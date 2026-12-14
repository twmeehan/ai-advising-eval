"""Question-bank pipeline: keeps generating questions into the big bank and moves the verified ones
into the final bank.

    Generator ─► quote check ─► Blind Solver ─► Fact-Checker ─┐
                    (code)                     Quality Reviewer ┴─► both pass ─► Labeler ─► Final Auditor
                                                     │ revise                                 │
                                                     ▼                              pass ─► final bank
                                               Reviser ─► reviewed again            fail ─► rejected
                                               (max 4 revisions, else rejected)   unsure ─► a person decides (web UI)

There is no duplicate screen: the labeler writes a description of what each question tests, which is
stored with the question so that similarity can be computed (from an embedding of it) when a benchmark
is later picked from the final bank.

Usage:
    python -m pipeline.flow run --new 40        generate 40 more questions and take them through every stage
    python -m pipeline.flow run --new 0         only finish questions that are part-way through
    python -m pipeline.flow status
    python -m pipeline.flow run --new 12 --fake --bank-dir bank_demo    no model calls: canned answers, for trying the UI

Everything is written to disk as it happens (see pipeline/bank.py); an interrupted run picks up where it stopped.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import random
import re
import signal
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from . import prompts as P
from .bank import ITEM_FIELDS, Bank, now, write_atomic
from .common import HANDBOOK_PAGES, HANDBOOK_SYSTEM, ROOT, AgentError, Agents, find_quote

# Different models in different seats so that one model's blind spot is not shared by the whole chain.
MODELS = {
    "scout": "codex:gpt-6.2-sol",          # OpenAI, through the Codex CLI; "codex:<model>" picks a model
    "generator": "codex:gpt-6.2-sol",
    "solver": "sonnet",
    "fact_checker": "opus",
    "quality_reviewer": "haiku",
    "reviser": "opus",
    "labeler": "sonnet",
    "key_checker": "haiku",                # checks which key points grading should require
    "key_arbiter": "opus",                 # settles what the checker (or the final auditor) could not, and may split points
    "auditor": "opus",
}
IDEAS_PER_QUESTION = 3     # the scout proposes this many ideas for every question wanted; the most novel are kept
IDEAS_PER_SCOUT_CALL = 32
REVIEW_CHUNK = 12          # questions that go through review and revision together, as one independent group
CONCURRENCY = 12           # reviewer-side agent calls in flight at once (solver, fact-checker, ..., auditor)
GEN_CONCURRENCY = 10       # scout and generator calls in flight at once
LANE_OF = {"scouting ideas": "make", "generating": "make", "reviewing": "review", "revising": "review",
           "labeling": "finish", "checking key points": "finish", "auditing": "finish"}
LABELS_SHOWN_TO_SCOUT = 1200
TYPE_MIX = [("scenario", .34), ("direct", .18), ("multi_hop", .16), ("procedural", .14), ("numeric", .10), ("unanswerable", .08)]
TYPES = [t for t, _ in TYPE_MIX]
DIFFS = ["easy", "medium", "hard"]
MAX_REVISIONS = 4          # a question is rejected if it still fails review after this many revisions
PER_GENERATOR_CALL = 8     # questions asked of the generator in one call
FOCUS_WINDOW = 3           # handbook pages the generator is pointed at in one call


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def chunks(xs: list, n: int) -> list[list]:
    return [xs[i:i + n] for i in range(0, len(xs), n)]


def clean_item(raw: dict) -> dict | None:
    """Validate/normalise the item fields produced by the generator or reviser."""
    try:
        it = {k: raw[k] for k in ITEM_FIELDS}
        it["question"], it["answer"] = it["question"].strip(), it["answer"].strip()
        it["key_points"] = [str(k).strip() for k in it["key_points"] if str(k).strip()]
        it["evidence"] = [{"page": int(e["page"]), "quote": str(e["quote"]).strip()} for e in it["evidence"]]
        it["sections"] = [str(s) for s in it["sections"]]
        it["question_type"] = str(it["question_type"]).strip().lower().replace("-", "_")
        it["difficulty"] = str(it["difficulty"]).strip().lower()
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    ok = (len(it["question"]) > 15 and len(it["answer"]) > 1 and 1 <= len(it["key_points"]) <= 5
          and it["evidence"] and it["question_type"] in TYPES and it["difficulty"] in DIFFS)
    return it if ok else None


def public(it: dict) -> dict:
    return {k: it[k] for k in ["id", *ITEM_FIELDS]}


class Flow:
    def __init__(self, bank_dir: Path, concurrency: int = CONCURRENCY, fake: bool = False,
                 gen_concurrency: int = GEN_CONCURRENCY):
        self.bank = Bank(bank_dir)
        self.agents = FakeAgents() if fake else Agents(self.bank.root, MODELS)
        self.concurrency, self.gen_concurrency = concurrency, gen_concurrency
        self.pool = ThreadPoolExecutor(max_workers=concurrency)           # reviewer-side calls
        self.gen_pool = ThreadPoolExecutor(max_workers=gen_concurrency)   # scout and generator calls
        self.items: dict[str, dict] = copy.deepcopy(self.bank.all())
        self._ilock = threading.Lock()          # guards adding to self.items while other lanes read it
        self._claimed: set[str] = set()         # questions a review group is already working on
        self._lanes: dict[str, str] = {}        # what each lane is doing, for the UI
        self._run_ideas: list[dict] = []        # ideas already handed to the generator in this run
        self._failed: list[str] = []
        self.stage, self.target, self.made = "starting", 0, 0
        self._alock = threading.Lock()
        self._active: dict[str, dict] = {}
        self._last: dict[str, float] = {}

    # ------------------------------------------------------------------ helpers
    def all_items(self) -> list[dict]:
        with self._ilock:
            return list(self.items.values())

    def by(self, *statuses: str) -> list[dict]:
        return sorted((it for it in self.all_items() if it["status"] in statuses), key=lambda it: it["id"])

    def set_status(self, it: dict, status: str, why: str = "", role: str = "pipeline") -> None:
        it["status"] = status
        it["history"].append({"event": status, "why": why, "at": now()})
        self.bank.save(it)
        self.bank.event(role, f"{it['id']} → {status}" + (f": {why[:140]}" if why else ""), ids=[it["id"]])

    def _publish(self) -> None:
        self.bank.set_activity({
            "pid": os.getpid(), "t": time.time(), "stage": self.stage, "target": self.target, "made": self.made,
            "active": {r: a for r, a in self._active.items() if a["calls"] > 0}, "last": self._last})

    def set_stage(self, stage: str, lane: str | None = None) -> None:
        """Record what a lane is doing. The three lanes (make, review, finish) run at the same time, so the
        stage shown is whatever each is busy with, joined together."""
        with self._alock:
            lane = lane or LANE_OF.get(stage)
            if lane:
                self._lanes[lane] = stage
                self.stage = " · ".join(s for s in (self._lanes.get(k) for k in ("make", "review", "finish")) if s) or "working"
            else:
                self._lanes, self.stage = {}, stage
            self._publish()

    @contextmanager
    def working(self, role: str, n: int = 1):
        """Mark an agent as busy so the UI can show it."""
        def bump(d: int) -> None:
            with self._alock:
                a = self._active.setdefault(role, {"calls": 0, "items": 0})
                a["calls"] += d
                a["items"] += d * n
                self._last[role] = time.time()
                self._publish()
        bump(1)
        try:
            yield
        finally:
            bump(-1)

    def call(self, role: str, prompt: str, system: str = HANDBOOK_SYSTEM, n: int = 1):
        with self.working(role, n):
            return self.agents.call_json(role, prompt, system)

    def run_batched(self, role: str, items: list[dict], size: int, render, system: str = HANDBOOK_SYSTEM,
                    valid=None, retry: bool = False) -> dict[str, dict]:
        """Fan a role out over batches of items; returns {item_id: agent result}. Items the agent
        skipped, or answered without what `valid` requires (e.g. a verdict), are asked again one at a time."""
        def work(batch):
            try:
                out = self.call(role, render(batch), system, n=len(batch))
            except AgentError as e:
                log(f"  ! {role} batch failed: {e}")
                return {}
            ids = {it["id"] for it in batch}
            return {r["id"]: r for r in out if isinstance(r, dict) and r.get("id") in ids
                    and (valid is None or valid(r))} if isinstance(out, list) else {}

        results: dict[str, dict] = {}
        for r in self.pool.map(work, chunks(items, size)):
            results.update(r)
        missing = [it for it in items if it["id"] not in results]
        if missing and not retry:
            log(f"  {role}: asking again for {len(missing)} incomplete or missing answer(s)")
            # the reminder also makes this a different prompt, so a cached incomplete reply is not reused
            again = lambda b: render(b) + "\n\n(Reminder: return one object per item with every field of the output format filled in.)"
            results.update(self.run_batched(role, missing, 1, again, system, valid, retry=True))
        return results

    # ------------------------------------------------------------------ stage 1: generate
    def _gen_state(self) -> dict:
        try:
            return json.loads((self.bank.root / "generator_state.json").read_text())
        except (OSError, json.JSONDecodeError):
            return {"batch": 0, "asked": {}}

    def scout(self, want: int) -> list[dict] | None:
        """Ask the idea scout for three times as many ideas as questions wanted, score each against the labels
        already in the bank, and return the `want` most novel. One pass, no retries: if ideas come back
        close to the bank, that is the signal the bank is filling up. Returns None if it cannot be done
        (no embedding model, scout failed), and the generator then falls back to page coverage."""
        from . import similarity as sim
        self.set_stage("scouting ideas")
        fake = isinstance(self.agents, FakeAgents)
        labelled = [it for it in self.all_items() if it["status"] != "rejected" and it.get("label")]
        shown = labelled if len(labelled) <= LABELS_SHOWN_TO_SCOUT else random.sample(labelled, LABELS_SHOWN_TO_SCOUT)
        # ideas used earlier in this run count as tested: their questions may still be in review, unlabelled
        tested = "\n".join([f"- {it['label'].get('category', '')}: {it['label'].get('theme', '')}" for it in shown] +
                           [f"- {i['category']}: {i['theme']}" for i in self._run_ideas]) or "(nothing yet)"
        total = want * IDEAS_PER_QUESTION
        sizes = [min(IDEAS_PER_SCOUT_CALL, total - i) for i in range(0, total, IDEAS_PER_SCOUT_CALL)]
        pages = sorted(HANDBOOK_PAGES)
        step = math.ceil(len(pages) / len(sizes))
        spans = [pages[i * step:(i + 1) * step] or pages for i in range(len(sizes))]
        random.shuffle(spans)
        log(f"scout: asking for {total} ideas in {len(sizes)} calls")

        def work(job):
            n, span = job
            try:
                out = self.call("scout", P.SCOUT.format(n=n, pages=f"{span[0]}-{span[-1]}", count=len(labelled), tested=tested), n=n)
                return out if isinstance(out, list) else []
            except AgentError as e:
                log(f"  ! scout failed: {e}")
                return []

        ideas = []
        for out in self.gen_pool.map(work, zip(sizes, spans)):
            for raw in out:
                if isinstance(raw, dict) and str(raw.get("theme", "")).strip():
                    idea = {k: str(raw.get(k, "")).strip() for k in ("category", "theme", "tests")}
                    idea["pages"] = [p for p in raw.get("pages", []) if isinstance(p, int)][:6] if isinstance(raw.get("pages"), list) else []
                    ideas.append(idea)
        if len(ideas) < want:
            log(f"scout: only {len(ideas)} usable ideas for {want} questions; falling back to page coverage")
            return None
        try:
            if fake:
                ids = [it["id"] for it in labelled]
                scores = [{"bank_sim": round(random.uniform(0.45, 0.95), 4), "nearest": [[q, 0.5] for q in random.sample(ids, min(3, len(ids)))]} for _ in ideas]
                for rank, i in enumerate(sorted(range(len(ideas)), key=lambda k: scores[k]["bank_sim"]), 1):
                    scores[i].update(rank=rank, pick_sim=scores[i]["bank_sim"])
            else:
                vecs, _ = sim.vectors(self.bank, {it["id"]: sim.label_text(it["label"]) for it in labelled})
                ids = list(vecs) + ["(idea used earlier in this run)"] * len(self._run_ideas)
                known = [vecs[q] for q in vecs] + (sim.embed_unit([sim.label_text(i) for i in self._run_ideas]) if self._run_ideas else [])
                scores = sim.rank_ideas(sim.embed_unit([sim.label_text(i) for i in ideas]), ids, known)
        except (OSError, KeyError, ValueError) as e:
            log(f"scout: could not score the ideas (is Ollama running with {sim.MODEL}?): {e}; falling back to page coverage")
            return None
        for idea, s in zip(ideas, scores):
            idea.update(s, chosen=s["rank"] <= want)
        ideas.sort(key=lambda i: i["rank"])
        chosen = ideas[:want]
        mean = lambda xs: round(sum(i["bank_sim"] for i in xs) / len(xs), 4)
        rec = {"at": now(), "wanted": want, "bank_size": len(labelled), "avg_all": mean(ideas), "avg_chosen": mean(chosen),
               "avg_dropped": mean(ideas[want:]) if ideas[want:] else None, "ideas": ideas}
        with open(self.bank.root / "ideas.jsonl", "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        msg = (f"{len(ideas)} ideas scored against {len(labelled)} questions: average similarity to the nearest existing "
               f"question {rec['avg_all']:.2f}; kept the {want} most novel (average {rec['avg_chosen']:.2f})")
        log("scout: " + msg)
        self.bank.event("scout", msg)
        self._run_ideas += [{k: i[k] for k in ("category", "theme", "tests")} for i in chosen]
        return chosen

    def generate_from_ideas(self, ideas: list[dict], state: dict) -> list[tuple]:
        """One generator call per group of ideas, each shown the existing questions nearest its ideas."""
        jobs = []
        for group in chunks(ideas, PER_GENERATOR_CALL):
            near, seen = [], set()
            for idea in group:
                for qid, _ in idea.get("nearest", [])[:3]:
                    if qid not in seen and qid in self.items:
                        seen.add(qid)
                        near.append(self.items[qid])
            existing = "\n".join(f"- Q: {it['question']}\n  A: {it['answer'][:200]}" for it in near[:24]) or "(none yet)"
            listing = "\n".join(f"{k}. " + json.dumps({f: idea[f] for f in ("category", "theme", "tests", "pages")}, ensure_ascii=False)
                                for k, idea in enumerate(group, 1))
            state["batch"] += 1
            mix = "\n".join(f"- {t}: about {max(1, round(len(group) * share))}" for t, share in TYPE_MIX)
            jobs.append((group, P.GENERATOR_BANK.format(
                n=len(group), where=P.WHERE_IDEAS.format(ideas=listing), types=P.QUESTION_TYPES, mix=mix,
                existing=existing, batch=state["batch"], schema=P.ITEM_SCHEMA)))
        return jobs

    def generate(self, want: int) -> int:
        """Ask the generator for `want` more questions. The idea scout says what to write about; if it
        cannot, each generator call is pointed at the least-covered pages instead."""
        want = min(want, PER_GENERATOR_CALL * self.gen_concurrency)
        ideas = self.scout(want)
        self.set_stage("generating")
        pages = sorted(HANDBOOK_PAGES)
        cover = Counter(e["page"] for it in self.all_items() if it["status"] != "rejected" for e in it["evidence"])
        state = self._gen_state()
        windows = [pages[i:i + FOCUS_WINDOW] for i in range(0, len(pages), FOCUS_WINDOW)]
        # "asked" stops pages that never yield questions (cover, contents) from being picked every time
        windows.sort(key=lambda w: ((sum(cover[p] for p in w) + state["asked"].get(str(w[0]), 0) / 2) / len(w), random.random()))
        sizes = [min(PER_GENERATOR_CALL, want - i) for i in range(0, want, PER_GENERATOR_CALL)][:self.gen_concurrency]
        coverage = "  ".join(f"p{p}:{cover[p]}" for p in pages)
        jobs = self.generate_from_ideas(ideas, state) if ideas else []
        for n, w in zip(sizes, [] if ideas else windows):
            near = [it for it in self.all_items() if any(e["page"] in w for e in it["evidence"])]
            ok = [it for it in near if it["status"] != "rejected"][-30:]
            bad = [it for it in near if it["status"] == "rejected"][-8:]
            existing = "\n".join(
                [f"- Q: {it['question']}\n  A: {it['answer'][:200]}" for it in ok] +
                [f"- REJECTED ({it['history'][-1]['why'][:160]}): Q: {it['question']}" for it in bad]) or "(none yet)"
            state["batch"] += 1
            state["asked"][str(w[0])] = state["asked"].get(str(w[0]), 0) + n
            mix = "\n".join(f"- {t}: about {max(1, round(n * share))}" for t, share in TYPE_MIX)
            jobs.append((w, P.GENERATOR_BANK.format(
                n=n, where=P.WHERE_PAGES.format(coverage=coverage, pages=f"{w[0]}-{w[-1]}"), types=P.QUESTION_TYPES, mix=mix,
                existing=existing, batch=state["batch"], schema=P.ITEM_SCHEMA)))
        write_atomic(self.bank.root / "generator_state.json", json.dumps(state))
        log(f"generate: {want} questions in {len(jobs)} calls" + (" from scouted ideas" if ideas else " by page coverage"))

        def work(job):
            w, prompt = job
            try:
                return w, self.call("generator", prompt, n=int(re.search(r"Write (\d+) new", prompt).group(1)))
            except AgentError as e:
                log(f"  ! generator call failed: {e}")
                return w, []

        made = 0
        for w, out in self.gen_pool.map(work, jobs):
            for raw in out if isinstance(out, list) else []:
                it = clean_item(raw) if isinstance(raw, dict) else None
                if not it:
                    continue
                if ideas:      # w is the group of ideas this call was given
                    k = raw.get("idea")
                    idea = w[k - 1] if isinstance(k, int) and 1 <= k <= len(w) else None
                    source = {"idea": {f: idea[f] for f in ("category", "theme", "tests", "bank_sim")}} if idea else {"idea": None}
                    why = f"from idea: {idea['theme'][:120]}" if idea else "from a scouted idea"
                else:
                    source, why = {"focus_pages": [w[0], w[-1]]}, f"focus pages {w[0]}-{w[-1]}"
                it.update(id=self.bank.new_id(), status="generated", revisions=0, review_errors=0, feedback=[],
                          created=now(), source=source, history=[])
                self.set_status(it, "generated", why, role="generator")
                with self._ilock:          # visible to the review lane only once it is fully set up and saved
                    self.items[it["id"]] = it
                made += 1
        log(f"generate: {made} new questions")
        return made

    # ------------------------------------------------------------------ stage 2: review team
    def check_quotes(self, it: dict) -> list[str]:
        """Machine-verify evidence quotes; auto-correct page numbers; return the quotes not found."""
        bad = []
        for ev in it["evidence"]:
            found = find_quote(ev["quote"])
            ev["found_pages"] = found
            if not found:
                bad.append(ev["quote"])
            elif ev["page"] not in found:
                ev["page"] = found[0]
        return bad

    def review(self, group: list[dict]) -> None:
        """Take one group of questions through review and revision until every one of them is settled
        (passed or rejected). Groups run independently, so a question that needs several revisions holds up
        only its own group."""
        while True:   # ends because every pass settles, revises (limited) or counts an error (limited) for each question
            cands = [it for it in group if it["status"] in ("generated", "in_review")]
            if not cands:
                break
            self.set_stage("reviewing")
            log(f"review: {len(cands)} questions")
            with self.working("quote_check", len(cands)):
                bad_quotes = {it["id"]: self.check_quotes(it) for it in cands}

            solved = self.run_batched("solver", cands, 6, lambda b: P.SOLVER.format(
                questions="\n".join(f"[{it['id']}] {it['question']}" for it in b)))

            def fc_render(batch):
                return P.FACT_CHECKER.format(items="\n\n".join(json.dumps({
                    "id": it["id"], "question": it["question"], "reference_answer": it["answer"],
                    "key_points": it["key_points"], "question_type": it["question_type"],
                    "evidence": [{"page": e["page"], "quote": e["quote"], "quote_found_on_pages": e["found_pages"]}
                                 for e in it["evidence"]],
                    "blind_solver": {k: solved.get(it["id"], {}).get(k) for k in ("answer", "pages", "confidence", "notes")},
                }, ensure_ascii=False, indent=1) for it in batch))

            def ql_render(batch):
                return P.QUALITY_REVIEWER.format(types=P.QUESTION_TYPES, items="\n\n".join(json.dumps({
                    k: it[k] for k in ("id", "question", "answer", "key_points", "question_type", "difficulty", "persona")
                }, ensure_ascii=False, indent=1) for it in batch))

            has_verdict = lambda r: r.get("verdict") in ("pass", "revise", "reject")
            res: dict[str, dict] = {}
            ths = [threading.Thread(target=lambda: res.__setitem__("fc", self.run_batched("fact_checker", cands, 4, fc_render, valid=has_verdict))),
                   threading.Thread(target=lambda: res.__setitem__("ql", self.run_batched("quality_reviewer", cands, 8, ql_render, valid=has_verdict)))]
            [t.start() for t in ths]
            [t.join() for t in ths]

            to_revise = []
            valid = ("pass", "revise", "reject")
            for it in cands:
                s, f, q = solved.get(it["id"]), res["fc"].get(it["id"]), res["ql"].get(it["id"])
                if not (s and f and q) or f.get("verdict") not in valid or q.get("verdict") not in valid:
                    it["review_errors"] += 1
                    if it["review_errors"] >= 2:
                        self.set_status(it, "rejected", "reviewers failed to return a verdict twice")
                    else:
                        self.bank.save(it)
                    continue
                it["reviews"] = {"solver": s, "fact_checker": f, "quality": q}
                fv, qv = f["verdict"], q["verdict"]
                it["history"].append({"event": "reviewed", "why": f"fact-checker: {fv}, quality reviewer: {qv}",
                                      "at": now(), "version": public(it), "reviews": it["reviews"]})
                if "reject" in (fv, qv):
                    who = "fact-checker" if fv == "reject" else "quality reviewer"
                    why = (f.get("unsupported_or_wrong") or f.get("missing_conditions_or_conflicts")) if fv == "reject" else q.get("issues")
                    self.set_status(it, "rejected", f"{who}: {json.dumps(why, ensure_ascii=False)[:400]}", role="reviewers")
                elif fv == "pass" and qv == "pass" and not bad_quotes[it["id"]]:
                    if q.get("question_type") in TYPES:
                        it["question_type"] = q["question_type"]
                    if q.get("difficulty") in DIFFS:
                        it["difficulty"] = q["difficulty"]
                    self.set_status(it, "passed", f"passed both reviewers after {it['revisions']} revision(s)", role="reviewers")
                elif it["revisions"] >= MAX_REVISIONS:
                    self.set_status(it, "rejected", "still failing review after the revision limit", role="reviewers")
                else:
                    fb = []
                    if fv != "pass":
                        fb.append({"from": "fact_checker", "their_answer": f.get("my_answer"),
                                   "wrong": f.get("unsupported_or_wrong"), "missing": f.get("missing_conditions_or_conflicts"),
                                   "fix": f.get("fix"), "blind_solver_answer": s.get("answer"), "blind_solver_notes": s.get("notes")})
                    if qv != "pass":
                        fb.append({"from": "quality_reviewer", "issues": q.get("issues"), "fix": q.get("fix")})
                    if bad_quotes[it["id"]]:
                        fb.append({"from": "quote_checker", "not_verbatim_in_handbook": bad_quotes[it["id"]]})
                    it["feedback"] = fb
                    to_revise.append(it)
            self.revise(to_revise)

    def revise(self, items: list[dict]) -> None:
        if not items:
            return
        self.set_stage("revising")
        log(f"revise: {len(items)} questions")
        out = self.run_batched("reviser", items, 3, lambda b: P.REVISER.format(schema=P.ITEM_SCHEMA, items="\n\n".join(
            json.dumps({"item": public(it), "feedback": it["feedback"]}, ensure_ascii=False, indent=1) for it in b)))
        for it in items:
            r = out.get(it["id"])
            new = clean_item(r) if r and not r.get("drop") else None
            if not new:
                self.set_status(it, "rejected", f"reviser dropped it: {(r or {}).get('reason', 'no valid revision')}"[:400], role="reviser")
                continue
            it.update(new)
            it["revisions"] += 1
            it["feedback"] = []
            self.set_status(it, "in_review", f"revised: {r.get('change_summary', '')}"[:400], role="reviser")

    # ------------------------------------------------------------------ stage 3: label
    def label(self) -> None:
        """Describe what each passed question tests (stored for a later similarity embedding) and mark each
        of its key points as required or optional for grading. Questions labelled before the marks existed,
        including ones already in the final bank, are labelled again."""
        todo = [it for it in self.by("passed", "needs_human", "final")
                if not (it.get("label") and it.get("key_point_roles")) and it.get("label_errors", 0) < 2]
        if not todo:
            return
        self.set_stage("labeling")
        log(f"label: {len(todo)} questions")
        out = self.run_batched("labeler", todo, 8, lambda b: P.LABELER.format(items="\n\n".join(json.dumps({
            k: it[k] for k in ("id", "question", "answer", "key_points", "evidence", "sections", "question_type")
        }, ensure_ascii=False, indent=1) for it in b)), system=P.LABELER_SYSTEM, valid=lambda r: bool(
            r.get("tests") and isinstance(r.get("key_points"), list)
            and len(r["key_points"]) == len(self.items[r["id"]]["key_points"])
            and set(r["key_points"]) <= {"required", "optional"} and "required" in r["key_points"]))
        for it in todo:
            r = out.get(it["id"])
            if not r:
                it["label_errors"] = it.get("label_errors", 0) + 1
                continue
            it["key_point_roles"] = r["key_points"]
            lab = {k: str(r.get(k, "")).strip() for k in ("category", "theme", "tests", "skill")}
            lab["text"] = f"{lab['category']}. {lab['theme']} Tests: {lab['tests']} Skill: {lab['skill']}."
            it["label"] = lab
            self.bank.save(it)
            self.bank.event("labeler", f"{it['id']} labelled: {lab['category']} "
                            f"({r['key_points'].count('required')} required, {r['key_points'].count('optional')} optional)", ids=[it["id"]])

    # ------------------------------------------------------------------ stage 3b: are the key points fair to grade on?
    @staticmethod
    def _tagged(it: dict) -> list[str]:
        roles = it.get("key_point_roles") or ["required"] * len(it["key_points"])
        return [f"({r}) {k}" for r, k in zip(roles, it["key_points"])]

    def _set_keys(self, it: dict, texts: list[str], roles: list[str], by: str, why: str, extra: dict | None = None) -> bool:
        """Store a decision about an item's key points; the previous version goes into its history if it changed."""
        changed = texts != it["key_points"] or roles != it.get("key_point_roles")
        if changed:
            it["history"].append({"event": "key points", "why": f"{by}: {why}"[:400], "at": now(),
                                  "before": {"key_points": it["key_points"], "key_point_roles": it.get("key_point_roles")}})
            it["key_points"], it["key_point_roles"] = texts, roles
        it["key_check"] = {**(it.get("key_check") or {}), "by": by, "why": why, "changed": changed or (it.get("key_check") or {}).get("changed", False),
                           "at": now(), **(extra or {})}
        self.bank.save(it)
        if changed:
            self.bank.event("key_arbiter" if "arbiter" in by else "key_checker",
                            f"{it['id']} key points changed ({roles.count('required')} required, {roles.count('optional')} optional): {why[:140]}", ids=[it["id"]])
        return changed

    def arbitrate(self, jobs: list[tuple[dict, str]], source: str) -> None:
        """Opus settles items the checker or the final auditor could not; it may re-mark and split key points."""
        if not jobs:
            return
        notes = {it["id"]: note for it, note in jobs}
        def ok(r) -> bool:
            kp = r.get("key_points")
            return (isinstance(kp, list) and 1 <= len(kp) <= 8 and all(isinstance(k, dict) and str(k.get("text", "")).strip()
                    and k.get("role") in ("required", "optional") for k in kp) and any(k["role"] == "required" for k in kp))
        out = self.run_batched("key_arbiter", [it for it, _ in jobs], 4, lambda b: P.KEY_ARBITER.format(items="\n\n".join(json.dumps({
            "id": it["id"], "question": it["question"], "answer": it["answer"], "key_points": self._tagged(it),
            "notes": notes[it["id"]]}, ensure_ascii=False, indent=1) for it in b)), system=P.KEY_SYSTEM, valid=ok)
        for it, note in jobs:
            r = out.get(it["id"])
            if not r:      # keep what we have; the auditor (or a person) still sees the item
                self._set_keys(it, it["key_points"], it["key_point_roles"], f"unsettled (arbiter gave no answer, after {source})", note, {"escalated": source})
                continue
            self._set_keys(it, [str(k["text"]).strip() for k in r["key_points"]], [k["role"] for k in r["key_points"]],
                           f"arbiter (after {source})", str(r.get("why", "")), {"escalated": source})

    def check_keys(self, statuses: tuple = ("passed",)) -> None:
        """After labelling: a checker demotes key points that grading should not require, and escalates to the
        arbiter what it cannot settle (a point that needs splitting, a direct answer that is not required)."""
        todo = [it for it in self.by(*statuses) if it.get("key_point_roles") and not it.get("key_check")
                and it.get("key_check_errors", 0) < 2]
        if not todo:
            return
        self.set_stage("checking key points")
        log(f"key points: checking {len(todo)} questions")
        render = lambda b: P.KEY_CHECKER.format(items="\n\n".join(json.dumps({
            "id": it["id"], "question": it["question"], "answer": it["answer"], "key_points": self._tagged(it)},
            ensure_ascii=False, indent=1) for it in b))
        valid = lambda r: bool(isinstance(r.get("key_points"), list) and len(r["key_points"]) == len(self.items[r["id"]]["key_points"])
                               and set(r["key_points"]) <= {"required", "optional"})
        # Two independent passes: one checker run alone changes its mind on roughly one question in six, so a
        # marking is applied only when both passes agree; anything else goes to the arbiter. The second pass
        # sees the questions in a different order and grouping, so it is a separate judgment.
        second = sorted(todo, key=lambda it: hashlib.sha256(it["id"].encode()).hexdigest())
        f1 = self.pool.submit(self.run_batched, "key_checker", todo, 8, render, P.KEY_SYSTEM, valid)
        out2 = self.run_batched("key_checker", second, 7, lambda b: render(b) + "\n\n(This is an independent second check of these items.)",
                                P.KEY_SYSTEM, valid)
        out1 = f1.result()
        up = []
        for it in todo:
            rs = [r for r in (out1.get(it["id"]), out2.get(it["id"])) if r]
            if not rs:
                it["key_check_errors"] = it.get("key_check_errors", 0) + 1
                if it["key_check_errors"] >= 2:
                    self._set_keys(it, it["key_points"], it["key_point_roles"], "unchecked", "the key point checker gave no answer twice")
                else:
                    self.bank.save(it)
                continue
            old = it["key_point_roles"]
            news = [["optional" if o == "required" and n == "optional" else o for o, n in zip(old, r["key_points"])] for r in rs]   # demote only
            whys, asked = [str(r.get("why", "")) for r in rs], str(rs[0].get("asked", ""))
            reason = ("only one checker pass answered" if len(rs) < 2 else
                      "a checker pass escalated" if any(r.get("escalate") is True for r in rs) else
                      "the two checker passes disagreed" if news[0] != news[1] else
                      "no required point would remain" if "required" not in news[0] else None)
            if reason:
                it["key_check"] = {"asked": asked}
                up.append((it, f"checker ({reason}). " + " ".join(f"Pass {n + 1} suggested {r['key_points']}: {w}"
                                                                   for n, (r, w) in enumerate(zip(rs, whys)))))
            else:
                self._set_keys(it, it["key_points"], news[0], "checker", whys[0], {"asked": asked})
        if up:
            log(f"key points: {len(up)} escalated to the arbiter")
            self.arbitrate(up, "checker")

    # ------------------------------------------------------------------ stage 4: final audit
    def audit(self) -> None:
        picks = [it for it in self.by("passed") if it.get("key_check") or it.get("label_errors", 0) >= 2]
        if not picks:
            return
        self.set_stage("auditing")
        log(f"audit: {len(picks)} questions")
        out = self.run_batched("auditor", picks, 4, lambda b: P.AUDITOR_BANK.format(items="\n\n".join(
            json.dumps({**{k: it[k] for k in ("id", "question", "answer", "evidence", "question_type")}, "key_points": self._tagged(it)},
                       ensure_ascii=False, indent=1) for it in b)), valid=lambda r: r.get("verdict") in ("pass", "fail", "unsure"))
        # key point markings the auditor disagrees with go to the arbiter before the question enters the final bank
        flagged = [(it, "final auditor: " + "; ".join(map(str, out[it["id"]]["key_point_issues"]))[:900]) for it in picks
                   if (out.get(it["id"]) or {}).get("verdict") == "pass" and out[it["id"]].get("key_point_issues")
                   and isinstance(out[it["id"]]["key_point_issues"], list) and it.get("key_point_roles")]
        if flagged:
            log(f"audit: key points of {len(flagged)} questions sent to the arbiter")
            self.arbitrate(flagged, "final auditor")
        for it in picks:
            r = out.get(it["id"])
            if not r or r.get("verdict") not in ("pass", "fail", "unsure"):
                it["audit_errors"] = it.get("audit_errors", 0) + 1
                if it["audit_errors"] >= 2:
                    self.set_status(it, "needs_human", "the final auditor returned no verdict twice", role="auditor")
                continue
            it["audit"] = r
            if r["verdict"] == "pass":
                self.set_status(it, "final", "passed the final audit", role="auditor")
            elif r["verdict"] == "fail":
                self.set_status(it, "rejected", f"final auditor: {json.dumps(r.get('problems'), ensure_ascii=False)[:400]}", role="auditor")
            else:
                self.set_status(it, "needs_human", f"final auditor unsure: {r.get('for_reviewer') or r.get('problems')}"[:400], role="auditor")

    # ------------------------------------------------------------------ driver
    def status(self) -> str:
        return " ".join(f"{k}={v}" for k, v in self.bank.counts().items())

    def _run_lanes(self, new: int) -> None:
        """Three lanes run at the same time and hand questions to each other through their status:
          make    scouts ideas and generates questions, wave after wave, until `new` have been written
          review  picks up new or revised questions in groups; each group is reviewed and revised on its own
          finish  labels and audits questions as soon as they pass review
        Anything an earlier run left part-way is picked up by the review and finish lanes straight away."""
        made_done, review_done = threading.Event(), threading.Event()

        def lane(name, fn):
            def run():
                try:
                    fn()
                except Exception as e:      # a lane must never die silently and leave the others waiting
                    import traceback
                    log(f"  ! the {name} lane failed: {e}\n{traceback.format_exc()}")
                    self._failed.append(f"{name} lane: {e}")
            t = threading.Thread(target=run, name=name, daemon=True)
            t.start()
            return t

        def make():
            try:
                misses = 0
                while self.made < new and misses < 3 and not self._failed:
                    got = self.generate(new - self.made)
                    self.made += got
                    misses = 0 if got else misses + 1
            finally:
                self.set_stage("", "make")
                made_done.set()

        def review():
            groups: list[threading.Thread] = []
            try:
                while not self._failed:
                    waiting = [it for it in self.by("generated", "in_review") if it["id"] not in self._claimed]
                    for group in chunks(waiting, REVIEW_CHUNK):
                        self._claimed.update(it["id"] for it in group)

                        def work(group=group):
                            try:
                                self.review(group)
                            finally:
                                self._claimed.difference_update(it["id"] for it in group)
                        groups.append(lane("review group", work))
                    groups = [t for t in groups if t.is_alive()]
                    if not groups and made_done.is_set() and not [it for it in self.by("generated", "in_review")]:
                        break
                    time.sleep(0.5)
            finally:
                self.set_stage("", "review")
                review_done.set()

        def finish():
            while not self._failed:
                last = review_done.is_set()
                self.label()
                self.check_keys()
                self.audit()
                if last and not self.by("passed"):
                    break
                time.sleep(0.5)
            self.set_stage("", "finish")

        lanes = [lane("make", make), lane("review", review), lane("finish", finish)]
        while any(t.is_alive() for t in lanes):     # short joins keep the main thread able to take a stop signal
            for t in lanes:
                t.join(0.3)

    def run(self, new: int) -> None:
        other = self.bank.pipeline_pid()
        if other and other != os.getpid():
            raise SystemExit(f"the pipeline is already running on this bank (process {other})")
        pidfile = self.bank.root / "pipeline.pid"
        pidfile.write_text(str(os.getpid()))
        self.target = new
        log(f"start: {self.status()} | generating {new} new")
        self.bank.event("pipeline", f"run started: {new} new questions requested")
        try:
            self._run_lanes(new)
            if self._failed:
                raise RuntimeError("; ".join(self._failed))
            if not isinstance(self.agents, FakeAgents):
                from .similarity import refresh_quietly
                self.set_stage("measuring similarity")
                log(refresh_quietly(self.bank))
            log(f"finished: {self.status()}")
            self.bank.event("pipeline", f"run finished: {self.status()}")
        finally:
            with self._alock:
                self.stage, self._active = "idle", {}
                self._publish()
            pidfile.unlink(missing_ok=True)


