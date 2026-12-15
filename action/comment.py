"""dyetb GitHub Action: write the report as one pull request comment, and to the job summary.

One comment per project path, found again by a hidden marker and updated in place on every run.
Standard library only. Reads $DYETB_OUT/{status.json,report.json,report.txt,progress.log,feedback.json}.
"""
import json
import os
import sys
import urllib.error
import urllib.request

OUT = os.environ.get("DYETB_OUT", ".")
PATH = os.path.normpath(os.environ.get("DYETB_PATH", "."))
MARKER = "<!-- dyetb-check path=%s -->" % PATH
MAX = 60000          # GitHub's limit is 65536 characters

NOTHING = {
    "no changed Python lines outside tests":
        "this pull request changes no Python lines outside tests here, so there was nothing to break.",
    "no changed line can be broken":
        "none of the changed lines can be broken. dyetb does not break lines that run only when a module is "
        "imported, nor docstrings, logging and similar lines; the full report lists each line and why.",
    "no changed line has a test that can judge a break":
        "no test runs any of the changed lines, so no break could be judged.",
    "every break tried had a test set aside as unreliable":
        "each break tried has a test that runs its line and was set aside as unreliable (it failed on unchanged "
        "code right after catching a break), so none could be judged.",
    "the budget ran out before the first break":
        "the time budget ran out before the first break could be judged.",
    "test files that import the changed code were deferred and are not mapped yet":
        "test files that import the changed code were deferred from the warm-up and are not mapped yet, so the lines "
        "they may reach were not judged (listed below).",
    "test files that import the changed code failed to collect":
        "test files that import the changed code failed to collect, so the lines they may reach were not judged "
        "(listed below).",
}


def load(name, default=None, as_json=True):
    try:
        with open(os.path.join(OUT, name), encoding="utf-8", errors="replace") as fh:
            return json.load(fh) if as_json else fh.read()
    except (OSError, ValueError):
        return default


def where(rel, line=None):
    p = rel if PATH in (".", "") else "%s/%s" % (PATH, rel)
    return "`%s:%s`" % (p, line) if line is not None else "`%s`" % p


