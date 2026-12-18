"""Evaluate the set 11 RAG backend (ai-advising/backend/set11) against a published benchmark.

Asks set 11 every question in the benchmark, using its own retrieval, prompt and generation code unchanged,
then hands the answers to the grader in pipeline/evaluate.py (Luna and Haiku, Opus when they do not agree).

    python scripts/evaluate_set11.py --benchmark benchmark/handbook-recall-hard-100/benchmark.jsonl

Everything lands in runs/eval/set11_<model>_<benchmark name>/:
    responses.jsonl   set 11's answer to each question, with timings, token counts, the chunks it retrieved
                      and how many of the question's evidence quotes were in them
    graded.jsonl      each answer with every grader's verdict and reasons, and which key points it covered
    graded.csv        the same at a glance
    report.json       accuracy and completeness, overall and by type and difficulty, plus accuracy split by
                      whether retrieval found the evidence

A stopped run resumes: questions already answered are not asked again, and grader replies are cached.

Needs set 11's own packages (pip install -r scripts/requirements-set11.txt) and Ollama running with the
embedding model and, for a local --llm, that model pulled. A Portkey model (name starting with "@") needs
PORTKEY_API_KEY in the environment. Grading uses Claude and Codex usage; --answers-only skips it.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SET11 = ROOT.parent / "ai-advising/backend/set11"

from pipeline import evaluate  # noqa: E402


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--benchmark", required=True, help="a published benchmark.jsonl")
    ap.add_argument("--llm", default="gpt-oss:20b", help="the model set 11 answers with (default: gpt-oss:20b)")
    ap.add_argument("--embedding", default="bge-m3")
    ap.add_argument("--collection", default="bge_collection")
    ap.add_argument("--backend", default=str(SET11), help="the set 11 folder")
    ap.add_argument("--chroma", help="vector database folder (default: a private copy of the backend's own)")
    ap.add_argument("--out", help="results folder (default: runs/eval/set11_<llm>_<benchmark name>)")
    ap.add_argument("--limit", type=int, help="only the first N questions")
    ap.add_argument("--answers-only", action="store_true", help="collect set 11's answers and stop before grading")
    ap.add_argument("--fake-graders", action="store_true", help="stand-in graders, no model calls (to test the plumbing)")
    ap.add_argument("--no-review", action="store_true", help="skip the Opus review of failures against the ECE and SGS handbooks")
    a = ap.parse_args()

    bench_path = Path(a.benchmark) if Path(a.benchmark).is_absolute() else ROOT / a.benchmark
    name = bench_path.parent.name if bench_path.name == "benchmark.jsonl" else bench_path.stem
    out = Path(a.out) if a.out else ROOT / "runs/eval" / f"set11_{re.sub(r'[^A-Za-z0-9.]+', '-', a.llm).strip('-')}_{name}"
    out.mkdir(parents=True, exist_ok=True)

    backend = Path(a.backend).resolve()
    sys.path.insert(0, str(backend))
    try:
        import test_llms as T  # set 11's own question-answering module
    except ModuleNotFoundError as e:
        sys.exit(f"cannot load set 11 ({e}). Install its packages: pip install -r scripts/requirements-set11.txt")

    if a.chroma:
        chroma = Path(a.chroma).resolve()
    else:                       # work on a copy, so the backend's committed database is never opened for writing
        chroma = out / "chroma_copy"
        if not chroma.exists():
            shutil.copytree(backend / "embeddings/chroma_db_bge", chroma)
    T.EMBEDDING_MODEL, T.CHROMA_PATH, T.COLLECTION_NAME, T.LLM_MODEL = a.embedding, chroma, a.collection, a.llm
    if a.llm.startswith("@"):
        T.get_portkey_client()

    config = {"system": "set11", "backend": str(backend), "llm_model": a.llm, "embedding_model": a.embedding,
              "top_k": T.TOP_K, "section_index_top_k": getattr(T, "SECTION_INDEX_TOP_K", None),
              "num_ctx": None if a.llm.startswith("@") else T.NUM_CTX,
              "chunk_size": T.build_databases.CHUNK_SIZE, "chunk_overlap": T.build_databases.CHUNK_OVERLAP,
              "benchmark": str(bench_path), "limit": a.limit}
    (out / "config.json").write_text(json.dumps(config, indent=1))

    def ask(q: dict) -> dict:
        """The hook the grader calls for each question: set 11's answer plus what it retrieved."""
        r = T.ask_rag(q["question"])
        retrieved = norm(" ".join(c["text"] for c in r["chunks"]))
        hits = [norm(e["quote"]) in retrieved for e in q["evidence"]]
        rec = {"response": r["answer"] or "", "status": r["status"],
               "evidence_quotes": len(hits), "evidence_retrieved": sum(hits),
               **{k: r[k] for k in ("retrieval_seconds", "generation_seconds", "total_seconds", "prompt_tokens", "output_tokens")},
               "chunks": [{k: c.get(k) for k in ("rank", "id", "distance", "metadata", "text")} for c in r["chunks"]]}
        if r["error"]:
            rec["error"] = r["error"]      # recorded, and asked again if the run is resumed
        return rec

    bench = evaluate.load(bench_path)[:a.limit]
    print(f"set 11 ({a.llm}) on {len(bench)} questions from {name} -> {out}")
    responses = evaluate.collect(bench, ask, out)
    saved = {r["id"]: r for r in evaluate.load(out / "responses.jsonl")}
    errors = sum(bool(r.get("error")) for r in saved.values())
    if errors:
        print(f"{errors} question(s) got no answer from set 11; they count as not accurate. Run again to retry them.")
    if a.answers_only:
        print(f"answers saved in {out / 'responses.jsonl'}; not graded")
        return

    rep = evaluate.grade(bench, responses, out, fake=a.fake_graders, review=not a.no_review)

    # how much of a miss is retrieval: accuracy by whether the evidence quotes were in the retrieved chunks
    rows = evaluate.load(out / "graded.jsonl")
    groups = defaultdict(list)
    for r in rows:
        s = saved.get(r["id"], {})
        n, hit = s.get("evidence_quotes") or 0, s.get("evidence_retrieved") or 0
        groups["no evidence quotes" if not n else "all evidence retrieved" if hit == n
               else "none retrieved" if hit == 0 else "some retrieved"].append(r)
    rep["system"] = config
    rep["retrieval"] = {k: {"questions": len(v), "accurate": sum(r["accuracy"] == "pass" for r in v),
                            "complete": sum(bool(r["complete"]) for r in v)} for k, v in sorted(groups.items())}
    times = [s["total_seconds"] for s in saved.values() if s.get("total_seconds")]
    rep["seconds_per_question"] = round(sum(times) / len(times), 1) if times else None
    (out / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1))
    print("\n" + evaluate.summary(rep, out))
    print("By retrieval: " + ", ".join(f"{k} {v['accurate']}/{v['questions']} accurate" for k, v in rep["retrieval"].items()))
    from view_grades import build          # scripts/view_grades.py: one page to browse how each answer was graded
    print(f"Open in a browser to look through the grading: {build(out)}")


if __name__ == "__main__":
    main()
