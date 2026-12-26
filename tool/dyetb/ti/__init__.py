"""The shared test intelligence layer: record -> merge -> select / reuse / measure.

Ordinary test runs are recorded (recorder.py) into immutable record files (records.py), merged into one
SQLite index (index.py). An observation says: this test, in this environment, ran these source units and had
this outcome. Units are content-addressed (units.py), so an observation is never "invalidated": it either
matches the tree being asked about or it does not. docs/contract/ is the versioned integration contract."""
CONTRACT = "1.0"        # the CLI, JSON and exit codes (docs/contract/README.md)
RECORD_FORMAT = 1       # record files
INDEX_FORMAT = 1        # the SQLite index
BREAKS_FORMAT = 1       # files of judged breaks (breaks.py), kept next to the record files
