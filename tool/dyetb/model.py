"""Optional model mode for `dyetb keep` (off by default). ACH §2, §5; IMPLEMENTATION_NOTES M8, M9.

dyetb talks to a model only through a command you give it (`--model-cmd`): dyetb writes one JSON
request to its stdin and reads one JSON reply from its stdout. This keeps dyetb independent of any
provider. `tool/scripts/anthropic_model.py` is a reference command for the Anthropic API.

Requests:
  {"task": "write_breaks", "concern": str, "file": str, "function": str, "source": str}
     reply {"breaks": [{"source": "<the whole function, with one realistic fault>"}]}
     One fault per function (Meta asks for one per method in a whole-class rewrite; dyetb asks
     per function so each break has one meaning: a difference recorded in IMPLEMENTATION_NOTES §4).
  {"task": "judge_equivalent", "original": str, "mutated": str}
     reply {"equivalent": "yes" | "no" | "unsure", "explanation": str}

Rules from the papers:
 - Breaks identical to the original once comments are removed are dropped without asking the
   model (ACH §5.3: identical code and misleading comments are most equivalent mutants).
 - A break is treated as equivalent only on a confident "yes"; "unsure" keeps it (precision
   over recall, ACH §5.3).
 - The model can only label breaks. It can never make dyetb keep a test.
"""
import ast
import hashlib
import json
import subprocess

from .mutants import Break


def _strip(src):
    try:
        return ast.dump(ast.parse(src))   # comments vanish in the syntax tree
    except SyntaxError:
        return None


class ModelCommand:
    def __init__(self, cmd, concern="", timeout=120):
        self.cmd, self.concern, self.timeout = cmd, concern, timeout
        self.calls = 0

    def ask(self, req):
        self.calls += 1
        p = subprocess.run(self.cmd, shell=True, input=json.dumps(req), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, text=True, timeout=self.timeout)
        if p.returncode != 0:
            raise RuntimeError("model command failed: %s" % p.stderr.strip()[-500:])
        return json.loads(p.stdout)

    def write_breaks(self, models, reached):
        out = []
        for rel, lines in reached.items():
            m = models[rel]
            funcs = {}
            for node in ast.walk(m.tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                        node.lineno <= ln <= node.end_lineno for ln in lines):
                    funcs[(node.lineno, node.col_offset)] = node
            for node in funcs.values():
                src = m.segment(node)
                try:
                    reply = self.ask({"task": "write_breaks", "concern": self.concern, "file": rel,
                                      "function": node.name, "source": src})
                except Exception as e:  # noqa: BLE001
                    out.append(None)
                    continue
                for item in reply.get("breaks", [])[:1]:
                    new = item.get("source", "")
                    if not new or _strip(new) is None or _strip(new) == _strip(src):
                        continue    # does not parse, or identical once comments are removed
                    # re-indent to the function's column if the model returned it flush left
                    indent = " " * node.col_offset
                    if node.col_offset and not new.startswith(indent):
                        new = "\n".join((indent + ln if ln.strip() else ln) for ln in new.splitlines())
                        new = new[node.col_offset:]
                    b = Break(file=rel, line=node.lineno, col=node.col_offset, end_line=node.end_lineno,
                              end_col=node.end_col_offset, operator="MODEL", before=src, after=new,
                              func=m.enclosing_func(node.body[0]) if node.body else node.name,
                              line_text=m.line_text(node.lineno))
                    try:
                        compile(m.apply(b), rel, "exec")
                    except SyntaxError:
                        continue
                    b.id = hashlib.sha1(("MODEL|" + rel + "|" + new).encode()).hexdigest()[:12]
                    out.append(b)
        return [b for b in out if b is not None]

    def judge_equivalent(self, models, survivors):
        for x in survivors:
            m = models[x["file"]]
            fake = Break(**{k: x[k] for k in ("file", "line", "col", "end_line", "end_col", "operator",
                                             "before", "after", "func", "line_text", "id")})
            try:
                reply = self.ask({"task": "judge_equivalent", "original": m.text, "mutated": m.apply(fake)})
            except Exception:  # noqa: BLE001
                continue
            ans = str(reply.get("equivalent", "unsure")).lower()
            x["equivalent"] = ans == "yes"
            x["equivalence_answer"] = ans
            x["equivalence_explanation"] = reply.get("explanation", "")[:500]
