---
name: claude-remote-launcher
description: Spawn a phone-attachable Claude Code Remote Control session in any recent project directory, straight from a running Claude Code session — without going back to a desktop terminal. Lists your most recently active project folders (read from real `cwd` in transcripts, not mangled folder names), lets you pick one, starts a detached `claude --remote-control` daemon there, and returns the claude.ai/code session URL you can open or scan on your phone. Use when you're away from your desk (on a phone / tablet / remote) and want to open a NEW local Claude Code session you can take over from the Claude mobile app or claude.ai/code. Triggers — `/remote-launch`, `/rc-launch`, "開一個手機能接手的 session", "遠端開一個 claude code", "列最近專案遠端開", "spawn a remote control session", "start a session I can pick up on my phone".
---

# Claude Code Remote Launcher

Open a **new local Claude Code session that you can take over from your phone**,
launched from inside an already-running session. Built for the case where you're
remote, only have your phone, and the desktop Claude Code is alive but you can't
reach its terminal to type `claude remote-control` yourself.

It wraps the official [Remote Control](https://code.claude.com/docs/en/remote-control)
feature — it does **not** reimplement any remote protocol. Claude keeps running
locally on your machine; the phone/browser is just a window into it.

## Requirements

- Claude Code **v2.1.51+** (`claude --version`)
- Signed in with a **claude.ai** account via `/login` (Pro/Max/Team/Enterprise).
  **API keys are not supported** by Remote Control.
- `claude` must have accepted the workspace-trust dialog for the target dir at
  least once.

## Workflow

### 1. Preflight (once per session)

```bash
claude --version          # must be >= 2.1.51
```

If the user is on an API key (not claude.ai OAuth), stop and tell them Remote
Control needs a claude.ai login — it will fail otherwise.

### 2. List recent project directories

```bash
python3 scripts/list_recent_projects.py --limit 10
```

Reads `~/.claude/projects/*/` transcripts and prints the real `cwd` of each
recently active project, newest first. Show this list to the user and ask which
one to open remotely (or let them give an explicit path / the current dir).

### 3. Launch a phone-attachable session in the chosen dir

```bash
python3 scripts/launch_remote.py "<chosen-project-dir>" "<optional-session-name>" --auto-trust
```

- Spawns a **detached** `claude --remote-control` daemon in that directory
  (survives this session exiting; double-fork + setsid + PTY).
- Waits up to ~45s and prints `URL: https://claude.ai/code/session_…` plus the
  pid file and log path.
- Starts on **Opus 4.8 (1M context)** by default. Override with
  `--model <alias-or-name>` (e.g. `--model sonnet`); quote the value since the
  default `claude-opus-4-8[1m]` contains shell-glob brackets.
- `--auto-trust` pre-approves the dir's safety flags first (see below). Needed
  for any dir not already opened+approved — a detached session has nobody to
  click the confirmation dialogs, so without this it silently stalls to timeout.

#### Why `--auto-trust`: the two blocking dialogs

The first time `claude` opens a directory it can show two one-time dialogs:

- **workspace trust** — "Is this a project you trust?"
- **external-includes** — appears if that dir's `CLAUDE.md` uses `@import`

A detached session can't click either, so it hangs until timeout. `--auto-trust`
(or running `scripts/ensure_trusted.py <dir>` beforehand) declaratively sets both
`hasTrustDialogAccepted` and `hasClaudeMdExternalIncludesApproved` to `True` for
that dir in `~/.claude.json` — the equivalent of you clicking "trust". It is
**off by default** and should only be used for directories you actually trust
(which is the case here: the user picks from their own recent-projects list).

Relay the `URL` to the user with these connect options:

- **Phone (Claude app)**: open the URL, or open the Claude app → **Code** tab →
  find the session by name (computer icon + green dot when online).
- **Browser**: open the URL on any device.
- **Back at the desktop**: `claude --resume` lists this session locally so you
  can take it over from the terminal too. (The `/resume` picker is local-only.)

If you want a scannable QR on the phone, generate one from the URL (e.g.
`qrencode -t ANSIUTF8 "<url>"` if installed) — the detached daemon has no
foreground terminal, so the official spacebar-QR trick does not apply here.

### 4. Stop / list running sessions

```bash
python3 scripts/stop_remote.py            # list launcher sessions
python3 scripts/stop_remote.py <name>     # stop one
python3 scripts/stop_remote.py --all      # stop all
```

## Limits (tell the user upfront)

- **The local process must stay alive.** If the whole machine sleeps with no
  network, or is offline >~10 min, Remote Control times out and the daemon
  exits — relaunch to get a new session.
- **One remote session per `claude` process.** This launcher spawns one detached
  process per call, so launching multiple projects = multiple daemons (fine).
- **Local-only commands** (`/resume`, `/mcp`, `/plugin`) work only from the
  desktop terminal, not from the phone/web window.

## Notes

- Real `cwd` comes from the transcript's `cwd` field, never from decoding the
  `~/.claude/projects` folder name (folder names turn `study-rpg` into
  `study/rpg`).
- `claude` is resolved with `shutil.which`, which ignores shell aliases such as
  a `claude` aliased to `caffeinate -s claude`.
