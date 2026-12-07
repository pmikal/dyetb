"""Which lines changed: Google mutates only changed lines (IMPLEMENTATION_NOTES G1)."""
import fnmatch
import os
import re
import subprocess

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
MAIN_NAMES = ("origin/main", "main", "origin/master", "master", "origin/HEAD")
TEST_FILE_PATTERNS = ("test_*.py", "*_test.py", "conftest.py")
TEST_DIR_NAMES = {"tests", "test", "testing"}


def _git(root, *args, check=True):
    p = subprocess.run(["git", "-C", root, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if check and p.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), p.stderr.strip()))
    return p.stdout.strip() if p.returncode == 0 else None


def is_repo(root):
    return _git(root, "rev-parse", "--is-inside-work-tree", check=False) == "true"


def is_test_name(rel):
    """A test file by its name alone (test_*.py, *_test.py, conftest.py), whatever folder it is in."""
    name = rel.replace("\\", "/").split("/")[-1]
    return any(fnmatch.fnmatch(name, p) for p in TEST_FILE_PATTERNS)


def is_test_path(rel):
    parts = rel.replace("\\", "/").split("/")
    name = parts[-1]
    if any(fnmatch.fnmatch(name, p) for p in TEST_FILE_PATTERNS):
        return True
    return any(d in TEST_DIR_NAMES for d in parts[:-1])


def default_base(root):
    """The merge base with the main branch; if HEAD is on it (or there is none), the last commit.
    Returns (ref, how)."""
    head = _git(root, "rev-parse", "HEAD", check=False)
    if head is None:
        return EMPTY_TREE, "no commits: every line counts as changed"
    for name in MAIN_NAMES:
        if _git(root, "rev-parse", "--verify", "--quiet", name, check=False) is None:
            continue
        mb = _git(root, "merge-base", "HEAD", name, check=False)
        if mb and mb != head:
            return mb, "merge base with %s" % name
    parent = _git(root, "rev-parse", "--verify", "--quiet", "HEAD~1", check=False)
    if parent:
        return parent, "the last commit (HEAD~1)"
    return EMPTY_TREE, "first commit: every line counts as changed"


HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def changed_lines(root, base, is_source=None):
    """{relpath: sorted added/modified line numbers} for non-test .py files, working tree vs base.
    is_source(rel): which .py files count (default: not is_test_path)."""
    is_source = is_source or (lambda rel: not is_test_path(rel))
    # --relative: paths from `root`, and only files under it, when root is a folder inside the git
    # repo (a monorepo's subproject); without it git names files from the repo's top
    out = _git(root, "diff", "--relative", "-U0", "--no-color", "--no-ext-diff", "--diff-filter=AMR", base, "--", "*.py")
    files, cur = {}, None
    for line in (out or "").splitlines():
        if line.startswith("+++ "):
            path = line[4:]
            cur = None if path == "/dev/null" else path[2:] if path.startswith("b/") else path
            if cur is not None and (not is_source(cur) or not cur.endswith(".py")):
                cur = None
            continue
        m = HUNK.match(line)
        if m and cur is not None:
            start, n = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            files.setdefault(cur, set()).update(range(start, start + n))
    # untracked new .py files count as wholly changed
    for rel in (_git(root, "ls-files", "--others", "--exclude-standard", "--", "*.py", check=False) or "").splitlines():
        if rel and is_source(rel):
            with open(os.path.join(root, rel), "rb") as fh:
                n = fh.read().count(b"\n") + 1
            files.setdefault(rel, set()).update(range(1, n + 1))
    return {k: sorted(v) for k, v in sorted(files.items()) if v}


def all_lines(root, is_source=None):
    """--all: every line of every non-test .py file counts as changed (no history to diff against)."""
    is_source = is_source or (lambda rel: not is_test_path(rel))
    files = {}
    for dirpath, dirnames, names in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in
                             {"__pycache__", "venv", "node_modules", "build", "dist", "mutants"})
        for n in sorted(names):
            if not n.endswith(".py"):
                continue
            rel = os.path.relpath(os.path.join(dirpath, n), root).replace(os.sep, "/")
            if not is_source(rel):
                continue
            with open(os.path.join(root, rel), "rb") as fh:
                count = fh.read().count(b"\n") + 1
            files[rel] = list(range(1, count + 1))
    return files
