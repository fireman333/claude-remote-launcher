#!/usr/bin/env python3
"""List the most recently active Claude Code project directories.

Reads ~/.claude/projects/*/ , finds the newest transcript (.jsonl) in each,
and extracts the real working directory from the transcript's `cwd` field
(NOT by decoding the folder name -- folder names mangle dashes, e.g.
`study-rpg` -> `study/rpg`). Deduplicates by cwd, sorts by recency, and prints
only directories that still exist on disk.

Usage:
    list_recent_projects.py [--limit N] [--json]

Default output (one per line):
    1  2026-06-05 10:21  /Users/me/coding/study-rpg
    2  2026-06-04 23:54  /Users/me/Desktop
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

PROJECTS = Path.home() / ".claude" / "projects"


def cwd_of(jsonl: Path) -> str | None:
    """Return the cwd recorded in a transcript, or None."""
    try:
        with open(jsonl, "r", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict) and obj.get("cwd"):
                    return obj["cwd"]
    except OSError:
        return None
    return None


def collect() -> list[tuple[str, float]]:
    """Return [(cwd, mtime), ...] newest first, deduped, existing dirs only."""
    if not PROJECTS.is_dir():
        return []
    best: dict[str, float] = {}
    for d in PROJECTS.iterdir():
        if not d.is_dir():
            continue
        jsonls = list(d.glob("*.jsonl"))
        if not jsonls:
            continue
        newest = max(jsonls, key=lambda p: p.stat().st_mtime)
        cwd = cwd_of(newest)
        if not cwd or not os.path.isdir(cwd):
            continue
        mt = newest.stat().st_mtime
        if cwd not in best or mt > best[cwd]:
            best[cwd] = mt
    return sorted(best.items(), key=lambda kv: kv[1], reverse=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="List recently active Claude Code project dirs.")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--json", action="store_true", help="Emit JSON array of {cwd, mtime, when}")
    args = ap.parse_args()

    rows = collect()[: args.limit]
    if not rows:
        print("(no recent project directories found in ~/.claude/projects)", file=sys.stderr)
        sys.exit(1)

    if args.json:
        out = [
            {"cwd": cwd, "mtime": mt, "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(mt))}
            for cwd, mt in rows
        ]
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return

    for i, (cwd, mt) in enumerate(rows, 1):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(mt))
        print(f"{i:>2}  {when}  {cwd}")


if __name__ == "__main__":
    main()
