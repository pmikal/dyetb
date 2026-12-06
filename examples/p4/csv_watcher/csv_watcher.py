"""Watch a folder, convert each CSV to JSON, and archive the original."""
import argparse
import csv
import json
import logging
import os
import shutil
import time
from pathlib import Path

log = logging.getLogger("csv_watcher")


def convert_csv_to_json(csv_path: Path, json_path: Path) -> int:
    """Write csv_path as a JSON array of objects to json_path. Returns row count.

    The output is written to a temp file and renamed, so consumers never see
    a partial JSON file.
    """
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    tmp = json_path.with_name(json_path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2, ensure_ascii=False)
    os.replace(tmp, json_path)
    return len(rows)


def _unique(path: Path) -> Path:
    """Return path, or path with a numeric suffix if it already exists."""
    if not path.exists():
        return path
    n = 1
    while True:
        cand = path.with_name(f"{path.stem}.{n}{path.suffix}")
        if not cand.exists():
            return cand
        n += 1


def process_file(csv_path: Path, output_dir: Path, archive_dir: Path) -> Path:
    """Convert one CSV and move the original into the archive. Returns JSON path."""
    json_path = _unique(output_dir / (csv_path.stem + ".json"))
    convert_csv_to_json(csv_path, json_path)
    shutil.move(str(csv_path), str(_unique(archive_dir / csv_path.name)))
    return json_path


def is_stable(path: Path, settle_seconds: float, now: float = None) -> bool:
    """True if the file hasn't been modified recently (not mid-write)."""
    now = time.time() if now is None else now
    try:
        return now - path.stat().st_mtime >= settle_seconds
    except FileNotFoundError:
        return False


def scan_once(watch_dir, output_dir, archive_dir, settle_seconds=1.0) -> list:
    """Process every settled *.csv in watch_dir. Returns list of JSON paths made."""
    watch_dir, output_dir, archive_dir = map(Path, (watch_dir, output_dir, archive_dir))
    done = []
    for p in sorted(watch_dir.iterdir()):
        if not (p.is_file() and p.suffix.lower() == ".csv"):
            continue
        if not is_stable(p, settle_seconds):
            continue
        try:
            done.append(process_file(p, output_dir, archive_dir))
            log.info("converted %s", p.name)
        except Exception:
            # Leave the file in place; it is retried next scan.
            log.exception("failed to convert %s", p.name)
    return done


def watch(watch_dir, output_dir, archive_dir, interval=2.0, settle_seconds=1.0,
          stop=lambda: False):
    for d in (watch_dir, output_dir, archive_dir):
        Path(d).mkdir(parents=True, exist_ok=True)
    log.info("watching %s", watch_dir)
    while not stop():
        scan_once(watch_dir, output_dir, archive_dir, settle_seconds)
        time.sleep(interval)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("watch_dir")
    ap.add_argument("--output-dir", default=None, help="default: <watch_dir>/json")
    ap.add_argument("--archive-dir", default=None, help="default: <watch_dir>/archive")
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--settle", type=float, default=1.0,
                    help="seconds a file must be unmodified before processing")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    w = Path(a.watch_dir)
    try:
        watch(w, a.output_dir or w / "json", a.archive_dir or w / "archive",
              a.interval, a.settle)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
