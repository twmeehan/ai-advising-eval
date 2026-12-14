"""Grade an advising system against a published benchmark.

This is the grading plumbing. Two ways in:

1. A hook. Any script can hand over a function that answers one question, and this module walks the whole
   benchmark, saves every answer, then grades them:

       from pipeline import evaluate
       evaluate.run(benchmark_path, ask, out_dir)        # ask(question_record) -> answer text, or a dict
                                                         # with "response" plus anything else worth keeping

2. A file of answers already collected, one {"id": ..., "response": ...} object per line:

       python -m pipeline.evaluate --benchmark benchmark/<name>/benchmark.jsonl --responses answers.jsonl

How a response is graded
  Two small graders, Luna (through Codex) and Haiku, each see the question, the response, the reference
  answer and the key points, without seeing each other. Each says pass, fail or raise, and marks every key
  point as covered or not. Both pass -> pass. Both fail -> fail. They disagree, or either one raises (or
  gives no answer) -> the response goes to Opus, whose verdict is final.

Two scores, kept apart
  accuracy      the verdict above: every REQUIRED key point is stated and nothing contradicts the reference.
  completeness  accurate, and every key point is stated, the optional ones too. A key point counts as
                covered when Opus says so (if Opus decided) or when both small graders say so.

Everything is saved in the output folder: responses.jsonl (the system's answers), graded.jsonl (one line per
question with the answer, the reference, each grader's verdict and reasons, and which key points were
covered), graded.csv (the same at a glance) and report.json (accuracy and completeness, overall and by type
and difficulty). Agent replies are cached there, so an interrupted run resumes where it stopped.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from . import prompts as P
from .common import ROOT, AgentError, Agents

GRADERS = {"luna": "codex:gpt-6-luna", "haiku": "haiku"}     # the two small graders, by name
SENIOR = "opus"                                               # settles anything they do not agree on
PER_CALL = 8            # responses per small-grader call
PER_SENIOR_CALL = 4     # responses per Opus call
CONCURRENCY = 8


def load(path: Path) -> list[dict]:
    return [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()]


def chunks(xs: list, n: int) -> list[list]:
    return [xs[i:i + n] for i in range(0, len(xs), n)]


def key_points(q: dict) -> list[dict]:
    """A benchmark question's key points as [{"text", "role"}]; untagged ones count as required."""
    return [{"text": k["text"], "role": k.get("role", "required")} if isinstance(k, dict) else {"text": k, "role": "required"}
            for k in q["key_points"]]


def view(q: dict, response: str, extra: dict | None = None) -> str:
    return json.dumps({"id": q["id"], "question": q["question"], "reference_answer": q["answer"],
                       "key_points": [f"({k['role']}) {k['text']}" for k in key_points(q)], "response": response,
                       **(extra or {})}, ensure_ascii=False, indent=1)


class FakeGraders:
    """Stand-in graders for testing the plumbing: verdicts come from a hash of the id, no model calls."""
    def call_json(self, role: str, prompt: str, system: str = ""):
        out = []
        items = prompt.split("ITEMS", 1)[1]
        for m in re.finditer(r'^ "id": "([^"]+)"', items, re.M):       # view() puts each item's id on its own line
            i = m.group(1)
            n = len(re.findall(r'^  "\((?:required|optional)\) ', items[m.end():].split('"response"', 1)[0], re.M))
            h = int(hashlib.sha256((role + i).encode()).hexdigest(), 16) % 10
            v = ("pass" if h < 5 else "fail") if role == "senior" else ("pass" if h < 6 else "fail" if h < 9 else "raise")
            out.append({"id": i, "covered": [v == "pass" and (k + h) % 4 != 0 or k == 0 and v == "pass" for k in range(n)],
                        "contradiction": None, "verdict": v, "why": f"[demo] {role}"})
        return out


# ---------------------------------------------------------------------------------- collecting answers

