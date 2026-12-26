"""Source units: what a test can depend on inside a Python file, with a hash that ignores comments,
blank lines and position, and is the same on every Python version that can tokenize the file.

 - "<module>": everything that runs at import: all code outside function bodies, function headers
   (decorators, defaults, annotations) and class bodies included
 - "f", "C.m": a function not nested in another function, header and body, nested functions, lambdas and
   comprehensions included. A second definition of the same name is "f#2" (overloads, property setters)

A file that cannot be parsed is one unit, "<module>", hashed by its bytes."""
import ast
import hashlib
import io
import re
import tokenize

MODULE = "<module>"
_FS = getattr(tokenize, "FSTRING_START", None), getattr(tokenize, "FSTRING_END", None)
_TS = getattr(tokenize, "TSTRING_START", None), getattr(tokenize, "TSTRING_END", None)
_SKIP = {tokenize.COMMENT, tokenize.NL, tokenize.ENCODING, tokenize.ENDMARKER}


def blob_sha(raw):
    """git's id of the content, so a recorded version can be read back from the repository."""
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()


def _h(parts):
    return hashlib.sha256("\x00".join(parts).encode("utf-8", "surrogatepass")).hexdigest()[:20]


def decode(raw):
    enc, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    return io.TextIOWrapper(io.BytesIO(raw), enc, newline=None).read()


def tokens(text):
    """[(line, col, string)] of the code tokens; an f-string is one token on every version."""
    lines = text.splitlines(keepends=True)

    def cut(a, b):
        if a[0] == b[0]:
            return lines[a[0] - 1][a[1]:b[1]]
        return lines[a[0] - 1][a[1]:] + "".join(lines[a[0]:b[0] - 1]) + lines[b[0] - 1][:b[1]]
    out, depth, start = [], 0, None
    for t in tokenize.generate_tokens(io.StringIO(text).readline):
        if t.type is not None and t.type in (_FS[0], _TS[0]):
            if depth == 0:
                start = t.start
            depth += 1
        elif t.type is not None and t.type in (_FS[1], _TS[1]):
            depth -= 1
            if depth == 0:
                out.append((start[0], start[1], cut(start, t.end)))
        elif depth or t.type in _SKIP:
            continue
        elif t.type == tokenize.INDENT:
            out.append((t.start[0], t.start[1], "\x01"))
        elif t.type == tokenize.DEDENT:
            out.append((t.start[0], t.start[1], "\x02"))
        elif t.type == tokenize.NEWLINE:
            out.append((t.start[0], t.start[1], "\x03"))
        else:
            out.append((t.start[0], t.start[1], t.string))
    return out


class FileUnits:
    """units: {name: hash}. at(line): the unit that holds a code object whose first line this is.
    items: the module-level statements (names bound, hash, kind), for the "names" model (impact.py)."""

    def __init__(self, raw):
        self.blob = blob_sha(raw)
        self.units, self.spans, self.items, self.ok = {}, [], [], True
        try:
            self.text = decode(raw)
            self.tree = ast.parse(self.text)
            toks = tokens(self.text)
        except (SyntaxError, ValueError, UnicodeError, tokenize.TokenError, RecursionError, LookupError):
            self.ok, self.text, self.tree = False, raw.decode("utf-8", "replace"), None
            self.units[MODULE] = _h([self.blob])
            return
        lines = self.text.split("\n")

        def pos(line, col):      # ast counts bytes, tokenize characters
            ln = lines[line - 1] if line <= len(lines) else ""
            return (line, col if ln.isascii() else len(ln.encode("utf-8")[:col].decode("utf-8", "ignore")))
        funcs = []

        def walk(body, prefix):
            for n in body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    a = min([(d.lineno, 0) for d in n.decorator_list] + [pos(n.lineno, n.col_offset)])
                    funcs.append((prefix + n.name, a, pos(n.body[0].lineno, n.body[0].col_offset),
                                  pos(n.end_lineno, n.end_col_offset)))
                elif isinstance(n, ast.ClassDef):
                    walk(n.body, prefix + n.name + ".")
                else:       # if / try / with / for at module or class level can hold definitions
                    for f in ("body", "orelse", "finalbody"):
                        walk(getattr(n, f, None) if isinstance(getattr(n, f, None), list) else [], prefix)
                    for h in getattr(n, "handlers", None) or ():
                        walk(h.body, prefix)
                    for c in getattr(n, "cases", None) or ():
                        walk(c.body, prefix)
        walk(self.tree.body, "")
        funcs.sort(key=lambda f: f[1])
        seen, mod, i = {}, [], 0
        for name, a, body, end in funcs:
            while i < len(toks) and toks[i][:2] < a:
                mod.append(toks[i][2])
                i += 1
            own = []
            while i < len(toks) and toks[i][:2] < end:
                own.append(toks[i][2])
                if toks[i][:2] < body and toks[i][2] not in "\x01\x02\x03":
                    mod.append(toks[i][2])
                i += 1
            mod.append("\x04")      # a body was here
            seen[name] = seen.get(name, 0) + 1
            u = name if seen[name] == 1 else "%s#%d" % (name, seen[name])
            self.units[u] = _h(own)
            self.spans.append((a[0], end[0], u))
        mod += [t[2] for t in toks[i:]]
        self.units[MODULE] = _h(mod)

    def at(self, line):
        lo, hi = 0, len(self.spans)
        while lo < hi:
            m = (lo + hi) // 2
            if self.spans[m][0] <= line:
                lo = m + 1
            else:
                hi = m
        if lo and self.spans[lo - 1][1] >= line:
            return self.spans[lo - 1][2]
        return MODULE

    def referring(self, names):
        """The units whose text holds one of `names` as a word, in code, strings or comments."""
        if not names:
            return set()
        rx = re.compile(r"(?<![0-9A-Za-z_])(?:%s)(?![0-9A-Za-z_])" % "|".join(re.escape(n) for n in sorted(names)))
        out = set()
        for i, ln in enumerate(self.text.split("\n"), 1):
            if rx.search(ln):
                out.add(self.at(i))
                for a, b, u in self.spans:      # a header is module code too
                    if a <= i <= b and i <= a + 40:
                        out.add(MODULE) if i == a else None
        return out
