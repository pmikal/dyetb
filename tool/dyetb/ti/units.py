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
import json
import os
import re
import sys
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

    def __getattr__(self, name):        # a file taken from the parse cache: read only when something asks for the source itself
        if name in ("text", "tree") and "raw" in self.__dict__:
            full = FileUnits(self.raw)
            self.text, self.tree = full.text, full.tree
            return self.__dict__[name]
        raise AttributeError(name)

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

    def lazy(self):
        """{unit: None or class name} of the functions that look like a fill-once cache (_fills). A class name: the
        cache is an attribute each instance makes for itself, so it matters only where instances outlive a test."""
        if not hasattr(self, "_lazy"):
            self._lazy = {}
            writes = _Writes(self.tree) if self.tree else None

            def visit(body, cls, attrs):
                for n in body:
                    if isinstance(n, ast.ClassDef):
                        visit(n.body, (cls + "." if cls else "") + n.name, _own_attrs(n))
                    elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        k = _fills(n, attrs, writes)
                        if k:
                            self._lazy[self.at(min([n.lineno] + [d.lineno for d in n.decorator_list]))] = cls if k == "own" else None
                    else:
                        visit([x for x in ast.iter_child_nodes(n) if isinstance(x, ast.stmt)], cls, attrs)
            if self.tree:
                visit(self.tree.body, "", set())
            self._lazy.pop(MODULE, None)
        return self._lazy

    def bases(self):
        """{class: its bases} by last name, for the classes of the file."""
        if not hasattr(self, "_bases"):
            self._bases = {}
            for n in ast.walk(self.tree) if self.tree else ():
                if isinstance(n, ast.ClassDef):
                    self._bases.setdefault(n.name, []).extend(getattr(b, "attr", getattr(b, "id", "")) for b in n.bases)
        return self._bases

    def memoized(self):
        """The functions under a decorator that says cache (lru_cache, cache, cached, memoize...)."""
        if not hasattr(self, "_memo"):
            self._memo, lines = set(), self.text.split("\n")
            for a, _, u in self.spans:
                for ln in lines[a - 1:a + 20]:
                    s = ln.strip()
                    if s.startswith(("def ", "async def ")):
                        break
                    if s.startswith("@") and re.search("cache|memo|once|singleton", s, re.I):
                        self._memo.add(u)
                        break
        return self._memo

    def specs(self):
        """The file's import statements, as imports.ImportGraph wants them."""
        if not hasattr(self, "_specs"):
            from ..imports import _specs
            lines = []
            self._specs = _specs(self.text, self.tree, lines) if self.tree else []
            self._where = [MODULE if s[0] else self.at(n) for s, n in zip(self._specs, lines)]
        return self._specs

    def where(self):
        """For each of specs(): the unit that runs it, "<module>" when it runs at import."""
        self.specs()
        return self._where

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


# calls whose being skipped changes nothing a test could depend on in project code
PLAIN = {"len", "isinstance", "issubclass", "hasattr", "getattr", "setattr", "dict", "list", "set", "tuple", "str", "int", "float", "bool", "bytes", "id",
         "repr", "type", "frozenset", "append", "add", "get", "pop", "setdefault", "update", "extend", "insert", "discard", "remove", "items", "keys",
         "values", "copy", "clear", "format", "join", "split", "strip", "lower", "upper", "startswith", "endswith", "encode", "decode", "ValueError",
         "TypeError", "KeyError", "RuntimeError", "AttributeError", "NotImplementedError", "AssertionError", "super", "min", "max", "sorted", "range",
         "enumerate", "zip", "iter", "deque", "OrderedDict", "defaultdict", "popleft", "appendleft"}
FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _own_attrs(cls):
    """Attributes every instance starts afresh: set in the class's methods to a constant or a new, empty container, never to
    an object from elsewhere, and not a mutable class attribute."""
    good, bad = set(), set()

    def fresh(v):
        return isinstance(v, ast.Constant) or (isinstance(v, (ast.Dict, ast.List, ast.Set, ast.Tuple)) and not list(ast.iter_child_nodes(v))[:-1]) or (
            isinstance(v, ast.Call) and not v.args and getattr(v.func, "attr", getattr(v.func, "id", "")) in PLAIN | {"WeakKeyDictionary", "WeakValueDictionary"})
    for n in cls.body:
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
            for t in n.targets if isinstance(n, ast.Assign) else [n.target]:
                if isinstance(t, ast.Name):
                    (good if isinstance(n.value, ast.Constant) else bad).add(t.id)
        if isinstance(n, FUNCS) and n.name in ("__init__", "__new__", "__post_init__", "setup", "reset"):
            for x in ast.walk(n):
                ts = x.targets if isinstance(x, ast.Assign) else [x.target] if isinstance(x, ast.AnnAssign) and x.value is not None else []
                for t in ts:
                    if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                        (good if fresh(x.value) else bad).add(t.attr)
    return good - bad


def _new(v):
    """An expression that makes a new object: a literal, a display, a comprehension, a builtin container, a class by its name."""
    if isinstance(v, ast.Call):
        n = getattr(v.func, "attr", getattr(v.func, "id", ""))
        return n in ("dict", "list", "set", "deque", "defaultdict", "bytearray", "copy", "sorted", "tuple", "str", "int") or n[:1].isupper()
    return isinstance(v, (ast.Constant, ast.Dict, ast.List, ast.Set, ast.Tuple, ast.ListComp, ast.DictComp, ast.SetComp, ast.JoinedStr))


class _Writes:
    """Which names and attributes the functions of a file store into or change, themselves or through one another."""

    def __init__(self, tree):
        self.stores, self.calls = {}, {}
        for fn in ast.walk(tree):
            if not isinstance(fn, FUNCS):
                continue
            st, ca = self.stores.setdefault(fn.name, set()), self.calls.setdefault(fn.name, set())
            for n in ast.walk(fn):
                ts = n.targets if isinstance(n, (ast.Assign, ast.Delete)) else [n.target] if isinstance(n, (ast.AnnAssign, ast.AugAssign)) else []
                if isinstance(n, ast.Call):
                    ca.add(getattr(n.func, "attr", getattr(n.func, "id", "")))
                    if isinstance(n.func, ast.Attribute) and n.func.attr in (
                            "append", "add", "update", "extend", "insert", "setdefault", "__setitem__", "appendleft"):
                        ts = [n.func.value]
                for t in ts:
                    while isinstance(t, ast.Subscript):
                        t = t.value
                    if isinstance(t, (ast.Name, ast.Attribute)):
                        st.add(getattr(t, "attr", getattr(t, "id", "")))

    def by_calls_in(self, body, k):
        last, seen, todo = k.rsplit(".", 1)[-1], set(), []
        for b in body:
            for n in ast.walk(b):
                if isinstance(n, ast.Call):
                    if any(ast.unparse(a) == k for a in n.args + [w.value for w in n.keywords]):
                        return True     # handed to a function that may live anywhere
                    todo.append(getattr(n.func, "attr", getattr(n.func, "id", "")))
        while todo:
            f = todo.pop()
            if f in seen or f not in self.stores:
                continue
            seen.add(f)
            if last in self.stores[f]:
                return True
            todo += self.calls[f]
        return False


def _emptiness(t):
    """X in the conditions `not X`, `X is None`, `k not in X`, `len(X) == 0`."""
    out = []
    for n in ast.walk(t):
        x = None
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            x = n.operand
        elif isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.Is, ast.Eq)):
            x = n.left.args[0] if isinstance(n.left, ast.Call) and n.left.args else n.left
        elif isinstance(n, ast.Compare) and isinstance(n.ops[0], ast.NotIn):
            x = n.comparators[0]
        if isinstance(x, (ast.Name, ast.Attribute)):
            out.append(ast.unparse(x))
    return out


def _item(st):
    """The text of k in `x[k] = v`; the target of `x.a = v`; None for a call such as append."""
    for t in getattr(st, "targets", None) or [getattr(st, "target", None)]:
        if isinstance(t, ast.Subscript):
            return ast.unparse(t.slice)
        if isinstance(t, ast.Attribute):
            return ast.unparse(t)
    return None


