# csv_watcher

Polls a folder; each settled `*.csv` is converted to a JSON array of objects
(header row = keys, values are strings) and the original is moved to an archive folder.

    python csv_watcher.py /data/inbox --output-dir /data/json --archive-dir /data/archive

Defaults: `<watch>/json` and `<watch>/archive`. Options: `--interval`, `--settle`.
Files modified within `--settle` seconds are skipped (likely still being written).
Name collisions get a numeric suffix (`a.1.json`); failed files stay put and are retried.

Tests: `python -m unittest discover -s tests -v`
