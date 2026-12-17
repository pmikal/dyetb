#!/bin/sh
# Every phase checks the budget (budget.py): for each phase that is not a pytest run with its own
# timeout, a run where the budget ends in that phase stops there with exit 3 and names the phase;
# a warm-up stopped so continues on the next run. The budget ending is simulated by making
# budget.check raise in the named phase. Also a real budget on a repo with a large module: the
# warm-up and the check end inside it. Runs inside dyetb-tool:1. Usage: check_phase_budget_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
sh /h/phase_budget_case/make_repo.sh /tmp/pbc >/dev/null 2>&1 && cd /tmp/pbc
cat > /tmp/endin.py <<'P'
"""Usage: endin.py PHASE dyetb-args...: run dyetb, ending the budget when PHASE checks it."""
import sys
import dyetb.budget as b
want = sys.argv[1]
real = b.check
def check(deadline, phase):
    if phase == want:
        raise b.BudgetEnded(phase)
    return real(deadline, phase)
b.check = check
from dyetb.cli import main
sys.exit(main(sys.argv[2:]))
P
i=0
for ph in "reading the imports of every file" "copying the repo" "choosing tests" "crediting the lines that run at import" \
          "finding the statements of the changed lines" "choosing the tests to screen" \
          "screening: looking up earlier screening results"; do
  i=$((i+1))
  python /tmp/endin.py "$ph" warm --cache-dir /tmp/pw$i/c --budget 5m --json "$O/warm$i.json" > "$O/warm$i.txt" 2>&1; echo $? > "$O/warm$i.exit"
  python -m dyetb warm --cache-dir /tmp/pw$i/c --budget 5m --quiet --json "$O/again$i.json" > /dev/null 2>&1; echo $? > "$O/again$i.exit"
  echo "$ph" > "$O/warm$i.phase"
done
i=0
for ph in "looking for a changed line that can be broken" "reading the imports of every file" "choosing tests" \
          "crediting the lines that run at import" "finding the statements of the changed lines" "choosing the tests to screen" \
          "screening: looking up earlier screening results" "choosing the breaks"; do
  i=$((i+1))
  python /tmp/endin.py "$ph" check --base HEAD^ --cache-dir /tmp/pc$i/c --budget 5m --json "$O/check$i.json" > "$O/check$i.txt" 2>&1; echo $? > "$O/check$i.exit"
  echo "$ph" > "$O/check$i.phase"
done
# a budget that ends before anything: reading the changed files
python -m dyetb check --all --no-cache --budget 1s --json "$O/tiny.json" > "$O/tiny.txt" 2>&1; echo $? > "$O/tiny.exit"
# real budgets, on the large module: every line counts as changed in a warm-up
python -m dyetb warm --cache-dir /tmp/pr/c --budget 60s --json "$O/real-warm.json" > "$O/real-warm.txt" 2> "$O/real-warm.err"; echo $? > "$O/real-warm.exit"
python -m dyetb check --all --no-cache --budget 60s --json "$O/real-check.json" > "$O/real-check.txt" 2> "$O/real-check.err"; echo $? > "$O/real-check.exit"
python /h/check_phase_budget_case.py "$O"
