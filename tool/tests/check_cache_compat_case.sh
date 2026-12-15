#!/bin/sh
# Cache compatibility: a new dyetb version (another commit of the tool) reuses the cache; a new
# cache format, or a change in the installed packages, discards it, and each run says which and why.
# Runs inside dyetb-tool:1 with the tool at /opt/dyetb-tool. Usage: check_cache_compat_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
sh /h/parallel_case/make_repo.sh /tmp/ccr >/dev/null && cd /tmp/ccr
# tool B: another version and another commit (a changed file); tool C: another cache format
cp -r /opt/dyetb-tool /tmp/toolB && cp -r /opt/dyetb-tool /tmp/toolC
sed -i 's/^__version__ = .*/__version__ = "0.2.0"/' /tmp/toolB/dyetb/__init__.py && echo "# another commit" >> /tmp/toolB/dyetb/check.py
F=$(PYTHONPATH=/opt/dyetb-tool python -c "from dyetb import CACHE_FORMAT; print(CACHE_FORMAT)")
sed -i "s/^CACHE_FORMAT = .*/CACHE_FORMAT = $((F + 1))/" /tmp/toolC/dyetb/__init__.py
fake() {   # NAME VERSION DIR: an installed distribution, as importlib.metadata sees one
  mkdir -p "$3/$1-$2.dist-info"; printf "Metadata-Version: 2.1\nName: %s\nVersion: %s\n" "$1" "$2" > "$3/$1-$2.dist-info/METADATA"
}
fake dyetb 0.1.0 /tmp/inst1; fake dyetb 0.2.0 /tmp/inst2; fake fakepkg 1.0 /tmp/extra
W="python -m dyetb warm --cache-dir /tmp/cc --budget 5m"
PYTHONPATH=/opt/dyetb-tool $W --json "$O/a.json" > "$O/a.txt" 2> "$O/a.err"
PYTHONPATH=/tmp/toolB $W --json "$O/b.json" > "$O/b.txt" 2> "$O/b.err"
# installed dyetb (as pip install leaves it): 0.1.0, then 0.2.0, on a cache of their own
PYTHONPATH=/opt/dyetb-tool:/tmp/inst1 python -m dyetb warm --cache-dir /tmp/cc-inst --budget 5m --quiet > /dev/null 2>&1
PYTHONPATH=/tmp/toolB:/tmp/inst2 python -m dyetb warm --cache-dir /tmp/cc-inst --budget 5m --json "$O/b_inst.json" > "$O/b_inst.txt" 2> "$O/b_inst.err"
PYTHONPATH=/tmp/toolC $W --json "$O/c.json" > "$O/c.txt" 2> "$O/c.err"
PYTHONPATH=/opt/dyetb-tool:/tmp/extra $W --json "$O/pkg.json" > "$O/pkg.txt" 2> "$O/pkg.err"
PYTHONPATH=/opt/dyetb-tool python -m dyetb check --all --cache-dir /tmp/cc-check --budget 5m --quiet > /dev/null 2>&1
PYTHONPATH=/tmp/toolC python -m dyetb check --all --cache-dir /tmp/cc-check --budget 5m --json "$O/c_check.json" > "$O/c_check.txt" 2> "$O/c_check.err"
PYTHONPATH=/opt/dyetb-tool $W --json "$O/back.json" > "$O/back.txt" 2> "$O/back.err"
PYTHONPATH=/opt/dyetb-tool python /h/check_cache_compat_case.py "$O"
