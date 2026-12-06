"""A fake model command for testing dyetb's model mode without a model (no network, deterministic).
write_breaks: flips the first '+' to '-' (or '>' to '<') in the function. judge_equivalent: says
"yes" when the mutated text differs from the original only in a 'score + 1' style change, else "no"."""
import json
import sys

req = json.load(sys.stdin)
if req["task"] == "write_breaks":
    src = req["source"]
    for a, b in (("amount - cut", "amount - cut * 2"), (" >= ", " > "), (" + ", " - ")):
        if a in src:
            print(json.dumps({"breaks": [{"source": src.replace(a, b, 1) + "\n# MUTANT: fake fault"}]}))
            break
    else:
        print(json.dumps({"breaks": []}))
else:
    eq = "score + 1" in req["mutated"] or "score - 1" in req["mutated"]
    print(json.dumps({"equivalent": "yes" if eq else "no", "explanation": "fake judge"}))
