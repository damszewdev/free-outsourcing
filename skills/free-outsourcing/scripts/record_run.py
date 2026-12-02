#!/usr/bin/env python3
"""Record one outsourced run and keep the tier list honest.

Appends a line to .free-outsourcing/runs.jsonl, updates per-model stats in
tierlist.json, and flags models that keep failing or need a cooldown after a
rate limit. The tier list order itself is never rewritten automatically: a
flagged model is still visible, the orchestrator decides when to demote it.

Usage:
    python3 record_run.py --model opencode/big-pickle --task "summarize auth flow" --outcome pass
    python3 record_run.py --model opencode/big-pickle --task "write tests" --outcome fail --note "tests failed"
    python3 record_run.py --model opencode/big-pickle --outcome rate_limited --cooldown 30
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


def load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=".free-outsourcing")
    ap.add_argument("--model", required=True, help="provider/model id")
    ap.add_argument("--task", default="", help="short description of the delegated chunk")
    ap.add_argument("--outcome", required=True, choices=["pass", "fail", "blocked", "rate_limited"])
    ap.add_argument("--note", default="", help="why it failed or what was verified")
    ap.add_argument("--cooldown", type=int, default=0, help="minutes to bench this model (rate limits)")
    args = ap.parse_args()

    base = Path(args.dir)
    tier_path = base / "tierlist.json"
    tier = load(tier_path, None)
    if tier is None:
        print(f"missing {tier_path}; create the tier list first (see SKILL.md phase 3)", file=sys.stderr)
        return 2

    entry = None
    for model in tier.get("models", []):
        if model.get("id") == args.model:
            entry = model
            break
    if entry is None:
        print(f"{args.model} is not in the tier list; add it or fix the id", file=sys.stderr)
        return 2

    stats = entry.setdefault(
        "stats", {"runs": 0, "passes": 0, "fails": 0, "consecutive_fails": 0, "cooldown_until": None, "smoke": "untested"}
    )
    stats["runs"] = stats.get("runs", 0) + 1
    stats["last_used"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    stats["last_outcome"] = args.outcome
    if args.outcome == "pass":
        stats["passes"] = stats.get("passes", 0) + 1
        stats["consecutive_fails"] = 0
    elif args.outcome == "fail":
        stats["fails"] = stats.get("fails", 0) + 1
        stats["consecutive_fails"] = stats.get("consecutive_fails", 0) + 1
    if args.cooldown > 0 or args.outcome == "rate_limited":
        minutes = args.cooldown or 30
        until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
        stats["cooldown_until"] = until.replace(microsecond=0).isoformat()

    # Pass rate ignores rate limits and blocked runs: those say nothing about quality.
    graded = stats.get("passes", 0) + stats.get("fails", 0)
    pass_rate = stats.get("passes", 0) / graded if graded else None
    stats["pass_rate"] = round(pass_rate, 3) if pass_rate is not None else None
    stats["suspect"] = bool(
        stats.get("consecutive_fails", 0) >= 2 or (graded >= 4 and (pass_rate or 0) < 0.5)
    )
    tier_path.write_text(json.dumps(tier, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    base.mkdir(parents=True, exist_ok=True)
    with (base / "runs.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "ts": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                    "model": args.model,
                    "task": args.task,
                    "outcome": args.outcome,
                    "note": args.note,
                },
                ensure_ascii=False,
            )
            + "\n"
        )

    print(
        f"{args.model}: {args.outcome} | runs={stats['runs']} "
        f"pass_rate={stats['pass_rate']} suspect={stats['suspect']}"
    )
    if stats.get("cooldown_until"):
        print(f"cooldown until {stats['cooldown_until']}")
    if stats["suspect"]:
        print("model is suspect: demote it in the tier list or exclude it before the next delegation")
    return 0


if __name__ == "__main__":
    sys.exit(main())
