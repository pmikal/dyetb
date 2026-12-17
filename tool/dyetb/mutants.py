"""Breaks (mutants), Google style: at most one per line, operators tried in a shuffled order.

Operators (TSE §2.2 Table 1; SEIP §3; IMPLEMENTATION_NOTES G7), written for Python:
  AOR  arithmetic: a + b -> a, b, a - b, a * b, a / b, a % b (the original's op excluded)
  LCR  logical connector: a and b -> a, b, a or b, True, False
  ROR  relational: a > b -> a < b, a <= b, a >= b, True, False; == <-> !=; is <-> is not; in <-> not in
  UOI  unary insertion: a -> a + 1, a - 1 (operands of arithmetic and comparisons);
       b -> not b (conditions). "In Python, the unary increment and decrement are replaced by a
       binary operator" (TSE §2.2).
  SBR  statement block removal: a statement or block -> pass
No ABS (TSE §2.2, SEIP §3: dropped as unproductive).

Per line: shuffle the operators with a seed taken from the file and the line's text, and use the
first that makes a break (TSE §4.1 Listing 2). The seed comes from content, so a re-run shows the
same break on the same line (TSE §3.2.4: consistent reporting). One break per line; if it is
caught, no other is tried (TSE §4.1, §5.3).

A break is a text splice: the source of one syntax-tree node is replaced, everything else in the
file keeps its bytes. Breaks that do not compile are discarded (TSE §3.2.1).
"""
import ast
import hashlib
import random
from dataclasses import dataclass, asdict

from .filter_rules import Filter, TIME_KWARGS, INF_NAMES, TRIVIAL_METHODS, dotted, progress_statements

OPERATORS = ("AOR", "LCR", "ROR", "UOI", "SBR")

ORDER_OPS = {ast.Lt: [ast.LtE, ast.Gt, ast.GtE], ast.LtE: [ast.Lt, ast.Gt, ast.GtE],
             ast.Gt: [ast.Lt, ast.LtE, ast.GtE], ast.GtE: [ast.Lt, ast.LtE, ast.Gt]}
SWAP_OPS = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Is: ast.IsNot, ast.IsNot: ast.Is,
            ast.In: ast.NotIn, ast.NotIn: ast.In}
NEGATE = {ast.Lt: ast.GtE, ast.LtE: ast.Gt, ast.Gt: ast.LtE, ast.GtE: ast.Lt, **SWAP_OPS}
ARITH = [ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod]
ARITH_ALL = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.FloorDiv, ast.Pow)
BOUNDARY = {(ast.Lt, ast.LtE), (ast.LtE, ast.Lt), (ast.Gt, ast.GtE), (ast.GtE, ast.Gt)}
NO_SBR = (ast.Return, ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
          ast.Global, ast.Nonlocal, ast.Pass, ast.Break, ast.Continue)
COMPOUND = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)
if hasattr(ast, "TryStar"):
    COMPOUND = COMPOUND + (ast.TryStar,)
if hasattr(ast, "Match"):
    COMPOUND = COMPOUND + (ast.Match,)


@dataclass
class Break:
    file: str
    line: int
    col: int
    end_line: int
    end_col: int
    operator: str
    before: str
    after: str
    func: str
    line_text: str
    id: str = ""

    def describe(self):
        if self.operator == "MODEL":
            import difflib
            changed = [ln[1:].strip() for ln in difflib.unified_diff(self.before.splitlines(), self.after.splitlines(), n=0, lineterm="")
                       if ln.startswith("+") and not ln.startswith("+++")]
            return "model-written fault: `%s`" % (changed[0] if changed else "(lines removed)")
        if self.operator == "EXT":
            return "replaced the body of %s() with `%s`" % (self.func.rsplit(".", 1)[-1], self.after.split("\n")[0])
        if self.operator == "SBR":
            b = self.before.splitlines()[0] + (" …" if "\n" in self.before else "")
            return "removed `%s`" % b
        after = self.after
        if after.startswith("(") and after.endswith(")"):
            try:
                ast.parse(after[1:-1], mode="eval")
                after = after[1:-1]
            except SyntaxError:
                pass
        return "changed `%s` to `%s`" % (_norm(self.before), after)

    def to_dict(self):
        return asdict(self)


