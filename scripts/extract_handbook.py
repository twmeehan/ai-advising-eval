"""Extract the handbook PDF into cleaned, page-marked text.

Outputs (NAME defaults to "handbook", the ECE handbook):
  data/NAME_pages.json  {"1": "<raw page text>", ...}   (used for evidence-quote verification)
  data/NAME.txt         cleaned text with [[PAGE n]] markers (what the agents read)

Usage: .venv/bin/python scripts/extract_handbook.py [pdf_path] [NAME]
       .venv/bin/python scripts/extract_handbook.py SGS-Handbook.pdf sgs_handbook   (read by the grading reviewer)
"""
import json, re, sys
from pathlib import Path
import pymupdf

ROOT = Path(__file__).resolve().parent.parent
pdf = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "2026_ECE_Graduate_Student_Handbook.pdf"
name = sys.argv[2] if len(sys.argv) > 2 else "handbook"

def clean(text: str, page: str = "") -> str:
    lines = [l.strip() for l in text.splitlines()]
    lines = [l for l in lines if l and not re.fullmatch(r"\d+ \| P a g e", l)]
    if lines and lines[0] == page:      # a bare page number heading the page (the SGS handbook)
        lines = lines[1:]
    out, i = [], 0
    while i < len(lines):
        l = lines[i]
        # bullets are extracted on their own line; course codes too ("332:541" / "Stochastic ...")
        while (l in ("•", "o") or re.fullmatch(r"(• )?\d{3}:\d[\dx]{2}", l)) and i + 1 < len(lines):
            i += 1
            l = f"{l} {lines[i]}"
        l = re.sub(r"\s*\.{5,}\s*", " ... ", l)  # table-of-contents dot leaders
        out.append(l)
        i += 1
    return "\n".join(out)

doc = pymupdf.open(pdf)
pages = {str(i + 1): p.get_text() for i, p in enumerate(doc)}
(ROOT / "data").mkdir(exist_ok=True)
(ROOT / f"data/{name}_pages.json").write_text(json.dumps(pages, ensure_ascii=False, indent=0))
txt = "\n\n".join(f"[[PAGE {n}]]\n{clean(t, n)}" for n, t in pages.items())
(ROOT / f"data/{name}.txt").write_text(txt)
print(f"{len(pages)} pages, {len(txt.split())} words -> data/{name}.txt")
