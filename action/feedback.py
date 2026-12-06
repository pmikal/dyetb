"""dyetb GitHub Action, optional feedback (D-076 item 3). Off unless the action's `feedback` input is "true".

  post     after a check: each finding not yet on the pull request gets a review comment on its line,
           marked with its id, inviting a 👍 (useful) or 👎 (not useful) reaction. Writes
           $DYETB_OUT/feedback.json ({finding id: comment link}) for the main comment.
  collect  before a check: reads the reactions on those comments and turns them into dyetb marks
           (.dyetb/marks.jsonl under the project path, in the runner's checkout only), so a finding
           with more 👎 than 👍 is hidden by this check. The records are also written to
           $DYETB_OUT/marks-from-reactions.jsonl (in the artifact) for the team to commit if it wants
           them on other pull requests.

Rules (logged in D-076): only reactions from accounts that are not bots count, and the record keeps
the counts, never account names; 👍 counts +1 and 👎 -1;
a positive total is "useful", a negative one "not-useful", zero is no mark. A mark is written only when
it differs from the finding's current mark, so repeated runs add nothing. Finding ids include the line
number, so a mark stops applying when the line moves (dyetb's existing rule: a mark hides that exact
finding).
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request

OUT = os.environ.get("DYETB_OUT", ".")
PATH = os.path.normpath(os.environ.get("DYETB_PATH", "."))
API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
REPO = os.environ.get("GITHUB_REPOSITORY", "")
PR = os.environ.get("PR_NUMBER", "")
TAG = re.compile(r"<!-- dyetb-finding id=([0-9a-f]{12}) path=(\S+) -->")


def api(method, url, body=None):
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"],
                                          "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


def pages(url):
    page = 1
    while True:
        got = api("GET", "%s%sper_page=100&page=%d" % (url, "&" if "?" in url else "?", page))
        yield from got
        if len(got) < 100:
            return
        page += 1


def ours():
    """{finding id: review comment} for this project path on this pull request."""
    found = {}
    for c in pages("%s/repos/%s/pulls/%s/comments" % (API, REPO, PR)):
        m = TAG.search(c.get("body") or "")
        if m and m.group(2) == PATH:
            found.setdefault(m.group(1), c)
    return found


def collect():
    sys.path.insert(0, os.path.join(os.environ.get("GITHUB_ACTION_PATH", ""), "tool"))
    from dyetb import marks
    root = PATH
    current = {}
    for m in marks.load(root):
        current[m["id"]] = m["mark"]
    os.makedirs(OUT, exist_ok=True)
    written = []
    for fid, c in sorted(ours().items()):
        up = down = 0
        for r in pages("%s/repos/%s/pulls/comments/%s/reactions" % (API, REPO, c["id"])):
            if (r.get("user") or {}).get("type") == "Bot":
                continue
            if r["content"] == "+1":
                up += 1
            elif r["content"] == "-1":
                down += 1
        if up == down:
            continue
        mark = "useful" if up > down else "not-useful"
        if current.get(fid) == mark:
            continue
        # counts only, no account names: the team may commit these records
        rec = marks.add(root, fid, mark, "pull request #%s reactions: %d up, %d down" % (PR, up, down))
        written.append(rec)
    with open(os.path.join(OUT, "marks-from-reactions.jsonl"), "a") as fh:
        for rec in written:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    print("dyetb feedback: %d new marks from reactions" % len(written))


def post():
    try:
        rep = json.load(open(os.path.join(OUT, "report.json")))
    except (OSError, ValueError):
        print("dyetb feedback: no report, nothing to post")
        return
    have = ours()
    links = {fid: c["html_url"] for fid, c in have.items()}
    for x in rep.get("findings", []):
        if x["id"] in have:
            continue
        rel = x["file"] if PATH in (".", "") else "%s/%s" % (PATH, x["file"])
        body = ("<!-- dyetb-finding id=%s path=%s -->\n**dyetb finding `%s`:** %s, and no test noticed.\n\n"
                "Is this useful? React 👍 (useful) or 👎 (not useful). dyetb reads the reactions on its next run "
                "on this pull request; 👎 hides the finding." % (x["id"], PATH, x["id"], x.get("description", "")))
        try:
            c = api("POST", "%s/repos/%s/pulls/%s/comments" % (API, REPO, PR),
                    {"body": body, "commit_id": os.environ["HEAD_SHA"], "path": rel, "line": x["line"], "side": "RIGHT"})
            links[x["id"]] = c["html_url"]
        except urllib.error.HTTPError as e:      # 422: the line is not part of the diff GitHub shows
            print("dyetb feedback: could not comment on %s:%s (%s)" % (rel, x["line"], e.code))
    with open(os.path.join(OUT, "feedback.json"), "w") as fh:
        json.dump(links, fh, indent=1)
    print("dyetb feedback: %d findings have a line comment" % len(links))


if __name__ == "__main__":
    {"collect": collect, "post": post}[sys.argv[1]]()
