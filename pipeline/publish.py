"""Publish a benchmark from the final bank.

1. Hard cutoff. One question from every pair of labels scoring at or above the cutoff is set aside
   (as few as possible: the most-connected question goes first, and anything left with no similar
   partner is put back).
2. Put-back check. A Sonnet agent reads the set-aside pairs and puts back any question that is in fact
   different enough from its partner.
3. Grouping. Everything still in the pool is grouped by hierarchical clustering (complete linkage: every
   question in a group is at least `group_threshold` similar to every other). Groups collect questions
   on the same thing, including the same question asked with different inputs.
4. Pick per group. For each group of two or more, the Sonnet agent decides how many questions the
   benchmark needs from it, from 1 up to N, and which; the rest are set aside.
5. A person ticks questions in the UI (sorted by group or by uniqueness).
6. Finalize. The selection is shown as one list where any question can be swapped for an unselected one.
   A Sonnet agent reads the whole selection, plus what every unselected question tests, and suggests
   swaps (leftover overlaps, weak questions, lopsided coverage); each is accepted or dismissed by hand.
   Publishing writes the selected questions to benchmark/vN/.

The draft lives in <bank>/publish_draft.json, so it survives a restart. All of this is driven from the
UI's Publish tab (pipeline/server.py); nothing here changes the final bank.
"""
from __future__ import annotations

import json
import random
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import prompts as P
from . import similarity as sim
from .bank import ITEM_FIELDS, Bank, now, write_atomic
from .common import AgentError, Agents

REVIEW_MODEL = "sonnet"
DRAFT_VERSION = 2
PAIRS_PER_CALL = 60          # set-aside pairs shown to the put-back agent in one call
QUESTIONS_PER_PICK_CALL = 60  # questions (whole groups) shown to the picking agent in one call
FINAL_MODEL = "sonnet"
FINALIZE_CHARS = 440_000     # the finalizing agent reads the whole selection in one call; past this, less of each question
MAX_SWAP_SUGGESTIONS = 40


def thin(ids: list[str], m, t: float) -> list[tuple[str, str, float]]:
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
        res.append((ids[i], ids[j], round(float(m[i][j]), 4)))
    return res


def cluster(idx: list[int], m, t: float) -> list[list[int]]:
    """Complete-linkage hierarchical clustering of the questions at positions `idx`, cut where two groups
    would have a pair scoring under t. Returns groups (lists of positions), largest first."""
    if not idx:
        return []
    s = np.array(m)[np.ix_(idx, idx)].astype(float)
    np.fill_diagonal(s, -1.0)
    groups = [[i] for i in idx]
    while True:
        a, b = np.unravel_index(s.argmax(), s.shape)
        if s[a, b] < t:
            break
        row = np.minimum(s[a], s[b])          # complete linkage: a merged group is as similar as its worst pair
        row[a] = -1.0
        s[a], s[:, a] = row, row
        s[b], s[:, b] = -1.0, -1.0
        groups[a] += groups[b]
        groups[b] = []
    return sorted((sorted(g) for g in groups if g), key=lambda g: (-len(g), g[0]))


def spread(group: list[int], m, n: int) -> list[int]:
    """The n members of a group most different from each other, by the scores alone (farthest-point pick).
    Used in demo mode and to fill in when the agent's answer for a group is unusable."""
    if len(group) <= n:
        return list(group)
    tot = {i: sum(m[i][j] for j in group) for i in group}
    kept = [min(group, key=lambda i: (tot[i], i))]
    while len(kept) < n:
        kept.append(min((i for i in group if i not in kept), key=lambda i: (max(m[i][k] for k in kept), i)))
    return kept


