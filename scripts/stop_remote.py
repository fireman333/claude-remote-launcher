#!/usr/bin/env python3
"""List or stop running Claude Code Remote Control sessions started by this
launcher (tracked via pid files under $TMPDIR/claude-remote-launcher).

Usage:
    stop_remote.py              # list running launcher sessions
    stop_remote.py <name>       # stop the session with that name
    stop_remote.py --all        # stop every launcher session
"""
import argparse
import os
import signal
import sys
from pathlib import Path


def logdir() -> Path:
    return Path(os.environ.get("TMPDIR", "/tmp")) / "claude-remote-launcher"


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def sessions() -> list[tuple[str, int]]:
    d = logdir()
    out = []
    if d.is_dir():
        for pf in sorted(d.glob("*.pid")):
            try:
                pid = int(pf.read_text().strip())
            except (ValueError, OSError):
                continue
            out.append((pf.stem, pid))
    return out


def stop(name: str, pid: int) -> None:
    if not alive(pid):
        print(f"  {name}: already gone (pid {pid})")
        return
    try:
        os.kill(pid, signal.SIGTERM)
        print(f"  {name}: stopped (pid {pid})")
    except OSError as e:
        print(f"  {name}: failed to stop pid {pid}: {e}", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser(description="List or stop launcher Remote Control sessions.")
    ap.add_argument("name", nargs="?", default=None)
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()

    sess = sessions()
    if not sess:
        print("(no launcher sessions tracked)")
        return

    if not args.name and not args.all:
        print("Running launcher Remote Control sessions:")
        for name, pid in sess:
            print(f"  {name:<30} pid {pid:<8} {'alive' if alive(pid) else 'dead'}")
        return

    targets = sess if args.all else [(n, p) for n, p in sess if n == args.name]
    if not targets:
        print(f"No session named '{args.name}'. Run with no args to list.", file=sys.stderr)
        sys.exit(1)
    for name, pid in targets:
        stop(name, pid)


if __name__ == "__main__":
    main()