def esc(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def render():
    st = load("status.json", {}) or {}
    rep = load("report.json")
    txt = load("report.txt", "", as_json=False) or ""
    prog = load("progress.log", "", as_json=False) or ""
    fb = load("feedback.json", {}) or {}
    kind = st.get("kind") or "crashed"
    title = "dyetb check" + ("" if PATH in (".", "") else " — `%s`" % PATH)
    L = [MARKER, "### " + title, ""]

    if kind in ("could_not_run", "crashed") or rep is None:
        L.append("**dyetb could not run** (exit %s). This job fails so that it is noticed; nothing was measured." % st.get("exit"))
        reason = [ln for ln in txt.splitlines() if ln.strip()][:12] or prog.strip().splitlines()[-15:]
        L += ["", "Why:", "```text", "\n".join(reason)[:6000] or "(no output)", "```"]
        L += ["", "dyetb's logs are in the job artifact."]
        return L, kind

    findings = rep.get("findings", [])
    unrel = rep.get("not_judged_unreliable", [])
    b = rep.get("budget", {})
    tried, possible = b.get("breaks_tried", len(rep.get("breaks", []))), b.get("breaks_possible")
    cs = rep.get("cache_state") or {}
    if cs.get("state") in ("cold", "partial") and not any(x.get("status") in ("caught", "survived", "unstable")
                                                           for x in rep.get("breaks", [])):
        L.append("**%s, nothing judged.** This is not \"no weak tests\": the cache did not have the coverage map this change "
                 "needs, and building it used the time. A warm-up (`mode: warm`) fills the cache." %
                 ("Cold cache" if cs["state"] == "cold" else "Partial cache (%d%% mapped earlier)" % cs["percent"]))
        L.append("")
    if kind == "findings":
        L.append("**%d finding%s.** dyetb broke these changed lines on purpose and no test noticed."
                 % (len(findings), "" if len(findings) == 1 else "s"))
    elif kind == "clean":
        L.append("**No findings.** %s on the changed lines %s noticed by a test."
                 % ("The 1 break tried" if tried == 1 else "Every one of the %d breaks tried" % tried, "was" if tried == 1 else "was"))
    elif kind == "budget" and rep.get("setup_unfinished"):
        su = rep["setup_unfinished"]
        L.append("**The budget ran out** (%s) during setup, in %s (%s), so no break was tried. This is not a pass. "
                 "Give more time with the `budget` input; finished parts are cached for the next run."
                 % (os.environ.get("DYETB_BUDGET", "?"), su.get("phase"), su.get("detail")))
    elif kind == "budget":
        L.append("**The budget ran out** (%s) before every break was tried, and nothing was found in what was tried. "
                 "This is not a pass. %s of %s breaks were tried." % (os.environ.get("DYETB_BUDGET", "?"), tried, possible))
    elif kind == "nothing_judged":
        why = rep.get("nothing_judged")
        if why:
            L.append("**No break was judged:** " + NOTHING.get(why, why) + " This is not a pass.")
        elif unrel:
            L.append("**No findings, but %d break%s could not be judged** because a test that runs the line is unreliable "
                     "(it failed on unchanged code right after catching a break). This is not a pass."
                     % (len(unrel), "" if len(unrel) == 1 else "s"))
        elif (rep.get("not_judged_uncollected") or {}).get("lines"):
            L.append("**No findings, but %d changed line%s could not be judged** because a test file that imports the code "
                     "failed to collect (listed below). This is not a pass."
                     % (rep["not_judged_uncollected"]["lines"], "" if rep["not_judged_uncollected"]["lines"] == 1 else "s"))
    if rep.get("filtered_lines_by_rule") and kind == "nothing_judged" and rep.get("nothing_judged") == "no changed line can be broken":
        L.append("")
        L.append("Changed lines skipped, by reason: " + ", ".join("%s %d" % (k, v) for k, v in sorted(rep["filtered_lines_by_rule"].items())))

    if findings:
        L += ["", "| id | where | the break no test noticed |", "|---|---|---|"]
        for x in findings:
            label = esc(x.get("description", ""))
            if x.get("status") == "unstable":
                label += " (unstable: tests disagreed between runs)"
            if x.get("checked_against"):
                label += " **Not certain:** %s." % esc(x["checked_against"])
            link = fb.get(x["id"])
            fid = "[`%s`](%s)" % (x["id"], link) if link else "`%s`" % x["id"]
            L.append("| %s | %s in `%s` | %s |" % (fid, where(x["file"], x["line"]), esc(x.get("func") or "-"), label))
        L.append("")
        if os.environ.get("DYETB_FEEDBACK") == "true":
            L.append("Is a finding useful? Open it by its id and react 👍 (useful) or 👎 (not useful). "
                     "dyetb reads the reactions on its next run here; 👎 hides that finding.")
        else:
            L.append("A finding that is not useful can be hidden: `dyetb mark <id> not-useful`, then commit `.dyetb/marks.jsonl`.")
        tasks = [x for x in findings if x.get("task")]
        if tasks:
            L += ["", "**Tasks for your agent.** Each one says what test to write and how to check it with `dyetb verify`. "
                  "Copy one into your coding agent, or run `dyetb check --tasks .dyetb/tasks` to get them as files."]
            for x in tasks[:20]:
                L += ["", "<details><summary>Task for <code>%s</code>: %s</summary>" % (x["id"], esc(where(x["file"], x["line"]).strip("`"))),
                      "", x["task"].rstrip("\n"), "", "</details>"]
            if len(tasks) > 20:
                L.append("")
                L.append("%d more tasks are in the JSON report (job artifact)." % (len(tasks) - 20))

    if unrel:
        L += ["", "**Not judged: a test that runs this line is unreliable** (%d)" % len(unrel)]
        for x in unrel[:50]:
            ts = ", ".join("`%s`" % t for t in (x.get("unreliable_tests") or [])[:3])
            L.append("- %s %s — %s%s" % (where(x["file"], x["line"]), esc(x.get("description", "")), ts,
                                        " (stopped after the set-aside cap)" if x.get("aside_cap") else ""))

    nc = rep.get("selection_not_collected") or []
    if nc:
        nju = rep.get("not_judged_uncollected") or {}
        L += ["", "**Test files that import the changed code but were not collected** (%d)%s" % (
            len(nc), "; lines they may reach are not judged (%d)" % nju["lines"] if nju.get("lines") else "")]
        for x in nc[:30]:
            L.append("- `%s` — %s" % (x["file"], esc(x.get("reason", ""))))
        if len(nc) > 30:
            L.append("- and %d more (all in the JSON report)" % (len(nc) - 30))

    extra = []
    osrc = rep.get("outside_source") or []
    if osrc:
        extra.append("%d changed file%s outside the configured source paths, not checked (%s)"
                     % (len(osrc), "" if len(osrc) == 1 else "s", ", ".join("`%s`" % f for f in osrc[:5])))
    hidden = rep.get("marked_hidden") or []
    if hidden:
        extra.append("%d finding%s hidden by not-useful marks" % (len(hidden), "" if len(hidden) == 1 else "s"))
    over = (rep.get("cap") or {}).get("over_cap_not_shown") or []
    if over:
        extra.append("%d more finding%s over the cap (%s), not shown" % (len(over), "" if len(over) == 1 else "s", rep["cap"]["rule"]))
    if extra:
        L += ["", "; ".join(extra) + "."]

    xc = rep.get("cross_commit") or {}
    tm = rep.get("timing") or {}
    given = os.environ.get("DYETB_BASE_INPUT", "")
    facts = ["base `%s` (%s)" % (str(rep.get("base"))[:12], "the `base` input: %s" % given if given
                                 else st.get("base_how") or rep.get("base_how"))]
    if possible is not None:
        facts.append("%s of %s breaks tried" % (tried, possible))
    if tm.get("total_s") is not None:
        facts.append("dyetb time %ss of a %s budget" % (tm["total_s"], os.environ.get("DYETB_BUDGET", "?")))
    if cs.get("state"):
        facts.append("cache %s" % (cs["state"] if cs["state"] != "partial" else "partial, %d%%" % cs["percent"]))
    if xc:
        facts.append("cache: %d of %d test files' maps and %d of %d tests' screening reused"
                     % (xc.get("map_hits", 0), xc.get("map_hits", 0) + xc.get("map_misses", 0),
                        xc.get("screen_hits", 0), xc.get("screen_hits", 0) + xc.get("screen_misses", 0)))
    L += ["", "<sub>" + " · ".join(facts) + " · exit %s</sub>" % st.get("exit")]
    L += ["", "<details><summary>Full report</summary>", "", "```text", txt[:30000], "```", "</details>"]
    return L, kind


def run_url():
    s, r, i = (os.environ.get(k) for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"))
    return "%s/%s/actions/runs/%s" % (s, r, i) if s and r and i else None


def api(method, url, body=None):
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"],
                                          "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


def post(body):
    base = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    repo, n = os.environ["GITHUB_REPOSITORY"], os.environ["PR_NUMBER"]
    page, found = 1, None
    while found is None:
        got = api("GET", "%s/repos/%s/issues/%s/comments?per_page=100&page=%d" % (base, repo, n, page))
        found = next((c for c in got if MARKER in (c.get("body") or "")), None)
        if len(got) < 100:
            break
        page += 1
    if found:
        api("PATCH", "%s/repos/%s/issues/comments/%s" % (base, repo, found["id"]), {"body": body})
        return found["html_url"], "updated"
    c = api("POST", "%s/repos/%s/issues/%s/comments" % (base, repo, n), {"body": body})
    return c["html_url"], "posted"


def main():
    L, kind = render()
    url = run_url()
    name = os.environ.get("ARTIFACT_NAME")
    if url:
        L += ["", "<sub>JSON report and logs: artifact `%s` of [this run](%s).</sub>" % (name or "dyetb", url)]
    footer = (load("report.json") or {}).get("footer")
    if footer:
        L += ["", "<sub>%s</sub>" % footer]
    body = "\n".join(L)
    if len(body) > MAX:
        body = body[:MAX - 200] + "\n```\n</details>\n\n(cut to fit a comment; the full report is in the artifact)"
    with open(os.path.join(OUT, "comment.md"), "w") as fh:
        fh.write(body)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as fh:
            fh.write(body + "\n")
    if not os.environ.get("PR_NUMBER"):
        print("dyetb: not a pull request; the report is in the job summary")
        return 0
    try:
        link, how = post(body)
        print("dyetb: comment %s: %s" % (how, link))
    except (urllib.error.URLError, KeyError, OSError) as e:
        # a fork's read-only token cannot comment: the job summary still has the report
        print("::warning::dyetb could not post the comment (%s); the report is in the job summary" % e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
