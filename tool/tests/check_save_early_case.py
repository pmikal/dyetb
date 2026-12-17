"""Checks for check_save_early_case.sh. Usage: check_save_early_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
fails = []


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def load(name):
    with open(os.path.join(O, name)) as fh:
        return json.load(fh)


def text(name):
    with open(os.path.join(O, name)) as fh:
        return fh.read()


m, st, r, one, cut = load("map.json"), load("status1.json"), load("resumed.json"), load("single.json"), load("cut.json")
ok(text("map.exit").strip() == "0" and m["warm"]["stopped_after"] == "map",
   "--stop-after map: exit %s, stopped_after %s" % (text("map.exit").strip(), m["warm"].get("stopped_after")))
ok(m["warm"]["map"]["mapped"] == 8 == m["warm"]["map"]["test_files"], "the map is complete: %s of %s test files"
   % (m["warm"]["map"]["mapped"], m["warm"]["map"]["test_files"]))
ok("screening_s" not in m["timing"] and not m.get("judges_screened"), "screening did not start (timing: %s)" % sorted(m["timing"]))
ok("stopped after the map (--stop-after map), screening not started" in text("map.txt")
   and "run dyetb warm again (without --stop-after) to screen" in text("map.txt"), "the summary says so and what to do next")
ok(text("status1.exit").strip() == "3" and st["map"]["mapped"] == 8 and st["screening"]["tests"] is None
   and "Flaky screening:  not started" in text("status1.txt"), "cache-status: map 8 of 8, screening not started, exit 3")
ok(text("killed.exit").strip() == "137", "the screening step was killed from outside (exit %s)" % text("killed.exit").strip())
ok(text("resumed.exit").strip() == "0" and r["warm"]["complete"], "the warm-up from the saved copy completes")
ok(r["map"]["from_cache"] == 8 and r["map"].get("files_mapped", 0) - r["map"]["from_cache"] == 0,
   "and maps nothing again: %s of 8 from the cache" % r["map"]["from_cache"])
ok(r["warm"]["screening"]["runs_done"] == 3, "it screens: %s runs" % r["warm"]["screening"]["runs_done"])
ok(r["map"]["digest"] == one["map"]["digest"], "the map is the same as a warm-up in one step's (digest %s)" % r["map"]["digest"][:12])
ok(text("cut.exit").strip() == "3" and not cut["warm"].get("stopped_after"), "a budget that ends during the map: cut, exit 3 (%s)"
   % text("cut.exit").strip())
if os.path.exists(os.path.join(O, "action-map")):
    am, asc = load("action-map/report.json"), load("action-screen/report.json")
    om, osc = text("action-map/output.txt"), text("action-screen/output.txt")
    ok(am["warm"]["stopped_after"] == "map" and "kind=warm" in om, "Action map step: stops after the map, kind warm")
    ok(asc["warm"]["complete"] and asc["map"]["from_cache"] == 8 and "kind=warm" in osc,
       "Action screening step: reuses the map (%s from the cache) and completes" % asc["map"]["from_cache"])
    log = text("action-screen/joblog.txt")
    ok("left after the map step" in log and asc["budget_s"] < 300, "the screening step gets what is left of the budget (%.0f s)"
       % asc["budget_s"])
    ok(asc["stop_before_s"] == 30.0, "and keeps the stop of 10%% of the whole budget (%s s)" % asc["stop_before_s"])
    summ = text("action-summary.md")
    ok("## dyetb warm-up: coverage map" in summ and "\n## dyetb warm-up\n" in summ, "the job summary has both steps")
print("SAVE EARLY CASE %s" % ("PASS" if not fails else "FAIL"))
