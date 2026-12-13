"""Publish a benchmark from the final bank.

1. Thin by similarity. At a chosen threshold, questions whose labels are too similar to another question
   are set aside (fewest possible: the most-connected question goes first, and anything left with no
   similar partner is put back).
2. Similarity review. A Sonnet agent is shown the set-aside pairs as examples of "too similar", looks for
   more pairs like them among the questions that remain, and may put back set-aside questions it judges
   different enough.
3. Pick. The remaining questions are listed most-unique first; a person ticks the ones to include.
4. Publish. The ticked questions are written to benchmark/vN/.

The draft lives in <bank>/publish_draft.json, so it survives a restart. All of this is driven from the
UI's Publish tab (pipeline/server.py); nothing here changes the final bank.
"""
from __future__ import annotations

import json
import random
import threading
from pathlib import Path

from . import prompts as P
from . import similarity as sim
from .bank import ITEM_FIELDS, Bank, now, write_atomic
from .common import AgentError, Agents

REVIEW_MODEL = "sonnet"


def thin(ids: list[str], m: list[list[float]], t: float) -> list[tuple[str, str, float]]:
    """Set aside as few questions as possible so that no two left score >= t.
    Returns (set-aside id, the kept question it is closest to, score)."""
    n = len(ids)
    near = [{j for j in range(n) if j != i and m[i][j] >= t} for i in range(n)]
    alive, out = set(range(n)), []
    while True:
        i = max(alive, key=lambda k: (len(near[k] & alive), k), default=None)
        if i is None or not near[i] & alive:
            break
        alive.discard(i)
        out.append(i)
    for i in reversed(out[:]):                       # put back anything whose partners all went too
        if not near[i] & alive:
            alive.add(i)
            out.remove(i)
    res = []
    for i in out:
        j = max(near[i] & alive, key=lambda k: m[i][k])
        res.append((ids[i], ids[j], round(m[i][j], 4)))
    return res


