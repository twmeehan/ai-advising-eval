"""Review an existing question set with the pipeline's own reviewers, without revising anything.

Takes a spreadsheet of questions with reference answers (by default the set 11 evaluation dataset in the
ai-advising repo) and puts every question in front of the same agents the question pipeline uses, with their
normal instructions:

    blind solver      answers each question from the handbook without seeing the reference
    fact-checker      is the reference answer exactly right according to the handbook?
    quality reviewer  is it a good benchmark question?
    final auditor     the last independent check, run here on every question, not only on those that passed

Nothing is revised and nothing enters the question bank. A question counts as flagged when any of the three
reviewers gives a verdict other than "pass", or the fact-checker says the citation does not support the
answer. The report gives the share flagged, by whom, and why.

    python scripts/review_dataset.py

Everything lands in runs/review/<name>/: items.jsonl (the questions as the reviewers saw them),
reviews.jsonl (every agent's full reply per question), flags.csv and report.json. Agent replies are cached,
so a stopped run resumes. Uses Claude usage (Sonnet, Haiku, and Opus twice per question).
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline import prompts as P  # noqa: E402
from pipeline.common import HANDBOOK_SYSTEM, AgentError, Agents  # noqa: E402
from pipeline.flow import MODELS, chunks  # noqa: E402

DATASET = ROOT.parent / "ai-advising/backend/set11/evaluation_dataset.xlsx"

# The reviewers' instructions are used unchanged. This note only tells them what this set does not have.
NOTE = """

