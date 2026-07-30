# claude-remote-launcher

A [Claude Code](https://claude.com/claude-code) **Skill** that spawns a
**phone-attachable Remote Control session** in any of your recent project
directories — launched from *inside* an already-running Claude Code session.

Built for the case where you're away from your desk, only have your phone, and
the desktop Claude Code is alive but you can't reach its terminal to type
`claude remote-control` yourself. Ask the running session to open a new one,
get a `claude.ai/code` URL back, and take it over on your phone.

It is a thin wrapper around the official
[Remote Control](https://code.claude.com/docs/en/remote-control) feature — it
does **not** reimplement any remote protocol. Claude keeps running locally on
your machine; the phone/browser is just a window into it.

## Why

The official feature already lets your phone take over a *running* session, and
[Dispatch](https://code.claude.com/docs/en/desktop#sessions-from-dispatch) lets
the mobile app spawn a Desktop session. What neither does:

- start a brand-new **CLI** Remote Control session from a session you're already
  in, and
- let you **pick which recent project** to open it in.

That's the ~5% gap this skill fills.

## What it does

1. **Lists your most recently active project directories** — read from the real
   `cwd` recorded in `~/.claude/projects/*/` transcripts (not by decoding folder
   names, which mangle dashes, e.g. `study-rpg` → `study/rpg`).
2. **Spawns a detached `claude --remote-control` daemon** in the one you pick —
   double-fork + `setsid` + a real PTY, so it survives the launching session
   exiting and `claude` gets the TTY it requires.
3. **Returns the `claude.ai/code` session URL** to open or scan on your phone,
   and tracks a pid file so you can stop it later.

## Requirements

- Claude Code **v2.1.51+** (`claude --version`)
- Signed in with a **claude.ai** account (`/login`) on a **Pro / Max / Team /
  Enterprise** plan. Remote Control does **not** support API keys.
- That login must be live for a **standalone** `claude` process — verify with
  `claude auth status` (expects `"loggedIn": true`). Being signed in inside the
  Claude desktop app is *not* sufficient: the app refreshes its OAuth token
  host-side without writing the fresh one back, so a detached daemon can find a
  stale credential and sit at "Not logged in" forever. The launcher runs this
  check itself and exits 5 with instructions rather than stalling.
- The target directory has accepted the workspace-trust dialog once.
- Python 3.9+ (standard library only — no dependencies).
- macOS or Linux.

## Startup dialogs (`--auto-trust`, auto-dismiss)

`claude` can show three one-time confirmation dialogs at startup, and a
*detached* session has nobody to click any of them, so it stalls until timeout:
**workspace trust** ("Is this a project you trust?"), an **external-includes**
approval if that dir's `CLAUDE.md` uses `@import`, and a **Settings Warning** if
any settings file holds an invalid entry (e.g. an allow rule written
`Read /path/**` instead of `Read(/path/**)`).

The first two are pre-approved by `--auto-trust` (below). The settings warning
cannot be pre-approved declaratively, so the daemon watches the PTY and presses
Enter for it — but only for dialogs on an explicit whitelist whose keypress
decides nothing on your behalf, capped at 3 keypresses, and never once the
session is live. Any other prompt is left blocking on purpose so it surfaces in
the diagnostics instead of being blind-answered. Disable with `--no-auto-dismiss`.

The Chrome integration raises its own consent panels, which are **prevented**
rather than answered: the daemon is started with `--no-chrome`. Answering those
panels either way persists `claudeInChromeDefaultEnabled` to `~/.claude.json`, so
a daemon that "just declines" would silently flip browser tools off for every
future session on the machine. `--allow-chrome` opts back in and accepts that the
panels will then block the launch.

`--auto-trust` (or running `scripts/ensure_trusted.py <dir>` beforehand)
declaratively sets `hasTrustDialogAccepted` and
`hasClaudeMdExternalIncludesApproved` to `True` for that directory in
`~/.claude.json` — the equivalent of clicking "trust". It is **off by default**
and only touches those two booleans (atomic write, everything else preserved).
Use it only for directories you actually trust.

## Install

Clone into your Claude Code skills directory:

```bash
git clone https://github.com/<you>/claude-remote-launcher \
  ~/.claude/skills/claude-remote-launcher
```

Claude Code discovers it automatically. Trigger it with `/remote-launch` or
phrases like *"open a session I can pick up on my phone"*.

## Manual use (without the skill layer)

The scripts work standalone too:

```bash
# List recent project dirs
python3 scripts/list_recent_projects.py --limit 10

# Open a phone-attachable session in one of them
python3 scripts/launch_remote.py ~/code/my-project "my-project-mobile" --auto-trust
#   -> URL: https://claude.ai/code/session_XXXX

# List / stop running launcher sessions
python3 scripts/stop_remote.py
python3 scripts/stop_remote.py my-project-mobile
python3 scripts/stop_remote.py --all
```

## Connecting from your phone

- **Claude app**: open the URL, or go to the **Code** tab and find the session
  by name (computer icon + green dot when online).
- **Browser**: open the URL on any device.
- **Back at the desktop**: `claude --resume` lists the session locally so you
  can take it over from the terminal too.

## Limits

- **The local process must stay alive.** If the machine sleeps with no network,
  or goes offline for >~10 minutes, Remote Control times out and the daemon
  exits — relaunch for a new session.
- **One remote session per `claude` process** (each launch = its own daemon).
- **Local-only commands** (`/resume`, `/mcp`, `/plugin`) work only from the
  desktop terminal, not the phone/web window.

## How it stays alive

`claude` refuses to run without a TTY and Remote Control needs the process to
persist. `launch_remote.py` therefore:

1. forks twice and calls `setsid` so the daemon detaches from the launching
   shell and can never reacquire a controlling terminal;
2. gives `claude` a PTY via `pty.openpty()`;
3. drains the PTY master into a log file so the kernel buffer never blocks, and
   reads the session URL back out of that log.

## License

MIT — see [LICENSE](LICENSE).

## Disclaimer

Not affiliated with Anthropic. "Claude" and "Claude Code" are trademarks of
Anthropic. This is an independent helper around a documented, official feature.
