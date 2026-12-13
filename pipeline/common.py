"""Shared plumbing: paths, handbook access, quote verification, the `claude -p` agent backend,
and a small TF-IDF similarity helper. Standard library only."""
from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
import tempfile
import threading
import time
import unicodedata
from collections import Counter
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


# --------------------------------------------------------------------------- similarity

_STOP = set("a an the of to in for on at by and or is are was be do does did i my me we you your it this that "
            "with as can could would should will if how what when which who whom am have has had from than "
            "then there their they them so but not no yes any all per into about".split())


def tokens(s: str) -> list[str]:
    w = [t for t in re.findall(r"[a-z0-9:+./-]+", s.lower()) if t not in _STOP]
    return w + [f"{a}_{b}" for a, b in zip(w, w[1:])]


class TfIdf:
    def __init__(self, docs: dict[str, str]):
        self.tf = {k: Counter(tokens(v)) for k, v in docs.items()}
        df = Counter(t for c in self.tf.values() for t in c)
        n = max(len(docs), 1)
        self.idf = {t: math.log((1 + n) / (1 + d)) + 1 for t, d in df.items()}
        self.vec = {k: self._weigh(c) for k, c in self.tf.items()}

    def _weigh(self, c: Counter) -> dict[str, float]:
        v = {t: (1 + math.log(f)) * self.idf.get(t, 1.0) for t, f in c.items()}
        nrm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / nrm for t, x in v.items()}

    def nearest(self, key: str, k: int, exclude: set[str] = frozenset()) -> list[tuple[str, float]]:
        a = self.vec[key]
        sims = []
        for other, b in self.vec.items():
            if other == key or other in exclude:
                continue
            small, big = (a, b) if len(a) < len(b) else (b, a)
            sims.append((other, sum(x * big.get(t, 0.0) for t, x in small.items())))
        return sorted(sims, key=lambda x: -x[1])[:k]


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

    def _raw(self, role: str, system: str, prompt: str) -> str:
        model = self.models[role]
        cmd = ["claude", "-p", "--model", model, "--system-prompt-file", str(self._sys_file(system)),
               "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
               "--no-session-persistence", "--setting-sources", "", "--output-format", "json"]
        err = ""
        for attempt in range(40):
            t0 = time.time()
            try:
                p = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                                   timeout=self.timeout, cwd=self._cwd)
                out = json.loads(p.stdout)
                if not out.get("is_error") and out.get("result"):
                    self._log({"role": role, "model": model, "secs": round(time.time() - t0, 1),
                               "cost_usd": out.get("total_cost_usd"), "usage": {
                                   k: out.get("usage", {}).get(k) for k in
                                   ("input_tokens", "cache_creation_input_tokens",
                                    "cache_read_input_tokens", "output_tokens")}})
                    return out["result"]
                err = str(out.get("result") or out)[:500]
            except subprocess.TimeoutExpired:
                err = "timeout"
            except json.JSONDecodeError:
                err = (p.stdout or p.stderr)[:500]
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
