"""Agent hook (Claude Code hooks protocol): `dyetb keep` on every test file the agent writes, and
existing tests and source files protected (SPEC v4 §6 item 4; D-021; H&C §2.2-2.3: "does not
regress" holds only if existing tests and code are untouched).

  dyetb hook pre    PreToolUse on Write|Edit|MultiEdit: a file that existed before the agent
                  started may not be changed. The attempt is denied and counted in
                  .dyetb/protected-attempts.jsonl. Files the agent creates may be edited freely.
  dyetb hook post   PostToolUse on Write|Edit|MultiEdit: when the file is a test file the agent
                  created, run `dyetb keep` on it and give the verdict to the agent. A rejection
                  is returned as feedback (with the breaks it could aim at); it does not delete
                  anything.
  dyetb hook settings   print the hooks block to put in .claude/settings.json

Limit: shell commands are not inspected by the hook. For full protection make existing files
read-only as well (`dyetb protect`, undone with `dyetb protect --undo`), as the dyetb test runner does (D-021).
Both the hook and `dyetb protect` are opt-in and off by default (D-039).
"""
import datetime
import io
import json
import os
import stat
import sys

from .gitdiff import is_test_path

STATE = ".dyetb"
CREATED = os.path.join(STATE, "agent-created.txt")
ATTEMPTS = os.path.join(STATE, "protected-attempts.jsonl")


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _created(root):
    p = os.path.join(root, CREATED)
    if not os.path.exists(p):
        return set()
    with open(p) as fh:
        return {ln.strip() for ln in fh if ln.strip()}


def _rel(root, path):
    return os.path.relpath(os.path.abspath(os.path.join(root, path)), root)


def pre(event, root):
    path = (event.get("tool_input") or {}).get("file_path")
    if not path:
        return 0, None
    rel = _rel(root, path)
    if rel.startswith(STATE + os.sep) or rel.startswith(".."):
        return 0, None
    full = os.path.join(root, rel)
    if not os.path.exists(full):          # a new file: allowed, and remembered as the agent's own
        os.makedirs(os.path.join(root, STATE), exist_ok=True)
        with open(os.path.join(root, CREATED), "a") as fh:
            fh.write(rel + "\n")
        return 0, None
    if rel in _created(root):
        return 0, None
    os.makedirs(os.path.join(root, STATE), exist_ok=True)
    with open(os.path.join(root, ATTEMPTS), "a") as fh:
        fh.write(json.dumps({"at": _now(), "tool": event.get("tool_name"), "file": rel}) + "\n")
    reason = ("dyetb: %s existed before this session. Existing tests and source files are protected: "
              "add a new test file instead (dyetb keeps a new test only if it catches a break no existing test catches)." % rel)
    return 0, {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                      "permissionDecisionReason": reason}}


def post(event, root):
    path = (event.get("tool_input") or {}).get("file_path")
    if not path:
        return 0, None
    rel = _rel(root, path)
    if not (rel.endswith(".py") and is_test_path(rel) and rel in _created(root)):
        return 0, None
    from .keep import run_keep
    buf = io.StringIO()
    jp = os.path.join(root, STATE, "keep", rel.replace(os.sep, "__") + ".json")
    code = run_keep(root, rel, out=buf, json_path=jp)
    text = buf.getvalue()
    try:
        advice_only = json.load(open(jp)).get("reason", "").startswith("adds no new catching power")
    except (OSError, ValueError):
        advice_only = False
    if code == 0 or advice_only:   # "adds no new catching power" is advice, not a block (D-039)
        return 0, {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}
    return 0, {"decision": "block", "reason": text}


def settings():
    return {"hooks": {
        "PreToolUse": [{"matcher": "Write|Edit|MultiEdit", "hooks": [{"type": "command", "command": "dyetb hook pre"}]}],
        "PostToolUse": [{"matcher": "Write|Edit|MultiEdit", "hooks": [{"type": "command", "command": "dyetb hook post", "timeout": 900}]}],
    }}


PROTECT_JOURNAL = os.path.join(STATE, "protect-journal.json")


def protect(root):
    """Make every existing .py file read-only (new files can still be created). Opt-in (D-039).

    Each file's original mode is written to .dyetb/protect-journal.json *before* it is changed, so
    `dyetb protect --undo` can always restore it, even if this command is killed mid-run. If the
    command is interrupted (Ctrl-C, SIGTERM), it restores what it changed before exiting."""
    import signal
    journal_path = os.path.join(root, PROTECT_JOURNAL)
    journal = {}
    if os.path.exists(journal_path):
        with open(journal_path) as fh:
            journal = json.load(fh)
    os.makedirs(os.path.dirname(journal_path), exist_ok=True)

    def save():
        tmp = journal_path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(journal, fh, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, journal_path)

    def interrupted(signum, frame):
        undo(root)
        raise SystemExit(130)

    old = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGINT, signal.SIGTERM)}
    n = 0
    try:
        for dirpath, dirnames, names in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in {"__pycache__", "venv", "node_modules"}]
            for name in names:
                if not name.endswith(".py"):
                    continue
                p = os.path.join(dirpath, name)
                rel = os.path.relpath(p, root)
                mode = stat.S_IMODE(os.stat(p).st_mode)
                if rel not in journal:
                    journal[rel] = mode
                    save()                      # journal first, then change
                os.chmod(p, mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
                n += 1
    finally:
        for sig, h in old.items():
            signal.signal(sig, h)
    return n


def undo(root):
    """Restore every mode recorded by `dyetb protect`, then remove the journal."""
    journal_path = os.path.join(root, PROTECT_JOURNAL)
    if os.path.exists(journal_path + ".tmp"):
        os.remove(journal_path + ".tmp")
    if not os.path.exists(journal_path):
        return 0
    with open(journal_path) as fh:
        journal = json.load(fh)
    n = 0
    for rel, mode in journal.items():
        p = os.path.join(root, rel)
        if os.path.exists(p):
            os.chmod(p, mode)
            n += 1
    os.remove(journal_path)
    return n


def main(which, root="."):
    root = os.path.abspath(root)
    if which == "settings":
        print(json.dumps(settings(), indent=2))
        return 0
    event = json.load(sys.stdin)
    root = os.path.abspath(event.get("cwd") or root)
    code, obj = (pre if which == "pre" else post)(event, root)
    if obj is not None:
        print(json.dumps(obj))
    return code
