"""Grade an advising system's responses against a published benchmark.

This is only the grading. Getting the questions into a system and its responses out is done elsewhere; this
script takes the result as a JSONL file with one {"id": ..., "response": ...} object per line, where id is a
question id from the benchmark.

    python -m pipeline.evaluate --benchmark benchmark/v1/benchmark.jsonl --responses my_system.jsonl

How a response is graded
  1. Two small graders, Luna (through Codex) and Haiku, each see the question, the response, the reference
     answer and the key points, without seeing each other. Each says pass, fail or raise.
  2. Both pass -> pass. Both fail -> fail. They disagree, or either one raises (or gives no answer) -> the
     response goes to Opus, whose verdict is final.
A response passes when it states every required key point and contradicts nothing in the reference.
Optional key points never decide the verdict.

Results go to runs/eval/<name>/: graded.jsonl (one line per question, with every grader's verdict and
reason) and report.json. Agent replies are cached there, so an interrupted run resumes where it stopped.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import prompts as P
from .common import ROOT, AgentError, Agents

GRADERS = {"luna": "codex:gpt-6-luna", "haiku": "haiku"}     # the two small graders, by name
SENIOR = "opus"                                               # settles anything they do not agree on
PER_CALL = 8            # responses per small-grader call
PER_SENIOR_CALL = 4     # responses per Opus call
CONCURRENCY = 8


def load(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def chunks(xs: list, n: int) -> list[list]:
    return [xs[i:i + n] for i in range(0, len(xs), n)]


def key_points(q: dict) -> tuple[list[str], list[str]]:
    """(required, optional) key points of a benchmark question. Untagged key points count as required."""
    req, opt = [], []
    for k in q["key_points"]:
        text, role = (k["text"], k.get("role", "required")) if isinstance(k, dict) else (k, "required")
        (opt if role == "optional" else req).append(text)
    return req, opt


def view(q: dict, response: str, extra: dict | None = None) -> str:
    req, opt = key_points(q)
    return json.dumps({"id": q["id"], "question": q["question"], "reference_answer": q["answer"],
                       "required_key_points": req, "optional_key_points": opt, "response": response,
                       **(extra or {})}, ensure_ascii=False, indent=1)


class FakeGraders:
    """Stand-in graders for testing the plumbing: verdicts come from a hash of the id, no model calls."""
    def call_json(self, role: str, prompt: str, system: str = ""):
        out = []
        for i in re.findall(r'^ "id": "([^"]+)"', prompt, re.M):       # view() puts each item's id on its own line
            h = int(hashlib.sha256((role + i).encode()).hexdigest(), 16) % 10
            v = ("pass" if h < 5 else "fail") if role == "senior" else ("pass" if h < 6 else "fail" if h < 9 else "raise")
            out.append({"id": i, "required_covered": [v == "pass"], "contradiction": None, "verdict": v, "why": f"[demo] {role}"})
        return out


def grade(bench: list[dict], responses: dict[str, str], out_dir: Path, fake: bool = False, log=print) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    agents = FakeGraders() if fake else Agents(out_dir, {**GRADERS, "senior": SENIOR})
    pool = ThreadPoolExecutor(CONCURRENCY)
    qs = {q["id"]: q for q in bench}
    todo = [q for q in bench if str(responses.get(q["id"], "")).strip()]
    ok = lambda r, allowed: isinstance(r, dict) and r.get("verdict") in allowed

    def run(role: str, template: str, items: list[tuple[dict, str]], size: int, allowed: tuple) -> dict[str, dict]:
        def work(batch):
            try:
                out = agents.call_json(role, template.format(items="\n\n".join(text for _, text in batch)), P.GRADER_SYSTEM)
            except AgentError as e:
                log(f"  ! {role} call failed: {e}")
                return {}
            ids = {q["id"] for q, _ in batch}
            return {r["id"]: r for r in out if ok(r, allowed) and r.get("id") in ids} if isinstance(out, list) else {}
        res: dict[str, dict] = {}
        for r in pool.map(work, chunks(items, size)):
            res.update(r)
        missing = [it for it in items if it[0]["id"] not in res]
        if missing and size > 1:              # ask again, one at a time, for anything skipped or malformed
            res.update(run(role, template + "\n\n(Reminder: one object per item, every field filled in.)", missing, 1, allowed))
        return res

    # ---- the two small graders, independently and at the same time
    first = [(q, view(q, responses[q["id"]])) for q in todo]
    log(f"grading {len(todo)} responses with {' and '.join(GRADERS)}")
    futs = {name: pool.submit(run, name, P.GRADER, first, PER_CALL, ("pass", "fail", "raise")) for name in GRADERS}
    small = {name: f.result() for name, f in futs.items()}

    # ---- anything not unanimous goes to the senior grader
    def why_escalated(i: str) -> str | None:
        vs = [small[n].get(i, {}).get("verdict") for n in GRADERS]
        if any(v is None for v in vs):
            return "a grader gave no answer"
        if "raise" in vs:
            return "raised by a grader"
        return None if len(set(vs)) == 1 else "graders disagreed"
    reasons = {q["id"]: why_escalated(q["id"]) for q in todo}
    up = [q for q in todo if reasons[q["id"]]]
    senior: dict[str, dict] = {}
    if up:
        log(f"{len(up)} of {len(todo)} go to {SENIOR}")
        brief = lambda r: {k: r.get(k) for k in ("verdict", "why", "contradiction")} if r else None
        senior = run("senior", P.GRADER_SENIOR, [(q, view(q, responses[q["id"]], {
            "grader_verdicts": {n: brief(small[n].get(q["id"])) for n in GRADERS}})) for q in up], PER_SENIOR_CALL, ("pass", "fail"))
    pool.shutdown(wait=False)

    # ---- results
    rows = []
    for q in bench:
        i = q["id"]
        row = {"id": i, "question_type": q.get("question_type"), "difficulty": q.get("difficulty"),
               "response": responses.get(i, ""), **{n: small[n].get(i) for n in GRADERS}, "senior": senior.get(i),
               "escalated": reasons.get(i)}
        if i not in reasons:
            row.update(verdict="fail", decided_by="no response")
        elif reasons[i]:
            row.update(verdict=senior[i]["verdict"], decided_by=SENIOR) if i in senior else row.update(verdict="ungraded", decided_by="nobody")
        else:
            row.update(verdict=small[next(iter(GRADERS))][i]["verdict"], decided_by="graders")
        rows.append(row)
    (out_dir / "graded.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))

    graded = [r for r in rows if r["verdict"] != "ungraded"]
    rate = lambda rs: round(sum(r["verdict"] == "pass" for r in rs) / len(rs), 4) if rs else None
    def split(field):
        groups = defaultdict(list)
        for r in graded:
            groups[r[field]].append(r)
        return {k: {"questions": len(v), "pass": sum(r["verdict"] == "pass" for r in v), "pass_rate": rate(v)} for k, v in sorted(groups.items(), key=lambda kv: str(kv[0]))}
    esc = [r for r in rows if r["escalated"] and r["senior"]]
    agree = lambda n: sum((r[n] or {}).get("verdict") == r["verdict"] for r in esc)
    report = {
        "questions": len(bench), "pass": sum(r["verdict"] == "pass" for r in rows), "fail": sum(r["verdict"] == "fail" for r in rows),
        "ungraded": len(rows) - len(graded), "no_response": sum(r["decided_by"] == "no response" for r in rows),
        "pass_rate": rate(graded), "by_type": split("question_type"), "by_difficulty": split("difficulty"),
        "graders": dict(GRADERS), "senior": SENIOR, "sent_to_senior": len(up),
        "sent_to_senior_rate": round(len(up) / len(todo), 4) if todo else None,
        "why_sent": dict(Counter(reasons[q["id"]] for q in up)),
        "senior_agreed_with": {n: agree(n) for n in GRADERS},
        "small_grader_verdicts": {n: dict(Counter((small[n].get(q["id"]) or {}).get("verdict", "no answer") for q in todo)) for n in GRADERS},
    }
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--benchmark", required=True, help="a published benchmark.jsonl")
    ap.add_argument("--responses", required=True, help='JSONL, one {"id": ..., "response": ...} per line')
    ap.add_argument("--out", help="results folder (default: runs/eval/<responses file name>)")
    ap.add_argument("--fake", action="store_true", help="stand-in graders, no model calls (to test the plumbing)")
    a = ap.parse_args()
    path = lambda s: Path(s) if Path(s).is_absolute() else ROOT / s
    bench = load(path(a.benchmark))
    raw = load(path(a.responses))
    responses = {str(r["id"]): str(r.get("response", r.get("answer", r.get("output", "")))) for r in raw if "id" in r}
    unknown = sorted(set(responses) - {q["id"] for q in bench})
    if unknown:
        print(f"note: {len(unknown)} response id(s) are not in the benchmark and are ignored, e.g. {unknown[:3]}")
    out_dir = path(a.out) if a.out else ROOT / "runs/eval" / (Path(a.responses).stem + ("_demo" if a.fake else ""))
    rep = grade(bench, responses, out_dir, fake=a.fake)
    pct = lambda x: "n/a" if x is None else f"{100 * x:.1f}%"
    print(f"\n{rep['pass']} of {rep['questions']} passed ({pct(rep['pass_rate'])}); {rep['fail']} failed"
          + (f", of which {rep['no_response']} had no response" if rep["no_response"] else "")
          + (f"; {rep['ungraded']} could not be graded" if rep["ungraded"] else ""))
    for name, part in (("By type", rep["by_type"]), ("By difficulty", rep["by_difficulty"])):
        print(f"{name}: " + ", ".join(f"{k} {v['pass']}/{v['questions']}" for k, v in part.items()))
    print(f"Sent to {rep['senior']}: {rep['sent_to_senior']} ({pct(rep['sent_to_senior_rate'])}) {rep['why_sent']}; "
          f"it agreed with " + ", ".join(f"{n} {c}" for n, c in rep["senior_agreed_with"].items()))
    print(f"Details: {out_dir}/graded.jsonl and report.json")


if __name__ == "__main__":
    main()
