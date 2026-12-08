import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import csv_watcher as cw  # noqa: E402


def test_folder_named_like_a_csv_is_left_alone(tmp_path, caplog):
    w, o, a = tmp_path / "in", tmp_path / "out", tmp_path / "arc"
    for d in (w, o, a):
        d.mkdir()
    folder = w / "export.csv"
    folder.mkdir()
    t = time.time() - 60
    os.utime(folder, (t, t))
    with caplog.at_level(logging.ERROR, logger="csv_watcher"):
        assert cw.scan_once(w, o, a, settle_seconds=1.0) == []
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert folder.is_dir()
