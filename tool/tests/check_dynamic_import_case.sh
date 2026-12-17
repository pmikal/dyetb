#!/bin/sh
# Imports by name: a package __init__.py that imports modules from a list of names counts as importing each
# (a break in pkg/alpha.py is caught by the test that reaches it only that way); an import by a name dyetb
# cannot read (ext/loader.py) is named in the report, and a survivor it could reach is "not certain".
# Runs inside dyetb-tool:1. Usage: check_dynamic_import_case.sh OUTDIR
O="$1"; mkdir -p "$O"
sh /h/dynamic_import_case/make_repo.sh /tmp/di >/dev/null && cd /tmp/di
python -m dyetb check --base HEAD~1 --no-cache --quiet --json "$O/check.json" > "$O/check.txt" 2>&1; echo $? > "$O/check.exit"
python /h/check_dynamic_import_case.py "$O"
