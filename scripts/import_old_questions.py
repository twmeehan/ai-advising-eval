"""Import previously used evaluation questions so the novelty agent can screen against them.

Reads the spreadsheets used by the ai-advising repo (columns: "Student-Style Question",
"Reference Answer", "Source", ...) and writes data/old_questions.jsonl.

Usage: .venv/bin/python scripts/import_old_questions.py [xlsx ...]
"""
import json, sys
from pathlib import Path
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = [
    ROOT.parent / "ai-advising/backend/set11/evaluation_dataset.xlsx",
    ROOT.parent / "ai-advising/backend/set4/evaluation_questions.xlsx",
    ROOT.parent / "ai-advising/backend/set3/evaluation_questions.xlsx",
]
paths = [Path(p) for p in sys.argv[1:]] or DEFAULT
seen, rows = set(), []
for path in paths:
    ws = load_workbook(path, read_only=True)["Evaluation Questions"]
    it = ws.iter_rows(values_only=True)
    header = [str(h) for h in next(it)]
    for r in it:
        d = dict(zip(header, r))
        q = (d.get("Student-Style Question") or "").strip()
        if not q or q.lower() in seen:
            continue
        seen.add(q.lower())
        rows.append({
            "id": f"old-{len(rows) + 1:03d}",
            "question": q,
            "answer": (d.get("Reference Answer") or "").strip(),
            "source": d.get("Source"),
            "topic": d.get("Topic"),
            "origin": f"{path.parent.name}/{path.name}#{d.get('ID')}",
        })
out = ROOT / "data/old_questions.jsonl"
out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
print(f"{len(rows)} old questions -> {out}")