class Publisher:
    def __init__(self, bank: Bank, fake: bool = False):
        self.bank, self.fake = bank, fake
        self.path = bank.root / "publish_draft.json"
        self.out_dir = bank.root.parent / ("benchmark" if bank.root.name == "bank" else bank.root.name + "_benchmark")
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._matrix = None        # (key, final, ids, m)

    # ------------------------------------------------------------------ similarity
    def matrix(self):
        final = {it["id"]: it for it in self.bank.final_items() if it.get("label")}
        ids = sorted(final)
        key = tuple(ids)
        if self._matrix and self._matrix[0] == key:
            return self._matrix[1:]
        if self.fake:
            rnd = random.Random(7)
            vecs = [sim._unit([rnd.gauss(0, 1) for _ in range(6)]) for _ in ids]
        else:
            got, _ = sim.vectors(self.bank, {q: sim.label_text(final[q]["label"]) for q in ids})
            vecs = [got[q] for q in ids]
        self._matrix = (key, final, ids, sim._dots(vecs, vecs))
        return self._matrix[1:]

    def preview(self, t: float) -> dict:
        final, ids, m = self.matrix()
        gone = len(thin(ids, m, t))
        return {"threshold": t, "questions": len(ids), "set_aside": gone, "remaining": len(ids) - gone}

    # ------------------------------------------------------------------ draft
    def draft(self) -> dict | None:
        try:
            d = json.loads(self.path.read_text())
        except (OSError, json.JSONDecodeError):
            return None
        if d.get("status") == "reviewing" and not (self._thread and self._thread.is_alive()):
            d.update(status="error", error="the similarity review was interrupted; start it again")
        return d

    def _save(self, d: dict) -> None:
        write_atomic(self.path, json.dumps(d, ensure_ascii=False))

    def start(self, t: float) -> dict:
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise ValueError("a similarity review is already running")
            final, ids, m = self.matrix()
            if len(ids) < 2:
                raise ValueError("the final bank needs at least two labelled questions")
            aside = thin(ids, m, t)
            gone = {a for a, _, _ in aside}
            d = {"threshold": t, "created": now(), "status": "reviewing", "error": None, "review": None, "items": {}}
            for q in ids:
                d["items"][q] = {"state": "remaining", "selected": True}
            for a, b, s in aside:
                d["items"][a] = {"state": "set_aside", "by": "threshold", "similar_to": b, "score": s, "selected": False}
            self._save(d)
            self._thread = threading.Thread(target=self._review, args=(d, final, ids, m, gone), daemon=True)
            self._thread.start()
            return {"ok": True, "set_aside": len(aside), "remaining": len(ids) - len(aside)}

    def _review(self, d: dict, final: dict, ids: list[str], m: list[list[float]], gone: set[str]) -> None:
        try:
            brief = lambda q: {"id": q, "question": final[q]["question"], "tests": final[q]["label"].get("tests", "")}
            pairs = [{"score": it["score"], "set_aside": brief(q), "kept": brief(it["similar_to"])}
                     for q, it in d["items"].items() if it["state"] == "set_aside"]
            prompt = P.PUBLISH_REVIEW.format(
                threshold=f"{d['threshold']:.2f}", n_pairs=len(pairs), n_remaining=len(ids) - len(gone),
                pairs="\n".join(json.dumps(p, ensure_ascii=False) for p in pairs) or "(none: nothing scored that high)",
                remaining="\n".join(json.dumps(brief(q), ensure_ascii=False) for q in ids if q not in gone))
            if self.fake:
                out = {"remove": [], "restore": []}
            else:
                agents = Agents(self.bank.root, {"publish_reviewer": REVIEW_MODEL})
                out = agents.call_json("publish_reviewer", prompt, P.LABELER_SYSTEM)
            out = out if isinstance(out, dict) else {}
            items, removed, restored = d["items"], [], []
            for r in out.get("restore") or []:
                q = str(r.get("id", "")) if isinstance(r, dict) else ""
                if items.get(q, {}).get("by") == "threshold" and items[q]["state"] == "set_aside":
                    items[q].update(state="remaining", selected=True, restored=True, why=str(r.get("why", ""))[:400])
                    restored.append(q)
            for r in out.get("remove") or []:
                if not isinstance(r, dict):
                    continue
                q, other = str(r.get("id", "")), str(r.get("similar_to", ""))
                if q != other and items.get(q, {}).get("state") == "remaining" and items.get(other, {}).get("state") == "remaining" \
                        and not items[q].get("restored"):
                    items[q] = {"state": "set_aside", "by": "reviewer", "similar_to": other, "selected": False,
                                "score": round(m[ids.index(q)][ids.index(other)], 4), "why": str(r.get("why", ""))[:400]}
                    removed.append(q)
            d["review"] = {"model": "demo" if self.fake else REVIEW_MODEL, "set_aside": removed, "restored": restored, "finished": now()}
            self._uniqueness(d, ids, m)
            d["status"] = "ready"
        except (AgentError, OSError, KeyError, ValueError) as e:
            d.update(status="error", error=f"similarity review failed: {e}")
            self._uniqueness(d, ids, m)
        self._save(d)

    @staticmethod
    def _uniqueness(d: dict, ids: list[str], m: list[list[float]]) -> None:
        """For every question, its closest remaining question. Lower score = more unique."""
        keep = [i for i, q in enumerate(ids) if d["items"][q]["state"] == "remaining"]
        for i, q in enumerate(ids):
            best = max((k for k in keep if k != i), key=lambda k: m[i][k], default=None)
            d["items"][q].update(nearest=ids[best] if best is not None else None,
                                 nearest_sim=round(m[i][best], 4) if best is not None else 0.0)

    def select(self, selected: list[str]) -> dict:
        with self._lock:
            d = self.draft()
            if not d or d["status"] == "reviewing":
                raise ValueError("there is no finished draft to select from")
            chosen = set(selected)
            for q, it in d["items"].items():
                it["selected"] = q in chosen
            self._save(d)
            return {"ok": True, "selected": sum(it["selected"] for it in d["items"].values())}

    # ------------------------------------------------------------------ publish
    def published(self) -> list[dict]:
        out = []
        for p in sorted(self.out_dir.glob("v*/manifest.json")):
            try:
                out.append(json.loads(p.read_text()))
            except (OSError, json.JSONDecodeError):
                pass
        return out

    def publish(self) -> dict:
        with self._lock:
            d = self.draft()
            if not d or d["status"] == "reviewing":
                raise ValueError("there is no finished draft to publish")
            final = {it["id"]: it for it in self.bank.final_items()}
            order = sorted((q for q, it in d["items"].items() if it["selected"] and q in final),
                           key=lambda q: (d["items"][q].get("nearest_sim", 0), q))
            if not order:
                raise ValueError("no questions are selected")
            n = 1 + max([int(p.name[1:]) for p in self.out_dir.glob("v*") if p.name[1:].isdigit()], default=0)
            out = self.out_dir / f"v{n}"
            out.mkdir(parents=True)
            recs = []
            for q in sorted(order):
                it = final[q]
                rec = {"id": q, **{k: it[k] for k in ITEM_FIELDS}}
                roles = it.get("key_point_roles") or ["required"] * len(it["key_points"])
                rec["key_points"] = [{"text": k, "role": r} for k, r in zip(it["key_points"], roles)]
                rec["label"] = {k: (it.get("label") or {}).get(k, "") for k in ("category", "theme", "tests", "skill")}
                recs.append(rec)
            (out / "benchmark.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs))
            (out / "benchmark.json").write_text(json.dumps(recs, ensure_ascii=False, indent=1))
            states = [it["state"] for it in d["items"].values()]
            manifest = {
                "version": f"v{n}", "published": now(), "questions": len(recs), "path": str(out),
                "final_bank_size": len(d["items"]), "similarity_threshold": d["threshold"],
                "set_aside_by_threshold": sum(it.get("by") == "threshold" and it["state"] == "set_aside" for it in d["items"].values()),
                "set_aside_by_reviewer": len((d.get("review") or {}).get("set_aside", [])),
                "restored_by_reviewer": len((d.get("review") or {}).get("restored", [])),
                "remaining_after_review": states.count("remaining"),
                "included_from_set_aside": sum(d["items"][q]["state"] == "set_aside" for q in order),
                "by_type": _count(r["question_type"] for r in recs), "by_difficulty": _count(r["difficulty"] for r in recs),
                "ids": sorted(order),
            }
            (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
            self.bank.event("pipeline", f"benchmark {manifest['version']} published: {len(recs)} questions")
            return manifest


def _count(xs) -> dict:
    out: dict = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items()))