NOTE ON THESE ITEMS
They come from an existing outside dataset that has not been through any earlier review. Each has a question,
a reference answer and a citation (handbook page and section), and nothing else: no key points, no verbatim
evidence quotes, no question type and no persona. Do not flag an item for lacking those fields. Apply every
other standard exactly as written. Treat the citation as the evidence: check that the cited page and section
are where the handbook supports the answer. Nothing will be revised afterwards, so a verdict other than
"pass" simply records that the item has a problem; say precisely what it is."""


def load(path: Path) -> list[dict]:
    import openpyxl
    ws = openpyxl.load_workbook(path, read_only=True)["Evaluation Questions"]
    rows = list(ws.iter_rows(values_only=True))
    head = [str(h).strip() if h else "" for h in rows[0]]
    items = []
    for r in rows[1:]:
        d = dict(zip(head, r))
        if d.get("ID") in (None, "") or not d.get("Student-Style Question"):
            continue
        cite = str(d.get("Evidence / Citation") or "").strip()
        page = re.search(r"\bpp?\.\s*(\d+)", cite)
        items.append({"id": f"d{int(str(d['ID']).strip()):03d}", "question": str(d["Student-Style Question"]).strip(),
                      "answer": str(d.get("Reference Answer") or "").strip(), "citation": cite,
                      "cited_page": int(page.group(1)) if page else None, "topic": d.get("Topic"),
                      "difficulty": str(d.get("Difficulty") or "").strip().lower() or None, "source": d.get("Source")})
    return items


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", default=str(DATASET), help="the spreadsheet to review")
    ap.add_argument("--out", help="results folder (default: runs/review/<spreadsheet's folder>_<file name>)")
    ap.add_argument("--limit", type=int, help="only the first N questions")
    a = ap.parse_args()

    path = Path(a.dataset).resolve()
    out = Path(a.out) if a.out else ROOT / "runs/review" / f"{path.parent.name}_{path.stem}"
    out.mkdir(parents=True, exist_ok=True)
    items = load(path)[:a.limit]
    (out / "items.jsonl").write_text("".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items))
    print(f"reviewing {len(items)} questions from {path} -> {out}")

    agents = Agents(out, MODELS)
    pool = ThreadPoolExecutor(6)

    def batched(role, size, render, valid=None, todo=None, retry=False) -> dict[str, dict]:
        """One agent over all questions in batches; anything it skipped or left incomplete is asked again singly."""
        todo = items if todo is None else todo

        def work(batch):
            try:
                reply = agents.call_json(role, render(batch), HANDBOOK_SYSTEM)
            except AgentError as e:
                print(f"  ! {role} batch failed: {e}")
                return {}
            ids = {it["id"] for it in batch}
            return {r["id"]: r for r in reply if isinstance(r, dict) and r.get("id") in ids
                    and (valid is None or valid(r))} if isinstance(reply, list) else {}

        got: dict[str, dict] = {}
        for r in pool.map(work, chunks(todo, size)):
            got.update(r)
        missing = [it for it in todo if it["id"] not in got]
        if missing and not retry:
            print(f"  {role}: asking again for {len(missing)} incomplete or missing answer(s)")
            again = lambda b: render(b) + "\n\n(Reminder: return one object per item with every field of the output format filled in.)"
            got.update(batched(role, 1, again, valid, missing, retry=True))
        print(f"{role}: {len(got)} of {len(todo)} answered")
        return got

    evidence = lambda it: [{"citation": it["citation"], "page": it["cited_page"]}]
    solved = batched("solver", 6, lambda b: P.SOLVER.format(questions="\n".join(f"[{it['id']}] {it['question']}" for it in b)))

    fc_render = lambda b: P.FACT_CHECKER.format(items="\n\n".join(json.dumps({
        "id": it["id"], "question": it["question"], "reference_answer": it["answer"], "key_points": [],
        "question_type": None, "evidence": evidence(it),
        "blind_solver": {k: solved.get(it["id"], {}).get(k) for k in ("answer", "pages", "confidence", "notes")},
    }, ensure_ascii=False, indent=1) for it in b)) + NOTE
    ql_render = lambda b: P.QUALITY_REVIEWER.format(types=P.QUESTION_TYPES, items="\n\n".join(json.dumps({
        "id": it["id"], "question": it["question"], "answer": it["answer"], "key_points": [], "question_type": None,
        "difficulty": it["difficulty"], "persona": None}, ensure_ascii=False, indent=1) for it in b)) + NOTE
    au_render = lambda b: P.AUDITOR_BANK.format(items="\n\n".join(json.dumps({
        "id": it["id"], "question": it["question"], "answer": it["answer"], "evidence": evidence(it),
        "question_type": None, "key_points": []}, ensure_ascii=False, indent=1) for it in b)) + NOTE

    review_ok = lambda r: r.get("verdict") in ("pass", "revise", "reject")
    res: dict[str, dict] = {}
    jobs = [("fact_checker", 4, fc_render, review_ok), ("quality_reviewer", 8, ql_render, review_ok),
            ("auditor", 4, au_render, lambda r: r.get("verdict") in ("pass", "fail", "unsure"))]
    threads = [threading.Thread(target=lambda j=j: res.__setitem__(j[0], batched(*j))) for j in jobs]
    [t.start() for t in threads]
    [t.join() for t in threads]

    rows = []
    for it in items:
        s, f, q, au = solved.get(it["id"]), res["fact_checker"].get(it["id"]), res["quality_reviewer"].get(it["id"]), res["auditor"].get(it["id"])
        flags = []
        if f and f["verdict"] != "pass":
            flags.append("fact-checker")
        if f and f["verdict"] == "pass" and f.get("evidence_ok") is False:
            flags.append("citation")
        if q and q["verdict"] != "pass":
            flags.append("quality reviewer")
        if au and au["verdict"] != "pass":
            flags.append("final auditor")
        rows.append({**it, "flags": flags, "flagged": bool(flags), "unreviewed": [n for n, r in (("fact-checker", f), ("quality reviewer", q), ("final auditor", au)) if not r],
                     "reviews": {"solver": s, "fact_checker": f, "quality": q, "auditor": au}})
    (out / "reviews.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))

    def why(r: dict) -> str:
        v, parts = r["reviews"], []
        if "fact-checker" in r["flags"] or "citation" in r["flags"]:
            f = v["fact_checker"]
            parts.append("FACT: " + "; ".join(map(str, (f.get("unsupported_or_wrong") or []) + (f.get("missing_conditions_or_conflicts") or []))) or str(f.get("fix")))
        if "quality reviewer" in r["flags"]:
            parts.append("QUALITY: " + "; ".join(map(str, v["quality"].get("issues") or [])))
        if "final auditor" in r["flags"]:
            parts.append("AUDIT: " + "; ".join(map(str, v["auditor"].get("problems") or [])) + " " + str(v["auditor"].get("for_reviewer") or ""))
        return " | ".join(parts)

    with open(out / "flags.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "difficulty", "topic", "flagged", "flagged_by", "fact_checker", "solver_agreement", "citation_ok",
                    "quality", "auditor", "question", "reference_answer", "why"])
        for r in rows:
            v = r["reviews"]
            g = lambda k, f: (v[k] or {}).get(f)
            w.writerow([r["id"], r["difficulty"], r["topic"], r["flagged"], ", ".join(r["flags"]), g("fact_checker", "verdict"),
                        g("fact_checker", "solver_agreement"), g("fact_checker", "evidence_ok"), g("quality", "verdict"),
                        g("auditor", "verdict"), r["question"], r["answer"], why(r)])

    n = len(rows)
    flagged = [r for r in rows if r["flagged"]]
    accuracy = [r for r in rows if set(r["flags"]) & {"fact-checker", "final auditor", "citation"}]
    rep = {"dataset": str(path), "questions": n, "flagged": len(flagged), "flagged_rate": round(len(flagged) / n, 4) if n else None,
           "flagged_by": dict(Counter(f for r in rows for f in r["flags"])),
           "flagged_for_accuracy": len(accuracy), "flagged_for_quality_only": len(flagged) - len(accuracy),
           "flagged_by_how_many_reviewers": dict(sorted(Counter(len(set(r["flags"]) - {"citation"}) for r in flagged).items())),
           "verdicts": {k: dict(Counter((r["reviews"][k] or {}).get("verdict", "no answer") for r in rows)) for k in ("fact_checker", "quality", "auditor")},
           "solver_agreement": dict(Counter((r["reviews"]["fact_checker"] or {}).get("solver_agreement", "no answer") for r in rows)),
           "by_difficulty": {d: {"questions": sum(r["difficulty"] == d for r in rows), "flagged": sum(r["difficulty"] == d and r["flagged"] for r in rows)}
                             for d in sorted({r["difficulty"] or "" for r in rows})},
           "not_fully_reviewed": [r["id"] for r in rows if r["unreviewed"]],
           "models": {k: MODELS[k] for k in ("solver", "fact_checker", "quality_reviewer", "auditor")}}
    (out / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1))
    print(f"\nFlagged: {len(flagged)} of {n} ({100 * len(flagged) / n:.0f}%)" if n else "no questions")
    print(f"  by reviewer: {rep['flagged_by']}")
    print(f"  for accuracy (fact-checker, auditor or citation): {len(accuracy)}; for quality only: {rep['flagged_for_quality_only']}")
    print(f"  verdicts: {rep['verdicts']}")
    if rep["not_fully_reviewed"]:
        print(f"  not fully reviewed (an agent gave no answer): {rep['not_fully_reviewed']}")
    print(f"Everything is saved in {out}")


if __name__ == "__main__":
    main()
