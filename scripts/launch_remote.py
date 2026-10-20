#!/usr/bin/env python3
"""Launch a detached Claude Code Remote Control session in a given project
directory, capture its claude.ai/code session URL, and keep the process alive
after the launching shell (or Claude Code Bash tool) exits.

Remote Control runs locally on your machine, so the spawned `claude` process
must stay alive for the phone/browser to keep controlling it. This launcher
double-forks + setsid so the daemon survives the launcher exiting, gives
`claude` a real PTY (it refuses to run without a TTY), and pumps the PTY output
to a log file so the buffer never blocks.

A detached session has nobody to answer `claude`'s one-time startup dialogs, so
two mechanisms keep it from stalling to timeout:

- `--auto-trust` declaratively pre-approves the workspace-trust and
  external-includes flags for the directory (see ensure_trusted.py).
- the daemon watches the PTY for *whitelisted* startup dialogs and answers only
  those, with a key that decides nothing on the owner's behalf (currently: Enter
  to acknowledge the settings-validation warning).
- `--no-chrome` is passed by default, which prevents the Claude-in-Chrome consent
  panels from ever appearing rather than answering them. Everything not covered
  by those three is left blocking and surfaces in the failure diagnostics.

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
import fcntl
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

URL_RE = re.compile(rb"https://claude\.ai/code/(?:session_|cse_)[A-Za-z0-9_-]+")

# Startup states that will never produce a URL. Matched against whitespace-
# squashed text so terminal wrapping cannot hide them; hitting one aborts the
# wait immediately instead of burning the full timeout on a dead session.
ABORT_SIGNS = (
    "Notloggedin",
    "mustbeloggedintouseRemoteControl",
    "RemoteControlisonlyavailablewith",
    "Failedtoauthenticate",
    "Remotecredentialsfetchfailed",
)

# Escape sequences `claude`'s TUI emits: CSI, OSC, and the short two-char forms.
ANSI_RE = re.compile(
    rb"\x1b\[[0-9;?<>=]*[ -/]*[@-~]"  # CSI (colour, cursor moves, modes)
    rb"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC (window title etc.)
    rb"|\x1b[()][A-Za-z0-9]"  # charset selection
    rb"|\x1b[@-Z\\-_]"  # remaining single-char escapes
)

# Startup dialogs the daemon may answer for itself. `needles` must ALL appear in
# the cleaned PTY text; keep them specific so no other prompt (trust, permission,
# update) can ever match.
# Needles are whitespace-free: the TUI spaces words with cursor-position escapes
# and re-wraps by terminal width, so only a squashed comparison is stable.
#
# An entry must clear two bars: the keypress is non-destructive, and it decides
# nothing on the owner's behalf. Consent dialogs therefore do NOT belong here —
# prevent them instead (that is what --no-chrome does for the Chrome panels).
# Answering one by "declining" is not neutral either: Esc on the Chrome prompt
# persists claudeInChromeDefaultEnabled=false into the owner's global config.
# Note the *error* variant of the settings dialog puts "Fix with Claude" in slot
# 1, so requiring a literal "1.Continue" is what keeps Enter off that path.
SAFE_DIALOGS = (
    (
        "settings-validation-warning",
        ("SettingsWarning", "1.Continue", "Entertoconfirm"),
        b"\r",  # acknowledge that invalid settings entries were skipped
    ),
)
MAX_DISMISS = 3  # hard cap so a redraw loop can never turn into a keypress storm
DISMISS_COOLDOWN = 1.0  # seconds between keypresses
DISMISS_SETTLE = 0.6  # let the TUI finish mounting before typing into it

# Only a literal `mcp__<server>__*` may carry a glob in the tool position of an
# allow rule; everything else needs `Tool(pattern)`. A bare `Tool pattern` is
# parsed as one wildcard tool name, gets skipped, and raises the blocking
# Settings Warning dialog.
RULE_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*\(.*\)$|^mcp__[A-Za-z0-9_-]+__",
    re.DOTALL,  # allow rules legitimately embed newlines inside Bash(...) patterns
)


def logdir() -> Path:
    base = Path(os.environ.get("TMPDIR", "/tmp")) / "claude-remote-launcher"
    base.mkdir(parents=True, exist_ok=True)
    return base


def clean(data: bytes) -> str:
    """Strip ANSI so the PTY log is greppable by us and readable by a human.

    Cursor-position escapes are the TUI's way of spacing words, so they become a
    single space rather than being deleted (otherwise "Settings Warning" would
    collapse into "SettingsWarning" and no dialog signature would ever match).
    """
    txt = ANSI_RE.sub(b" ", data).decode("utf-8", "replace")
    lines = (re.sub(r"[ \t]+", " ", ln).strip() for ln in txt.replace("\r", "\n").split("\n"))
    return "\n".join(ln for ln in lines if ln)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def malformed_allow_rules() -> list[tuple[str, str]]:
    """Find `permissions.allow` entries that will trip the Settings Warning.

    Read-only: we report them (with the corrected form) so the cause is visible,
    but never edit the user's settings files.
    """
    found = []
    for cfg in (
        Path.home() / ".claude/settings.json",
        Path.home() / ".claude/settings.local.json",
        Path(".claude/settings.json"),
        Path(".claude/settings.local.json"),
    ):
        try:
            rules = json.loads(cfg.read_text()).get("permissions", {}).get("allow", [])
        except (OSError, ValueError, AttributeError):
            continue
        for rule in rules:
            if isinstance(rule, str) and not RULE_RE.match(rule) and " " in rule:
                tool, _, pattern = rule.partition(" ")
                found.append((str(cfg), f"{rule!r} -> should be {tool}({pattern})"))
    return found


def daemon_env() -> dict:
    """Environment for the daemon: whitelist only, never the caller's.

    Remote Control refuses to run for a process that inherits an API key, an
    OAuth token, a scoped-token env, a non-default `ANTHROPIC_BASE_URL`, or the
    telemetry-disable vars — and a Claude Code session sets several of those for
    its children. Inheriting them is how a perfectly good login still ends up as
    "Not logged in" inside the daemon, so the daemon starts from a clean slate.
    """
    keep = ("HOME", "USER", "LOGNAME", "SHELL", "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TZ")
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["TERM"] = "xterm-256color"
    return env


def auth_status(claude: str) -> tuple[bool, str]:
    """Ask `claude auth status` whether a standalone process can log in.

    Remote Control needs a live claude.ai login and a detached daemon cannot run
    the browser OAuth flow, so this has to be caught *before* we spawn anything —
    otherwise the daemon starts, sits at "Not logged in", and we only find out at
    timeout. Uses the daemon's own environment so the answer matches what the
    daemon will actually see. Reads no credential store and handles no token.

    Note the Claude desktop app refreshes its token host-side without writing the
    fresh one back, so a session that works in the app can still report a logged
    out CLI here. That is not a false alarm — the daemon really cannot use it.
    """
    try:
        r = subprocess.run(
            [claude, "auth", "status"],
            env=daemon_env(),
            capture_output=True,
            text=True,
            timeout=30,
        )
        info = json.loads(r.stdout)
    except Exception:  # old CLI without `auth status`, timeout, non-JSON output
        return True, "could not verify (assuming ok)"
    if info.get("loggedIn"):
        return True, f"logged in via {info.get('authMethod', '?')}"
    return False, f"loggedIn=false, authMethod={info.get('authMethod', '?')}"


def diagnose(text: str) -> list[str]:
    """Map what the PTY actually showed onto the likely fix."""
    hints = []
    if "Settings Warning" in text and "auto-dismissed dialog" not in text:
        hints.append(
            "A settings-validation dialog blocked startup. Keep auto-dismiss on "
            "(default) or fix the invalid permission rules listed above."
        )
    if "trust" in text.lower() and "folder" in text.lower():
        hints.append("Workspace-trust dialog is blocking. Re-run with --auto-trust.")
    if "external" in text.lower() and "include" in text.lower():
        hints.append("CLAUDE.md external-includes dialog is blocking. Re-run with --auto-trust.")
    low = text.lower()
    if "not logged in" in low or "/login" in text or "failed to authenticate" in low:
        hints.append(
            "The spawned `claude` is not signed in. Remote Control needs a live claude.ai "
            "login and a detached daemon cannot run the browser OAuth flow — run `claude` "
            "in a real Terminal, `/login` once, then relaunch."
        )
    if "invalid model" in low or "model is not supported" in low or "unknown model" in low:
        hints.append("The --model value was rejected. Try --model opus (or another alias).")
    if "remote control is not" in low or "remote control requires" in low:
        hints.append("Remote Control itself refused to start — check `claude --version` >= 2.1.51.")
    return hints


def wait_for_url(log: Path, pidf: Path, timeout: int) -> tuple[str | None, str]:
    """Poll the log for the session URL; give up early if it can never appear.

    Returns (url, reason) with reason in {"ok", "blocked", "died", "timeout"} so
    the caller can report what actually happened instead of blaming the clock.
    """
    deadline = time.time() + timeout
    pid_seen = False
    while time.time() < deadline:
        try:
            raw = log.read_bytes()
            m = URL_RE.search(raw)
            if m:
                return m.group(0).decode(), "ok"
            squashed = "".join(clean(raw).split())
            if any(sign in squashed for sign in ABORT_SIGNS):
                return None, "blocked"  # a state no amount of waiting will fix
        except FileNotFoundError:
            pass
        if pidf.exists():
            pid_seen = True
            try:
                if not alive(int(pidf.read_text().strip())):
                    return None, "died"  # claude exited without printing a URL
            except (ValueError, OSError):
                pass
        elif pid_seen:
            return None, "died"  # daemon cleaned up its pid file = process gone
        time.sleep(0.5)
    return None, "timeout"


def pump(master: int, log: Path, auto_dismiss: bool) -> None:
    """Drain the PTY into the log, answering whitelisted dialogs on the way.

    Draining is not optional: an unread PTY fills its kernel buffer and blocks
    `claude`. Once the URL is out the log has served its purpose, so the sink
    switches to /dev/null — a long-lived TUI redraws forever and would otherwise
    grow the log without bound.
    """
    sink = open(log, "wb", buffering=0)
    recent = b""
    dismissed: set[str] = set()
    sends = 0
    last_send = 0.0
    try:
        while True:
            # Poll rather than block: a dialog that finishes drawing during the
            # cooldown then goes silent produces no further output, so a blocking
            # read would never re-evaluate and the daemon would hang there.
            ready, _, _ = select.select([master], [], [], 0.5)
            chunk = b""
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                sink.write(chunk)
            if not auto_dismiss or sends >= MAX_DISMISS:
                continue
            recent = (recent + chunk)[-16384:]
            if URL_RE.search(recent):
                # Session is up: never type into a live session, and stop logging.
                auto_dismiss = False
                sink.close()
                sink = open(os.devnull, "wb", buffering=0)
                continue
            if time.time() - last_send < DISMISS_COOLDOWN:
                continue
            squashed = "".join(clean(recent).split())
            for label, needles, key in SAFE_DIALOGS:
                if label in dismissed or not all(n in squashed for n in needles):
                    continue
                time.sleep(DISMISS_SETTLE)  # let the TUI finish mounting
                os.write(master, key)
                sink.write(f"\n[launcher] auto-dismissed dialog: {label}\n".encode())
                dismissed.add(label)
                sends += 1
                last_send = time.time()
                recent = b""
                break
    finally:
        sink.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="Spawn a detached Claude Code Remote Control session.")
    ap.add_argument("cwd", help="Project directory to start the session in")
    ap.add_argument("name", nargs="?", default=None, help="Session title (default: <dir>-mobile)")
    ap.add_argument("--timeout", type=int, default=45, help="Seconds to wait for the session URL")
    ap.add_argument(
        "--model",
        default="claude-opus-5-5",
        help="Model for the remote session (alias or full name). Default: Opus 5.5.",
    )
    ap.add_argument(
        "--effort",
        default="medium",
        help="Effort level for the remote session (passed to claude --effort). Default: medium.",
    )
    ap.add_argument(
        "--auto-trust",
        action="store_true",
        help="Pre-approve the target dir's trust + external-includes flags so a "
        "detached session does not stall on the safety dialogs. Only use for dirs you trust.",
    )
    ap.add_argument(
        "--allow-chrome",
        action="store_true",
        help="Let the remote session use the Chrome integration. Off by default: it "
        "raises startup consent panels a detached session cannot answer.",
    )
    ap.add_argument(
        "--no-auto-dismiss",
        dest="auto_dismiss",
        action="store_false",
        help="Do not answer the whitelisted settings-validation dialog (see SAFE_DIALOGS).",
    )
    ap.add_argument("--log-tail", type=int, default=20, help="Cleaned log lines to show on failure")
    ap.add_argument(
        "--skip-auth-check",
        action="store_true",
        help="Spawn even if the local claude.ai credential looks expired (see auth_status).",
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

    for cfg, detail in malformed_allow_rules():
        print(f"WARN: {cfg}: invalid allow rule {detail}", file=sys.stderr)

    ok, detail = auth_status(claude)
    if not ok and not args.skip_auth_check:
        print(f"ERROR: `claude auth status` says not signed in ({detail}).", file=sys.stderr)
        print(
            "Remote Control needs a live claude.ai login, and a detached daemon cannot run "
            "the browser OAuth flow. Fix it once, then relaunch:\n"
            "    1. open a real Terminal window\n"
            "    2. run `claude` and then `/login`\n"
            "    3. re-run this launcher\n"
            "(Running inside the Claude desktop app is not enough — it refreshes its token "
            "host-side and standalone processes cannot reuse it.)\n"
            "Override with --skip-auth-check if you believe this is wrong.",
            file=sys.stderr,
        )
        sys.exit(5)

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
        url, reason = wait_for_url(log, pidf, args.timeout)
        if url:
            print(f"URL: {url}")
            print(f"NAME: {name}")
            print(f"CWD: {cwd}")
            print(f"PID_FILE: {pidf}")
            print(f"LOG: {log}")
            sys.exit(0)
        text = clean(log.read_bytes()) if log.exists() else ""
        tail = text.splitlines()[-args.log_tail :]
        why = {
            "blocked": "the session started but reported a state that can never yield a URL",
            "died": "the `claude` process exited before printing a URL",
            "timeout": f"no session URL within {args.timeout}s",
        }[reason]
        print(f"FAILED: {why}.", file=sys.stderr)
        # A daemon that never produced a URL is a stuck TUI nobody can reach.
        # Reap it here, or every failed attempt leaves one running forever.
        try:
            stuck = int(pidf.read_text().strip())
            if alive(stuck):
                os.kill(stuck, signal.SIGTERM)
                print(f"(stopped the stuck daemon, pid {stuck})", file=sys.stderr)
        except (OSError, ValueError):
            pass
        print(f"--- last {len(tail)} log lines ({log}) ---", file=sys.stderr)
        for ln in tail:
            print(f"  {ln}", file=sys.stderr)
        for hint in diagnose(text):
            print(f"HINT: {hint}", file=sys.stderr)
        sys.exit(4)

    # --- Child: become session leader, detach from controlling terminal. ---
    os.setsid()
    if os.fork() > 0:
        os._exit(0)  # second fork: daemon can never reacquire a controlling tty

    # --- Grandchild = daemon ---
    os.chdir(cwd)
    # Drop the caller's stdio. Without this the daemon keeps the launching shell's
    # stdout open for its whole life, so any caller that pipes us (`| tee`, `| grep`,
    # a tool that captures output) never sees EOF and hangs long past --timeout.
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)
    if devnull > 2:
        os.close(devnull)
    master, slave = pty.openpty()
    # A default 0x0 / 80-col PTY makes the TUI wrap or ellipsize the session URL,
    # which then no longer matches URL_RE. Give it a wide window instead.
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 200, 0, 0))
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
        argv = [claude, "--model", args.model, "--effort", args.effort, "--remote-control", name]
        if not args.allow_chrome:
            # Keep the daemon out of the owner's Chrome. Two reasons: an unattended
            # phone-driven session has no business driving their real browser, and
            # the Chrome integration raises consent panels at startup that nobody
            # can answer — answering them for the owner is not ours to do, and
            # declining rewrites their global claudeInChromeDefaultEnabled.
            argv.append("--no-chrome")
        os.execve(claude, argv, daemon_env())
        os._exit(127)

    # daemon: drain the PTY master into the log so the kernel buffer never fills.
    os.close(slave)
    pidf.write_text(str(cpid))
    try:
        pump(master, log, args.auto_dismiss)
    finally:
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
