"""Agent mode: one task per finding, for a coding agent (or a person) to write the missing test.

`dyetb check --tasks DIR` writes, for each finding, DIR/<id>.md and DIR/<id>.json (the same task,
for a program), and DIR/index.json. `dyetb verify` reads the JSON copy. dyetb calls no model.

A task holds everything `dyetb verify` needs to apply the break again: the file, the span, the
text before and after, and a hash of the file as it was when the task was written. If the file has
changed since, verify refuses: the break could land on different code.
"""
import difflib
import hashlib
import json
import os
import shlex

FORMAT = 1
GOAL = ("Write a test that passes on the current code and fails with this diff applied. "
        "Add a new test, do not edit existing tests or source.")
SCOPED_GOAL = ("Change the tests you wrote for this change, or add one, so that they pass on the current code and one of them "
               "fails with this diff applied. Do not edit the source or tests that were there before.")
DEFAULT_DIR = ".dyetb/tasks"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def offsets(raw, line, col, end_line, end_col):
    """Byte offsets in `raw` of an ast span (1-based lines, UTF-8 byte columns)."""
    starts = [0]
    for ln in raw.split(b"\n")[:-1]:
        starts.append(starts[-1] + len(ln) + 1)
    return starts[line - 1] + col, starts[end_line - 1] + end_col


def apply(raw, task):
    """The file's bytes with the task's break applied. ValueError if the span no longer holds `before`."""
    b = task["break"]
    a, e = offsets(raw, b["line"], b["col"], b["end_line"], b["end_col"])
    if raw[a:e].decode("utf-8", "replace") != b["before"]:
        raise ValueError("the code at %s:%d is no longer `%s`" % (task["file"], b["line"], b["before"]))
    return raw[:a] + b["after"].encode("utf-8") + raw[e:]


def diff(rel, raw, broken):
    return "".join(difflib.unified_diff(raw.decode("utf-8", "replace").splitlines(True),
                                        broken.decode("utf-8", "replace").splitlines(True),
                                        "a/" + rel, "b/" + rel, n=3))


def suggested_test(finding, passed):
    """A new test file next to the first test that ran the line (its folder), named after the finding."""
    d = os.path.dirname(passed[0].split("::", 1)[0]) if passed else "tests"
    return (d + "/" if d else "") + "test_dyetb_%s.py" % finding["id"]


def verify_command(fid, test, tasks_dir, path_arg):
    cmd = ["dyetb", "verify", fid, test]
    if tasks_dir != DEFAULT_DIR:
        cmd += ["--tasks", tasks_dir]
    if path_arg not in ("", "."):
        cmd += ["--path", path_arg]
    return " ".join(shlex.quote(c) for c in cmd)


def mark_command(fid, path_arg):
    cmd = ["dyetb", "mark", fid, "not-useful", "--reason", "..."]
    if path_arg not in ("", "."):
        cmd += ["--path", path_arg]
    return " ".join(shlex.quote(c) if c != "..." else '"..."' for c in cmd)


def build(finding, root, tasks_dir=DEFAULT_DIR, path_arg=".", base=None):
    """The task for one finding (a dict; see FORMAT)."""
    rel = finding["file"]
    with open(os.path.join(root, rel), "rb") as fh:
        raw = fh.read()
    brk = {k: finding[k] for k in ("line", "col", "end_line", "end_col", "before", "after", "operator")}
    task = {"format": FORMAT, "id": finding["id"], "file": rel, "line": finding["line"], "func": finding.get("func", ""),
            "description": finding.get("description", ""), "status": finding.get("status"), "break": brk,
            "file_sha256": sha(raw), "base": base}
    broken = apply(raw, task)
    passed = sorted(t for t, o in (finding.get("results") or {}).items() if o == "passed")
    task["diff"] = diff(rel, raw, broken)
    task["tests_that_ran_and_passed"] = passed[:3]
    task["tests_that_ran_and_passed_total"] = len(passed)
    task["not_certain"] = finding.get("checked_against") or None      # why the verdict rests on part of the tests
    task["goal"] = GOAL
    task["suggested_test_file"] = suggested_test(finding, passed)
    if finding.get("scoped"):       # dyetb check --tests: only the named files were run
        from .scoped import others_text
        task.update({"scoped": True, "goal": SCOPED_GOAL, "suggested_test_file": finding["test_file"], "label": finding["label"],
                     "other_tests": finding["other_tests"], "other_tests_text": others_text(finding["other_tests"])})
    task["verify"] = verify_command(finding["id"], task["suggested_test_file"], tasks_dir, path_arg)
    task["mark"] = mark_command(finding["id"], path_arg)
    task["tasks_dir"] = tasks_dir
    return task


