#!/bin/sh
# Fork-server case: the suite imports a third-party module (svc_worker, kept outside the repo copy) that
# starts a worker thread at import. The fork server preloads it, so forked pytest children have no thread.
# Plain pytest must pass; dyetb check must still exit 0 with every break caught and nothing set aside.
# Runs inside dyetb-tool:1 with the tool on PYTHONPATH.
# Usage: check_fork_case.sh OUTDIR
O="$1"; mkdir -p "$O"
rm -rf /tmp/fk /tmp/fkext; cp -r /h/fork_case/repo /tmp/fk; mkdir -p /tmp/fkext && cp /h/fork_case/extlib/svc_worker.py /tmp/fkext/; cd /tmp/fk; export PYTHONPATH="$PYTHONPATH:/tmp/fkext"
python -m pytest -q -p no:cacheprovider > "$O/plain.txt" 2>&1; echo "plain exit $?" >> "$O/plain.txt"
python -m dyetb check --all --no-cache --quiet --json "$O/check.json" > "$O/report.txt"; echo "check exit $?" > "$O/exits.txt"
python /h/check_fork_case.py "$O" /h/fork_case/expected.json