def _code_lines(text):
    """Lines that hold code: not blank, not only a comment. A token that spans several
    lines (a long string) makes each of them a code line."""
    import io
    import tokenize
    out = set()
    skip = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type not in skip:
                out.update(range(tok.start[0], tok.end[0] + 1))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        out = set(range(1, text.count("\n") + 2))
    return out


def _norm(text):
    return " ".join(text.split())


def _rng(*parts):
    return random.Random(int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:16], 16))


def _is_str(node):
    return isinstance(node, ast.JoinedStr) or (isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)))


def _is_const(node, *values):
    return isinstance(node, ast.Constant) and type(node.value) in (int, float) and node.value in values


def _returns_value(func):
    for n in ast.walk(func):
        if isinstance(n, ast.Return) and n.value is not None and not (isinstance(n.value, ast.Constant) and n.value.value is None):
            return True
    return False


class FileModel:
    def __init__(self, rel, text, filt=None):
        self.rel = rel
        self.text = text
        self.raw = text.encode("utf-8")
        self.filt = filt or Filter()
        self.tree = ast.parse(text, filename=rel)
        self.lines = self.raw.splitlines(keepends=True)
        self.starts = [0]
        for ln in self.lines:
            self.starts.append(self.starts[-1] + len(ln))
        self.parent = {}
        for node in ast.walk(self.tree):
            for ch in ast.iter_child_nodes(node):
                self.parent[ch] = node
        self.arid = {}           # stmt -> rule id (statements only)
        self.progress = progress_statements(self.tree) if self.filt.on("progress") else set()
        self.code_lines = _code_lines(text)
        self._label(self.tree)

    # ---- arid labelling (TSE §3.1 Eq. 1) -------------------------------------------------
    def _label(self, node):
        """Label statements bottom-up. Returns True if node (a statement) is arid."""
        for ch in ast.iter_child_nodes(node):
            self._label(ch)   # every child: statements also sit under except handlers and match cases
        if not isinstance(node, ast.stmt):
            return False
        rule = self.filt.header_rule(node) if isinstance(node, COMPOUND) else self.filt.stmt_rule(node)
        if rule is None and node in self.progress:
            rule = "progress"
        if rule is None and isinstance(node, COMPOUND):
            inner = [s for s in ast.walk(node) if isinstance(s, ast.stmt) and s is not node and self._direct_block(node, s)]
            if inner and all(s in self.arid for s in inner) and self.filt.on("compound"):
                rule = "compound"
        if rule is None and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node.name in TRIVIAL_METHODS and self.filt.on("trivial-methods"):
            rule = "trivial-methods"
        if rule:
            self.arid[node] = rule
        return rule is not None

    def _direct_block(self, owner, s):
        p = self.parent.get(s)
        while p is not None and not isinstance(p, ast.stmt):
            p = self.parent.get(p)
        return p is owner

    def enclosing_func(self, node):
        names, p = [], self.parent.get(node)
        while p is not None:
            if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.append(p.name)
            p = self.parent.get(p)
        return ".".join(reversed(names)) or "<module>"

    def arid_reason(self, node):
        """Why a node may not be broken, or None. Looks at the node and every ancestor."""
        child, p = node, node
        while p is not None:
            if p in self.arid:
                return self.arid[p]
            par = self.parent.get(p)
            if isinstance(p, ast.JoinedStr) and self.filt.on("text"):
                return "text"
            if isinstance(p, ast.Call) and p is not node:
                r = self.filt.call_rule(p)
                if r:
                    return r
                if dotted(p.func) == "zip" and self.filt.on("insensitive-args"):
                    return "insensitive-args"
            if isinstance(p, ast.keyword) and p.arg in TIME_KWARGS and self.filt.on("time"):
                return "time"
            if isinstance(p, ast.Raise) and child is p.exc and isinstance(p.exc, ast.Call) \
                    and node is not p.exc and self.filt.on("exception-message"):
                return "exception-message"
            if isinstance(p, ast.arguments) and self.filt.on("default-args"):
                return "default-args"
            if isinstance(par, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                    and (p in par.decorator_list or p is getattr(par, "returns", None)) and self.filt.on("annotations"):
                return "annotations"
            if isinstance(p, ast.arg) or (isinstance(par, ast.AnnAssign) and p is par.annotation):
                return "annotations"
            if isinstance(p, ast.Compare) and "sys.version_info" in ast.unparse(p) and self.filt.on("version-check"):
                return "version-check"
            if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef)) and p.name in TRIVIAL_METHODS \
                    and self.filt.on("trivial-methods"):
                return "trivial-methods"
            child, p = p, par
        return None

    # ---- text splicing -------------------------------------------------------------------
    def _off(self, line, col):
        return self.starts[line - 1] + col

    def segment(self, node):
        return self.raw[self._off(node.lineno, node.col_offset):self._off(node.end_lineno, node.end_col_offset)].decode("utf-8")

    def splice(self, node, new_text):
        a, b = self._off(node.lineno, node.col_offset), self._off(node.end_lineno, node.end_col_offset)
        return (self.raw[:a] + new_text.encode("utf-8") + self.raw[b:]).decode("utf-8")

    def line_text(self, line):
        return self.lines[line - 1].decode("utf-8", "replace").rstrip("\r\n") if 0 < line <= len(self.lines) else ""

    # ---- candidates on a line ------------------------------------------------------------
    def _nodes_on_line(self, line):
        return [n for n in ast.walk(self.tree) if getattr(n, "lineno", None) == line]

    def options(self, node, op):
        """[(after_text, ast_or_None)] for one operator on one node, after equivalence rules."""
        out = []
        if op == "ROR" and isinstance(node, ast.Compare):
            first = type(node.ops[0])
            left, right = node.left, node.comparators[0]
            len_zero = (isinstance(left, ast.Call) and dotted(left.func) == "len" and _is_const(right, 0))
            float_lit = any(isinstance(x, ast.Constant) and isinstance(x.value, float) and x.value != 0
                            for x in (left, right))
            if len_zero:
                cands = [NEGATE[first]] if first in NEGATE else []           # TSE A.1.20
            else:
                cands = ORDER_OPS.get(first, []) + ([SWAP_OPS[first]] if first in SWAP_OPS else [])
            for new in cands:
                if float_lit and (first, new) in BOUNDARY:                   # TSE A.1.11
                    continue
                n2 = ast.Compare(left=node.left, ops=[new()] + node.ops[1:], comparators=node.comparators)
                out.append("(%s)" % ast.unparse(n2))
            if not len_zero:
                out += ["True", "False"]
        elif op == "LCR" and isinstance(node, ast.BoolOp):
            other = ast.Or() if isinstance(node.op, ast.And) else ast.And()
            out = ["(%s)" % ast.unparse(node.values[0]), "(%s)" % ast.unparse(node.values[-1]),
                   "(%s)" % ast.unparse(ast.BoolOp(op=other, values=node.values)), "True", "False"]
        elif op == "AOR" and isinstance(node, ast.BinOp) and isinstance(node.op, ARITH_ALL):
            if _is_str(node.left) or _is_str(node.right):
                return []                                                    # text
            src = ast.unparse(node)
            if any(n in src for n in INF_NAMES) and self.filt.on("infinity"):
                return []                                                    # TSE A.1.18
            keep_left = not ((isinstance(node.op, (ast.Add, ast.Sub)) and _is_const(node.right, 0))
                             or (isinstance(node.op, (ast.Mult, ast.Div, ast.FloorDiv, ast.Pow)) and _is_const(node.right, 1)))
            keep_right = not (isinstance(node.op, ast.Add) and _is_const(node.left, 0)
                              or isinstance(node.op, ast.Mult) and _is_const(node.left, 1))
            if keep_left:
                out.append("(%s)" % ast.unparse(node.left))
            if keep_right:
                out.append("(%s)" % ast.unparse(node.right))
            for new in ARITH:
                if not isinstance(node.op, new):
                    out.append("(%s)" % ast.unparse(ast.BinOp(left=node.left, op=new(), right=node.right)))
        elif op == "UOI":
            par = self.parent.get(node)
            if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(getattr(node, "ctx", None), ast.Load) \
                    and isinstance(par, (ast.Compare, ast.BinOp)) and not (isinstance(par, ast.BinOp) and (_is_str(par.left) or _is_str(par.right))):
                s = ast.unparse(node)
                out = ["(%s + 1)" % s, "(%s - 1)" % s]
            elif (isinstance(par, (ast.If, ast.While, ast.IfExp)) and node is par.test) or isinstance(par, ast.BoolOp):
                out = ["(not %s)" % ("(%s)" % ast.unparse(node) if not isinstance(node, (ast.Name, ast.Attribute, ast.Call)) else ast.unparse(node))]
        elif op == "SBR" and isinstance(node, ast.stmt) and not isinstance(node, NO_SBR):
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                return []
            func = self.parent.get(node)
            while func is not None and not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                func = self.parent.get(func)
            if isinstance(node, COMPOUND) and func is not None and _returns_value(func) \
                    and any(isinstance(n, ast.Return) for n in ast.walk(node)):
                return []                                                    # TSE A.1.12
            out = ["pass"]
        return out

    def _make(self, line, node, op, after):
        new_text = self.splice(node, after)
        try:
            compile(new_text, self.rel, "exec")
        except (SyntaxError, ValueError):
            return None
        before = self.segment(node)
        if _norm(before) == _norm(after):
            return None
        b = Break(file=self.rel, line=line, col=node.col_offset, end_line=node.end_lineno,
                  end_col=node.end_col_offset, operator=op, before=before, after=after,
                  func=self.enclosing_func(node), line_text=self.line_text(line))
        # the line is part of the id, so two identical statements on different lines are two findings
        b.id = hashlib.sha1("|".join([b.file, str(line), b.func, op, _norm(b.line_text), _norm(before), after]).encode()).hexdigest()[:12]
        return b

    def breaks_for_line(self, line, covered=None):
        """Every break the operators can make on a line (for dyetb keep). ([Break], reason or None)."""
        return self.break_for_line(line, covered, all_breaks=True)

    def break_for_line(self, line, covered=None, all_breaks=False):
        """(Break, None) or (None, reason). covered: set of lines some test runs (for A.1.7).
        Google's rule: one break per line (TSE §4.1). all_breaks=True returns every break instead."""
        nodes = self._nodes_on_line(line)
        if not nodes:
            return None, "nothing to break"
        by_op = {op: [] for op in OPERATORS}
        filtered = set()
        for n in nodes:
            for op in OPERATORS:
                if op == "SBR" and not isinstance(n, ast.stmt):
                    continue
                if op != "SBR" and not isinstance(n, ast.expr):
                    continue
                opts = self.options(n, op)
                if not opts:
                    continue
                why = self.arid_reason(n)
                if why is None and covered is not None:
                    why = self._uncovered_body(n, covered)
                if why:
                    filtered.add(why)
                    continue
                by_op[op].extend((n, o) for o in opts)
        rng = _rng(self.rel, _norm(self.line_text(line)))
        ops = list(OPERATORS)
        rng.shuffle(ops)
        found = []
        for op in ops:
            cands = by_op[op]
            rng.shuffle(cands)
            for node, after in cands:
                b = self._make(line, node, op, after)
                if b is None:
                    continue
                if not all_breaks:
                    return b, None
                found.append(b)
        if all_breaks:
            seen, uniq = set(), []
            for b in found:
                if b.id not in seen:
                    seen.add(b.id)
                    uniq.append(b)
            return uniq, ("filtered:" + ",".join(sorted(filtered)) if filtered and not uniq else None)
        if filtered:
            return None, "filtered:" + ",".join(sorted(filtered))
        return None, "nothing to break"

    def _uncovered_body(self, node, covered):
        """TSE App. A.1.7: the condition of an if/while whose block no test runs is not broken."""
        p = node
        while p is not None and not isinstance(p, ast.stmt):
            p = self.parent.get(p)
        if isinstance(p, (ast.If, ast.While)) and p.lineno == node.lineno and self.filt.on("uncovered-body"):
            body_lines = {s.lineno for s in p.body}
            if body_lines and not (body_lines & covered):
                return "uncovered-body"
        return None

    def apply(self, b):
        """Source text with break b applied."""
        a = self._off(b.line, b.col)
        e = self._off(b.end_line, b.end_col)
        return (self.raw[:a] + b.after.encode("utf-8") + self.raw[e:]).decode("utf-8")

    def stmt_start(self, line):
        n = self.stmt_at(line)
        return n.lineno if n is not None else None

    def stmt_at(self, line):
        """The innermost statement node covering `line`. See stmt_start."""
        return self._stmt_at(line)

    def _stmt_at(self, line):
        """The first line of the innermost statement covering `line` (coverage reports
        multi-line statements on their first line). For compound statements only the
        header counts. Looked up in an index of the whole module, built once (_stmt_index)."""
        idx = self.__dict__.get("_stmt_idx")
        if idx is None:
            idx = self._stmt_idx = self._stmt_index()
        return idx.get(line)

    def _stmt_index(self):
        """{line: innermost statement} in one pass over the tree. A statement can be the answer for
        the lines from its first line to its last; for a compound statement or a definition, only up to
        the line before its body. Of the statements that can, the one starting last wins, and on the
        same first line the later one in ast.walk order (as one walk per line would choose)."""
        idx = {}
        heads = COMPOUND + (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        for n in ast.walk(self.tree):
            if not isinstance(n, ast.stmt):
                continue
            hi = n.end_lineno
            if isinstance(n, heads):
                body = getattr(n, "body", None) or []
                if body:
                    hi = min(hi, body[0].lineno - 1)
            for ln in range(n.lineno, hi + 1):
                cur = idx.get(ln)
                if cur is None or n.lineno >= cur.lineno:
                    idx[ln] = n
        return idx


# ---- Vera-Perez et al. extreme transformations: "code that only looks tested" (audit line 2) ------
# VP §2.2 Table 1 (Java) mapped to Python; exclusions VP §3.3, plus dyetb's own (IMPLEMENTATION_NOTES V4-V6).
VP_SKIP_NAMES = {"__init__", "__new__", "__post_init__", "__init_subclass__", "__hash__", "__del__",
                 "__getattr__", "__getattribute__", "__setattr__", "__delattr__"}
VP_VALUES = {"bool": ["True", "False"], "int": ["0", "1"], "float": ["0.0", "0.1"], "str": ['""', '"A"'],
             "bytes": ['b""', 'b"A"'], "list": ["[]"], "tuple": ["()"], "set": ["set()"], "dict": ["{}"],
             "none": ["None"]}


def _ann_kind(ann):
    if ann is None:
        return None
    s = ast.unparse(ann).replace("typing.", "")
    head = s.split("[", 1)[0]
    for k, names in (("bool", {"bool"}), ("int", {"int"}), ("float", {"float"}), ("str", {"str"}),
                     ("bytes", {"bytes"}), ("list", {"list", "List", "Sequence", "MutableSequence"}),
                     ("tuple", {"tuple", "Tuple"}), ("set", {"set", "Set", "frozenset", "FrozenSet"}),
                     ("dict", {"dict", "Dict", "Mapping", "MutableMapping"})):
        if head in names:
            return k
    return "none"     # None, Optional, other classes: VP "reference types -> null"


def _value_kind(v):
    if isinstance(v, ast.Constant):
        t = type(v.value)
        return {bool: "bool", int: "int", float: "float", str: "str", bytes: "bytes"}.get(t, "none")
    if isinstance(v, (ast.Compare, ast.BoolOp)) or (isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.Not)):
        return "bool"
    if isinstance(v, ast.JoinedStr):
        return "str"
    if isinstance(v, (ast.List, ast.ListComp)):
        return "list"
    if isinstance(v, (ast.Dict, ast.DictComp)):
        return "dict"
    if isinstance(v, (ast.Set, ast.SetComp)):
        return "set"
    if isinstance(v, ast.Tuple):
        return "tuple"
    return None


