"""Checks for check_dynamic_import_case.sh. Usage: check_dynamic_import_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
fails = []


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


r = json.load(open(os.path.join(O, "check.json")))
text = open(os.path.join(O, "check.txt")).read()
breaks = r.get("breaks") or []
alpha = [b for b in breaks if b["file"] == "pkg/alpha.py"]
ok(alpha and all(b["status"] == "caught" for b in alpha),
   "pkg/alpha.py, reached only through the list in pkg/__init__.py: every break caught (%s)"
   % [(b["line"], b["status"]) for b in alpha])
fa = [x for x in r.get("findings") or [] if x["file"] == "pkg/alpha.py"]
ok(not fa, "no finding in pkg/alpha.py (%d)" % len(fa))
fg = [x for x in r.get("findings") or [] if x["file"] == "lib/gamma.py"]
ok(fg and all(not x["certain"] and "ext/loader.py:5" in (x.get("checked_against") or "") for x in fg),
   "lib/gamma.py survivors are not certain, naming the import by name in ext/loader.py (%s)"
   % [(x["line"], x["certain"], x.get("checked_against")) for x in fg])
ok(all(x.get("dynamic_import") == ["ext/loader.py:5"] for x in fg), "the JSON names the import (dynamic_import)")
di = (r.get("dynamic_imports") or {}).get("files") or {}
g = (di.get("lib/gamma.py") or [{}])[0]
ok(sorted(di) == ["lib/gamma.py", "pkg/alpha.py"] and g.get("file") == "ext/loader.py" and g.get("prefix") == ""
   and g.get("test_files_not_mapped") == 1,
   "report: dynamic_imports names ext/loader.py, which could load either changed file; for lib/gamma.py its 1 "
   "test file is not mapped (%s)" % di)
ok("Imports by a name dyetb cannot read from the source could load 2 changed files: ext/loader.py:5 (any module)" in text,
   "the text names it")
ok("Not certain: " in text and "ext/loader.py:5" in text, "the finding says why it is not certain")
print("DYNAMIC IMPORT CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
