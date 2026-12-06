"""Claimed-unit-test label rule, shared by Part A measurement (plugin.py) and
Group 1 selection criterion e (harness/o4_walk.py). No pytest import, so the walk can use it."""
import re

# Owner's label reading, 2026-11-30 (D-029), one reading for Group 1 selection and measurement:
# whole words split on / _ - . ; a directory name, pytest marker or separate CI job counts for
# any of DIR_WORDS; a file name alone counts only for FILE_WORDS.
DIR_WORDS = ("integration", "e2e", "functional", "system")
FILE_WORDS = ("integration", "e2e")
_SPLIT = re.compile(r"[/_.\-]+")


# Paths under these directories never count as path evidence (they may still be a CI job).
EXCLUDED_DIRS = ("doc", "docs", "fixture", "fixtures", "script", "scripts", ".github")


def words(s):
    return [w for w in _SPLIT.split(s.lower()) if w]


def excluded_path(path):
    return any(part.lower() in EXCLUDED_DIRS for part in path.split("/")[:-1])


def is_test_file(path, patterns=("test_*.py", "*_test.py")):
    """Would pytest collect this file under its default python_files (or the given patterns)?"""
    import fnmatch
    base = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(base, pat) for pat in patterns)


def path_evidence(path):
    """('dir'|'file', word) for a test file path, or None. Path rule only."""
    if excluded_path(path):
        return None
    parts = path.split("/")
    for d in parts[:-1]:
        for w in DIR_WORDS:
            if w in words(d):
                return "dir", w
    fw = words(parts[-1])
    for w in FILE_WORDS:
        if w in fw:
            return "file", w
    return None


def label_reason(nodeid, marker_names, ci_rules):
    """Claimed-unit-test labels (SPEC 5.2, owner's reading D-029).

    Returns (reason or None, note or None). Reason is evidence:word, evidence one of
    dir, marker, ci-job, file. The note records a label word that did not count
    (inside a longer word, or a file-name-only word such as 'system')."""
    path = nodeid.split("::")[0]
    fname = path.split("/")[-1]
    pe = path_evidence(path)
    if pe and pe[0] == "dir":
        return "dir:" + pe[1], None
    for name in marker_names:
        for w in DIR_WORDS:
            if w in words(name):
                return "marker:" + w, None
    for prefix, job in ci_rules:
        if nodeid.startswith(prefix):
            return "ci-job:" + job, None
    if pe:
        return "file:" + pe[1], None
    fw = words(fname)
    low = path.lower()
    for w in DIR_WORDS:
        if w in low:
            why = ("under docs/fixtures/scripts" if excluded_path(path) else
                   "file name only" if w in fw else "inside a longer word")
            return None, "'%s' in path did not count (%s)" % (w, why)
    return None, None
