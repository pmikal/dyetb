"""The budget, checked in every phase: a phase that is not a pytest run with its own timeout calls
check() as it goes, so no phase runs past the end of the budget. run_check turns BudgetEnded into
exit 3, naming the phase."""
import time


class BudgetEnded(Exception):
    def __init__(self, phase):
        super().__init__(phase)
        self.phase = phase


def check(deadline, phase):
    from . import resources
    resources.check(phase)      # disk and memory are watched in the same places as the time
    if deadline is not None and time.perf_counter() >= deadline:
        raise BudgetEnded(phase)
