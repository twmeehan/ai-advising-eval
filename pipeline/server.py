"""Web UI for the question banks: watch the pipeline work, browse the big bank and the final bank, and
approve or reject the questions the final auditor was unsure about.

    python -m pipeline.server                 then open http://127.0.0.1:8765
    python -m pipeline.server --demo          same UI on a throwaway bank with made-up questions (no model calls)

The server only reads and writes the files under the bank directory (see pipeline/bank.py). The pipeline
runs as its own process, started from the UI or from the command line; closing the UI does not stop it.
Standard library only. It listens on this computer only.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .bank import STATUSES, Bank
from .common import ROOT
from .publish import Publisher

UI = Path(__file__).with_name("ui.html")
MODELS: dict[str, str] = {}
MAX_REVISIONS = [0]


class App:
    def __init__(self, bank_dir: Path, demo: bool):
        self.bank, self.demo = Bank(bank_dir), demo
        self.publisher = Publisher(self.bank, fake=demo)
        self.child: subprocess.Popen | None = None
        self._cost_off, self._usage = 0, {}

    def running_pid(self) -> int | None:
        if self.child and self.child.poll() is not None:   # reap, so a finished run is not seen as alive
            self.child = None
        return self.bank.pipeline_pid()

    def cost(self) -> dict:
        """Usage so far, from the record the pipeline keeps of every agent call (bank/calls.jsonl).
        Dollar figures are what the Claude CLI reports for each call: the list-price equivalent."""
        path = self.bank.root / "calls.jsonl"
        try:
            with open(path, "rb") as f:
                f.seek(self._cost_off)
                data = f.read()
            data = data[: data.rfind(b"\n") + 1]
            self._cost_off += len(data)
            for line in data.splitlines():
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                r = self._usage.setdefault(rec.get("role", "?"), {
                    "model": rec.get("model", ""), "calls": 0, "retries": 0, "usd": 0.0, "secs": 0.0,
                    "input": 0, "cache_write": 0, "cache_read": 0, "output": 0})
                if "error" in rec:
                    r["retries"] += 1
                    continue
                u = rec.get("usage") or {}
                r["calls"] += 1
                r["usd"] += rec.get("cost_usd") or 0
                r["secs"] += rec.get("secs") or 0
                r["input"] += u.get("input_tokens") or 0
                r["cache_write"] += u.get("cache_creation_input_tokens") or 0
                r["cache_read"] += u.get("cache_read_input_tokens") or 0
                r["output"] += u.get("output_tokens") or 0
        except OSError:
            pass
        return {"usd": round(sum(r["usd"] for r in self._usage.values()), 2),
                "calls": sum(r["calls"] for r in self._usage.values()), "by_role": self._usage}

    def state(self) -> dict:
        pid = self.running_pid()
        act = self.bank.activity() if pid else {}
        return {"now": time.time(), "running": bool(pid), "demo": self.demo, "models": MODELS,
                "stage": act.get("stage", "idle"), "active": act.get("active", {}), "last": act.get("last", {}),
                "target": act.get("target", 0), "made": act.get("made", 0),
                "counts": self.bank.counts(), "max_revisions": MAX_REVISIONS[0], "final_count": len(list(self.bank.final.glob("q*.json"))),
                "events": self.bank.events(80), "cost": self.cost(), "bank_dir": str(self.bank.root)}

    def rows(self) -> list[dict]:
        return [{"id": it["id"], "status": it["status"], "question": it["question"], "type": it["question_type"],
                 "difficulty": it["difficulty"], "revisions": it.get("revisions", 0),
                 "category": (it.get("label") or {}).get("category", ""), "updated": it.get("updated", ""),
                 "pages": sorted({e["page"] for e in it["evidence"]}),
                 "by": (it.get("human") or {}).get("decision") and "human"} for it in self.bank.all().values()]

    def queue(self) -> list[dict]:
        return [it for it in self.bank.all().values() if it["status"] == "needs_human"]

    def start(self, new: int) -> dict:
        if self.running_pid():
            return {"error": "the pipeline is already running"}
        cmd = [sys.executable, "-m", "pipeline.flow", "run", "--new", str(new), "--bank-dir", str(self.bank.root)]
        if self.demo:
            cmd.append("--fake")
        log = open(self.bank.root / "pipeline.log", "a")
        self.child = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        return {"ok": True, "pid": self.child.pid}

    def stop(self) -> dict:
        pid = self.running_pid()
        if not pid:
            return {"error": "the pipeline is not running"}
        try:
            os.killpg(pid, signal.SIGTERM) if self.child and self.child.pid == pid else os.kill(pid, signal.SIGTERM)
        except OSError as e:
            return {"error": str(e)}
        return {"ok": True}


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):   # the stock version looks up this machine's host name, which can stall for seconds
        import socketserver
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def make_handler(app: App, port: int):
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code: int, body, ctype: str = "application/json") -> None:
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", f"{ctype}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def local(self) -> bool:
            """Only this computer's own page may talk to the server."""
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in allowed and (origin is None or urlparse(origin).netloc in allowed)

        def do_GET(self):
            if not self.local():
                return self.send(403, {"error": "forbidden"})
            path = urlparse(self.path).path
            if path == "/":
                return self.send(200, UI.read_bytes(), "text/html")
            if path == "/api/state":
                return self.send(200, app.state())
            if path == "/api/big":
                return self.send(200, app.rows())
            if path == "/api/final":
                return self.send(200, app.bank.final_items())
            if path == "/api/publish":
                return self.send(200, {"draft": app.publisher.draft(), "published": app.publisher.published()})
            if path == "/api/publish/preview":
                try:
                    qs = parse_qs(urlparse(self.path).query)
                    flt = {"difficulty": [x for x in qs.get("d", [""])[0].split(",") if x],
                           "question_type": [x for x in qs.get("ty", [""])[0].split(",") if x]}
                    return self.send(200, app.publisher.preview(float(qs["t"][0]), float(qs["g"][0]), max(1, int(qs["n"][0])), flt))
                except (KeyError, ValueError, OSError) as e:
                    return self.send(200, {"error": f"could not score similarity (is Ollama running?): {e}"})
            if path == "/api/publish/candidates":
                try:
                    return self.send(200, app.publisher.candidates(parse_qs(urlparse(self.path).query)["id"][0]))
                except (KeyError, ValueError, OSError) as e:
                    return self.send(200, {"error": str(e)})
            if path == "/api/ideas":
                try:
                    lines = (app.bank.root / "ideas.jsonl").read_text().splitlines()
                except OSError:
                    lines = []
                rounds = [json.loads(x) for x in lines[-40:] if x.strip()]
                for r in rounds:
                    r["n_ideas"] = len(r.get("ideas") or [])
                for r in rounds[:-1]:
                    r.pop("ideas", None)        # only the latest round's ideas are listed
                return self.send(200, rounds)
            if path == "/api/similarity":
                try:
                    return self.send(200, (app.bank.root / "similarity.json").read_bytes())
                except OSError:
                    return self.send(200, {})
            if path == "/api/queue":
                return self.send(200, app.queue())
            if path.startswith("/api/item/"):
                it = app.bank.get(path.rsplit("/", 1)[1])
                return self.send(200, it) if it else self.send(404, {"error": "no such question"})
            self.send(404, {"error": "not found"})

        def do_POST(self):
            if not self.local() or "application/json" not in (self.headers.get("Content-Type") or ""):
                return self.send(403, {"error": "forbidden"})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                path = urlparse(self.path).path
                if path == "/api/review":
                    it = app.bank.decide(str(body["id"]), body["decision"] == "approve", str(body.get("note", ""))[:1000])
                    return self.send(200, {"ok": True, "status": it["status"]})
                if path == "/api/run":
                    return self.send(200, app.start(max(0, min(int(body.get("new", 0)), 500))))
                if path == "/api/publish/draft":
                    return self.send(200, app.publisher.start(
                        max(0.3, min(float(body["threshold"]), 1.0)), max(0.3, min(float(body["group_threshold"]), 1.0)),
                        max(1, min(int(body["per_group"]), 20)), body.get("filter")))
                if path == "/api/publish/select":
                    return self.send(200, app.publisher.select([str(x) for x in body["selected"]]))
                if path == "/api/publish/swap":
                    return self.send(200, app.publisher.swap(str(body["out"]), str(body["in"])))
                if path == "/api/publish/suggestion":
                    return self.send(200, app.publisher.suggestion(int(body["index"]), str(body["action"])))
                if path == "/api/publish/finalize":
                    return self.send(200, app.publisher.finalize())
                if path == "/api/publish/publish":
                    return self.send(200, app.publisher.publish())
                if path == "/api/stop":
                    return self.send(200, app.stop())
            except (KeyError, ValueError, OSError) as e:
                return self.send(400, {"error": str(e)})
            self.send(404, {"error": "not found"})

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bank-dir", default=None)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--demo", action="store_true", help="made-up questions, no model calls, separate bank_demo folder")
    a = ap.parse_args()
    from .flow import MAX_REVISIONS as limit, MODELS as flow_models
    MAX_REVISIONS[0] = limit
    MODELS.update({r: ("demo" if a.demo else m) for r, m in flow_models.items()})
    bank_dir = Path(a.bank_dir or ("bank_demo" if a.demo else "bank"))
    app = App(bank_dir if bank_dir.is_absolute() else ROOT / bank_dir, a.demo)
    assert all(s in STATUSES for s in app.bank.counts())
    httpd = LocalServer(("127.0.0.1", a.port), make_handler(app, a.port))
    print(f"Question bank UI: http://127.0.0.1:{a.port}   (bank: {app.bank.root}{', demo mode' if a.demo else ''})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
