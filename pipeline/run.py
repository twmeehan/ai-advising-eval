"""Benchmark-generation pipeline.

    generate -> [blind solver -> fact-checker] + quality reviewer -> (revise, re-review)
             -> novelty reviewer (vs. old question bank + pool) -> select per coverage quota
             -> final auditor -> export

Usage:
    python -m pipeline.run run    --run-dir runs/v1 [--target 100] [--max-rounds 6] [--concurrency 6]
    python -m pipeline.run status --run-dir runs/v1
    python -m pipeline.run export --run-dir runs/v1 [--out benchmark]
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import prompts as P
from .common import DATA, HANDBOOK_SYSTEM, ROOT, AgentError, Agents, TfIdf, find_quote

# Different models in different seats so that one model's blind spot is not shared by the whole chain.
MODELS = {
    "generator": "opus",
    "solver": "sonnet",
    "fact_checker": "opus",
    "quality_reviewer": "sonnet",
    "reviser": "opus",
    "novelty": "sonnet",
    "auditor": "fable",
}

# (key, description, handbook pages, number of questions wanted in the final benchmark)
BUCKETS = [
    ("intro_admissions_general", "Introduction, general program policies and admission basics (request lead times, communication duties, full/part-time study, English test rules)", "6-7", 3),
    ("ms_bsms_admission", "MS admission and combined BS/MS admission", "8-9", 4),
    ("phd_cert_nondegree_admission", "PhD admission, graduate-certificate admission, non-degree students", "9-10", 4),
    ("ms_credits_coursework", "MS credit and coursework requirements (thesis vs non-thesis credits, colloquium, core/elective rules, substitutions, ECE residency, online courses)", "10-12", 7),
    ("ms_thesis_techpaper", "MS thesis (advisor, committee, defense, failure) and the MS technical paper", "12-13 and 55-56", 6),
    ("bsms_provisions", "Special provisions for the combined BS/MS program, incl. use of unused undergraduate credits and Topics courses", "13-14, 26-27 and 57", 5),
    ("internship", "For-credit internships for MS students", "14-15 and 58", 5),
    ("ms_timelines_grad_to_phd", "Example MS timelines, MS graduation, continuing from MS to PhD", "15-17", 3),
    ("phd_requirements", "PhD requirements overview and PhD course requirements", "18-19", 5),
    ("phd_qualifying", "Becoming a PhD candidate and the PhD qualifying examination", "20-22", 7),
    ("phd_proposal", "PhD proposal defense and proposal/dissertation committee selection", "22-23", 4),
    ("phd_dissertation", "PhD dissertation committee and dissertation defense, PhD graduation", "23-25", 5),
    ("certs_exchange", "Graduate certificate requirements and course lists; inter-university exchange courses", "25-26 and 53-54", 4),
    ("transfer_credits", "Transfer of credits", "26-27", 4),
    ("academic_standing", "Academic standing: performance expectations, IDPs, degree time limits, incomplete grades, full-time status, probation and dismissal", "27-29", 8),
    ("appeals_aid_ethics", "Appeals procedures, financial aid (TA/GA/grader/fellowship), ethics guidelines for university-funded students", "30-31", 5),
    ("registration", "Registration policies (matriculation continued, readmission, assistantship registration, special problems, undergraduate and non-credit courses) and graduate-faculty tiers / course categories", "31-34", 5),
    ("ms_courses_appendix_b", "MS core and elective course lists by specialization (Appendix B)", "35-43", 6),
    ("phd_courses_appendix_c", "PhD qualifying-exam course lists by specialization (Appendix C)", "44-52", 4),
    ("intl_training_rcl", "CPT, OPT, Academic Training and Reduced Credit Load for international students (Appendix G.2-G.3)", "58-60", 6),
]
# Cross-cutting themes for the optional "harden" round: (area the item is filed under, theme).
HARD_THEMES = [
    ("ms_credits_coursework", "MS degree audits: how the 30 credits, core/restricted/general elective minimums, ECE residency credits, online-course cap, Special Problems cap and internship-credit cap interact for a specific course history"),
    ("ms_courses_appendix_b", "Appendix B specialization rules applied to specific course lists: thesis vs non-thesis elective counts, List A/List B constraints, equivalent courses for which credit is given only once, outside-department courses and residency"),
    ("bsms_provisions", "BS/MS students: unused undergraduate credits (level, type, 12-credit cap), the 9-graduate-credits-after-transition rule, cross-listed Topics courses, internship and admission-tier rules in combination"),
    ("phd_courses_appendix_c", "PhD qualifying-exam coursework: computing the combined GPA of the four core/restricted courses against 3.75, the B+ mathematics elective, Appendix C list membership, and the transfer-credit replacement rules in C.7 and C.10"),
    ("phd_qualifying", "PhD milestone timelines: coursework deadlines, qualifying-exam windows, second attempts, committee-selection deadlines, probation triggers and degree time limits applied to dated scenarios"),
    ("phd_dissertation", "Whether a specific proposed committee is valid: MS thesis committee vs PhD qualifying exam committee vs proposal committee vs dissertation committee, using graduate-faculty membership tiers, core-faculty counts, outside members, and virtual-attendance and voting rules"),
    ("academic_standing", "Academic standing outcomes for specific combinations of grades, incompletes, GPA and time in program (only where the handbook's statements agree with each other)"),
    ("intl_training_rcl", "International students: CPT/OPT/Academic Training eligibility and registration combined with full-time status rules, incompletes, reduced credit load and for-credit internship rules"),
    ("transfer_credits", "Transfer-credit eligibility for specific course histories: timing, grade, age of course, course type, per-program caps, and how transferred credits interact with other degree rules"),
    ("registration", "Registration and funding interactions: TA/GA registration credits and full-time status, matriculation continued vs research-credit registration, readmission, not-for-credit and undergraduate courses, outside employment, incompletes and funding"),
    ("ms_timelines_grad_to_phd", "Finishing the MS and moving on: thesis-defense failure paths, technical-paper readers and attempts, turning an internship report into the technical paper, continuing to the PhD and using the MS thesis for the qualifying exam"),
    ("certs_exchange", "Graduate certificates: checking a specific set of courses against List A/List B rules and GPA, who may enrol in which certificate, and exchange-program eligibility"),
]
HARD_NOTE = """