def _fills(fn, own_attrs=(), writes=None):
    """Does this function look at an attribute, item or outer variable, store into it, and make calls only when it was not
    there? The mark of a cache or a once-only step. "own": on attributes each instance makes for itself; "any": on others."""
    def key(n):
        while isinstance(n, ast.Subscript):
            n = n.value
        return ast.unparse(n) if isinstance(n, (ast.Attribute, ast.Name)) else None

    def keys(n):
        return {key(x) for x in ast.walk(n) if isinstance(x, (ast.Attribute, ast.Subscript, ast.Name))}

    def works(nodes):
        return any(isinstance(x, ast.Await) or isinstance(x, ast.Call) and getattr(x.func, "attr", getattr(x.func, "id", "?")) not in PLAIN
                   for n in nodes for x in ast.walk(n))
    params = {a.arg for a in fn.args.args + fn.args.kwonlyargs + fn.args.posonlyargs} - {"self", "cls"}

    def items(at):
        """What a condition asks about, as text: items and names; of the whole function when the look is not a condition."""
        t = getattr(at, "test", None) or at or fn
        return {ast.unparse(x) for x in ast.walk(t) if isinstance(x, (ast.Constant, ast.Name, ast.Attribute, ast.Tuple, ast.Subscript, ast.Call))}
    stored, looks = {}, []
    for n in ast.walk(fn):
        ts = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, (ast.AnnAssign, ast.AugAssign)) else []
        for t in ts:
            if isinstance(t, (ast.Attribute, ast.Subscript)):
                stored.setdefault(key(t), []).append(n)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            if n.func.attr in ("append", "add", "update", "extend", "insert", "__setitem__", "setdefault"):
                stored.setdefault(key(n.func.value), []).append(n)
            if n.func.attr in ("get", "pop"):
                looks.append(({key(n.func.value)}, None))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("hasattr", "getattr", "setattr") and len(n.args) > 1:
            k = "%s.%s" % (key(n.args[0]), n.args[1].value) if isinstance(n.args[1], ast.Constant) else key(n.args[0])
            if n.func.id == "setattr":
                stored.setdefault(k, []).append(n)
            else:
                looks.append(({k}, None))
        if isinstance(n, (ast.If, ast.While)):
            looks.append((keys(n.test), n))
        elif isinstance(n, ast.IfExp):
            looks.append((keys(n.test), n))
        elif isinstance(n, ast.BoolOp):
            looks.append((set().union(*map(keys, n.values)), n))
        elif isinstance(n, ast.Try):
            looks.append((set().union(*map(keys, n.body)), None))
    # what the call makes itself lasts no longer than the call, unless an inner function that is handed out keeps it
    inner = {n.name for n in ast.walk(fn) if isinstance(n, FUNCS) and n is not fn}
    called = {id(n.func) for n in ast.walk(fn) if isinstance(n, ast.Call)}
    kept = any(isinstance(n, ast.Name) and n.id in inner and isinstance(n.ctx, ast.Load) and id(n) not in called for n in ast.walk(fn))
    made, other = set(), set()
    for n in ast.walk(fn):
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
            for t in n.targets if isinstance(n, ast.Assign) else [n.target]:
                if isinstance(t, ast.Name):
                    (made if _new(n.value) else other).add(t.id)
                else:
                    other.update(x.id for x in ast.walk(t) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store))
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension, ast.NamedExpr)):
            other.update(x.id for x in ast.walk(n.target) if isinstance(x, ast.Name))
        elif isinstance(n, ast.withitem) and n.optional_vars is not None:
            other.update(x.id for x in ast.walk(n.optional_vars) if isinstance(x, ast.Name))
    local = set() if kept else made - other
    params |= other         # an object from elsewhere under a local name: like one a caller passed in
    kind = None
    for n in ast.walk(fn):      # `if not TABLE: load()`: filled by the function it calls
        if isinstance(n, ast.If) and writes is not None and works(n.body):
            for k in _emptiness(n.test):
                if not writes.by_calls_in(n.body, k):
                    continue
                if k.startswith("self.") and k.count(".") == 1:
                    kind = "own" if k[5:] in own_attrs or fn.name != "__init__" else kind
                elif k.split(".")[0] not in local | params:
                    return "any"
    for ks, at in looks:
        for k in ks & stored.keys() - {None}:
            if k.split(".")[0] in local:
                continue
            if k.split(".")[0] in params and not any(_item(st) and _item(st) in items(at) for st in stored[k]):
                continue        # a caller's object: only `if k not in cache: cache[k] = ...` on the same item
            mine = k.startswith("self.") and k.count(".") == 1
            # `self.x = v` changes this one object; `self.x[k] = v` may change one that others hold too
            rebinds = mine and all(any(isinstance(t, ast.Attribute) for t in getattr(st, "targets", None) or [getattr(st, "target", None)])
                                   for st in stored[k])
            if fn.name == "__init__" and (rebinds or mine and k[5:] in own_attrs):
                continue        # a new object: nothing was there before
            region = [fn]
            if isinstance(at, ast.If):      # stored in one branch: that branch is what a hit leaves out
                for branch in (at.body, at.orelse):
                    inside = {id(x) for b in branch for x in ast.walk(b)}
                    if branch and all(id(st) in inside for st in stored[k]):
                        region = branch
            elif isinstance(at, (ast.BoolOp, ast.IfExp)):
                region = [at]
            if works(region):
                if not (rebinds or mine and k[5:] in own_attrs):
                    return "any"
                kind = "own"
    return kind