# ---------------------------------------------------------------------- stand-in agents (no model calls)

def _json_objects(text: str) -> list[dict]:
    dec, out, i = json.JSONDecoder(), [], 0
    while (i := text.find("{", i)) >= 0:
        try:
            obj, end = dec.raw_decode(text, i)
        except json.JSONDecodeError:
            i += 1
            continue
        if isinstance(obj, dict):
            out.append(obj)
        i = end
    return out


class FakeAgents:
    """Returns made-up but well-formed output for every role after a short pause, so the pipeline and the
    UI can be exercised without spending anything. The 'questions' it writes are meaningless."""

    def call_json(self, role: str, prompt: str, system: str = ""):
        time.sleep(random.uniform(0.8, 2.6))
        return getattr(self, f"_{role}")(prompt)

    @staticmethod
    def _sentence(lo: int = 1, hi: int = 10 ** 6) -> tuple[int, str]:
        for _ in range(200):
            p = random.choice([p for p in HANDBOOK_PAGES if lo <= p <= hi] or list(HANDBOOK_PAGES))
            sents = [s.strip() for s in re.split(r"(?<=\.)\s+", HANDBOOK_PAGES[p].replace("\n", " ")) if 60 < len(s.strip()) < 220]
            if sents:
                return p, random.choice(sents)
            lo, hi = 1, 10 ** 6
        return 1, "placeholder"

    def _item(self, lo: int, hi: int) -> dict:
        page, quote = self._sentence(lo, hi)
        return {"question": f"[demo] What should I know about this: “{quote[:80]}…”?", "answer": quote,
                "key_points": [quote[:90]], "sections": ["demo"], "topic": "demo question",
                "evidence": [{"page": page, "quote": quote if random.random() > 0.12 else "this quote is not in the handbook at all"}],
                "question_type": random.choice(TYPES), "difficulty": random.choice(DIFFS), "persona": "demo student"}

    def _generator(self, prompt: str) -> list[dict]:
        n = int(re.search(r"Write (\d+) new", prompt).group(1))
        m = re.search(r"Start from pages (\d+)-(\d+)", prompt)
        lo, hi = map(int, m.groups()) if m else (1, 10 ** 6)
        return [dict(self._item(lo, hi), idea=k) for k in range(1, n + 1)]

    def _scout(self, prompt: str) -> list[dict]:
        n = int(re.search(r"Propose (\d+) ideas", prompt).group(1))
        return [{"category": random.choice(["admissions", "MS coursework", "PhD qualifying exam", "registration"]),
                 "theme": f"[demo] idea about: {self._sentence()[1][:70]}", "tests": "demo rule", "pages": [random.choice(list(HANDBOOK_PAGES))]}
                for _ in range(n)]

    def _solver(self, prompt: str) -> list[dict]:
        return [{"id": i, "answer": "demo answer", "pages": [1], "confidence": "high", "notes": ""}
                for i in re.findall(r"^\[(q\d+)\]", prompt, re.M)]

    @staticmethod
    def _ids(prompt: str) -> list[str]:
        return [o["id"] for o in _json_objects(prompt.split("ITEMS", 1)[1]) if re.fullmatch(r"q\d+", str(o.get("id", "")))]

    def _fact_checker(self, prompt: str) -> list[dict]:
        return [{"id": i, "my_answer": "demo", "solver_agreement": "agree", "unsupported_or_wrong": [],
                 "missing_conditions_or_conflicts": [], "evidence_ok": True,
                 "verdict": (v := random.choices(["pass", "revise", "reject"], [78, 20, 2])[0]),
                 "fix": "demo: tighten the answer" if v == "revise" else ""} for i in self._ids(prompt)]

    def _quality_reviewer(self, prompt: str) -> list[dict]:
        out = [{"id": i, "scores": {"clarity": 4, "realism": 4, "value": 4}, "issues": [],
                "verdict": (v := random.choices(["pass", "revise", "reject"], [82, 16, 2])[0]),
                "fix": "demo: narrow the question" if v == "revise" else "",
                "question_type": "scenario", "difficulty": "medium"} for i in self._ids(prompt)]
        for r in out:   # real reviewers sometimes leave the verdict out; imitate that so the retry is exercised
            if random.random() < 0.15 and "(Reminder:" not in prompt:
                del r["verdict"]
        return out

    def _reviser(self, prompt: str) -> list[dict]:
        out = []
        for o in _json_objects(prompt.split("FEEDBACK", 1)[1]):
            if not isinstance(o.get("item"), dict):
                continue
            item = dict(o["item"])
            if random.random() < 0.05:
                out.append({"id": item["id"], "drop": True, "reason": "demo: cannot be fixed"})
                continue
            page, quote = self._sentence()
            item["evidence"] = [e if find_quote(e["quote"]) else {"page": page, "quote": quote} for e in item["evidence"]]
            out.append({**item, "change_summary": "demo revision"})
        return out

    def _labeler(self, prompt: str) -> list[dict]:
        return [{"id": o["id"], "category": random.choice(["admissions", "MS coursework", "PhD qualifying exam", "registration"]),
                 "theme": "demo theme", "tests": "demo rule", "skill": "single fact lookup",
                 "key_points": ["required"] + [random.choice(["required", "optional"]) for _ in o["key_points"][1:]]}
                for o in _json_objects(prompt.split("ITEMS", 1)[1]) if re.fullmatch(r"q\d+", str(o.get("id", ""))) and "key_points" in o]

    def _key_checker(self, prompt: str) -> list[dict]:
        out = []
        for o in _json_objects(prompt.split("ITEMS", 1)[1]):
            if not (re.fullmatch(r"q\d+", str(o.get("id", ""))) and "key_points" in o):
                continue
            roles = [k.split(")")[0].strip("(") for k in o["key_points"]]
            new = [roles[0]] + [("optional" if random.random() < .35 else r) for r in roles[1:]]
            out.append({"id": o["id"], "asked": "demo: what the asker asked", "key_points": new, "escalate": random.random() < .2,
                        "why": "demo: demoted a point nobody asked for" if new != roles else "no change"})
        return out

    def _key_arbiter(self, prompt: str) -> list[dict]:
        out = []
        for o in _json_objects(prompt.split("ITEMS", 1)[1]):
            if not (re.fullmatch(r"q\d+", str(o.get("id", ""))) and "key_points" in o):
                continue
            kp = [{"role": k.split(")")[0].strip("("), "text": k.split(") ", 1)[1]} for k in o["key_points"]]
            if random.random() < .5 and len(kp) < 6:       # split the first point in two
                kp = [{"role": "required", "text": kp[0]["text"] + " (direct answer)"}, {"role": "optional", "text": kp[0]["text"] + " (detail)"}] + kp[1:]
            kp[0]["role"] = "required"
            out.append({"id": o["id"], "key_points": kp, "why": "demo: split the first point"})
        return out

    def _auditor(self, prompt: str) -> list[dict]:
        return [{"id": i, "my_answer": "demo answer from the auditor", "pages": [1],
                 "key_point_issues": ["demo: point 2 is required but was not asked"] if random.random() < .15 else [],
                 "verdict": (v := random.choices(["pass", "unsure", "fail"], [72, 22, 6])[0]),
                 "problems": [] if v == "pass" else ["demo: the second key point may ask for more than the question does"],
                 "for_reviewer": "demo: check key point 2 against the quoted passage" if v == "unsure" else ""}
                for i in self._ids(prompt)]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["run", "status", "check-keys"],
                    help="check-keys: run the key point checker over final-bank questions that have not had it")
    ap.add_argument("--bank-dir", default="bank")
    ap.add_argument("--new", type=int, default=0, help="how many new questions to generate in this run")
    ap.add_argument("--concurrency", type=int, default=CONCURRENCY, help="reviewer-side agent calls at once")
    ap.add_argument("--gen-concurrency", type=int, default=GEN_CONCURRENCY, help="scout and generator calls at once")
    ap.add_argument("--fake", action="store_true", help="no model calls; canned outputs (use a separate --bank-dir)")
    a = ap.parse_args()
    if a.fake and a.bank_dir == "bank":
        a.bank_dir = "bank_demo"       # never mix made-up questions into the real bank
    bank_dir = Path(a.bank_dir) if Path(a.bank_dir).is_absolute() else ROOT / a.bank_dir
    flow = Flow(bank_dir, concurrency=a.concurrency, fake=a.fake, gen_concurrency=a.gen_concurrency)
    if a.cmd == "status":
        return print(flow.status())

    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        if a.cmd == "check-keys":
            if flow.bank.pipeline_pid() not in (None, os.getpid()):
                raise SystemExit("the pipeline is running on this bank; wait for it to finish")
            pidfile = flow.bank.root / "pipeline.pid"
            pidfile.write_text(str(os.getpid()))
            try:
                flow.check_keys(("passed", "needs_human", "final"))
            finally:
                flow.set_stage("", "finish")
                pidfile.unlink(missing_ok=True)
            return log("key points checked: " + flow.status())
        flow.run(a.new)
    except KeyboardInterrupt:
        log("stopped; everything so far is saved")
        flow.bank.event("pipeline", "run stopped")
        os._exit(130)


if __name__ == "__main__":
    main()
