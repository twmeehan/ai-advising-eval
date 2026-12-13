"""Shared plumbing: paths, handbook access, quote verification, and the `claude -p`
agent backend. Standard library only."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# --------------------------------------------------------------------------- handbook

HANDBOOK_TEXT = (DATA / "handbook.txt").read_text()
HANDBOOK_PAGES: dict[int, str] = {int(k): v for k, v in json.loads((DATA / "handbook_pages.json").read_text()).items()}

# Every agent that reads the handbook gets this exact system prompt, so the ~55k-token
# handbook is prompt-cached once per model and re-used across all roles.
HANDBOOK_SYSTEM = (
    "You are part of a team building an evaluation benchmark for an AI academic-advising assistant "
    "serving the Rutgers ECE graduate program. The complete text of the 2026 ECE Graduate Student "
    "Handbook follows; it is the ONLY source of truth. `[[PAGE n]]` markers give the handbook page "
    "number of the text that follows them.\n\n"
    "Notes on the text extraction:\n"
    "- Bold formatting was lost. Where the handbook says ECE-department courses are 'bolded', those are "
    "the courses with subject code 332 (16:332:xxx); other codes (198, 640, 642, 650, 960, ...) are "
    "outside departments.\n"
    "- The handbook has a few typos (e.g. '322:561' for 332:561 Machine Vision; section number 3.4 is "
    "used twice) and a few passages that are in tension with each other. Never paper over these.\n\n"
    "<handbook>\n" + HANDBOOK_TEXT + "\n</handbook>\n\n"
    "Follow the task instructions in the user message exactly and reply in the requested format."
)


def norm(s: str) -> str:
    """Aggressive normalisation for verbatim-quote matching: letters and digits only."""
    s = unicodedata.normalize("NFKD", s).lower()
    return re.sub(r"[^a-z0-9]+", "", s)


_PAGE_NORM = {p: norm(t) for p, t in HANDBOOK_PAGES.items()}
_PAGE_ORDER = sorted(_PAGE_NORM)
# "N|Page" footers sit between pages; strip them so quotes spanning a page break still match.
_DOC_NORM, _DOC_OFFSETS = "", []
for _p in _PAGE_ORDER:
    _body = re.sub(rf"^{_p}page", "", _PAGE_NORM[_p])
    _DOC_OFFSETS.append((len(_DOC_NORM), _p))
    _DOC_NORM += _body


def find_quote(quote: str) -> list[int]:
    """Return the handbook page(s) on which `quote` appears verbatim (modulo whitespace,
    punctuation and case). Empty list => the quote is not in the handbook."""
    q = norm(quote)
    if len(q) < 12:
        return []
    pages = [p for p in _PAGE_ORDER if q in _PAGE_NORM[p]]
    if pages:
        return pages
    i = _DOC_NORM.find(q)
    if i < 0:
        return []
    start = [p for off, p in _DOC_OFFSETS if off <= i][-1]
    end = [p for off, p in _DOC_OFFSETS if off <= i + len(q) - 1][-1]
    return list(range(start, end + 1))


# --------------------------------------------------------------------------- agent backend


class AgentError(RuntimeError):
    pass


class Agents:
    """Runs one-shot, tool-less agents through the Claude Code CLI (`claude -p`).

    Every call is cached on disk (keyed by role/model/system/prompt), so an interrupted run
    resumes without repeating finished work, and every call is logged to calls.jsonl.
    """

    def __init__(self, run_dir: Path, models: dict[str, str], timeout: int = 1500):
        self.run_dir = run_dir
        self.cache = run_dir / "cache"
        self.cache.mkdir(parents=True, exist_ok=True)
        self.models = models
        self.timeout = timeout
        self._lock = threading.Lock()
        self._sys_files: dict[str, Path] = {}
        self._cwd = Path(tempfile.mkdtemp(prefix="advising-eval-agent-"))  # keep agents out of the repo

    def _sys_file(self, system: str) -> Path:
        h = hashlib.sha256(system.encode()).hexdigest()[:12]
        with self._lock:
            if h not in self._sys_files:
                p = self.run_dir / f"system_{h}.txt"
                p.write_text(system)
                self._sys_files[h] = p
            return self._sys_files[h]

    def _log(self, rec: dict) -> None:
        with self._lock:
            with open(self.run_dir / "calls.jsonl", "a") as f:
                f.write(json.dumps(rec) + "\n")

    def _claude(self, model: str, system: str, prompt: str) -> tuple[str | None, dict, str]:
        """One `claude -p` call. Returns (reply or None, usage record, error text)."""
        cmd = ["claude", "-p", "--model", model, "--system-prompt-file", str(self._sys_file(system)),
               "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
               "--no-session-persistence", "--setting-sources", "", "--output-format", "json"]
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=self.timeout, cwd=self._cwd)
        try:
            out = json.loads(p.stdout)
        except json.JSONDecodeError:
            return None, {}, (p.stdout or p.stderr)[:500]
        if out.get("is_error") or not out.get("result"):
            return None, {}, str(out.get("result") or out)[:500]
        return out["result"], {"cost_usd": out.get("total_cost_usd"), "usage": {
            k: out.get("usage", {}).get(k) for k in
            ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")}}, ""

    def _codex(self, model: str, system: str, prompt: str) -> tuple[str | None, dict, str]:
        """One `codex exec` call (OpenAI models through the Codex CLI's ChatGPT sign-in). A seat uses this
        when its model is "codex" (Codex's default model) or "codex:<model name>". Codex has no separate
        system prompt and is an agent with a shell, so the system text leads the prompt, it is told to
        answer from the text alone, and it runs read-only in an empty folder. It reports tokens, not cost."""
        fd, out_path = tempfile.mkstemp(prefix="codex-reply-", suffix=".txt", dir=self._cwd)
        os.close(fd)
        name = model.partition(":")[2]
        cmd = ["codex", "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--ephemeral", "--color", "never",
               "--json", "-o", out_path] + (["-m", name] if name else []) + ["-"]
        text = (system + "\n\nAnswer from the text in this message alone. Do not run commands, read files or search; "
                "reply with your answer only.\n\n" + prompt)
        try:
            p = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=self.timeout, cwd=self._cwd)
            reply = Path(out_path).read_text().strip()
        finally:
            Path(out_path).unlink(missing_ok=True)
        usage, err = {}, ""
        for line in p.stdout.splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(ev, dict) and isinstance(ev.get("usage"), dict):
                u = ev["usage"]
                cached = u.get("cached_input_tokens") or 0
                usage = {"input_tokens": (u.get("input_tokens") or 0) - cached, "cache_creation_input_tokens": 0,
                         "cache_read_input_tokens": cached, "output_tokens": u.get("output_tokens")}
            if isinstance(ev, dict) and "error" in str(ev.get("type", "")):
                err = json.dumps(ev)[:500]
        if p.returncode != 0 or not reply:
            return None, {}, err or (p.stderr or p.stdout)[-500:] or "no reply"
        return reply, {"cost_usd": None, "usage": usage}, ""

    def _raw(self, role: str, system: str, prompt: str) -> str:
        model = self.models[role]
        backend = self._codex if model.split(":")[0] == "codex" else self._claude
        err = ""
        for attempt in range(40):
            t0 = time.time()
            try:
                reply, usage, err = backend(model, system, prompt)
                if reply:
                    self._log({"role": role, "model": model, "secs": round(time.time() - t0, 1), **usage})
                    return reply
            except subprocess.TimeoutExpired:
                err = "timeout"
            except OSError as e:
                err = f"could not run the model command: {e}"
            limited = re.search(r"limit|overloaded|429|529|quota", err, re.I)
            wait = 600 if limited else min(30 * (attempt + 1), 300)
            self._log({"role": role, "model": model, "error": err, "retry_in": wait})
            if not limited and attempt >= 5:
                break
            time.sleep(wait)
        raise AgentError(f"{role}: {err}")

    def call_json(self, role: str, prompt: str, system: str = HANDBOOK_SYSTEM):
        """Call an agent and parse the JSON it returns inside <json>...</json> tags."""
        key = hashlib.sha256("\x00".join([role, self.models[role], system, prompt]).encode()).hexdigest()[:24]
        path = self.cache / f"{role}_{key}.json"
        if path.exists():
            return json.loads(path.read_text())
        last = ""
        for attempt in range(3):
            suffix = "" if attempt == 0 else (
                "\n\n(Your previous reply could not be parsed. Reply with valid JSON inside <json></json> "
                "tags; escape double quotes inside strings.)")
            last = self._raw(role, system, prompt + suffix)
            m = re.search(r"<json>\s*(.*)\s*</json>", last, re.S)
            body = m.group(1) if m else last
            body = re.sub(r"^```(?:json)?\s*|\s*```$", "", body.strip())
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                continue
            path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
            return data
        raise AgentError(f"{role}: unparseable output: {last[:300]}")
