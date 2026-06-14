#!/usr/bin/env python3
"""Launch a detached Claude Code Remote Control session in a given project
directory, capture its claude.ai/code session URL, and keep the process alive
after the launching shell (or Claude Code Bash tool) exits.

Remote Control runs locally on your machine, so the spawned `claude` process
must stay alive for the phone/browser to keep controlling it. This launcher
double-forks + setsid so the daemon survives the launcher exiting, gives
`claude` a real PTY (it refuses to run without a TTY), and pumps the PTY output
to a log file so the buffer never blocks.

macOS + Linux compatible. No third-party dependencies.

Usage:
    launch_remote.py <project-dir> [session-name] [--timeout SECONDS]

Prints on success (stdout):
    URL: https://claude.ai/code/session_XXXX
    NAME: <session name>
    CWD: <abs project dir>
    PID_FILE: <path to pid file>
    LOG: <path to log file>
"""
import argparse
import os
import pty
import re
import shutil
import sys
import time
from pathlib import Path

URL_RE = re.compile(rb"https://claude\.ai/code/session_[A-Za-z0-9]+")


def logdir() -> Path:
    base = Path(os.environ.get("TMPDIR", "/tmp")) / "claude-remote-launcher"
    base.mkdir(parents=True, exist_ok=True)
    return base


def main() -> None:
    ap = argparse.ArgumentParser(description="Spawn a detached Claude Code Remote Control session.")
    ap.add_argument("cwd", help="Project directory to start the session in")
    ap.add_argument("name", nargs="?", default=None, help="Session title (default: <dir>-mobile)")
    ap.add_argument("--timeout", type=int, default=45, help="Seconds to wait for the session URL")
    ap.add_argument(
        "--model",
        default="claude-opus-4-8[1m]",
        help="Model for the remote session (alias or full name). Default: Opus 4.8 1M context.",
    )
    ap.add_argument(
        "--auto-trust",
        action="store_true",
        help="Pre-approve the target dir's trust + external-includes flags so a "
        "detached session does not stall on the safety dialogs. Only use for dirs you trust.",
    )
    args = ap.parse_args()

    cwd = os.path.abspath(os.path.expanduser(args.cwd))
    if not os.path.isdir(cwd):
        print(f"ERROR: not a directory: {cwd}", file=sys.stderr)
        sys.exit(2)

    name = args.name or (os.path.basename(cwd.rstrip("/")) + "-mobile")
    # shutil.which resolves the real binary on PATH and ignores shell aliases
    # (e.g. a `claude` aliased to `caffeinate -s claude` in the user's profile).
    claude = shutil.which("claude")
    if not claude:
        print("ERROR: `claude` not found in PATH", file=sys.stderr)
        sys.exit(3)

    if args.auto_trust:
        # Declarative pre-approval so the detached session does not stall on the
        # workspace-trust / external-includes dialogs (nobody can click them).
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import ensure_trusted

        ensure_trusted.ensure(cwd)

    safe = re.sub(r"[^A-Za-z0-9_-]", "_", name)
    log = logdir() / f"{safe}.log"
    pidf = logdir() / f"{safe}.pid"
    # Fresh log so we only read URLs from this launch.
    log.write_bytes(b"")

    # --- First fork: front-end (parent) reports the URL; daemon detaches. ---
    if os.fork() > 0:
        deadline = time.time() + args.timeout
        url = None
        while time.time() < deadline:
            try:
                m = URL_RE.search(log.read_bytes())
                if m:
                    url = m.group(0).decode()
                    break
            except FileNotFoundError:
                pass
            time.sleep(0.5)
        if url:
            print(f"URL: {url}")
            print(f"NAME: {name}")
            print(f"CWD: {cwd}")
            print(f"PID_FILE: {pidf}")
            print(f"LOG: {log}")
            sys.exit(0)
        print(f"TIMEOUT: no session URL within {args.timeout}s. Check log: {log}", file=sys.stderr)
        sys.exit(4)

    # --- Child: become session leader, detach from controlling terminal. ---
    os.setsid()
    if os.fork() > 0:
        os._exit(0)  # second fork: daemon can never reacquire a controlling tty

    # --- Grandchild = daemon ---
    os.chdir(cwd)
    master, slave = pty.openpty()
    cpid = os.fork()
    if cpid == 0:
        # claude process: attach the PTY slave as its controlling terminal.
        os.setsid()
        os.dup2(slave, 0)
        os.dup2(slave, 1)
        os.dup2(slave, 2)
        for fd in (master, slave):
            try:
                os.close(fd)
            except OSError:
                pass
        os.execv(claude, [claude, "--model", args.model, "--remote-control", name])
        os._exit(127)

    # daemon: drain the PTY master into the log so the kernel buffer never fills.
    os.close(slave)
    pidf.write_text(str(cpid))
    sink = open(log, "wb", buffering=0)
    try:
        while True:
            try:
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            sink.write(chunk)
    finally:
        sink.close()
        try:
            os.waitpid(cpid, 0)
        except OSError:
            pass
        try:
            pidf.unlink()
        except OSError:
            pass
    os._exit(0)


if __name__ == "__main__":
    main()
