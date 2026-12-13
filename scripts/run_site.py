"""Ask a deployed advising site's /api/ask endpoint every benchmark question, without the web page.

The request is the one the site's own app.js makes:

    POST <site>/api/ask      Content-Type: application/json
    {"question": "...", "history": []}
    -> {"answer", "citations": [...], "needs_clarification"?, "referral"?: {"message", "draft"}}

The endpoint sits behind the site's sign-in, so the script needs the session cookie of a signed-in browser.
Get it from DevTools > Network > the `ask` request > Request Headers > Cookie (or "Copy as cURL"), and pass
it in the SITE_COOKIE environment variable. Do not save it in a file in this repository.

    export SITE_COOKIE='name=value; name2=value2'
    python scripts/run_site.py --site https://example.chatgpt.site --out runs/eval/site.jsonl --limit 1
    python scripts/run_site.py --site https://example.chatgpt.site --out runs/eval/site.jsonl
    python -m pipeline.evaluate grade --predictions runs/eval/site.jsonl

Each question is sent as a new conversation (empty history). Writes <out> ({"id", "response"} per line) and
<out stem>.details.json (the full JSON reply for each question). Re-running resumes where it stopped.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def ask(site: str, cookie: str, question: str, timeout: int) -> dict:
    req = urllib.request.Request(
        site + "/api/ask", method="POST",
        data=json.dumps({"question": question, "history": []}).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json", "Cookie": cookie,
                 "Origin": site, "Referer": site + "/", "User-Agent": UA})
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, ctype, body = r.status, r.headers.get("Content-Type", ""), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        status, ctype, body = e.code, e.headers.get("Content-Type", ""), e.read().decode("utf-8", "replace")
    except Exception as e:  # timeout, connection reset
        return {"status": "error", "error": f"{type(e).__name__}: {e}", "seconds": time.perf_counter() - start}
    seconds = time.perf_counter() - start
    if "json" not in ctype:
        hint = " (sign-in page: the cookie is missing, wrong or expired)" if status == 401 else ""
        return {"status": "error", "http": status, "error": f"HTTP {status}, non-JSON reply{hint}", "seconds": seconds}
    data = json.loads(body)
    if status != 200:
        return {"status": "error", "http": status, "error": str(data.get("error", data))[:500], "seconds": seconds}
    return {"status": "ok", "error": "", "seconds": seconds, "data": data}


def response_text(data: dict) -> str:
    """What the student sees: the answer, plus the referral note when the site hands off to the coordinator."""
    text = str(data.get("answer") or "")
    referral = data.get("referral") or {}
    if referral.get("message"):
        text += "\n\n" + str(referral["message"])
    return text.strip()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", required=True, help="site origin, e.g. https://name.workspace.chatgpt.site")
    ap.add_argument("--benchmark", default=str(ROOT / "benchmark/ece_grad_handbook_benchmark.jsonl"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--timeout", type=int, default=150)
    ap.add_argument("--pause", type=float, default=2.0, help="seconds between questions")
    a = ap.parse_args()

    cookie = os.environ.get("SITE_COOKIE", "").strip()
    if not cookie:
        sys.exit("Set SITE_COOKIE to the Cookie header of a signed-in browser session (see the top of this file).")
    site = a.site.rstrip("/")

    bench = [json.loads(l) for l in Path(a.benchmark).read_text().splitlines() if l.strip()]
    if a.limit:
        bench = bench[: a.limit]
    out = Path(a.out)
    details_path = out.with_suffix(".details.json")
    done = {}
    if details_path.exists():
        done = {r["id"]: r for r in json.loads(details_path.read_text())["results"] if r["status"] == "ok"}

    results = []
    for i, q in enumerate(bench, 1):
        r = done.get(q["id"])
        if r is None:
            r = {"id": q["id"], **ask(site, cookie, q["question"], a.timeout)}
            if r["status"] == "ok":
                r["response"] = response_text(r["data"])
            time.sleep(a.pause)
        results.append(r)
        d = r.get("data", {})
        flags = " ".join(k for k in ("needs_clarification", "referral") if d.get(k))
        print(f"[{i}/{len(bench)}] {q['id']} {r['status']} {r['seconds']:.1f}s "
              f"citations={len(d.get('citations') or [])} {flags} {r['error']}", flush=True)
        details_path.write_text(json.dumps({"site": site, "results": results}, indent=1, ensure_ascii=False))
        if r.get("http") == 401:
            sys.exit("Stopped: the site asked for sign-in. Refresh SITE_COOKIE and run again to resume.")

    out.write_text("".join(json.dumps({"id": r["id"], "response": r.get("response", "")}, ensure_ascii=False) + "\n"
                           for r in results))
    errors = sum(r["status"] != "ok" for r in results)
    print(f"wrote {len(results)} predictions ({errors} errors) -> {out}\ndetails -> {details_path}")


if __name__ == "__main__":
    main()
