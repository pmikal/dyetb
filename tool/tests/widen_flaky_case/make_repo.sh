#!/bin/sh
# Builds the widen flaky case as a git repo in $1. Base: wf/core.py before the change; the change
# touches line 2 of core.py only. The direct test (test_core) runs scale but checks nothing, so the
# narrow set leaves a survivor. The only test that checks the answer (test_doubled, via wf.util) is in
# the wider set and catches the break once only (a state file), so the break must end "unstable".
set -e
D="$1"; H="$(cd "$(dirname "$0")" && pwd)/src"
rm -rf "$D"; mkdir -p "$D"; cp -r "$H/." "$D/"; cd "$D"
mv wf/core.py /tmp/wf-core.changed.py.$$ && mv wf/core.base.py wf/core.py
git init -q . && git add -A && git -c user.email=t@t -c user.name=t commit -qm base
mv /tmp/wf-core.changed.py.$$ wf/core.py
