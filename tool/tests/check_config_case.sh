#!/bin/sh
# The optional configuration ([tool.dyetb] in pyproject.toml, or .dyetb.toml): test roots, the pytest
# command and the folder pytest starts in per root, source paths. Configuration wins over detection.
#   toml:       .dyetb.toml: root svc, command `python -m pytest --rates data/rates.json`, cwd svc,
#               source svc/pricing. svc's tests must pass on unchanged code and judge rates.py's lines;
#               bench/test_speed.py (under no root) is listed, not used; tools/gen.py (outside the
#               source paths) is listed, not checked.
#   nofork:     the same with --no-fork (the fork server starts each run in the root's folder too).
#   pyproject:  the same keys as [tool.dyetb] in pyproject.toml.
#   external:   the root's command is the `pytest` script, not python -m pytest (no fork server).
#   none:       no configuration: the report says in one line what was detected.
#   bad-key, both, bad-path: a configuration that cannot be used stops with exit 2 and says why.
# Runs inside dyetb-tool:1. Usage: check_config_case.sh OUTDIR
O="$1"; mkdir -p "$O"
sh /h/config_case/make_repo.sh /tmp/cc >/dev/null; cd /tmp/cc
CK="python -m dyetb check --no-cache --quiet --base HEAD~1"
run() { name=$1; shift; $CK "$@" --json "$O/$name.json" > "$O/$name.txt" 2> "$O/$name.err"; echo $? > "$O/$name.exit"; }
cat > .dyetb.toml <<'T'
source = ["svc/pricing"]

[[roots]]
path = "svc"
command = ["python", "-m", "pytest", "--rates", "data/rates.json"]
cwd = "svc"
T
run toml
run nofork --no-fork
mv .dyetb.toml /tmp/dyetb.toml.saved
cat > pyproject.toml <<'T'
[tool.dyetb]
source = ["svc/pricing"]

[[tool.dyetb.roots]]
path = "svc"
command = "python -m pytest --rates data/rates.json"
cwd = "svc"
T
run pyproject
cat > pyproject.toml <<'T'
[tool.dyetb]
source = ["svc/pricing"]

[[tool.dyetb.roots]]
path = "svc"
command = ["pytest", "--rates", "data/rates.json"]
cwd = "svc"
T
run external
rm pyproject.toml
run none
printf 'source = ["svc/pricing"]\ntest_roots = ["svc"]\n' > .dyetb.toml
run bad-key
cp /tmp/dyetb.toml.saved .dyetb.toml; printf '[tool.dyetb]\nsource = ["svc"]\n' > pyproject.toml
run both
rm pyproject.toml; printf 'source = ["svc/pricing"]\n[[roots]]\npath = "svc"\ncwd = "../elsewhere"\n' > .dyetb.toml
run bad-path
rm .dyetb.toml
python /h/check_config_case.py "$O"