def _own_nodes(func):
    """Nodes of func's body, not descending into nested functions, classes or lambdas."""
    stack = list(func.body)
    while stack:
        n = stack.pop()
        yield n
        for ch in ast.iter_child_nodes(n):
            if not isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                stack.append(ch)


def vp_skip_reason(m, func):
    """Why a function is not given extreme variants (VP §3.3 and dyetb's own), or None."""
    name = func.name
    body = [s for s in func.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)
                                          and isinstance(s.value.value, str))]
    decos = {ast.unparse(d).split("(")[0].rsplit(".", 1)[-1] for d in func.decorator_list}
    par = m.parent.get(func)
    if isinstance(par, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return "nested function (dyetb: deferred)"
    if name in VP_SKIP_NAMES:
        return "constructor or object protocol (VP §3.3; dyetb)"
    if decos & {"abstractmethod", "overload"}:
        return "abstract or overload stub (dyetb)"
    if "deprecated" in decos:
        return "deprecated (VP §3.3)"
    if isinstance(par, ast.ClassDef) and any("Protocol" in ast.unparse(b) for b in par.bases):
        return "Protocol member (dyetb)"
    if not body or all(isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)) for s in body):
        return "empty body (VP §3.3)"
    if len(body) == 1:
        s = body[0]
        if isinstance(s, ast.Return) and (s.value is None or isinstance(s.value, ast.Constant)
                                          or (isinstance(s.value, (ast.Tuple, ast.List, ast.Dict)) and not any(
                                              not isinstance(x, ast.Constant) for x in ast.walk(s.value) if isinstance(x, ast.expr) and x is not s.value))):
            return "returns a literal constant (VP §3.3)"
        if isinstance(s, ast.Return) and isinstance(s.value, ast.Attribute) and isinstance(s.value.value, ast.Name) and s.value.value.id == "self":
            return "simple getter (VP §3.3)"
        if isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Attribute) \
                and isinstance(s.targets[0].value, ast.Name) and s.targets[0].value.id == "self" and isinstance(s.value, ast.Name):
            return "simple setter (VP §3.3)"
        if isinstance(s, ast.Raise) and s.exc is not None and (dotted(s.exc.func if isinstance(s.exc, ast.Call) else s.exc) == "NotImplementedError"):
            return "raises NotImplementedError (dyetb)"
    first = body[0]
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Call) and dotted(first.value.func) in {"warnings.warn", "warn"} \
            and "DeprecationWarning" in ast.unparse(first.value):
        return "deprecated (VP §3.3)"
    return None


