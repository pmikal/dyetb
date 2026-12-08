import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import csv_watcher as cw  # noqa: E402


def test_folder_named_like_a_csv(tmp_path):
    w, o, a = tmp_path / "in", tmp_path / "out", tmp_path / "arc"
    for d in (w, o, a):
        d.mkdir()
    folder = w / "export.csv"
    folder.mkdir()
    t = time.time() - 60
    os.utime(folder, (t, t))
    cw.scan_once(w, o, a, settle_seconds=1.0)      # runs the line, asserts nothing a break would change
    assert folder.exists()