OVERRIDE FOR THIS BATCH — hard items only
Ignore the difficulty mix above: every item in this batch must be genuinely HARD, and only of type scenario,
multi_hop or numeric. Hard means at least two of: (a) two or more rules from different passages must be
combined; (b) an exception, boundary case or a rule for a different student group must be noticed; (c) a
multi-step count or calculation is needed; (d) there is a tempting wrong answer that a careless reader or a
retrieval system fetching a single passage would give. The question must still be pointed, self-contained and
have exactly one defensible answer; state every fact the answer depends on. Double-check your own arithmetic
and every list membership against the handbook text before writing the answer."""
TYPE_MIX = [("scenario", .34), ("direct", .18), ("multi_hop", .16), ("procedural", .14), ("numeric", .10), ("unanswerable", .08)]
TYPES = [t for t, _ in TYPE_MIX]
DIFFS = ["easy", "medium", "hard"]
MAX_UNANSWERABLE = 8
MAX_REVISIONS = 2
ITEM_FIELDS = ["question", "answer", "key_points", "evidence", "sections", "topic", "question_type", "difficulty", "persona"]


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


class Pipeline:
    def __init__(self, run_dir: Path, target: int = 100, concurrency: int = 6, buckets=BUCKETS):
        self.run_dir = run_dir
        run_dir.mkdir(parents=True, exist_ok=True)
        self.agents = Agents(run_dir, MODELS)
        self.pool = ThreadPoolExecutor(max_workers=concurrency)
        scale = target / sum(b[3] for b in buckets)
        self.buckets = [(k, d, pg, max(1, round(q * scale))) for k, d, pg, q in buckets]
        self.target = sum(b[3] for b in self.buckets)
        self.state_path = run_dir / "items.json"
        self.items: dict[str, dict] = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        old_path = DATA / "old_questions.jsonl"
        self.old = [json.loads(l) for l in old_path.read_text().splitlines()] if old_path.exists() else []
        self.old_hb = [o for o in self.old if "handbook" in (o.get("source") or "").lower()] or self.old
        self.old_text = "\n".join(f"[{o['id']}] Q: {o['question']}\n    A: {o['answer'][:260]}" for o in self.old_hb) or "(none)"

    # ------------------------------------------------------------------ helpers
    def save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False, indent=1))
        tmp.replace(self.state_path)

    def by(self, status: str, bucket: str | None = None) -> list[dict]:
        return [it for it in self.items.values()
                if it["status"] == status and (bucket is None or it["bucket"] == bucket)]

    def set_status(self, it: dict, status: str, why: str = "") -> None:
        it["status"] = status
        it["history"].append({"event": status, "why": why})

    def run_batched(self, role: str, items: list[dict], size: int, render, system: str = HANDBOOK_SYSTEM) -> dict[str, dict]:
        """Fan a role out over batches of items; returns {item_id: agent result}. Items the agent
        skipped are retried once individually."""
        def work(batch):
            try:
                out = self.agents.call_json(role, render(batch), system)
            except AgentError as e:
                log(f"  ! {role} batch failed: {e}")
                return {}
            ids = {it["id"] for it in batch}
            return {r["id"]: r for r in out if isinstance(r, dict) and r.get("id") in ids}

        results: dict[str, dict] = {}
        for r in self.pool.map(work, chunks(items, size)):
            results.update(r)
        missing = [it for it in items if it["id"] not in results]
        if missing and size > 1:
            results.update(self.run_batched(role, missing, 1, render, system))
        return results

    # ------------------------------------------------------------------ stage 1: generate
    def generate(self, rnd: int) -> None:
        jobs = []
        for key, desc, pages, quota in self.buckets:
            have = sum(len(self.by(s, key)) for s in ("final", "ready", "reviewed", "candidate"))
            need = quota - have
            if need <= 0:
                continue
            n = min(14, math.ceil(need * (1.6 if rnd == 1 else 2.2)) + 1)
            existing = [it for it in self.items.values() if it["bucket"] == key]
            ex_text = "\n".join(
                f"- {'REJECTED (' + it['history'][-1]['why'][:160] + '): ' if it['status'] in ('rejected', 'duplicate') else ''}"
                f"Q: {it['question']}\n  A: {it['answer'][:200]}" for it in existing) or "(none yet)"
            mix = "\n".join(f"- {t}: about {max(1, round(n * w))}" for t, w in TYPE_MIX)
            prompt = P.GENERATOR.format(
                n=n, bucket_name=desc, pages=pages, types=P.QUESTION_TYPES, mix=mix, old=self.old_text,
                existing=ex_text, schema=P.ITEM_SCHEMA,
                rejected_note=" Items marked REJECTED failed review for the stated reason; do not produce "
                              "variants of them that have the same problem.")
            jobs.append((key, prompt))
        if not jobs:
            return
        log(f"generate: {len(jobs)} focus areas")

        def work(job):
            key, prompt = job
            try:
                return key, self.agents.call_json("generator", prompt)
            except AgentError as e:
                log(f"  ! generator failed for {key}: {e}")
                return key, []

        made = 0
        for key, out in self.pool.map(work, jobs):
            for raw in out if isinstance(out, list) else []:
                it = clean_item(raw) if isinstance(raw, dict) else None
                if not it:
                    continue
                it.update(id=f"c{len(self.items) + 1:04d}", bucket=key, round=rnd, status="candidate",
                          revisions=0, review_errors=0, feedback=[], history=[{"event": "generated", "why": ""}])
                self.items[it["id"]] = it
                made += 1
        log(f"generate: {made} candidates")
        self.save()

    def harden(self, per_theme: int = 6) -> None:
        """Extra round: generate hard, cross-cutting items, review them and audit every survivor.
        `export` then curates the final set from all audited items."""
        rnd = 1 + max((it["round"] for it in self.items.values()), default=0)
        pages = {k: pg for k, _, pg, _ in self.buckets}
        jobs = []
        for key, theme in HARD_THEMES:
            existing = [it for it in self.items.values() if it["bucket"] == key and it["status"] != "duplicate"]
            ex_text = "\n".join(f"- Q: {it['question']}\n  A: {it['answer'][:200]}" for it in existing) or "(none yet)"
            mix = "- scenario, multi_hop and numeric in roughly equal parts"
            jobs.append((key, P.GENERATOR.format(
                n=per_theme, bucket_name=theme, pages=f"{pages[key]} (plus whatever other sections the theme needs)",
                types=P.QUESTION_TYPES, mix=mix, old=self.old_text, existing=ex_text, schema=P.ITEM_SCHEMA,
                rejected_note=HARD_NOTE)))
        log(f"harden: {len(jobs)} themes x {per_theme}")

        def work(job):
            try:
                return job[0], self.agents.call_json("generator", job[1])
            except AgentError as e:
                log(f"  ! generator failed for {job[0]}: {e}")
                return job[0], []

        for key, out in self.pool.map(work, jobs):
            for raw in out if isinstance(out, list) else []:
                it = clean_item(raw) if isinstance(raw, dict) else None
                if it:
                    it.update(id=f"c{len(self.items) + 1:04d}", bucket=key, round=rnd, status="candidate", hard_round=True,
                              revisions=0, review_errors=0, feedback=[], history=[{"event": "generated", "why": "harden"}])
                    self.items[it["id"]] = it
        self.save()
        for _ in range(2):   # second pass picks up items the auditor sent back for a fix
            self.review()
            self.novelty()
            self.audit([it for it in self.by("ready") if it.get("hard_round")])
        log(f"harden done: {self.status()}")

    # ------------------------------------------------------------------ stage 2: review team
    @staticmethod
    def check_quotes(it: dict) -> list[str]:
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

    def review(self) -> None:
        for _ in range(MAX_REVISIONS + 1):
            cands = sorted(self.by("candidate"), key=lambda it: (it["bucket"], it["id"]))
            if not cands:
                break
            log(f"review: {len(cands)} candidates")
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

            res: dict[str, dict] = {}
            ths = [threading.Thread(target=lambda: res.__setitem__("fc", self.run_batched("fact_checker", cands, 4, fc_render))),
                   threading.Thread(target=lambda: res.__setitem__("ql", self.run_batched("quality_reviewer", cands, 8, ql_render)))]
            [t.start() for t in ths]
            [t.join() for t in ths]

            to_revise = []
            for it in cands:
                s, f, q = solved.get(it["id"]), res["fc"].get(it["id"]), res["ql"].get(it["id"])
                valid = ("pass", "revise", "reject")
                if not (s and f and q) or f.get("verdict") not in valid or q.get("verdict") not in valid:
                    it["review_errors"] += 1
                    if it["review_errors"] >= 2:
                        self.set_status(it, "rejected", "reviewers failed to return a verdict twice")
                    continue
                it["reviews"] = {"solver": s, "fact_checker": f, "quality": q}
                it["history"].append({"event": "reviewed", "why": f"fact={f.get('verdict')} quality={q.get('verdict')}",
                                      "version": public(it), "reviews": it["reviews"]})
                fv, qv = f.get("verdict"), q.get("verdict")
                if "reject" in (fv, qv):
                    who = "fact-checker" if fv == "reject" else "quality reviewer"
                    why = f.get("unsupported_or_wrong") or f.get("missing_conditions_or_conflicts") if fv == "reject" else q.get("issues")
                    self.set_status(it, "rejected", f"{who}: {json.dumps(why, ensure_ascii=False)[:400]}")
                elif fv == "pass" and qv == "pass" and not bad_quotes[it["id"]]:
                    if q.get("question_type") in TYPES:
                        it["question_type"] = q["question_type"]
                    if q.get("difficulty") in DIFFS:
                        it["difficulty"] = q["difficulty"]
                    sc = q.get("scores") or {}
                    it["quality_score"] = sum(v for v in sc.values() if isinstance(v, (int, float)))
                    self.set_status(it, "reviewed")
                elif it["revisions"] >= MAX_REVISIONS:
                    self.set_status(it, "rejected", "still failing review after the revision limit")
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
            self.save()
            self.revise(to_revise)
        self.save()

    def revise(self, items: list[dict]) -> None:
        if not items:
            return
        log(f"revise: {len(items)} items")
        out = self.run_batched("reviser", items, 3, lambda b: P.REVISER.format(schema=P.ITEM_SCHEMA, items="\n\n".join(
            json.dumps({"item": public(it), "feedback": it["feedback"]}, ensure_ascii=False, indent=1) for it in b)))
        for it in items:
            r = out.get(it["id"])
            new = clean_item(r) if r and not r.get("drop") else None
            if not new:
                self.set_status(it, "rejected", f"reviser dropped it: {(r or {}).get('reason', 'no valid revision')}"[:400])
                continue
            it.update(new)
            it["revisions"] += 1
            it["feedback"] = []
            self.set_status(it, "candidate", f"revised: {r.get('change_summary', '')}"[:400])
        self.save()

    # ------------------------------------------------------------------ stage 3: novelty
    def novelty(self) -> None:
        cands = self.by("reviewed")
        if not cands:
            return
        log(f"novelty: {len(cands)} candidates vs {len(self.old_hb)} old questions + pool")
        pool = self.by("final") + self.by("ready")
        docs = {it["id"]: f"{it['question']} {it['answer']}" for it in cands + pool}
        tf = TfIdf(docs)
        pending = {it["id"] for it in cands}

        def render(batch):
            blocks = []
            for it in batch:
                nb = [f"    [{i}{' pending' if i in pending else ''}] Q: {self.items[i]['question']}\n        A: {self.items[i]['answer'][:260]}"
                      for i, _ in tf.nearest(it["id"], 7)]
                blocks.append(f"[{it['id']}] Q: {it['question']}\n  A: {it['answer']}\n  nearest pool/pending items:\n" + "\n".join(nb))
            return P.NOVELTY.format(old=self.old_text, candidates="\n\n".join(blocks))

        out = self.run_batched("novelty", cands, 8, render, system=P.NOVELTY_SYSTEM)
        for it in sorted(cands, key=lambda x: -x.get("quality_score", 0)):
            r = out.get(it["id"])
            if not r:
                continue  # stays "reviewed"; retried next round
            it["novelty"] = r
            other = r.get("closest_id")
            if r.get("verdict") != "duplicate":
                self.set_status(it, "ready")
            elif other in pending and self.items[other]["status"] == "duplicate" \
                    and self.items[other].get("novelty", {}).get("closest_id") == it["id"]:
                self.set_status(it, "ready", f"mutual duplicate with {other}; kept this one")
            else:
                self.set_status(it, "duplicate", f"duplicate of {other}: {r.get('overlap', '')}"[:400])
        self.save()

    # ------------------------------------------------------------------ stage 4: select + audit
    def select(self, any_bucket: bool = False) -> list[dict]:
        picks: list[dict] = []
        n_unans = sum(it["question_type"] == "unanswerable" for it in self.by("final"))
        groups = [(None, self.target - len(self.by("final")))] if any_bucket else \
                 [(k, q - len(self.by("final", k))) for k, _, _, q in self.buckets]
        for key, deficit in groups:
            ready = self.by("ready", key)
            types = Counter(it["question_type"] for it in self.by("final", key))
            for _ in range(max(0, deficit)):
                ok = [it for it in ready if it not in picks
                      and (it["question_type"] != "unanswerable" or n_unans < MAX_UNANSWERABLE)]
                if not ok:
                    break
                best = max(ok, key=lambda it: (-types[it["question_type"]], it.get("quality_score", 0)))
                picks.append(best)
                types[best["question_type"]] += 1
                n_unans += best["question_type"] == "unanswerable"
        return picks

    def audit(self, picks: list[dict]) -> None:
        if not picks:
            return
        log(f"audit: {len(picks)} selected items")
        out = self.run_batched("auditor", picks, 4, lambda b: P.AUDITOR.format(items="\n\n".join(
            json.dumps({k: it[k] for k in ("id", "question", "answer", "key_points", "evidence", "question_type")},
                       ensure_ascii=False, indent=1) for it in b)))
        fixes = []
        for it in picks:
            r = out.get(it["id"])
            if not r:
                continue
            it["audit"] = r
            it["history"].append({"event": "audited", "why": r.get("verdict"), "audit": r})
            if r.get("verdict") == "pass":
                self.set_status(it, "final")
            elif r.get("verdict") == "fix" and it["revisions"] <= MAX_REVISIONS:
                it["feedback"] = [{"from": "final_auditor", "their_answer": r.get("my_answer"),
                                   "problems": r.get("problems"), "fix": r.get("fix")}]
                self.set_status(it, "candidate", "auditor requested a fix")
                fixes.append(it)
            else:
                self.set_status(it, "rejected", f"auditor: {json.dumps(r.get('problems'), ensure_ascii=False)[:400]}")
        self.save()
        self.revise(fixes)   # revised items go back through the whole review team before re-audit

    # ------------------------------------------------------------------ driver
    def status(self) -> str:
        c = Counter(it["status"] for it in self.items.values())
        return " ".join(f"{k}={v}" for k, v in sorted(c.items())) + f" | target={self.target}"

    def run(self, max_rounds: int) -> None:
        log(f"start: {self.status()}")
        first = 1 + max((it["round"] for it in self.items.values()), default=0)
        for rnd in range(first, first + max_rounds):
            for step in (lambda: None, lambda: self.generate(rnd)):
                step()               # first pass: leftovers from an interrupted run / auditor fixes
                self.review()
                self.novelty()
                self.audit(self.select())
                if len(self.by("final")) >= self.target:
                    break
            log(f"round {rnd} done: {self.status()}")
            if len(self.by("final")) >= self.target:
                break
        if len(self.by("final")) < self.target:   # quota for some area could not be met: fill from reserve
            self.review()
            self.novelty()
            self.audit(self.select(any_bucket=True))
        log(f"finished: {self.status()}")


# ---------------------------------------------------------------------- export

def curate(final: list[dict], target: int, max_easy: float = 0.30) -> list[dict]:
    """Pick the published set from all audited items: honour the per-area quotas, prefer harder items,
    keep question types varied, cap unanswerable items and the share of easy ones."""
    if len(final) <= target:
        return final
    rank = {"hard": 2, "medium": 1, "easy": 0}
    quota = {k: q for k, _, _, q in BUCKETS}
    chosen: list[dict] = []
    for key, q in quota.items():
        avail = [it for it in final if it["bucket"] == key]
        types: Counter = Counter()
        hard = sum(it["difficulty"] == "hard" for it in avail)
        for _ in range(min(len(avail), max(q, min(hard, q + 3)))):   # hard items may stretch an area by up to 3
            best = max((it for it in avail if it not in chosen),
                       key=lambda it: (rank[it["difficulty"]], -types[it["question_type"]], it.get("quality_score", 0)))
            chosen.append(best)
            types[best["question_type"]] += 1

    def drop_order(it):   # easiest, most over-represented first
        over = sum(c["bucket"] == it["bucket"] for c in chosen) - quota[it["bucket"]]
        return (rank[it["difficulty"]], -over, it.get("quality_score", 0))

    rest = sorted((it for it in final if it not in chosen), key=lambda it: (-rank[it["difficulty"]], -it.get("quality_score", 0)))
    while len(chosen) < target and rest:
        chosen.append(rest.pop(0))
    while len(chosen) > target:
        chosen.remove(min(chosen, key=drop_order))
    # swap surplus easy items for harder reserves, then enforce the unanswerable cap
    while sum(it["difficulty"] == "easy" for it in chosen) > max_easy * target and any(it["difficulty"] != "easy" for it in rest):
        chosen.remove(min((it for it in chosen if it["difficulty"] == "easy"), key=drop_order))
        chosen.append(rest.pop(next(i for i, it in enumerate(rest) if it["difficulty"] != "easy")))
    while sum(it["question_type"] == "unanswerable" for it in chosen) > MAX_UNANSWERABLE and any(it["question_type"] != "unanswerable" for it in rest):
        chosen.remove(min((it for it in chosen if it["question_type"] == "unanswerable"), key=drop_order))
        chosen.append(rest.pop(next(i for i, it in enumerate(rest) if it["question_type"] != "unanswerable")))
    return chosen


def export(run_dir: Path, out_dir: Path, name: str = "ece_grad_handbook_benchmark", target: int = 100) -> None:
    items = json.loads((run_dir / "items.json").read_text())
    order = {k: i for i, (k, *_r) in enumerate(BUCKETS)}
    final = sorted(curate([it for it in items.values() if it["status"] == "final"], target),
                   key=lambda it: (order.get(it["bucket"], 99), min(e["page"] for e in it["evidence"]), it["id"]))
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for i, it in enumerate(final, 1):
        rows.append({
            "id": f"ECE26-{i:03d}", "question": it["question"], "answer": it["answer"],
            "key_points": it["key_points"],
            "evidence": [{"page": e["page"], "quote": e["quote"]} for e in it["evidence"]],
            "sections": it["sections"], "topic": it["topic"], "area": it["bucket"],
            "question_type": it["question_type"], "difficulty": it["difficulty"], "persona": it["persona"],
            "source": "2026 ECE Graduate Student Handbook", "pipeline_id": it["id"],
        })
    (out_dir / f"{name}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    (out_dir / f"{name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2))   # human-readable copy

    # Readable version: grouped by handbook area, no evidence or citations.
    titles = {
        "intro_admissions_general": "General Policies and Admission Basics", "ms_bsms_admission": "MS and BS/MS Admission",
        "phd_cert_nondegree_admission": "PhD, Certificate and Non-Degree Admission",
        "ms_credits_coursework": "MS Credits and Coursework", "ms_thesis_techpaper": "MS Thesis and Technical Paper",
        "bsms_provisions": "BS/MS Combined Program", "internship": "For-Credit Internships",
        "ms_timelines_grad_to_phd": "MS Graduation and Continuing to the PhD", "phd_requirements": "PhD Requirements",
        "phd_qualifying": "PhD Qualifying Exam", "phd_proposal": "PhD Proposal", "phd_dissertation": "PhD Dissertation",
        "certs_exchange": "Graduate Certificates and Exchange Courses", "transfer_credits": "Transfer of Credits",
        "academic_standing": "Academic Standing", "appeals_aid_ethics": "Appeals, Financial Aid and Funded Students",
        "registration": "Registration", "ms_courses_appendix_b": "MS Course Lists by Specialization",
        "phd_courses_appendix_c": "PhD Qualifying-Exam Course Lists", "intl_training_rcl": "International Students: CPT, OPT, AT, RCL",
    }
    md = ["# ECE Graduate Handbook Advising Benchmark", "",
          f"{len(rows)} questions with reference answers, based on the 2026 ECE Graduate Student Handbook.", ""]
    area = None
    for r in rows:
        if r["area"] != area:
            area = r["area"]
            md += ["", f"## {titles.get(area, area)}", ""]
        md += [f"### {r['id'][-3:].lstrip('0')}. {r['question']}", "",
               f"**Answer:** {r['answer']}", "",
               f"*{r['question_type'].replace('_', '-')} · {r['difficulty']}*", ""]
    (out_dir / "questions.md").write_text("\n".join(md))

    def cite(r):
        pages = sorted({e["page"] for e in r["evidence"]})
        return (f"2026 ECE Graduate Student Handbook, p{'p' if len(pages) > 1 else ''}. "
                f"{', '.join(map(str, pages))}; Section(s) {', '.join(r['sections'])}")

    cols = ["ID", "Source Type", "Source", "Topic", "Difficulty", "Student-Style Question", "Reference Answer",
            "Evidence / Citation", "Question Type", "Key Points", "Evidence Quotes", "Persona"]
    table = [[r["id"], "PDF", r["source"], r["topic"], r["difficulty"].capitalize(), r["question"], r["answer"],
              cite(r), r["question_type"], "\n".join(f"- {k}" for k in r["key_points"]),
              "\n".join(f"p.{e['page']}: \"{e['quote']}\"" for e in r["evidence"]), r["persona"]] for r in rows]
    with open(out_dir / f"{name}.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows(table)
    try:  # same sheet layout as the earlier evaluation_dataset.xlsx so existing tooling can load it
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Evaluation Questions"
        ws.append(cols)
        for t in table:
            ws.append(t)
        wb.save(out_dir / f"{name}.xlsx")
    except ImportError:
        pass
    stats = {
        "n": len(rows),
        "by_type": Counter(r["question_type"] for r in rows),
        "by_difficulty": Counter(r["difficulty"] for r in rows),
        "by_area": Counter(r["area"] for r in rows),
        "audited_items_available": sum(it["status"] == "final" for it in items.values()),
        "pipeline_status_counts": Counter(it["status"] for it in items.values()),
        "candidates_generated": len(items),
    }
    (out_dir / f"{name}.stats.json").write_text(json.dumps(stats, indent=1))
    print(json.dumps(stats, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["run", "harden", "status", "export"])
    ap.add_argument("--run-dir", default="runs/v1")
    ap.add_argument("--target", type=int, default=100)
    ap.add_argument("--max-rounds", type=int, default=6)
    ap.add_argument("--concurrency", type=int, default=6)
    ap.add_argument("--out", default="benchmark")
    ap.add_argument("--smoke", action="store_true", help="tiny run over two focus areas to test the plumbing")
    a = ap.parse_args()
    run_dir = (ROOT / a.run_dir) if not Path(a.run_dir).is_absolute() else Path(a.run_dir)
    if a.cmd == "export":
        return export(run_dir, ROOT / a.out, target=a.target)
    buckets = [BUCKETS[6], BUCKETS[14]] if a.smoke else BUCKETS
    p = Pipeline(run_dir, target=4 if a.smoke else a.target, concurrency=a.concurrency, buckets=buckets)
    if a.cmd == "status":
        return print(p.status())
    if a.cmd == "harden":
        return p.harden()
    p.run(a.max_rounds)


if __name__ == "__main__":
    main()
