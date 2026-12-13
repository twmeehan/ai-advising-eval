"""Run the set 11 COMPASS RAG backend (ai-advising/backend/set11/test_llms.py) over the benchmark.

Uses the backend's own retrieval, prompt and generation code unchanged; only the question source differs.
Needs the backend's dependencies (chromadb, ollama, portkey-ai, tiktoken, pymupdf, openpyxl) and a running
Ollama with the embedding model pulled.

    python scripts/run_set11.py --llm gpt-oss:20b --out runs/eval/set11_gpt-oss-20b.jsonl
    python -m pipeline.evaluate grade --predictions runs/eval/set11_gpt-oss-20b.jsonl

Writes <out> ({"id", "response"} per line, the format the grader takes) and <out stem>.details.json
(retrieved chunks, timings, and whether each evidence quote was in the retrieved context).

--chroma points at a copy of the vector database so the committed one is not opened for writing.
A Portkey model (name starting with "@") needs PORTKEY_API_KEY in the environment.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SET11 = ROOT.parent / "ai-advising/backend/set11"


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", default=str(SET11))
    ap.add_argument("--benchmark", default=str(ROOT / "benchmark/ece_grad_handbook_benchmark.jsonl"))
    ap.add_argument("--llm", default="gpt-oss:20b")
    ap.add_argument("--embedding", default="bge-m3")
    ap.add_argument("--chroma", help="vector DB directory (default: the backend's own)")
    ap.add_argument("--collection", default="bge_collection")
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()

    backend = Path(a.backend).resolve()
    sys.path.insert(0, str(backend))
    import test_llms as T  # the backend's evaluation module

    T.EMBEDDING_MODEL = a.embedding
    T.CHROMA_PATH = Path(a.chroma).resolve() if a.chroma else backend / "embeddings/chroma_db_bge"
    T.COLLECTION_NAME = a.collection
    T.LLM_MODEL = a.llm
    if a.llm.startswith("@"):
        T.get_portkey_client()

    bench = [json.loads(l) for l in Path(a.benchmark).read_text().splitlines() if l.strip()]
    if a.limit:
        bench = bench[: a.limit]

    out = Path(a.out)
    details_path = out.with_suffix(".details.json")
    done = {}
    if details_path.exists():  # resume
        done = {r["id"]: r for r in json.loads(details_path.read_text())["results"] if r["status"] == "ok"}

    config = {"backend": str(backend), "llm_model": a.llm, "embedding_model": a.embedding, "top_k": T.TOP_K,
              "num_ctx": None if a.llm.startswith("@") else T.NUM_CTX,
              "chunk_size": T.build_databases.CHUNK_SIZE, "chunk_overlap": T.build_databases.CHUNK_OVERLAP,
              "benchmark": Path(a.benchmark).name, "questions": len(bench)}
    results = []
    for i, q in enumerate(bench, 1):
        r = done.get(q["id"])
        if r is None:
            r = T.ask_rag(q["question"])
            r.pop("context", None)
            retrieved = norm(" ".join(c["text"] for c in r["chunks"]))
            hits = [norm(e["quote"]) in retrieved for e in q["evidence"]]
            r = {"id": q["id"], **r, "evidence_quotes": len(hits), "evidence_retrieved": sum(hits)}
        results.append(r)
        print(f"[{i}/{len(bench)}] {q['id']} {r['status']} evidence {r['evidence_retrieved']}/{r['evidence_quotes']} "
              f"{r['total_seconds']:.1f}s {r['error']}", flush=True)
        details_path.write_text(json.dumps({"configuration": config, "results": results}, indent=1, ensure_ascii=False))

    out.write_text("".join(json.dumps({"id": r["id"], "response": r["answer"]}, ensure_ascii=False) + "\n"
                           for r in results))
    errors = sum(r["status"] != "ok" for r in results)
    print(f"wrote {len(results)} predictions ({errors} errors) -> {out}\ndetails -> {details_path}")


if __name__ == "__main__":
    main()
