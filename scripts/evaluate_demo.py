"""Evaluate the hosted demo (ECE Graduate Study Guide on chatgpt.site) against a published benchmark.

Sends every question in the benchmark to the demo's own answer endpoint, POST /api/ask with
{"question": ..., "history": []} (each question is a fresh conversation), then hands the answers to the
grader in pipeline/evaluate.py (Luna and Haiku, Opus when they do not agree).

    python scripts/evaluate_demo.py --benchmark benchmark/handbook-recall-hard-100/benchmark.jsonl

The site sits behind a ChatGPT sign-in and identifies you by a session cookie, so the script needs that
cookie. The site allows 5 questions a minute, so the script spaces its requests 13 seconds apart
(--per-minute changes that) and waits a minute if it is told to slow down. Sign in to the site in a browser, open its developer tools (Network tab), click the /api/ask
request, copy the value of its "Cookie" request header and save it as the only content of
.demo_session in the repo root (Git ignores that file). When the session expires the script stops with
a message, and a later run picks up where it left off once the file is refreshed.

Everything lands in runs/eval/demo_<benchmark name>/:
    responses.jsonl   the demo's answer to each question, with its citations, timing, the model it reports
                      and how many of the question's evidence pages it cited
    graded.jsonl      each answer with every grader's verdict and reasons, and which key points it covered
    graded.csv        the same at a glance
    report.json       accuracy and completeness, overall and by type and difficulty, plus accuracy split by
                      whether the demo cited the evidence pages

A stopped run resumes: questions already answered are not asked again, and grader replies are cached.
Grading uses Claude and Codex usage; --answers-only skips it.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pipeline import evaluate  # noqa: E402

SITE = "https://ece-graduate-study-guide-v1.burlygoby6.chatgpt.site"
SESSION_FILE = ROOT / ".demo_session"


def read_cookie(path: Path) -> str:
    if not path.exists():
        sys.exit(f"no session cookie: save the Cookie header of a signed-in /api/ask request in {path} (see the top of this script)")
    text = " ".join(line.strip() for line in path.read_text().splitlines() if line.strip())
    if text.lower().startswith("cookie:"):
        text = text[7:].strip()
    if "=" not in text:
        sys.exit(f"{path} does not look like a Cookie header (expected name=value; name=value ...)")
    return text


def post(url: str, cookie: str, body: dict, timeout: int) -> tuple[int, str]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json", "Cookie": cookie,
        "Origin": SITE, "Referer": SITE + "/", "User-Agent": "Mozilla/5.0 (evaluation script)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--benchmark", required=True, help="a published benchmark.jsonl")
    ap.add_argument("--site", default=SITE, help="the demo's address")
    ap.add_argument("--session", default=str(SESSION_FILE), help="file holding the signed-in Cookie header")
    ap.add_argument("--out", help="results folder (default: runs/eval/demo_<benchmark name>)")
    ap.add_argument("--limit", type=int, help="only the first N questions")
    ap.add_argument("--timeout", type=int, default=150, help="seconds to wait for one answer")
    ap.add_argument("--per-minute", type=float, default=5, help="the site's rate limit: at most this many questions a minute (default 5)")
    ap.add_argument("--answers-only", action="store_true", help="collect the demo's answers and stop before grading")
    ap.add_argument("--fake-graders", action="store_true", help="stand-in graders, no model calls (to test the plumbing)")
    ap.add_argument("--no-review", action="store_true", help="skip the Opus review of failures against the ECE and SGS handbooks")
    a = ap.parse_args()

    bench_path = Path(a.benchmark) if Path(a.benchmark).is_absolute() else ROOT / a.benchmark
    name = bench_path.parent.name if bench_path.name == "benchmark.jsonl" else bench_path.stem
    out = Path(a.out) if a.out else ROOT / "runs/eval" / f"demo_{name}"
    out.mkdir(parents=True, exist_ok=True)
    cookie = read_cookie(Path(a.session))
    url = a.site.rstrip("/") + "/api/ask"
    gap = 60.0 / a.per_minute + 1      # seconds between the starts of two requests, with a second to spare
    seen, last = {}, [0.0]

    def send(body: dict) -> tuple[int, str]:
        wait = last[0] + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        last[0] = time.time()
        try:
            return post(url, cookie, body, a.timeout)
        except (urllib.error.URLError, TimeoutError) as e:
            return 0, f"{type(e).__name__}: {e}"

    def ask(q: dict) -> dict:
        """The hook the grader calls for each question: the demo's answer plus what it cited."""
        for attempt in (1, 2, 3):
            status, text = send({"question": q["question"], "history": []})
            secs = round(time.time() - last[0], 1)
            if status == 429:            # over the rate limit anyway: sit out a full minute, then try again
                time.sleep(60)
                continue
            if status in (401, 403):     # every later question would fail the same way: stop, keep what is saved
                sys.exit(f"the demo refused the session (HTTP {status}). Sign in again, refresh {a.session}, and rerun to resume.")
            if status == 200 or attempt == 3:
                break
        if status != 200:
            return {"response": "", "status": f"http {status}", "total_seconds": secs, "error": f"HTTP {status}: {text[:300]}"}
        d = json.loads(text)
        cites = d.get("citations") or []
        cited = {c.get("page") for c in cites if c.get("document") == "ece"}
        pages = [e.get("page") for e in q.get("evidence", [])]
        seen.update(model=d.get("model"), inference=d.get("inference"), source=d.get("source"))
        return {"response": d.get("answer") or "", "status": "ok", "total_seconds": secs,
                "supported": d.get("supported"), "needs_clarification": d.get("needs_clarification"),
                "referral": bool(d.get("referral")), "model": d.get("model"),
                "evidence_quotes": len(pages), "evidence_retrieved": sum(p in cited for p in pages),
                "chunks": [{"rank": i, "id": c.get("source_id"), "distance": None, "text": c.get("quote"),
                            "metadata": {"section": f"{(c.get('document') or '').upper()} p{c.get('page')} · {c.get('section')}",
                                         "source": c.get("title"), "document": c.get("document"), "page": c.get("page")}}
                           for i, c in enumerate(cites, 1)]}

    bench = evaluate.load(bench_path)[:a.limit]
    print(f"demo ({url}) on {len(bench)} questions from {name} -> {out}")
    responses = evaluate.collect(bench, ask, out)
    saved = {r["id"]: r for r in evaluate.load(out / "responses.jsonl")}
    config = {"system": "demo", "endpoint": url, "benchmark": str(bench_path), "limit": a.limit,
              "model": seen.get("model") or next((r.get("model") for r in saved.values() if r.get("model")), None),
              "inference": seen.get("inference"), "sources": seen.get("source")}
    (out / "config.json").write_text(json.dumps(config, indent=1))
    errors = sum(bool(r.get("error")) for r in saved.values())
    if errors:
        print(f"{errors} question(s) got no answer from the demo; they count as not accurate. Run again to retry them.")
    if a.answers_only:
        print(f"answers saved in {out / 'responses.jsonl'}; not graded")
        return

    rep = evaluate.grade(bench, responses, out, fake=a.fake_graders, review=not a.no_review)

    # accuracy by whether the demo cited the handbook pages the evidence is on
    rows = evaluate.load(out / "graded.jsonl")
    groups = defaultdict(list)
    for r in rows:
        s = saved.get(r["id"], {})
        n, hit = s.get("evidence_quotes") or 0, s.get("evidence_retrieved") or 0
        groups["no evidence pages" if not n else "all evidence pages cited" if hit == n
               else "none cited" if hit == 0 else "some cited"].append(r)
    rep["system"] = config
    rep["citations"] = {k: {"questions": len(v), "accurate": sum(r["accuracy"] == "pass" for r in v),
                            "complete": sum(bool(r["complete"]) for r in v)} for k, v in sorted(groups.items())}
    flags = [s for s in saved.values() if s.get("status") == "ok"]
    rep["demo_flags"] = {"unsupported": sum(s.get("supported") is False for s in flags),
                         "asked_for_clarification": sum(bool(s.get("needs_clarification")) for s in flags),
                         "referred_to_coordinator": sum(bool(s.get("referral")) for s in flags)}
    times = [s["total_seconds"] for s in saved.values() if s.get("total_seconds")]
    rep["seconds_per_question"] = round(sum(times) / len(times), 1) if times else None
    (out / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1))
    print("\n" + evaluate.summary(rep, out))
    print("By citation: " + ", ".join(f"{k} {v['accurate']}/{v['questions']} accurate" for k, v in rep["citations"].items()))
    from view_grades import build          # scripts/view_grades.py: one page to browse how each answer was graded
    print(f"Open in a browser to look through the grading: {build(out)}")


if __name__ == "__main__":
    main()
