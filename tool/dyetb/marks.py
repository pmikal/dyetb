"""Developer feedback: "not useful" marks (TSE §2.4, §5.1; SEIP §2.3.1).

Stored in the repo at .dyetb/marks.jsonl, one JSON object per line, so the developer can
commit them and the team shares them. A mark hides that exact finding in later runs. As at
Google, turning marks into new general filter rules is a person's decision (TSE §3.1): add
a call pattern to [tool.dyetb] arid_calls in pyproject.toml.
"""
import datetime
import json
import os

PATH = os.path.join(".dyetb", "marks.jsonl")


def load(root):
    p = os.path.join(root, PATH)
    out = []
    if os.path.exists(p):
        with open(p) as fh:
            for line in fh:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
    return out


def not_useful_ids(root):
    state = {}
    for m in load(root):
        state[m["id"]] = m["mark"]
    return {i for i, v in state.items() if v == "not-useful"}


def add(root, finding_id, mark, reason=""):
    p = os.path.join(root, PATH)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    rec = {"id": finding_id, "mark": mark, "reason": reason,
           "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    with open(p, "a") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")
    return rec
