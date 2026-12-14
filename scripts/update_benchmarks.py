"""Bring published benchmarks up to date with the final bank.

A published benchmark is a copy of its questions as they were on the day it was published. When the bank's
questions change afterwards (for example the key-point check re-marks or splits key points), this rewrites
each benchmark's files from the bank's current version of the same questions. The selection of questions
does not change; a question that is no longer in the final bank is kept as it was and reported.

    python scripts/update_benchmarks.py                 # every folder under benchmark/
    python scripts/update_benchmarks.py benchmark/handbook-recall-hard-100
    python scripts/update_benchmarks.py --dry-run       # report what would change, write nothing

Each manifest gets an "updated" entry saying when, and how many questions changed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.bank import ITEM_FIELDS, Bank, now  # noqa: E402


def record(it: dict) -> dict:
    """A final-bank question in the published format (the same shape pipeline/publish.py writes)."""
    rec = {"id": it["id"], **{k: it[k] for k in ITEM_FIELDS}}
    roles = it.get("key_point_roles") or ["required"] * len(it["key_points"])
    rec["key_points"] = [{"text": k, "role": r} for k, r in zip(it["key_points"], roles)]
    rec["label"] = {k: (it.get("label") or {}).get(k, "") for k in ("category", "theme", "tests", "skill")}
    return rec


def update(folder: Path, final: dict[str, dict], dry: bool) -> dict:
    old = [json.loads(l) for l in (folder / "benchmark.jsonl").read_text().splitlines() if l.strip()]
    new, changed, kp_changed, missing = [], [], [], []
    for o in old:
        it = final.get(o["id"])
        if it is None:
            missing.append(o["id"])
            new.append(o)
            continue
        r = record(it)
        if r != o:
            changed.append(o["id"])
            if r["key_points"] != o["key_points"]:
                kp_changed.append(o["id"])
        new.append(r)
    req = lambda recs: sum(k["role"] == "required" for r in recs for k in r["key_points"])
    pts = lambda recs: sum(len(r["key_points"]) for r in recs)
    out = {"benchmark": folder.name, "questions": len(old), "changed": len(changed), "key_points_changed": len(kp_changed),
           "required_before": req(old), "required_after": req(new), "points_before": pts(old), "points_after": pts(new),
           "not_in_final_bank": missing}
    if not dry and changed:
        (folder / "benchmark.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in new))
        (folder / "benchmark.json").write_text(json.dumps(new, ensure_ascii=False, indent=1))
        mp = folder / "manifest.json"
        m = json.loads(mp.read_text())
        m.setdefault("updates", []).append({"at": now(), "questions_changed": len(changed), "key_points_changed": len(kp_changed),
                                            "required_key_points": [req(old), req(new)], "changed_ids": changed})
        m["updated"] = now()
        mp.write_text(json.dumps(m, ensure_ascii=False, indent=1))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="*", help="benchmark folders (default: every folder under benchmark/)")
    ap.add_argument("--bank-dir", default="bank")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    bank = Bank(ROOT / a.bank_dir if not Path(a.bank_dir).is_absolute() else Path(a.bank_dir))
    final = {it["id"]: it for it in bank.final_items()}
    folders = [Path(f).resolve() for f in a.folders] or sorted(p.parent for p in (ROOT / "benchmark").glob("*/benchmark.jsonl"))
    for f in folders:
        r = update(f, final, a.dry_run)
        print(f"{r['benchmark']}: {r['changed']} of {r['questions']} questions {'would change' if a.dry_run else 'updated'} "
              f"({r['key_points_changed']} with key point changes); required key points {r['required_before']} -> {r['required_after']}, "
              f"all key points {r['points_before']} -> {r['points_after']}"
              + (f"; {len(r['not_in_final_bank'])} no longer in the final bank, left as they were: {r['not_in_final_bank'][:5]}" if r["not_in_final_bank"] else ""))


if __name__ == "__main__":
    main()
