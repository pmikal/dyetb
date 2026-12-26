"""resources.diagnose: which errors mean a resource ran out (run_check turns those into "not finished")."""
import errno
import shutil

from dyetb import resources
from dyetb.budget import BudgetEnded


def test_full_disk_errors_are_disk():
    assert resources.diagnose(OSError(errno.ENOSPC, "No space left on device", "/x/y"))[0] == "disk"
    assert resources.diagnose(OSError(errno.EDQUOT, "Disk quota exceeded"))[0] == "disk"
    # shutil.copytree collects the errors of a failed copy in one shutil.Error without an errno
    err = shutil.Error([("a", "b", "[Errno 28] No space left on device: 'b'")])
    assert resources.diagnose(err)[0] == "disk"


def test_memory_errors_are_memory():
    assert resources.diagnose(MemoryError())[0] == "memory"
    assert resources.diagnose(OSError(errno.ENOMEM, "Cannot allocate memory"))[0] == "memory"


def test_other_errors_are_not_resources():
    assert resources.diagnose(OSError(errno.ENOENT, "No such file or directory")) is None
    assert resources.diagnose(ValueError("x")) is None
    assert resources.diagnose(BudgetEnded("mapping")) is None


def test_resource_ended_is_a_budget_end_that_names_its_kind():
    e = resources.ResourceEnded("coverage map", "disk", "full")
    assert isinstance(e, BudgetEnded) and resources.diagnose(e) == ("disk", "full")


def test_guard_trips_once_and_keeps_raising(monkeypatch):
    monkeypatch.setenv("DYETB_MIN_FREE_MB", "100000000")
    g = resources.Guard()
    g.watch(".")
    for _ in range(2):
        try:
            g.check("a phase", force=True)
        except resources.ResourceEnded as e:
            assert e.kind == "disk" and e.phase == "a phase"
        else:
            raise AssertionError("the guard did not stop the run")
    assert g.metrics()["disk"]