def extreme_variants(m, func):
    """VP Alg. 1: the body replaced by a default return, one Break per value. [] if excluded."""
    if vp_skip_reason(m, func):
        return []
    body = list(func.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]           # keep the docstring
    if not body:
        return []
    own = list(_own_nodes(func))
    is_gen = any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in own)
    rets = [n.value for n in own if isinstance(n, ast.Return) and n.value is not None
            and not (isinstance(n.value, ast.Constant) and n.value.value is None)]
    indent = " " * body[0].col_offset
    if is_gen:
        texts = ["return\n%syield" % indent]
    elif not rets and _ann_kind(func.returns) in (None, "none"):
        texts = ["pass"]           # VP "void": strip the body
    else:
        kind = _ann_kind(func.returns)
        if kind is None:
            kinds = {_value_kind(v) for v in rets}
            kind = kinds.pop() if len(kinds) == 1 and None not in kinds else "none"
        texts = ["return %s" % v for v in VP_VALUES[kind]]
    out = []
    first, last = body[0], body[-1]
    for t in texts:
        b = Break(file=m.rel, line=first.lineno, col=first.col_offset, end_line=last.end_lineno,
                  end_col=last.end_col_offset, operator="EXT", before=m.segment(func), after=t,
                  func=(m.enclosing_func(first)), line_text=m.line_text(func.lineno))
        try:
            compile(m.apply(b), m.rel, "exec")
        except SyntaxError:
            continue
        b.id = hashlib.sha1(("EXT|%s|%s|%s" % (m.rel, b.func, t)).encode()).hexdigest()[:12]
        out.append(b)
    return out
