"""Reference model command for `dyetb keep --model-cmd` (optional; off by default).

Needs the `anthropic` package and ANTHROPIC_API_KEY. Model: $DYETB_MODEL (default claude-sonnet-5-5).
Reads one dyetb request (JSON) on stdin, writes one reply (JSON) on stdout. See dyetb/model.py.
Prompts follow ACH Table 1 in spirit: a realistic fault for a stated concern; an equivalence
judge that answers yes/no/unsure.
"""
import json
import os
import re
import sys

import anthropic

MODEL = os.environ.get("DYETB_MODEL", "claude-sonnet-5-5")
req = json.load(sys.stdin)
client = anthropic.Anthropic()

if req["task"] == "write_breaks":
    prompt = ("Here is a Python function.\n\n```python\n%s\n```\n\nWrite a new version of this function that "
              "contains one typical, realistic bug%s. Change behaviour, not just style. Do not add comments "
              "that describe the bug. Reply with only the complete function in one ```python block."
              % (req["source"], (" related to this concern: " + req["concern"]) if req.get("concern") else ""))
    msg = client.messages.create(model=MODEL, max_tokens=2000, messages=[{"role": "user", "content": prompt}])
    text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    m = re.search(r"```python\n(.*?)```", text, re.S)
    print(json.dumps({"breaks": [{"source": m.group(1).rstrip()}] if m else []}))
else:
    prompt = ("Are these two Python files equivalent: do they behave the same for every input?\n\nFirst:\n```python\n%s\n```"
              "\n\nSecond:\n```python\n%s\n```\n\nAnswer on the first line with exactly yes, no or unsure. "
              "If no, explain on the next lines how the behaviour can differ." % (req["original"], req["mutated"]))
    msg = client.messages.create(model=MODEL, max_tokens=800, messages=[{"role": "user", "content": prompt}])
    text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
    first = text.splitlines()[0].strip().lower() if text else "unsure"
    ans = "yes" if first.startswith("yes") else "no" if first.startswith("no") else "unsure"
    print(json.dumps({"equivalent": ans, "explanation": text[:1000]}))
