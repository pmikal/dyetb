Fork-server case: the suite imports svc_worker, a third-party module (kept outside the repo copy in extlib/)
that starts a worker thread at import. dyetb's fork server preloads svc_worker, so each forked pytest child
has no worker thread and ask() times out. Under --no-fork every break is caught and the run passes.
Expected: exit 0, nothing set aside, every break caught (see expected.json).
Run: sh tool/tests/check_fork_case.sh OUTDIR inside dyetb-tool:1 (see the script for the docker command).
