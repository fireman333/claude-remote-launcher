#!/usr/bin/env python3
"""Pre-approve a directory's Claude Code safety flags so a *detached* Remote
Control session does not block on the interactive dialogs (no human can press
the buttons in a backgrounded session).

It sets exactly two booleans to True in ~/.claude.json for the given directory:

    hasTrustDialogAccepted              (workspace-trust dialog)
    hasClaudeMdExternalIncludesApproved (CLAUDE.md `@import` external-includes dialog)

This is a declarative equivalent of the user clicking "Yes, I trust this folder"
— meaningful only for directories the user already chose to open. It never
removes or changes any other field, and writes atomically (temp + os.replace).

Usable as a CLI (`ensure_trusted.py <dir>`) or imported (`ensure(dir)`).
"""
import json
import os
import sys
import tempfile

FLAGS = ("hasTrustDialogAccepted", "hasClaudeMdExternalIncludesApproved")


def ensure(target_dir: str) -> dict:
    """Set both safety flags True for target_dir in ~/.claude.json.

    Returns the `before` values. Idempotent — a no-op write is skipped.
    """
    target = os.path.abspath(os.path.expanduser(target_dir))
    cfg = os.path.expanduser("~/.claude.json")

    with open(cfg, "r") as f:
        data = json.load(f)

    entry = data.setdefault("projects", {}).setdefault(target, {})
    before = {k: entry.get(k) for k in FLAGS}
    if all(before[k] is True for k in FLAGS):
        return before

    for k in FLAGS:
        entry[k] = True

    # Atomic write so a concurrent Claude Code process never sees a half file.
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(cfg), prefix=".claude.json.tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, cfg)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return before


def main() -> None:
    if len(sys.argv) < 2:
        print("usage: ensure_trusted.py <dir>", file=sys.stderr)
        sys.exit(2)
    target = os.path.abspath(os.path.expanduser(sys.argv[1]))
    before = ensure(target)
    if all(before[k] is True for k in FLAGS):
        print(f"already approved: {target}")
    else:
        print(f"pre-approved: {target}")
        print(f"  before: {before}")
        print("  after:  {'hasTrustDialogAccepted': True, 'hasClaudeMdExternalIncludesApproved': True}")


if __name__ == "__main__":
    main()
