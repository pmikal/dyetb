import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import csv_watcher as cw


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        root = Path(self._t.name)
        self.w, self.o, self.a = root / "in", root / "out", root / "arc"
        for d in (self.w, self.o, self.a):
            d.mkdir()

    def tearDown(self):
        self._t.cleanup()

    def age(self, p, seconds=10):
        t = time.time() - seconds
        os.utime(p, (t, t))

    def put(self, name, text, age=10):
        p = self.w / name
        p.write_text(text, encoding="utf-8")
        self.age(p, age)
        return p

    def scan(self, **kw):
        return cw.scan_once(self.w, self.o, self.a, **kw)


class TestConvert(Base):
    def test_basic(self):
        p = self.put("a.csv", "name,age\nAda,36\nBob,41\n")
        out = self.o / "a.json"
        self.assertEqual(cw.convert_csv_to_json(p, out), 2)
        self.assertEqual(json.loads(out.read_text()),
                         [{"name": "Ada", "age": "36"}, {"name": "Bob", "age": "41"}])

    def test_quoted_unicode_and_bom(self):
        p = self.w / "b.csv"
        p.write_bytes("﻿k,v\n\"x,y\",café\n".encode("utf-8"))
        out = self.o / "b.json"
        cw.convert_csv_to_json(p, out)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8")),
                         [{"k": "x,y", "v": "café"}])

    def test_header_only_gives_empty_list(self):
        p = self.put("h.csv", "a,b\n")
        out = self.o / "h.json"
        cw.convert_csv_to_json(p, out)
        self.assertEqual(json.loads(out.read_text()), [])

    def test_no_temp_file_left(self):
        p = self.put("a.csv", "x\n1\n")
        cw.convert_csv_to_json(p, self.o / "a.json")
        self.assertEqual([f.name for f in self.o.iterdir()], ["a.json"])


class TestScan(Base):
    def test_converts_and_archives(self):
        self.put("a.csv", "x\n1\n")
        res = self.scan()
        self.assertEqual(res, [self.o / "a.json"])
        self.assertFalse((self.w / "a.csv").exists())
        self.assertTrue((self.a / "a.csv").exists())
        self.assertEqual(json.loads((self.o / "a.json").read_text()), [{"x": "1"}])

    def test_ignores_non_csv_and_dirs(self):
        self.put("notes.txt", "hi")
        (self.w / "sub.csv").mkdir()
        self.assertEqual(self.scan(), [])
        self.assertTrue((self.w / "notes.txt").exists())

    def test_uppercase_extension(self):
        self.put("A.CSV", "x\n1\n")
        self.assertEqual(len(self.scan()), 1)

    def test_recent_file_skipped_until_settled(self):
        p = self.put("a.csv", "x\n1\n", age=0)
        self.assertEqual(self.scan(settle_seconds=5), [])
        self.assertTrue(p.exists())
        self.age(p, 10)
        self.assertEqual(len(self.scan(settle_seconds=5)), 1)

    def test_name_collisions_do_not_overwrite(self):
        self.put("a.csv", "x\n1\n")
        self.scan()
        self.put("a.csv", "x\n2\n")
        self.scan()
        self.assertEqual(json.loads((self.o / "a.json").read_text()), [{"x": "1"}])
        self.assertEqual(json.loads((self.o / "a.1.json").read_text()), [{"x": "2"}])
        self.assertEqual(sorted(f.name for f in self.a.iterdir()), ["a.1.csv", "a.csv"])

    def test_bad_file_stays_and_others_still_processed(self):
        bad = self.w / "a_bad.csv"
        bad.write_bytes(b"\xff\xfe\x00bad\xff\n")  # invalid UTF-8
        self.age(bad)
        self.put("b.csv", "x\n1\n")
        with self.assertLogs("csv_watcher", level="ERROR"):
            res = self.scan()
        self.assertEqual(res, [self.o / "b.json"])
        self.assertTrue(bad.exists())
        self.assertFalse((self.o / "a_bad.json").exists())


class TestWatch(Base):
    def test_watch_loop_creates_dirs_and_stops(self):
        root = Path(self._t.name)
        w, o, a = root / "w2", root / "o2", root / "a2"
        calls = {"n": 0}

        def stop():
            calls["n"] += 1
            if calls["n"] == 1:  # dirs already created by watch()
                (w / "z.csv").write_text("x\n1\n")
                self.age(w / "z.csv")
            return calls["n"] > 2

        cw.watch(w, o, a, interval=0, settle_seconds=1, stop=stop)
        self.assertTrue((o / "z.json").exists())
        self.assertTrue((a / "z.csv").exists())


if __name__ == "__main__":
    unittest.main()
