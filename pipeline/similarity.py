"""How similar are the questions in the final bank to each other?

Each question's label (what the labeler said it tests) is turned into an embedding by a model running on
this computer (Ollama, `bge-m3`), and every pair of questions gets a cosine similarity between 0 and 1.
Nothing is filtered here: the scores are stored so a threshold can be chosen later.

    python -m pipeline.similarity                 embed any new labels and refresh the scores
    python -m pipeline.similarity --show 20       also print the 20 most similar pairs

Files (under the bank directory):
    embeddings.json   one vector per question; rebuilt for free, so not kept in Git
    similarity.json   every pair scoring at least PAIR_FLOOR, and each question's nearest neighbours

The pipeline refreshes this at the end of every run if Ollama is running; if it is not, the run is
unaffected and the scores are simply left as they were.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import urllib.error
import urllib.request
from pathlib import Path

from .bank import Bank, now, write_atomic

MODEL = "bge-m3"
OLLAMA = "http://127.0.0.1:11434"
PAIR_FLOOR = 0.70      # pairs scoring below this are not stored
NEAREST = 5            # neighbours kept per question
DENSITY_K = 10         # an idea's density is its average similarity to this many closest questions
DENSITY_RADIUS = 0.75  # "nearby" counts the questions at least this similar to an idea


def label_text(label: dict) -> str:
    """What gets embedded: the policy area, what the question is getting at, and the rule it tests.
    The 'skill' part of the label is left out, since two unrelated questions can need the same skill."""
    return f"{label.get('category', '')}. {label.get('theme', '')} {label.get('tests', '')}".strip()


def embed(texts: list[str], model: str = MODEL) -> list[list[float]]:
    out: list[list[float]] = []
    for i in range(0, len(texts), 32):
        req = urllib.request.Request(f"{OLLAMA}/api/embed", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"model": model, "input": texts[i:i + 32]}).encode())
        with urllib.request.urlopen(req, timeout=300) as r:
            out.extend(json.loads(r.read())["embeddings"])
    return out


def _unit(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _dots(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    """Cosine similarity of every unit vector in a with every one in b."""
    if not a or not b:
        return [[] for _ in a]
    try:
        import numpy as np     # much faster when it happens to be installed; not required
        return (np.array(a) @ np.array(b).T).tolist()
    except ImportError:
        return [[sum(x * y for x, y in zip(u, v)) for v in b] for u in a]


def embed_unit(texts: list[str], model: str = MODEL) -> list[list[float]]:
    return [_unit(v) for v in embed(texts, model)]


def vectors(bank: Bank, texts: dict[str, str], model: str = MODEL) -> tuple[dict[str, list[float]], int]:
    """Unit vectors for labelled questions by id, embedding only the ones that are new or have changed.
    Returns the vectors and how many had to be embedded."""
    path = bank.root / "embeddings.json"
    try:
        store = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        store = {}
    if store.get("model") != model:
        store = {"model": model, "items": {}}
    sig = {qid: hashlib.sha256(t.encode()).hexdigest()[:16] for qid, t in texts.items()}
    todo = [qid for qid in texts if store["items"].get(qid, {}).get("sig") != sig[qid]]
    if todo:
        for qid, vec in zip(todo, embed([texts[q] for q in todo], model)):
            store["items"][qid] = {"sig": sig[qid], "vec": [round(x, 6) for x in _unit(vec)]}
        write_atomic(path, json.dumps(store))
    return {q: store["items"][q]["vec"] for q in texts}, len(todo)


def rank_ideas(idea_vecs: list[list[float]], bank_ids: list[str], bank_vecs: list[list[float]]) -> list[dict]:
    """Score each idea against the bank and order the ideas from most to least novel.

    Two measures, both 0 to 1 and lower is better:
      bank_sim  similarity to the single closest existing question (is this idea already asked?)
      density   average similarity to the DENSITY_K closest existing questions (how crowded is the area?)
    `nearby` counts the existing questions scoring DENSITY_RADIUS or more, as a readable form of density.
    An idea's score is the average of bank_sim and density. The order is greedy: each next pick is the idea
    with the lowest score that is also not close to an idea already picked, so that two copies of the same
    fresh idea do not both land at the top. Returns one dict per idea, in the ideas' original order."""
    to_bank = _dots(idea_vecs, bank_vecs)
    among = _dots(idea_vecs, idea_vecs)
    out = []
    for row in to_bank:
        near = sorted(((s, bank_ids[j]) for j, s in enumerate(row)), reverse=True)[:DENSITY_K]
        best = near[0][0] if near else 0.0
        density = sum(s for s, _ in near) / len(near) if near else 0.0
        out.append({"bank_sim": round(best, 4), "density": round(density, 4),
                    "nearby": sum(s >= DENSITY_RADIUS for s in row), "score": round((best + density) / 2, 4),
                    "nearest": [[q, round(s, 4)] for s, q in near[:3]]})
    worst = [o["score"] for o in out]             # the idea's score, or its similarity to anything picked so far
    left = set(range(len(out)))
    for rank in range(1, len(out) + 1):
        i = min(left, key=lambda k: (worst[k], k))
        left.discard(i)
        out[i].update(rank=rank, pick_sim=round(worst[i], 4))
        for k in left:
            worst[k] = max(worst[k], among[i][k])
    return out


def update(bank: Bank, model: str = MODEL) -> dict:
    """Embed labels that are new or have changed, then recompute similarity for the final bank."""
    final = {it["id"]: it for it in bank.final_items() if it.get("label")}
    vecs, embedded = vectors(bank, {qid: label_text(it["label"]) for qid, it in final.items()}, model)
    todo = [None] * embedded

    ids = sorted(final)
    sims = _dots([vecs[q] for q in ids], [vecs[q] for q in ids])
    pairs, nearest = [], {}
    for i, a in enumerate(ids):
        row = sorted(((sims[i][j], b) for j, b in enumerate(ids) if j != i), reverse=True)[:NEAREST]
        nearest[a] = [[b, round(s, 4)] for s, b in row]
        pairs.extend([a, ids[j], round(sims[i][j], 4)] for j in range(i + 1, len(ids)) if sims[i][j] >= PAIR_FLOOR)
    pairs.sort(key=lambda p: -p[2])
    result = {"model": model, "updated": now(), "questions": len(ids), "pair_floor": PAIR_FLOOR,
              "embedded_text": "label category + theme + tests", "nearest": nearest, "pairs": pairs}
    write_atomic(bank.root / "similarity.json", json.dumps(result, ensure_ascii=False))
    return {"embedded": len(todo), "questions": len(ids), "pairs": len(pairs)}


def refresh_quietly(bank: Bank) -> str:
    """For the pipeline: never let a missing embedding model stop a run."""
    try:
        r = update(bank)
        return f"similarity refreshed: {r['embedded']} new embeddings, {r['questions']} questions"
    except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
        return f"similarity not refreshed (is Ollama running with {MODEL}?): {e}"


def main() -> None:
    from .common import ROOT
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bank-dir", default="bank")
    ap.add_argument("--show", type=int, default=0, help="print this many of the most similar pairs")
    a = ap.parse_args()
    bank = Bank(Path(a.bank_dir) if Path(a.bank_dir).is_absolute() else ROOT / a.bank_dir)
    print(update(bank))
    if a.show:
        sim = json.loads((bank.root / "similarity.json").read_text())
        q = {it["id"]: it["question"] for it in bank.final_items()}
        for x, y, s in sim["pairs"][:a.show]:
            print(f"\n{s:.3f}  {x}: {q[x][:110]}\n       {y}: {q[y][:110]}")


if __name__ == "__main__":
    main()