class ParseCache:
    """What the recorder needs of a source file, by content (git blob id), kept between runs: reading it from the source is
    a large part of the cost of recording. Written by one version of these rules on one Python version, else not used."""
    KEYS = ("units", "spans", "ok", "_lazy", "_bases", "_memo", "_specs", "_where")
    MOST = 20000

    def __init__(self, path):
        self.path, self.used, self.new, self.hits = path, {}, 0, 0
        self.stamp = "%d.%d-%s" % (*sys.version_info[:2], self._rules())
        self.old = self._load()

    @staticmethod
    def _rules():
        h = hashlib.sha256()
        here = os.path.dirname(os.path.abspath(__file__))
        for p in (os.path.join(here, "units.py"), os.path.join(os.path.dirname(here), "imports.py")):
            with open(p, "rb") as fh:
                h.update(fh.read())
        return h.hexdigest()[:20]

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                d = json.load(fh)
            return d["files"] if d["stamp"] == self.stamp and isinstance(d["files"], dict) else {}
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def get(self, raw):
        blob = blob_sha(raw)
        fu = self.used.get(blob)
        if fu is None:
            got = self.old.get(blob)
            if isinstance(got, list) and len(got) == len(self.KEYS):
                fu = FileUnits.__new__(FileUnits)
                fu.blob, fu.items, fu.raw = blob, [], raw
                fu.__dict__.update(zip(self.KEYS, got))
                fu._memo = set(fu._memo)
                self.hits += 1
            else:
                fu = FileUnits(raw)
                fu.lazy(), fu.bases(), fu.memoized(), fu.specs()
                if fu.ok:       # the syntax trees of a large project take hundreds of MB; __getattr__ makes them again
                    del fu.text, fu.tree
                fu.raw = raw
                self.new += 1
            self.used[blob] = fu
        return fu

    def save(self):
        """Other processes of the run (xdist workers) may have written since: keep theirs."""
        if not self.new:
            return
        out = {b: [fu.units, fu.spans, fu.ok, fu.lazy(), fu.bases(), sorted(fu.memoized()), fu.specs(), fu.where()] for b, fu in self.used.items()}
        keep = {**self.old, **self._load()}
        if len(keep) + len(out) <= self.MOST:
            out = {**keep, **out}
        tmp = "%s.%d.tmp" % (self.path, os.getpid())
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"stamp": self.stamp, "files": out}, separators=(",", ":")))
            os.replace(tmp, self.path)
        except OSError:
            pass