def markdown(task, setup=None):
    """The task as text an agent can be handed. setup: an extra first step (the PR comment's
    "write the task files first"), or None."""
    scoped, unsure = task.get("scoped"), task.get("not_certain")
    who = (task["label"] if scoped else "NOT CERTAIN, only part of the tests was tried: none of those noticed" if unsure else "no test noticed")
    notes = ["- " + task["other_tests_text"]] if task.get("other_tests_text") else []
    if unsure:
        notes += ["- **Not certain:** %s." % unsure, "- An existing test that was not tried may already notice this break. Look for one before writing a new test."]
    L = ["# dyetb task %s: %s a break at %s:%d" % (task["id"], who, task["file"], task["line"]), "",
         "- Finding: `%s`" % task["id"],
         "- File: `%s`, line %d%s" % (task["file"], task["line"], ", in `%s()`" % task["func"] if task.get("func") else ""),
         "- Break: %s%s" % (task["description"], " (unstable: only some runs noticed it)" if task.get("status") == "unstable" else ""),
         *notes, "", "## The break", "", "```diff", task["diff"].rstrip("\n"), "```", "",
         "## Tests that ran this line and still passed", ""]
    ts = task["tests_that_ran_and_passed"]
    L += ["- `%s`" % t for t in ts] or ["- (none passed)"]
    more = task.get("tests_that_ran_and_passed_total", len(ts)) - len(ts)
    if more > 0:
        L.append("- and %d more" % more)
    if scoped:
        L += ["", "Only the tests for this change were run; dyetb did not check the rest of the suite."]
    L += ["", "## Goal", "", task["goal"], "",
          ("The test belongs in `%s` (for another file, change the path in the command below)." if scoped else
           "Put the new test in `%s` (or another new file; then change the path in the command below).")
          % task["suggested_test_file"], "", "## Verify", ""]
    if setup:
        L += [setup, ""]
    L += ["```", task["verify"], "```", "",
          "It runs the test twice on the current code and twice with the break applied, in a private copy.",
          "Exit 0 and \"verified\" means done. Otherwise it says which half failed.", "",
          "## If no test can tell the two versions apart", "",
          "If no test can tell the current code from the code with this diff applied (the change makes no "
          "difference any caller can see), do not write a test. Mark the finding instead, with the reason in one sentence:",
          "", "```", task.get("mark") or mark_command(task["id"], "."), "```"]
    return "\n".join(L) + "\n"


def write(tasks_dir, tasks, marked=()):
    """Write DIR/<id>.md, DIR/<id>.json and DIR/index.json. Task files from an earlier run that
    index.json listed and this run does not have are removed, except those of findings marked not
    useful (`marked`: check hides them), which stay so that `verify --all` can count them; they are
    listed under "marked" in index.json. Nothing else in DIR is touched."""
    os.makedirs(tasks_dir, exist_ok=True)
    idx = os.path.join(tasks_dir, "index.json")
    old = []
    if os.path.exists(idx):
        try:
            with open(idx) as fh:
                old = json.load(fh).get("tasks", [])
        except (OSError, ValueError):
            old = []
    ids = [t["id"] for t in tasks]
    try:
        with open(idx) as fh:
            old_marked = json.load(fh).get("marked", [])
    except (OSError, ValueError):
        old_marked = []
    kept = sorted(f for f in set(marked) if f not in ids and os.path.exists(os.path.join(tasks_dir, f + ".json")))
    for fid in list(old) + list(old_marked):
        if fid not in ids and fid not in kept:
            for ext in (".md", ".json"):
                p = os.path.join(tasks_dir, fid + ext)
                if os.path.exists(p):
                    os.unlink(p)
    for t in tasks:
        with open(os.path.join(tasks_dir, t["id"] + ".md"), "w") as fh:
            fh.write(markdown(t))
        with open(os.path.join(tasks_dir, t["id"] + ".json"), "w") as fh:
            json.dump(t, fh, indent=1, sort_keys=True)
    with open(idx, "w") as fh:
        json.dump({"format": FORMAT, "tasks": ids, "marked": kept}, fh, indent=1)


def load(tasks_dir, fid):
    p = os.path.join(tasks_dir, fid + ".json")
    if not os.path.exists(p):
        raise FileNotFoundError("no task %s in %s (run dyetb check --tasks %s first)" % (fid, tasks_dir, tasks_dir))
    with open(p) as fh:
        return json.load(fh)


def all_ids(tasks_dir):
    """Every task in DIR: the findings of the last check, then the tasks of findings since marked not useful."""
    idx = os.path.join(tasks_dir, "index.json")
    if os.path.exists(idx):
        with open(idx) as fh:
            d = json.load(fh)
        ids = list(d.get("tasks", []))
        return ids + [i for i in d.get("marked", []) if i not in ids]
    return sorted(f[:-5] for f in os.listdir(tasks_dir) if f.endswith(".json") and f != "index.json")
