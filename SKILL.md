---
name: claude-remote-launcher
description: 'claude-remote-launcher: spawn a phone-attachable Claude Code Remote Control session in any recent project dir from inside a running session — detached daemon, returns the claude.ai/code URL to open/scan on your phone. Trigger: /remote-launch, /rc-launch, "開一個手機能接手的 session", "遠端開一個 claude code", "列最近專案遠端開", "spawn a remote control session", "start a session I can pick up on my phone".'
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
- The login must be live for a **standalone `claude` process**, not just for the
  session you are typing in. Running inside the Claude **desktop app** is not
  enough: the app refreshes its OAuth token host-side and does not write the
  fresh one back, so a detached daemon spawned from an app session can sit at
  *"Not logged in"* forever. Check with:

  ```bash
  claude auth status
  ```

  `{"loggedIn": false}` means this launcher cannot work yet — open a real Terminal,
  run `claude`, `/login` once. `launch_remote.py` runs this check itself before
  spawning anything and exits 5 with that instruction rather than stalling.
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
- Starts on **Opus 5.5, effort medium** by default (owner preference, 2026-10-07).
  Override with `--model <alias-or-name>` (e.g. `--model sonnet`; quote values
  with brackets such as `claude-opus-5[1m]`) and `--effort <level>`.
- `--auto-trust` pre-approves the dir's safety flags first (see below). Needed
  for any dir not already opened+approved — a detached session has nobody to
  click the confirmation dialogs, so without this it silently stalls to timeout.
- On failure it prints the **ANSI-stripped tail of the PTY log** plus targeted
  hints, so you see the actual blocker instead of `check log:` pointing at a file
  full of escape sequences. `--log-tail N` changes how many lines. It also stops
  the stuck daemon so a failed launch leaves nothing running.
- Known dead-end states (`Not logged in`, auth failure, Remote-Control refusal)
  abort the wait in ~2s instead of burning the whole timeout.
- The daemon is exec'd with a **whitelisted environment** (`HOME`/`USER`/`PATH`/
  `TERM`/locale/`TMPDIR` only). Remote Control refuses to run for a process
  carrying an API key, an OAuth token, a scoped-token env or a redirected
  `ANTHROPIC_BASE_URL` — and the session you launch from sets several of those
  for its children, so inheriting them breaks an otherwise fine login.

#### The three blocking dialogs

`claude` can show three one-time dialogs at startup, none of which a detached
session can answer:

| Dialog | When | Handled by |
|---|---|---|
| **workspace trust** — "Is this a project you trust?" | first time a dir is opened | `--auto-trust` |
| **external-includes** | that dir's `CLAUDE.md` uses `@import` | `--auto-trust` |
| **Settings Warning** — "N values were skipped… 1. Continue" | any settings file has an invalid entry (e.g. an allow rule written `Read /path/**` instead of `Read(/path/**)`) | auto-dismiss (Enter), **on by default** |
| **Claude in Chrome** — extension-detected consent, then an info panel | the Chrome integration is enabled | prevented by `--no-chrome`, **passed by default** |

The Chrome panels are *prevented*, not answered. Answering either one writes
`claudeInChromeDefaultEnabled` into `~/.claude.json`, so a daemon that "just
declines" silently flips browser tools off for **all** future sessions including
your own desktop ones — a global consent decision no unattended process should
make. `--no-chrome` sidesteps both panels and leaves your config alone. An
unattended phone-driven session also has no business driving your real browser.

`--allow-chrome` opts back in, and then the panels *will* block the launch (they
show up in the diagnostics) because answering them is yours to do, not the
daemon's.

`--auto-trust` (or `scripts/ensure_trusted.py <dir>` beforehand) declaratively
sets `hasTrustDialogAccepted` and `hasClaudeMdExternalIncludesApproved` to `True`
for that dir in `~/.claude.json` — the equivalent of you clicking "trust". It is
**off by default** and should only be used for directories you actually trust
(which is the case here: the user picks from their own recent-projects list).

The settings warning can't be pre-approved declaratively, so the daemon watches
the PTY and presses Enter for it — but **only** for dialogs on an explicit
whitelist (`SAFE_DIALOGS` in `launch_remote.py`) whose default action is
non-destructive, capped at 3 keypresses, and never after the session URL appears.
Any other prompt is deliberately left blocking so it shows up in the diagnostics
rather than being blind-answered. `--no-auto-dismiss` turns it off.

The launcher also prints a `WARN:` line naming any malformed allow rule it finds
(with the corrected `Tool(pattern)` form) so the underlying settings bug is
visible — it never edits your settings files.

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

## Troubleshooting

Exit codes from `launch_remote.py`:

| Code | Meaning | Fix |
|---|---|---|
| 2 | target is not a directory | check the path |
| 3 | `claude` not on `PATH` | install / fix PATH |
| 4 | no URL: blocked / died / timed out (the message says which) | read the printed log tail + `HINT:` lines |
| 5 | `claude auth status` reports not signed in | Terminal → `claude` → `/login`, then relaunch (`--skip-auth-check` overrides) |

If you get code 4, the printed tail is the ground truth — do not guess. Both
failures seen in the wild were invisible before the tail existed: a Settings
Warning dialog nobody could click, and a `Not logged in` statusline.

Unverified alternative worth trying if `--remote-control` keeps misbehaving:
`claude remote-control --name <name>` (the **subcommand**, not the flag) is the
server-mode entry point. It *exits with an error* when the login is ineligible,
where the flag form starts an interactive session anyway and only shows a failure
notice later — i.e. exactly the hang this skill had to work around. It was not
adopted because its URL/session semantics could not be tested while logged out.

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
  a `claude` aliased to `caffeinate -s claude`. Note this can differ from the
  binary running *your* session: the desktop app uses its own bundled copy at
  `$CLAUDE_CODE_EXECPATH`, so `claude --version` on `PATH` may be older.
- The daemon's PTY is sized 200x50 on purpose. At the default width the TUI wraps
  or ellipsizes the session URL and the URL regex stops matching it. Dialog
  signatures are matched with all whitespace removed for the same reason — the TUI
  spaces words with cursor escapes and re-wraps by width.
- The URL matcher accepts both `session_…` and `cse_…` ids; the compat shim that
  rewrites one into the other is behind a flag that may be off.
- The daemon redirects its own stdio to /dev/null. Without that it holds the
  caller's stdout open for its whole life, so `launch_remote.py … | tee` hangs
  long past `--timeout`. After the URL is captured the log sink also switches to
  /dev/null, since a long-lived TUI redraws forever.
- The launcher waits on the log *and* the daemon's pid file, so if `claude` dies
  early it reports in seconds rather than burning the whole timeout.