class Publisher:
    def __init__(self, bank: Bank, fake: bool = False):
        self.bank, self.fake = bank, fake
        self.path = bank.root / "publish_draft.json"
        self.out_dir = bank.root.parent / ("benchmark" if bank.root.name == "bank" else bank.root.name + "_benchmark")
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._fthread: threading.Thread | None = None
        self._matrix = None        # (key, final, ids, m)

    # ------------------------------------------------------------------ similarity
    @staticmethod
    def clean_filter(f: dict | None) -> dict:
        """{"difficulty": [...], "question_type": [...]}; an empty or missing list means no limit on it."""
        f = f or {}
        return {k: sorted({str(x) for x in (f.get(k) or [])}) for k in ("difficulty", "question_type")}

    def matrix(self, flt: dict | None = None):
        """Labelled final-bank questions (only those the filter lets through) and their similarity matrix."""
        flt = self.clean_filter(flt)
        final = {it["id"]: it for it in self.bank.final_items() if it.get("label")
                 and all(not flt[k] or it.get(k) in flt[k] for k in flt)}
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

    def preview(self, t: float, group_t: float, per_group: int, flt: dict | None = None) -> dict:
        """What the scores alone would do at these settings (before either agent has a say)."""
        final, ids, m = self.matrix(flt)
        if not ids:
            return {"questions": 0, "set_aside": 0, "groups": 0, "groups_multi": 0, "largest": 0, "remaining_min": 0, "remaining_max": 0}
        gone = {a for a, _, _ in thin(ids, m, t)}
        groups = cluster([i for i, q in enumerate(ids) if q not in gone], m, group_t)
        return {"questions": len(ids), "set_aside": len(gone), "groups": len(groups),
                "groups_multi": sum(len(g) > 1 for g in groups), "largest": len(groups[0]) if groups else 0,
                "remaining_min": len(groups), "remaining_max": sum(min(len(g), per_group) for g in groups)}

    # ------------------------------------------------------------------ draft
    def draft(self) -> dict | None:
        try:
            d = json.loads(self.path.read_text())
        except (OSError, json.JSONDecodeError):
            return None
        if d.get("version") != DRAFT_VERSION:       # a draft from before grouping existed
            return None
        if d.get("status") == "reviewing" and not (self._thread and self._thread.is_alive()):
            d.update(status="error", error="the review was interrupted; start it again")
        f = d.get("finalize")
        if f and f.get("status") == "running" and not (self._fthread and self._fthread.is_alive()):
            f.update(status="error", error="the finalizing review was interrupted; run it again")
        return d

    def _ready(self) -> dict:
        d = self.draft()
        if not d or d["status"] == "reviewing":
            raise ValueError("there is no finished draft yet")
        return d

    def _save(self, d: dict) -> None:
        write_atomic(self.path, json.dumps(d, ensure_ascii=False))

    def start(self, t: float, group_t: float, per_group: int, flt: dict | None = None) -> dict:
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise ValueError("a review is already running")
            flt = self.clean_filter(flt)
            final, ids, m = self.matrix(flt)
            if len(ids) < 2:
                raise ValueError("fewer than two labelled questions in the final bank match these filters")
            aside = thin(ids, m, t)
            d = {"version": DRAFT_VERSION, "threshold": t, "group_threshold": group_t, "per_group": per_group, "filter": flt,
                 "created": now(), "status": "reviewing", "stage": "checking the set-aside pairs", "error": None,
                 "review": None, "items": {q: {"state": "remaining", "selected": True} for q in ids}}
            for a, b, s in aside:
                d["items"][a] = {"state": "set_aside", "by": "cutoff", "similar_to": b, "score": s, "selected": False}
            self._save(d)
            self._thread = threading.Thread(target=self._review, args=(d, final, ids, m), daemon=True)
            self._thread.start()
            return {"ok": True, "set_aside": len(aside)}

    def _ask(self, agents: Agents | None, prompt: str):
        return agents.call_json("publish_reviewer", prompt, P.LABELER_SYSTEM) if agents else None

    def _review(self, d: dict, final: dict, ids: list[str], m) -> None:
        items, pos, problems = d["items"], {q: i for i, q in enumerate(ids)}, []
        brief = lambda q: {"id": q, "question": final[q]["question"], "tests": final[q]["label"].get("tests", "")}
        agents = None if self.fake else Agents(self.bank.root, {"publish_reviewer": REVIEW_MODEL})
        pool = ThreadPoolExecutor(4)
        try:
            # ---- stage 2: put back set-aside questions that are different enough after all
            pairs = [{"score": it["score"], "set_aside": brief(q), "kept": brief(it["similar_to"])}
                     for q, it in items.items() if it["state"] == "set_aside"]
            batches = [pairs[i:i + PAIRS_PER_CALL] for i in range(0, len(pairs), PAIRS_PER_CALL)]

            def restore(batch):
                try:
                    out = self._ask(agents, P.PUBLISH_RESTORE.format(
                        threshold=f"{d['threshold']:.2f}", n=len(batch),
                        pairs="\n".join(json.dumps(p, ensure_ascii=False) for p in batch)))
                    return out.get("restore", []) if isinstance(out, dict) else []
                except AgentError as e:
                    problems.append(f"put-back check: {e}")
                    return []

            restored = []
            for out in pool.map(restore, batches):
                for r in out if isinstance(out, list) else []:
                    q = str(r.get("id", "")) if isinstance(r, dict) else ""
                    if items.get(q, {}).get("state") == "set_aside":
                        items[q] = {"state": "remaining", "selected": True, "restored": True, "why": str(r.get("why", ""))[:400]}
                        restored.append(q)

            # ---- stage 3: group what is still in the pool
            d["stage"] = "choosing within groups"
            self._save(d)
            groups = cluster([pos[q] for q in ids if items[q]["state"] == "remaining"], m, d["group_threshold"])
            for g, members in enumerate(groups, 1):
                for i in members:
                    items[ids[i]].update(group=g, group_size=len(members))

            # ---- stage 4: in each group of two or more, the agent keeps between 1 and N questions
            n = d["per_group"]
            big = [(g, members) for g, members in enumerate(groups, 1) if len(members) > 1]
            calls, cur, count = [], [], 0
            for g, members in big:
                if cur and count + len(members) > QUESTIONS_PER_PICK_CALL:
                    calls.append(cur)
                    cur, count = [], 0
                cur.append((g, members))
                count += len(members)
            if cur:
                calls.append(cur)

            def pick(batch):
                try:
                    text = "\n\n".join(f"GROUP {g} ({len(ms)} questions)\n" + "\n".join(
                        json.dumps(brief(ids[i]), ensure_ascii=False) for i in ms) for g, ms in batch)
                    out = self._ask(agents, P.PUBLISH_PICK.format(n=n, groups=text))
                    return out if isinstance(out, list) else []
                except AgentError as e:
                    problems.append(f"choosing within groups: {e}")
                    return []

            answers = {}
            for out in pool.map(pick, calls):
                for r in out:
                    if isinstance(r, dict) and isinstance(r.get("keep"), list):
                        answers[str(r.get("group"))] = r
            trimmed, by_scores = [], 0
            for g, members in big:
                r = answers.get(str(g)) or {}
                keep = list(dict.fromkeys(pos[q] for q in map(str, r.get("keep", [])) if q in pos and pos[q] in members))[:n]
                if not keep:                           # no usable answer for this group: the scores decide
                    by_scores += 1
                    keep = spread(members, m, min(n, len(members)))
                why = str(r.get("why", ""))[:400]
                for i in members:
                    if i not in keep:
                        j = max(keep, key=lambda k: m[i][k])
                        items[ids[i]] = {"state": "set_aside", "by": "group", "similar_to": ids[j], "selected": False,
                                         "score": round(float(m[i][j]), 4), "group": g, "group_size": len(members), "why": why}
                        trimmed.append(ids[i])
            d["review"] = {"model": "demo" if self.fake else REVIEW_MODEL, "restored": restored, "set_aside": trimmed,
                           "groups": len(groups), "groups_trimmed": len(big), "groups_decided_by_scores": by_scores,
                           "finished": now()}
            d["status"], d["error"] = ("error", "; ".join(problems)[:600]) if problems else ("ready", None)
        except (OSError, KeyError, ValueError) as e:
            d.update(status="error", error=f"the review failed: {e}")
        finally:
            pool.shutdown(wait=False)
        self._uniqueness(d, ids, m)
        d["stage"] = None
        self._save(d)

    @staticmethod
    def _uniqueness(d: dict, ids: list[str], m) -> None:
        """For every question, its closest remaining question. Lower score = more unique."""
        keep = [i for i, q in enumerate(ids) if d["items"][q]["state"] == "remaining"]
        for i, q in enumerate(ids):
            best = max((k for k in keep if k != i), key=lambda k: m[i][k], default=None)
            d["items"][q].update(nearest=ids[best] if best is not None else None,
                                 nearest_sim=round(float(m[i][best]), 4) if best is not None else 0.0)

    def select(self, selected: list[str]) -> dict:
        with self._lock:
            d = self.draft()
            if not d or d["status"] == "reviewing":
                raise ValueError("there is no finished draft to select from")
            chosen = set(selected)
            for q, it in d["items"].items():
                it["selected"] = q in chosen
            self._restale(d)
            self._save(d)
            return {"ok": True, "selected": sum(it["selected"] for it in d["items"].values())}

    # ------------------------------------------------------------------ finalize: swaps and suggestions
    @staticmethod
    def _restale(d: dict) -> None:
        """A suggestion stops applying once its outgoing question has left the selection or its incoming one
        has joined it."""
        for s in (d.get("finalize") or {}).get("suggestions", []):
            if s["state"] == "open" and not (d["items"].get(s["out"], {}).get("selected")
                                             and s["in"] in d["items"] and not d["items"][s["in"]]["selected"]):
                s["state"] = "stale"

    def _swap(self, d: dict, out: str, inn: str) -> None:
        items = d["items"]
        if not items.get(out, {}).get("selected"):
            raise ValueError(f"{out} is not in the selection")
        if inn not in items or items[inn]["selected"]:
            raise ValueError(f"{inn} is not available to swap in")
        items[out]["selected"], items[inn]["selected"] = False, True
        d.setdefault("swaps", []).append({"out": out, "in": inn, "at": now()})
        for s in (d.get("finalize") or {}).get("suggestions", []):
            if s["state"] == "open" and s["out"] == out and s["in"] == inn:
                s["state"] = "accepted"
        self._restale(d)

    def swap(self, out: str, inn: str) -> dict:
        with self._lock:
            d = self._ready()
            self._swap(d, out, inn)
            self._save(d)
            return {"ok": True}

    def suggestion(self, index: int, action: str) -> dict:
        with self._lock:
            d = self._ready()
            sugg = (d.get("finalize") or {}).get("suggestions", [])
            if not 0 <= index < len(sugg) or sugg[index]["state"] != "open":
                raise ValueError("that suggestion is no longer open")
            if action == "accept":
                self._swap(d, sugg[index]["out"], sugg[index]["in"])
            else:
                sugg[index]["state"] = "dismissed"
            self._save(d)
            return {"ok": True}

    def candidates(self, q: str, limit: int = 15) -> list[dict]:
        """Unselected questions to swap in for q: the ones from its own group first, then the closest by score."""
        d = self._ready()
        final, ids, m = self.matrix()
        pos, items = {x: i for i, x in enumerate(ids)}, d["items"]
        if q not in pos or q not in items:
            return []
        i, g = pos[q], items[q].get("group")
        out = [{"id": x, "sim": round(float(m[i][pos[x]]), 4), "same_group": bool(g and items[x].get("group") == g),
                "state": items[x]["state"], "by": items[x].get("by")}
               for x in ids if x in items and x != q and not items[x]["selected"]]
        return sorted(out, key=lambda c: (not c["same_group"], -c["sim"]))[:limit]

    def finalize(self) -> dict:
        with self._lock:
            d = self._ready()
            if self._fthread and self._fthread.is_alive():
                raise ValueError("the finalizing review is already running")
            if sum(it["selected"] for it in d["items"].values()) < 2:
                raise ValueError("select at least two questions first")
            d["finalize"] = {"status": "running", "started": now(), "overview": "", "suggestions": [], "error": None}
            self._save(d)
            self._fthread = threading.Thread(target=self._finalize, args=(d,), daemon=True)
            self._fthread.start()
            return {"ok": True}

    def _finalize(self, snap: dict) -> None:
        res = {"status": "ready", "started": snap["finalize"]["started"], "overview": "", "suggestions": [],
               "error": None, "model": "demo" if self.fake else FINAL_MODEL}
        try:
            final = {it["id"]: it for it in self.bank.final_items()}
            items = {q: it for q, it in snap["items"].items() if q in final}
            sel = sorted(q for q, it in items.items() if it["selected"])
            uns = sorted(q for q, it in items.items() if not it["selected"])
            if self.fake:
                _, ids, m = self.matrix()
                pos, used, swaps = {x: i for i, x in enumerate(ids)}, set(), []
                for q in sel:
                    free = [x for x in uns if x not in used and x in pos]
                    if len(swaps) >= 4 or not free or q not in pos:
                        break
                    x = max(free, key=lambda x: m[pos[q]][pos[x]])
                    used.add(x)
                    swaps.append({"out": q, "in": x, "why": "[demo] the incoming question covers something the selection is thin on."})
                out = {"overview": "[demo] The selection is broadly balanced; a few questions overlap.", "swaps": swaps}
            else:
                lab = lambda q: (final[q].get("label") or {})
                views = [lambda q: {"id": q, "topic": lab(q).get("category", ""), "question": final[q]["question"],
                                    "answer": final[q]["answer"], "tests": lab(q).get("tests", "")},
                         lambda q: {"id": q, "topic": lab(q).get("category", ""), "question": final[q]["question"],
                                    "tests": lab(q).get("tests", "")},
                         lambda q: {"id": q, "topic": lab(q).get("category", ""), "tests": lab(q).get("tests", "")}]
                def other(q):
                    r = {"id": q, "topic": lab(q).get("category", ""), "tests": lab(q).get("tests", "")}
                    if items[q]["state"] == "set_aside":
                        r["similar_to"] = items[q].get("similar_to")
                    return r
                unselected = "\n".join(json.dumps(other(q), ensure_ascii=False) for q in uns) or "(none)"
                for view in views:      # the fullest view of the selected questions that fits in one call
                    selected = "\n".join(json.dumps(view(q), ensure_ascii=False) for q in sel)
                    if len(selected) + len(unselected) <= FINALIZE_CHARS:
                        break
                agents = Agents(self.bank.root, {"finalizer": FINAL_MODEL})
                out = agents.call_json("finalizer", P.FINALIZE.format(
                    n_sel=len(sel), n_uns=len(uns), max_swaps=MAX_SWAP_SUGGESTIONS, selected=selected, unselected=unselected),
                    P.FINALIZER_SYSTEM)
            out = out if isinstance(out, dict) else {}
            res["overview"] = str(out.get("overview", ""))[:1200]
            seen: set[str] = set()
            for s in out.get("swaps", []) if isinstance(out.get("swaps"), list) else []:
                a, b = (str(s.get("out", "")), str(s.get("in", ""))) if isinstance(s, dict) else ("", "")
                if a in sel and b in uns and a not in seen and b not in seen:
                    seen.update((a, b))
                    res["suggestions"].append({"out": a, "in": b, "why": str(s.get("why", ""))[:500], "state": "open"})
            res["suggestions"] = res["suggestions"][:MAX_SWAP_SUGGESTIONS]
        except (AgentError, OSError, KeyError, ValueError) as e:
            res.update(status="error", error=f"the finalizing review failed: {e}"[:600])
        res["finished"] = now()
        with self._lock:                 # the selection may have changed while the agent was reading
            d = self.draft() or snap
            d["finalize"] = res
            self._restale(d)
            self._save(d)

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
            order = sorted(q for q, it in d["items"].items() if it["selected"] and q in final)
            if not order:
                raise ValueError("no questions are selected")
            n = 1 + max([int(p.name[1:]) for p in self.out_dir.glob("v*") if p.name[1:].isdigit()], default=0)
            out = self.out_dir / f"v{n}"
            out.mkdir(parents=True)
            recs = []
            for q in order:
                it = final[q]
                rec = {"id": q, **{k: it[k] for k in ITEM_FIELDS}}
                roles = it.get("key_point_roles") or ["required"] * len(it["key_points"])
                rec["key_points"] = [{"text": k, "role": r} for k, r in zip(it["key_points"], roles)]
                rec["label"] = {k: (it.get("label") or {}).get(k, "") for k in ("category", "theme", "tests", "skill")}
                recs.append(rec)
            (out / "benchmark.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs))
            (out / "benchmark.json").write_text(json.dumps(recs, ensure_ascii=False, indent=1))
            vals, rv = list(d["items"].values()), d.get("review") or {}
            manifest = {
                "version": f"v{n}", "published": now(), "questions": len(recs), "path": str(out),
                "filter": d.get("filter") or self.clean_filter(None), "questions_matching_filter": len(vals),
                "final_bank_size": len(final), "similarity_threshold": d["threshold"],
                "group_threshold": d["group_threshold"], "kept_per_group": d["per_group"],
                "set_aside_by_cutoff": sum(it.get("by") == "cutoff" and it["state"] == "set_aside" for it in vals),
                "put_back_by_reviewer": len(rv.get("restored", [])),
                "groups": rv.get("groups"), "set_aside_within_groups": len(rv.get("set_aside", [])),
                "remaining_after_review": sum(it["state"] == "remaining" for it in vals),
                "included_from_set_aside": sum(d["items"][q]["state"] == "set_aside" for q in order),
                "swaps_made": len(d.get("swaps", [])),
                "swaps_suggested_by_agent": len((d.get("finalize") or {}).get("suggestions", [])),
                "swaps_accepted_from_agent": sum(s["state"] == "accepted" for s in (d.get("finalize") or {}).get("suggestions", [])),
                "by_type": _count(r["question_type"] for r in recs), "by_difficulty": _count(r["difficulty"] for r in recs),
                "ids": order,
            }
            (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
            self.bank.event("pipeline", f"benchmark {manifest['version']} published: {len(recs)} questions")
            return manifest


def _count(xs) -> dict:
    out: dict = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items()))
