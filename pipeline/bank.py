"""The two question banks, kept as plain files on disk so nothing is lost if a run crashes.

    <bank dir>/big/<id>.json      the big bank: every question ever generated, with its status,
                                  review verdicts and full history
    <bank dir>/final/<id>.json    the final bank: questions that passed every check (clean record)
    <bank dir>/events.jsonl       what happened, in order (the UI's activity feed)
    <bank dir>/activity.json      which agents are working right now (the UI's animation)
    <bank dir>/pipeline.pid       process id of the pipeline while it is running

Status of a question in the big bank:
    generated     written by the generator, not reviewed yet
    in_review     sent back by a reviewer and revised; waiting to be reviewed again
    passed        passed the fact-checker and the quality reviewer; waiting for the labeler, key point check / final auditor
    needs_human   the final auditor was not sure; waiting for a person to approve or reject it in the UI
    final         in the final bank
    rejected      failed review, failed the final audit, or rejected by a person

The pipeline and the web UI are separate processes that both write here. Every write of a question goes
through `Bank.save` / `Bank.decide`, which hold a file lock and never overwrite a person's decision.
"""
from __future__ import annotations

import fcntl
import json
import os
import threading
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

STATUSES = ["generated", "in_review", "passed", "needs_human", "final", "rejected"]
ITEM_FIELDS = ["question", "answer", "key_points", "evidence", "sections", "topic", "question_type", "difficulty", "persona"]


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text)
    tmp.replace(path)


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


class Bank:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.big, self.final = self.root / "big", self.root / "final"
        self.big.mkdir(parents=True, exist_ok=True)
        self.final.mkdir(exist_ok=True)
        self._tlock = threading.Lock()
        self._cache: dict[str, tuple[tuple[int, int], dict]] = {}

    # ------------------------------------------------------------------ locking
    @contextmanager
    def locked(self):
        """Exclusive across threads and across processes (pipeline vs. web UI)."""
        with self._tlock, open(self.root / ".lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    # ------------------------------------------------------------------ reading
    def _read(self, path: Path) -> dict | None:
        try:
            st = path.stat()
            sig = (st.st_mtime_ns, st.st_size)
            hit = self._cache.get(path.name)
            if hit and hit[0] == sig:
                return hit[1]
            item = json.loads(path.read_text())
            self._cache[path.name] = (sig, item)
            return item
        except (OSError, json.JSONDecodeError):
            return None

    def get(self, qid: str) -> dict | None:
        if not qid.replace("_", "").isalnum():
            return None
        return self._read(self.big / f"{qid}.json")

    def all(self) -> dict[str, dict]:
        """Every question in the big bank, keyed by id. Treat the returned records as read-only."""
        out = {}
        for p in sorted(self.big.glob("q*.json")):
            it = self._read(p)
            if it:
                out[it["id"]] = it
        return out

    def final_items(self) -> list[dict]:
        return [it for it in (self._read(p) for p in sorted(self.final.glob("q*.json"))) if it]

    def counts(self) -> dict[str, int]:
        c = Counter(it["status"] for it in self.all().values())
        return {s: c.get(s, 0) for s in STATUSES}

    # ------------------------------------------------------------------ writing
    def new_id(self) -> str:
        with self.locked():
            counter = self.root / "next_id"
            n = int(counter.read_text()) if counter.exists() else 1 + max(
                (int(p.stem[1:]) for p in self.big.glob("q*.json") if p.stem[1:].isdigit()), default=0)
            write_atomic(counter, str(n + 1))
        return f"q{n:06d}"

    def save(self, it: dict) -> None:
        """Write a question to the big bank (and to the final bank if it is final). If a person decided
        on this question in the UI since it was loaded, their decision is kept."""
        with self.locked():
            path = self.big / f"{it['id']}.json"
            if path.exists():
                try:
                    disk = json.loads(path.read_text())
                except json.JSONDecodeError:
                    disk = {}
                if disk.get("human") and not it.get("human"):
                    it["human"], it["status"], it["history"] = disk["human"], disk["status"], disk["history"]
            it["updated"] = now()
            write_atomic(path, json.dumps(it, ensure_ascii=False, indent=1))
            if it["status"] == "final":
                self._write_final(it)

    def _write_final(self, it: dict) -> None:
        rec = {"id": it["id"], **{k: it[k] for k in ITEM_FIELDS}}
        rec["evidence"] = [{"page": e["page"], "quote": e["quote"]} for e in it["evidence"]]
        rec["key_point_roles"] = it.get("key_point_roles")   # "required" / "optional", one per key point
        rec["label"] = it.get("label")
        rec["approved_by"] = "human" if it.get("human") else "final_auditor"
        rec["added"] = (self._read(self.final / f"{it['id']}.json") or {}).get("added") or now()
        write_atomic(self.final / f"{it['id']}.json", json.dumps(rec, ensure_ascii=False, indent=1))

    def decide(self, qid: str, approve: bool, note: str = "") -> dict:
        """A person's verdict on a question the final auditor was unsure about."""
        with self.locked():
            path = self.big / f"{qid}.json"
            it = json.loads(path.read_text())
            if it["status"] != "needs_human":
                raise ValueError(f"{qid} is not waiting for review (status: {it['status']})")
            it["human"] = {"decision": "approve" if approve else "reject", "note": note, "at": now()}
            it["status"] = "final" if approve else "rejected"
            it["history"].append({"event": it["status"], "why": f"human review: {note}".strip(": "), "at": now()})
            it["updated"] = now()
            write_atomic(path, json.dumps(it, ensure_ascii=False, indent=1))
            if approve:
                self._write_final(it)
        self.event("human", f"{qid} {'approved' if approve else 'rejected'} by reviewer", ids=[qid])
        return it

    # ------------------------------------------------------------------ feed for the UI
    def event(self, role: str, msg: str, **extra) -> None:
        line = json.dumps({"t": now(), "role": role, "msg": msg, **extra}, ensure_ascii=False)
        with self._tlock, open(self.root / "events.jsonl", "a") as f:
            f.write(line + "\n")

    def events(self, n: int = 60) -> list[dict]:
        path = self.root / "events.jsonl"
        if not path.exists():
            return []
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 40_000))
            lines = f.read().decode("utf-8", "replace").splitlines()[-n:]
        out = []
        for l in lines:
            try:
                out.append(json.loads(l))
            except json.JSONDecodeError:
                pass
        return out

    def set_activity(self, data: dict) -> None:
        write_atomic(self.root / "activity.json", json.dumps(data))

    def activity(self) -> dict:
        try:
            return json.loads((self.root / "activity.json").read_text())
        except (OSError, json.JSONDecodeError):
            return {}

    def pipeline_pid(self) -> int | None:
        try:
            pid = int((self.root / "pipeline.pid").read_text())
        except (OSError, ValueError):
            return None
        return pid if pid_alive(pid) else None
