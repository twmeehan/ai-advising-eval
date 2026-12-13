"""Run the review team (blind solver, fact-checker, quality reviewer, final auditor) over an existing
question set without changing it, and write a report of what they flag.

Usage: .venv/bin/python scripts/review_old_questions.py [evaluation_dataset.xlsx] [--out runs/old_review]
Only questions whose Source mentions the 2026 handbook are reviewed (the agents can only check against it).
"""
import json, sys, threading
from pathlib import Path
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pipeline import prompts as P
from pipeline.run import MODELS, Pipeline

args = [a for a in sys.argv[1:] if not a.startswith("--")]
xlsx = Path(args[0]) if args else ROOT.parent / "ai-advising/backend/set11/evaluation_dataset.xlsx"
out_dir = ROOT / "runs/old_review"

ws = load_workbook(xlsx, read_only=True)["Evaluation Questions"]
rows = ws.iter_rows(values_only=True)
header = [str(h) for h in next(rows)]
items = []
for r in rows:
    d = dict(zip(header, r))
    if d.get("Student-Style Question") and "2026" in str(d.get("Source")):
        items.append({"id": f"old-{int(d['ID']):02d}", "question": d["Student-Style Question"].strip(),
                      "answer": d["Reference Answer"].strip(), "citation": d.get("Evidence / Citation"),
                      "difficulty": str(d.get("Difficulty", "")).lower(), "topic": d.get("Topic")})

NOTE = ("NOTE: these items come from an older, hand-built question set. They have no key points and no verbatim "
        "evidence quotes, only a citation; do not flag the absence of those. Judge the question and the reference "
        "answer as written. Ignore the ~80-word length guideline. Use \"revise\" for a fixable flaw and \"reject\" "
        "for an item that is wrong or should not be in a benchmark.\n\n")
pipe = Pipeline(out_dir, target=1)
pipe.items = {}

solved = pipe.run_batched("solver", items, 6, lambda b: P.SOLVER.format(
    questions="\n".join(f"[{it['id']}] {it['question']}" for it in b)))

def fc(batch):
    return NOTE + P.FACT_CHECKER.format(items="\n\n".join(json.dumps({
        "id": it["id"], "question": it["question"], "reference_answer": it["answer"], "citation": it["citation"],
        "blind_solver": {k: solved.get(it["id"], {}).get(k) for k in ("answer", "pages", "confidence", "notes")}},
        ensure_ascii=False, indent=1) for it in batch))

def ql(batch):
    return NOTE + P.QUALITY_REVIEWER.format(types=P.QUESTION_TYPES, items="\n\n".join(json.dumps(
        {k: it[k] for k in ("id", "question", "answer", "difficulty")}, ensure_ascii=False, indent=1) for it in batch))

def au(batch):
    return NOTE + P.AUDITOR.format(items="\n\n".join(json.dumps(
        {k: it[k] for k in ("id", "question", "answer", "citation")}, ensure_ascii=False, indent=1) for it in batch))

res = {}
jobs = {"fact_checker": (fc, 4), "quality_reviewer": (ql, 8)}  # add "auditor": (au, 4) for a second accuracy opinion
res["auditor"] = {}
ths = [threading.Thread(target=lambda k=k, v=v: res.__setitem__(k, pipe.run_batched(k, items, v[1], v[0]))) for k, v in jobs.items()]
[t.start() for t in ths]; [t.join() for t in ths]

report = []
for it in items:
    i = it["id"]
    report.append({**it, "solver": solved.get(i), "fact_checker": res["fact_checker"].get(i),
                   "quality": res["quality_reviewer"].get(i), "auditor": res["auditor"].get(i)})
(out_dir / "old_review.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
for r in report:
    f, q, a = (r["fact_checker"] or {}), (r["quality"] or {}), (r["auditor"] or {})
    print(r["id"], "fact=%s quality=%s audit=%s solver=%s" % (f.get("verdict"), q.get("verdict"), a.get("verdict"), f.get("solver_agreement")))
