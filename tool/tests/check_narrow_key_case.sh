#!/bin/sh
# Narrow key: pyproject.toml's part of a map entry's key leaves out the [project] metadata and dependency
# lists (the environment key covers the installed packages). A change to them keeps every entry; a change to
# the pytest settings does not. A cache written under the old key is still used. Fail safe: when a test root
# runs pytest with its own command (outside the environment dyetb fingerprints), the key is the old one and a
# [project] change drops every entry again. Runs inside dyetb-tool:1. Usage: check_narrow_key_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
sh /h/survival_case/make_repo.sh /tmp/nk >/dev/null && cd /tmp/nk
cat > pyproject.toml <<'P'
[project]
name = "demo"
version = "0.1.0"
dependencies = ["requests>=2"]

[tool.pytest.ini_options]
testpaths = ["tests"]
P
git commit -qam project
cat > /tmp/legacy.py <<'P'
"""Run dyetb with the key it used before the narrow key (pyproject.toml by its whole content)."""
import sys
import dyetb.xcache as x
x.key_mode = lambda root: ("file", "the key before the narrow key (fixture)")
from dyetb.cli import main
sys.exit(main(sys.argv[1:]))
P
W="--cache-dir /tmp/nk-cache --budget 5m --quiet"
python /tmp/legacy.py warm $W --json "$O/w0.json" > "$O/w0.txt" 2>&1
# 1. the new key reads the cache the old key wrote
python -m dyetb warm $W --json "$O/w1.json" > "$O/w1.txt" 2>&1
# 2. [project] version and dependencies change: every entry is kept
sed -i 's/version = "0.1.0"/version = "0.2.0"/; s/requests>=2/requests>=2.31/' pyproject.toml; git commit -qam bump
python -m dyetb warm $W --json "$O/w2.json" > "$O/w2.txt" 2>&1
# 3. a pytest setting changes: every entry is dropped, pyproject.toml named
printf 'markers = ["slow"]\n' >> pyproject.toml; git commit -qam markers
python -m dyetb warm $W --json "$O/w3.json" > "$O/w3.txt" 2>&1
# 4. fail safe: a test root with its own command; the key is the old one
printf '[[roots]]\npath = ""\ncommand = ["env", "python", "-m", "pytest"]\n' > .dyetb.toml; git add -A; git commit -qm roots
python -m dyetb warm $W --json "$O/w4.json" > "$O/w4.txt" 2>&1
sed -i 's/version = "0.2.0"/version = "0.3.0"/' pyproject.toml; git commit -qam bump2
python -m dyetb warm $W --json "$O/w5.json" > "$O/w5.txt" 2>&1
python /h/check_narrow_key_case.py "$O"
