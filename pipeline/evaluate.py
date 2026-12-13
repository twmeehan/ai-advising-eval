"""Score an advising assistant against the benchmark.

1) Produce predictions with your own system: a JSONL file with one {"id": ..., "response": ...} per line.
   For a quick baseline you can let this script produce them with a Claude model, either closed-book
   (no handbook: measures how much is guessable) or open-book (full handbook in context: a ceiling):

       python -m pipeline.evaluate answer --mode closed --model haiku --out runs/eval/closed_haiku.jsonl

2) Grade them with the LLM judge (key-point rubric; see prompts.JUDGE):

       python -m pipeline.evaluate grade --predictions runs/eval/closed_haiku.jsonl
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import prompts as P
from .common import HANDBOOK_SYSTEM, ROOT, Agents

PLAIN_SYSTEM = ("You are an academic-advising assistant for graduate students in the Rutgers Electrical and "
                "Computer Engineering (ECE) graduate program. Answer the question concisely and directly.")
OPEN_SUFFIX = ("\n\nAnswer the following advising question using only the handbook. Be concise and direct. If "
               "the handbook does not specify something, say so.\n\nQuestion: ")


def load(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["answer", "grade"])
    ap.add_argument("--benchmark", default="benchmark/ece_grad_handbook_benchmark.jsonl")
    ap.add_argument("--predictions")
    ap.add_argument("--mode", choices=["closed", "open"], default="closed")
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--judge-model", default="sonnet")
    ap.add_argument("--out")
    ap.add_argument("--concurrency", type=int, default=6)
    a = ap.parse_args()

    bench = load(ROOT / a.benchmark)
    work_dir = ROOT / "runs/eval"
    agents = Agents(work_dir, {"sut": a.model, "judge": a.judge_model})
    pool = ThreadPoolExecutor(a.concurrency)

    if a.cmd == "answer":
        out = Path(a.out or work_dir / f"{a.mode}_{a.model}.jsonl")

        def ans(q):
            if a.mode == "open":
                return agents._raw("sut", HANDBOOK_SYSTEM, OPEN_SUFFIX.strip() + " " + q["question"])
            return agents._raw("sut", PLAIN_SYSTEM, q["question"])

        preds = [{"id": q["id"], "response": r} for q, r in zip(bench, pool.map(ans, bench))]
        out.write_text("".join(json.dumps(p, ensure_ascii=False) + "\n" for p in preds))
        print(f"wrote {len(preds)} predictions -> {out}")
        return

    preds = {p["id"]: p["response"] for p in load(Path(a.predictions))}

    def grade(q):
        resp = preds.get(q["id"])
        if not resp:
            return {"label": "incorrect", "rationale": "no response", "key_points_met": [], "contradictions": []}
        return agents.call_json("judge", P.JUDGE.format(
            question=q["question"], answer=q["answer"], response=resp,
            key_points="\n".join(f"{i}. {k}" for i, k in enumerate(q["key_points"], 1))), system=P.NOVELTY_SYSTEM)

    results = [{"id": q["id"], "question_type": q["question_type"], "difficulty": q["difficulty"], **g}
               for q, g in zip(bench, pool.map(grade, bench))]
    out = Path(a.out or Path(a.predictions).with_suffix(".graded.jsonl"))
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results))

    def summarize(rows):
        c = Counter(r["label"] for r in rows)
        n = len(rows)
        return f"n={n:3d}  correct={c['correct'] / n:6.1%}  partial={c['partial'] / n:6.1%}  incorrect={c['incorrect'] / n:6.1%}"

    print("overall".ljust(16), summarize(results))
    for field in ("question_type", "difficulty"):
        groups = defaultdict(list)
        for r in results:
            groups[r[field]].append(r)
        for k in sorted(groups):
            print(k.ljust(16), summarize(groups[k]))
    print(f"details -> {out}")


if __name__ == "__main__":
    main()