def collect(bench: list[dict], ask: Callable[[dict], object], out_dir: Path, log=print) -> dict[str, str]:
    """Walk the whole benchmark through `ask` and save each answer as it arrives (responses.jsonl).
    `ask` gets the question record and returns the answer text, or a dict with "response" and any extra
    fields to keep. Questions already answered in an earlier, interrupted run are not asked again."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "responses.jsonl"
    done = {r["id"]: r for r in load(path)} if path.exists() else {}
    with open(path, "a") as f:
        for n, q in enumerate(bench, 1):
            if q["id"] in done and not done[q["id"]].get("error"):
                continue
            try:
                r = ask(q)
                rec = {"id": q["id"], **(r if isinstance(r, dict) else {"response": str(r)})}
            except Exception as e:           # one failed question must not lose the rest of the run
                rec = {"id": q["id"], "response": "", "error": f"{type(e).__name__}: {e}"[:500]}
            done[q["id"]] = rec
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            log(f"[{n}/{len(bench)}] {q['id']} " + (f"ERROR {rec['error']}" if rec.get("error") else f"{len(str(rec.get('response', '')))} chars"))
    # keep only the latest record per question, in benchmark order
    path.write_text("".join(json.dumps(done[q["id"]], ensure_ascii=False) + "\n" for q in bench if q["id"] in done))
    return {i: str(r.get("response", "")) for i, r in done.items()}


# ---------------------------------------------------------------------------------- grading

def grade(bench: list[dict], responses: dict[str, str], out_dir: Path, fake: bool = False, log=print) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    agents = FakeGraders() if fake else Agents(out_dir, {**GRADERS, "senior": SENIOR})
    pool = ThreadPoolExecutor(CONCURRENCY)
    kps = {q["id"]: key_points(q) for q in bench}
    todo = [q for q in bench if str(responses.get(q["id"], "")).strip()]

    def ok(r, allowed) -> bool:        # a usable answer: a verdict, and one covered/not for every key point
        return (isinstance(r, dict) and r.get("verdict") in allowed and r.get("id") in kps and isinstance(r.get("covered"), list)
                and len(r["covered"]) == len(kps[r["id"]]) and all(isinstance(c, bool) for c in r["covered"]))

    def ask_graders(role: str, template: str, items: list[tuple[dict, str]], size: int, allowed: tuple) -> dict[str, dict]:
        def work(batch):
            try:
                out = agents.call_json(role, template.format(items="\n\n".join(text for _, text in batch)), P.GRADER_SYSTEM)
            except AgentError as e:
                log(f"  ! {role} call failed: {e}")
                return {}
            ids = {q["id"] for q, _ in batch}
            return {r["id"]: r for r in out if ok(r, allowed) and r["id"] in ids} if isinstance(out, list) else {}
        res: dict[str, dict] = {}
        for r in pool.map(work, chunks(items, size)):
            res.update(r)
        missing = [it for it in items if it[0]["id"] not in res]
        if missing and size > 1:              # ask again, one at a time, for anything skipped or malformed
            res.update(ask_graders(role, template + "\n\n(Reminder: one object per item, every field filled in, one true/false per key point.)", missing, 1, allowed))
        return res

    # ---- the two small graders, independently and at the same time
    first = [(q, view(q, responses[q["id"]])) for q in todo]
    log(f"grading {len(todo)} responses with {' and '.join(GRADERS)}")
    futs = {name: pool.submit(ask_graders, name, P.GRADER, first, PER_CALL, ("pass", "fail", "raise")) for name in GRADERS}
    small = {name: f.result() for name, f in futs.items()}

    # ---- anything not unanimous goes to the senior grader
    def why_escalated(i: str) -> str | None:
        vs = [small[n].get(i, {}).get("verdict") for n in GRADERS]
        if any(v is None for v in vs):
            return "a grader gave no answer"
        if "raise" in vs:
            return "raised by a grader"
        if any(small[n][i]["verdict"] == "pass" and small[n][i].get("contradiction") for n in GRADERS):
            return "a grader passed it but noted a contradiction"
        return None if len(set(vs)) == 1 else "graders disagreed"
    reasons = {q["id"]: why_escalated(q["id"]) for q in todo}
    up = [q for q in todo if reasons[q["id"]]]
    senior: dict[str, dict] = {}
    if up:
        log(f"{len(up)} of {len(todo)} go to {SENIOR}")
        brief = lambda r: {k: r.get(k) for k in ("verdict", "why", "contradiction", "covered")} if r else None
        senior = ask_graders("senior", P.GRADER_SENIOR, [(q, view(q, responses[q["id"]], {
            "grader_verdicts": {n: brief(small[n].get(q["id"])) for n in GRADERS}})) for q in up], PER_SENIOR_CALL, ("pass", "fail"))
    pool.shutdown(wait=False)

    # ---- one row per question
    rows = []
    for q in bench:
        i, kp = q["id"], kps[q["id"]]
        gs = {n: small[n].get(i) for n in GRADERS}
        row = {"id": i, "question_type": q.get("question_type"), "difficulty": q.get("difficulty"), "question": q["question"],
               "reference_answer": q["answer"], "response": responses.get(i, ""), "escalated": reasons.get(i)}
        covered = None
        if i not in reasons:
            row.update(accuracy="fail", decided_by="no response", why="the system gave no response")
        elif reasons[i]:
            s = senior.get(i)
            row.update(accuracy=s["verdict"], decided_by=SENIOR, why=s.get("why"), contradiction=s.get("contradiction")) if s else \
                row.update(accuracy="ungraded", decided_by="nobody", why="no grader returned a usable verdict")
            covered = s["covered"] if s else None
        else:
            a = gs[next(iter(GRADERS))]
            row.update(accuracy=a["verdict"], decided_by="graders", why=" / ".join(f"{n}: {g.get('why', '')}" for n, g in gs.items()),
                       contradiction=next((g.get("contradiction") for g in gs.values() if g.get("contradiction")), None)
                       if a["verdict"] == "fail" else None)
            covered = [all(g["covered"][k] for g in gs.values()) for k in range(len(kp))]     # both must say so
            row["coverage_disagreements"] = sum(len({g["covered"][k] for g in gs.values()}) > 1 for k in range(len(kp)))
        row["key_points"] = [{**k, "covered": covered[n] if covered else None,
                              **{g: (gs[g]["covered"][n] if gs[g] else None) for g in GRADERS},
                              **({SENIOR: senior[i]["covered"][n]} if i in senior else {})} for n, k in enumerate(kp)]
        row["complete"] = None if row["accuracy"] == "ungraded" else bool(row["accuracy"] == "pass" and covered and all(covered))
        row["required_covered"] = None if covered is None else f"{sum(c for c, k in zip(covered, kp) if k['role'] == 'required')}/{sum(k['role'] == 'required' for k in kp)}"
        row["optional_covered"] = None if covered is None else f"{sum(c for c, k in zip(covered, kp) if k['role'] == 'optional')}/{sum(k['role'] == 'optional' for k in kp)}"
        row.update(graders=gs, senior=senior.get(i))
        rows.append(row)
    (out_dir / "graded.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    with open(out_dir / "graded.csv", "w", newline="") as f:
        w = csv.writer(f)
        cols = ["id", "question_type", "difficulty", "accuracy", "complete", "decided_by", "required_covered", "optional_covered",
                "contradiction", "why", "question", "response", "reference_answer"]
        w.writerow(cols)
        w.writerows([[r.get(c) for c in cols] for r in rows])

    # ---- the two scores, kept apart
    graded = [r for r in rows if r["accuracy"] != "ungraded"]
    def score(hit) -> dict:
        def part(rs):
            return {"questions": len(rs), "count": sum(map(hit, rs)), "rate": round(sum(map(hit, rs)) / len(rs), 4) if rs else None}
        def split(field):
            groups = defaultdict(list)
            for r in graded:
                groups[r[field]].append(r)
            return {str(k): part(v) for k, v in sorted(groups.items(), key=lambda kv: str(kv[0]))}
        return {**part(graded), "by_type": split("question_type"), "by_difficulty": split("difficulty")}
    esc = [r for r in rows if r["escalated"] and r["senior"]]
    opt = [k for r in graded for k in r["key_points"] if k["role"] == "optional" and k["covered"] is not None]
    req = [k for r in graded for k in r["key_points"] if k["role"] == "required" and k["covered"] is not None]
    report = {
        "questions": len(bench), "graded": len(graded), "ungraded": len(rows) - len(graded),
        "no_response": sum(r["decided_by"] == "no response" for r in rows),
        "accuracy": {"means": "every required key point stated and nothing contradicts the reference", **score(lambda r: r["accuracy"] == "pass")},
        "completeness": {"means": "accurate, and every key point stated, optional ones included", **score(lambda r: bool(r["complete"])),
                         "required_points_covered": f"{sum(k['covered'] for k in req)}/{len(req)}",
                         "optional_points_covered": f"{sum(k['covered'] for k in opt)}/{len(opt)}",
                         "questions_where_graders_split_on_a_point": sum(bool(r.get("coverage_disagreements")) for r in rows)},
        "grading": {"graders": dict(GRADERS), "senior": SENIOR, "sent_to_senior": len(up),
                    "sent_to_senior_rate": round(len(up) / len(todo), 4) if todo else None,
                    "why_sent": dict(Counter(reasons[q["id"]] for q in up)),
                    "senior_agreed_with": {n: sum((r["graders"][n] or {}).get("verdict") == r["accuracy"] for r in esc) for n in GRADERS},
                    "small_grader_verdicts": {n: dict(Counter((small[n].get(q["id"]) or {}).get("verdict", "no answer") for q in todo)) for n in GRADERS}},
    }
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    return report


def summary(rep: dict, out_dir: Path) -> str:
    pct = lambda x: "n/a" if x is None else f"{100 * x:.1f}%"
    a, c, g = rep["accuracy"], rep["completeness"], rep["grading"]
    lines = [f"Accuracy:     {a['count']} of {a['questions']} ({pct(a['rate'])})  required points covered, nothing contradicted",
             f"Completeness: {c['count']} of {c['questions']} ({pct(c['rate'])})  accurate and every optional point covered too",
             "Accuracy by type: " + ", ".join(f"{k} {v['count']}/{v['questions']}" for k, v in a["by_type"].items()),
             "Accuracy by difficulty: " + ", ".join(f"{k} {v['count']}/{v['questions']}" for k, v in a["by_difficulty"].items()),
             f"Optional key points covered: {c['optional_points_covered']}",
             f"Sent to {g['senior']}: {g['sent_to_senior']} ({pct(g['sent_to_senior_rate'])}) {g['why_sent']}; it agreed with "
             + ", ".join(f"{n} {k}" for n, k in g["senior_agreed_with"].items())]
    if rep["no_response"] or rep["ungraded"]:
        lines.append(f"No response: {rep['no_response']} (counted as not accurate). Could not be graded: {rep['ungraded']} (left out).")
    return "\n".join(lines + [f"Everything is saved in {out_dir}"])


def run(benchmark: Path | str, ask: Callable[[dict], object], out_dir: Path | str, limit: int | None = None,
        fake_graders: bool = False, log=print) -> dict:
    """The hook: answer every benchmark question with `ask`, save the answers, grade them, save the scores."""
    bench, out_dir = load(Path(benchmark))[:limit], Path(out_dir)
    responses = collect(bench, ask, out_dir, log)
    rep = grade(bench, responses, out_dir, fake=fake_graders, log=log)
    log("\n" + summary(rep, out_dir))
    return rep


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--benchmark", required=True, help="a published benchmark.jsonl")
    ap.add_argument("--responses", required=True, help='JSONL, one {"id": ..., "response": ...} per line')
    ap.add_argument("--out", help="results folder (default: runs/eval/<responses file name>)")
    ap.add_argument("--fake", action="store_true", help="stand-in graders, no model calls (to test the plumbing)")
    a = ap.parse_args()
    path = lambda s: Path(s) if Path(s).is_absolute() else ROOT / s
    bench = load(path(a.benchmark))
    responses = {str(r["id"]): str(r.get("response", r.get("answer", r.get("output", "")))) for r in load(path(a.responses)) if "id" in r}
    unknown = sorted(set(responses) - {q["id"] for q in bench})
    if unknown:
        print(f"note: {len(unknown)} response id(s) are not in the benchmark and are ignored, e.g. {unknown[:3]}")
    out_dir = path(a.out) if a.out else ROOT / "runs/eval" / (Path(a.responses).stem + ("_demo" if a.fake else ""))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "responses.jsonl").write_text("".join(json.dumps({"id": q["id"], "response": responses[q["id"]]}, ensure_ascii=False) + "\n"
                                                     for q in bench if q["id"] in responses))
    print("\n" + summary(grade(bench, responses, out_dir, fake=a.fake), out_dir))


if __name__ == "__main__":
    main()
