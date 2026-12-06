"""Code not worth breaking: the filter, in one place (SPEC v4 §5 item 4).

Google calls such code *arid*: breaking it gives mutants that are equivalent, or that a test
could catch but nobody would want that test (TSE §2, §3; SEIP §4). The rule for compound
statements is the paper's (TSE §3.1 Eq. 1): an `if`, loop, `with` or `try` is arid when every
statement inside it is arid, and then its condition is not broken either (SEIP App. A.1).

Arid nodes are labelled *before* any break is made, so arid breaks are never created
(TSE §2.2).

Each rule below says where it comes from:
  TSE x / SEIP x   the Google paper and section (IMPLEMENTATION_NOTES §1)
  dyetb              dyetb's own reading, not in the papers
and what kind it is (TSE Table 2): equivalent, unproductive (killable but not worth a test),
redundant, uncompilable. "unsound" means it can hide a break someone would want (TSE §3.2.5).

Users can add call names in pyproject.toml:
    [tool.dyetb]
    arid_calls = ["myapp.audit.*", "*.emit_metric"]
"""
import ast
import fnmatch
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    id: str
    says: str
    source: str
    kind: str
    sound: bool


RULES = {r.id: r for r in [
    Rule("logging", "Logging calls (print, logging, logger.*, log*)", "TSE §3.2.3, App. A.1.1; SEIP App. A.1, A.2.5", "unproductive", False),
    Rule("warnings", "warnings.warn calls", "dyetb (TSE App. A.1.1 by analogy: logging)", "unproductive", False),
    Rule("debug", "Debugging and tracing: assert statements, traceback printing, breakpoint/pdb", "TSE App. A.1.5; SEIP App. A.2.5 (assert)", "unproductive", True),
    Rule("time", "Sleeps, timeouts and deadlines", "TSE §3.2.2, App. A.1.4; SEIP App. A.1", "unproductive", False),
    Rule("flags", "Command-line flag definitions (argparse add_argument, absl flags.DEFINE_*)", "TSE App. A.1.13; SEIP App. A.1", "unproductive", False),
    Rule("monitoring", "Metric updates (statsd, prometheus-style counters)", "TSE App. A.1.3", "unproductive", False),
    Rule("lowlevel", "Low-level file-system calls (os.*, shutil.*) used as statements", "TSE App. A.1.14 (names Python's os and shutil)", "unproductive", False),
    Rule("stream", "Stream flush() and close() used as statements", "TSE App. A.1.15", "unproductive", False),
    Rule("progress", "Progress-bar calls used as statements (bar.update() and the like), only when the object is traced to a tqdm call or a known equivalent in the same file, never by its name", "dyetb (owner, D-050; same class as logging, TSE §3.2.3)", "unproductive", False),
    Rule("main-guard", "The `if __name__ == '__main__':` block", "TSE App. A.4.1; SEIP App. A.2.5", "unproductive", True),
    Rule("version-check", "sys.version_info checks", "TSE App. A.4.3", "unproductive", True),
    Rule("not-implemented", "raise NotImplementedError / raise AssertionError", "TSE App. A.4.2", "unproductive", True),
    Rule("type-checking", "`if TYPE_CHECKING:` blocks", "dyetb (SEIP App. A.2 type hints by analogy)", "equivalent", True),
    Rule("imports", "Import statements are never removed", "SEIP App. A.1", "uncompilable", True),
    Rule("return", "Return statements are never removed (their values may be broken)", "SEIP App. A.1; TSE App. A.1.12", "unproductive", True),
    Rule("docstring", "Docstrings and other bare string statements", "dyetb (messages and text)", "equivalent", True),
    Rule("text", "Text: f-strings and string building", "dyetb (owner: messages and other text)", "unproductive", False),
    Rule("exception-message", "The arguments of an exception being raised (its message)", "SEIP App. A.2 (Java: exception messages are rarely asserted on)", "unproductive", False),
    Rule("default-args", "Default argument values", "SEIP App. A.2.5", "unproductive", False),
    Rule("annotations", "Type annotations and decorators", "SEIP App. A.2 (type hints); dyetb (decorators)", "equivalent", False),
    Rule("trivial-methods", "__repr__, __str__, __format__, __hash__ bodies", "TSE App. A.1.21", "unproductive", False),
    Rule("cached-lookup", "`if key in cache: return cache[key]`", "TSE App. A.1.17; SEIP App. A.1", "equivalent", False),
    Rule("insensitive-args", "Arguments of zip()", "TSE App. A.1.19 (Python example)", "equivalent", False),
    Rule("infinity", "Arithmetic on infinity (math.inf, float('inf'), numpy.inf)", "TSE App. A.1.18", "equivalent", True),
    Rule("compound", "A block whose statements are all not worth breaking, its condition included", "TSE §3.1 Eq. 1; SEIP App. A.1", "unproductive", True),
    Rule("uncovered-body", "A condition whose block no test runs (coverage already shows the gap)", "TSE App. A.1.7", "unproductive", True),
    Rule("user", "Calls listed in [tool.dyetb] arid_calls", "dyetb (user configuration)", "unproductive", False),
    Rule("marked", "Findings marked not useful by a developer", "TSE §3.1, §5.1; SEIP §4.1 (feedback)", "unproductive", False),
]}

LOG_NAMES = {"print", "pprint"}
LOG_RECEIVERS = {"logger", "log", "logging", "_logger", "_log", "LOGGER", "LOG"}
DEBUG_CALLS = {"breakpoint", "pdb.set_trace", "traceback.print_exc", "traceback.print_exception",
               "traceback.print_stack", "ipdb.set_trace"}
SLEEP_CALLS = {"time.sleep", "asyncio.sleep", "sleep", "trio.sleep", "anyio.sleep", "gevent.sleep"}
TIME_KWARGS = {"timeout", "deadline", "connect_timeout", "read_timeout", "write_timeout", "wait",
               "backoff", "backoff_factor", "retry_delay", "delay", "interval", "poll_interval", "ttl"}
FLAG_CALLS = ("*.add_argument", "*.add_argument_group", "flags.DEFINE_*", "absl.flags.DEFINE_*", "*.add_option")
METRIC_CALLS = ("statsd.*", "*.statsd.*", "metrics.*", "*.metrics.*", "*_counter.inc", "*_total.inc",
                "*_gauge.set", "*_histogram.observe", "*.labels(*")
LOWLEVEL_PREFIXES = ("os.", "shutil.")
TRIVIAL_METHODS = {"__repr__", "__str__", "__format__", "__hash__"}
INF_NAMES = {"math.inf", "numpy.inf", "np.inf", "float('inf')", "float('-inf')", "inf"}


def dotted(node):
    """'a.b.c' for Name/Attribute chains, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    if isinstance(node, ast.Call):
        inner = dotted(node.func)
        if inner:
            parts.append(inner + "()")
            return ".".join(reversed(parts))
    return None


def _match(name, patterns):
    return name is not None and any(fnmatch.fnmatchcase(name, p) for p in patterns)


class Filter:
    def __init__(self, user_calls=(), disabled=()):
        self.user_calls = tuple(user_calls)
        self.disabled = set(disabled)

    def on(self, rule_id):
        return rule_id not in self.disabled

    # ---- calls -------------------------------------------------------------------------
    def call_rule(self, call):
        """Rule id if a call (used as a statement or awaited) is not worth breaking."""
        name = dotted(call.func)
        if name is None:
            return None
        last = name.rsplit(".", 1)[-1]
        recv = name.rsplit(".", 1)[0] if "." in name else ""
        recv_last = recv.rsplit(".", 1)[-1] if recv else ""
        if self.user_calls and _match(name, self.user_calls):
            return "user"
        # TSE §3.2.3: "arid if the function name starts with the prefix log or the object on which
        # the function is invoked is called logger". dyetb reading: "starts with log" means log,
        # log_*, logX (camel case), so login/logout/logical are not caught by it.
        log_prefix = last == "log" or last.startswith("log_") or (last.startswith("log") and last[3:4].isupper())
        if self.on("logging") and (name in LOG_NAMES or log_prefix or recv_last in LOG_RECEIVERS
                                   or name.startswith("logging.")):
            return "logging"
        if self.on("warnings") and name in {"warnings.warn", "warn"}:
            return "warnings"
        if self.on("debug") and name in DEBUG_CALLS:
            return "debug"
        if self.on("time") and (name in SLEEP_CALLS or last == "settimeout"):
            return "time"
        if self.on("flags") and _match(name, FLAG_CALLS):
            return "flags"
        if self.on("monitoring") and _match(name, METRIC_CALLS):
            return "monitoring"
        if self.on("lowlevel") and name.startswith(LOWLEVEL_PREFIXES) and not name.startswith("os.path."):
            return "lowlevel"
        if self.on("stream") and last in {"flush", "close"} and not call.args:
            return "stream"
        return None

    # ---- simple statements (Google's expert function) ----------------------------------
    def stmt_rule(self, s):
        if isinstance(s, (ast.Import, ast.ImportFrom)):
            return "imports"
        if isinstance(s, ast.Pass):
            return "docstring"
        if isinstance(s, ast.Assert) and self.on("debug"):
            return "debug"
        if isinstance(s, ast.Expr):
            v = s.value
            if isinstance(v, ast.Constant):
                return "docstring"
            if isinstance(v, ast.Await):
                v = v.value
            if isinstance(v, ast.Call):
                return self.call_rule(v)
            return None
        if isinstance(s, ast.Raise) and self.on("not-implemented") and s.exc is not None:
            exc = s.exc.func if isinstance(s.exc, ast.Call) else s.exc
            if dotted(exc) in {"NotImplementedError", "AssertionError"}:
                return "not-implemented"
        if isinstance(s, ast.Assign) and isinstance(s.value, ast.Call):
            name = dotted(s.value.func) or ""
            if self.on("logging") and name in {"logging.getLogger", "getLogger", "structlog.get_logger"}:
                return "logging"
        return None

    # ---- compound statements that are arid as a whole (by their header) ----------------
    def header_rule(self, s):
        if isinstance(s, ast.If):
            t = s.test
            src = ast.unparse(t)
            if self.on("main-guard") and src.replace('"', "'") in {"__name__ == '__main__'", "'__main__' == __name__"}:
                return "main-guard"
            if self.on("type-checking") and src in {"TYPE_CHECKING", "typing.TYPE_CHECKING"}:
                return "type-checking"
            if self.on("version-check") and "sys.version_info" in src:
                return "version-check"
            if self.on("cached-lookup") and _cached_lookup(s):
                return "cached-lookup"
        return None


def _cached_lookup(s):
    t = s.test
    if not (isinstance(t, ast.Compare) and len(t.ops) == 1 and isinstance(t.ops[0], ast.In)):
        return False
    cont = ast.unparse(t.comparators[0])
    key = ast.unparse(t.left)
    if len(s.body) != 1 or s.orelse:
        return False
    b = s.body[0]
    return (isinstance(b, ast.Return) and isinstance(b.value, ast.Subscript)
            and ast.unparse(b.value.value) == cont and ast.unparse(b.value.slice) == key)


# ---- progress bars (D-050) ---------------------------------------------------------------
# A statement like `bar.update()` is not worth a test, in the same way as a logging call, but
# only when `bar` can be traced, inside the same file, to a call of a known progress-bar
# constructor: assigned from it, bound by `with ... as bar`, or passed as an argument at every
# call site of a function defined in the file. Never by the variable's name. If any binding of
# the name cannot be traced, nothing is filtered.
PROGRESS_CTORS = {
    "tqdm.tqdm", "tqdm.trange", "tqdm.auto.tqdm", "tqdm.auto.trange", "tqdm.notebook.tqdm",
    "tqdm.notebook.trange", "tqdm.std.tqdm", "tqdm.std.trange", "tqdm.rich.tqdm", "tqdm.rich.trange",
    "tqdm.asyncio.tqdm", "tqdm.asyncio.trange", "tqdm.contrib.telegram.tqdm",
    "rich.progress.Progress", "click.progressbar", "alive_progress.alive_bar", "progressbar.ProgressBar",
}
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


class _Progress:
    def __init__(self, tree):
        self.tree = tree
        self.scope_of = {}        # node -> enclosing scope (Module or function def)
        self.parent_scope = {}    # scope -> enclosing scope (class scopes are skipped, as in Python)
        self.binds = {}           # scope -> {name: [binding]}
        self._walk(tree, tree, None)
        self._memo = {}

    def _bind(self, scope, name, kind):
        self.binds.setdefault(scope, {}).setdefault(name, []).append(kind)

    def _targets(self, scope, t, kind):
        if isinstance(t, ast.Name):
            self._bind(scope, t.id, kind)
        elif isinstance(t, (ast.Tuple, ast.List)):
            for e in t.elts:
                self._targets(scope, e, ("other",))
        elif isinstance(t, ast.Starred):
            self._targets(scope, t.value, ("other",))

    def _walk(self, node, scope, cls):
        for ch in ast.iter_child_nodes(node):
            self.scope_of[ch] = scope
            if isinstance(ch, _FUNCS):
                bscope = cls if cls is not None else scope     # a method is bound in its class
                self._bind(bscope, ch.name, ("def", ch))
                self.parent_scope[ch] = scope
                a = ch.args
                params = list(getattr(a, "posonlyargs", [])) + list(a.args)
                for i, arg in enumerate(params):
                    self._bind(ch, arg.arg, ("param", ch, i, arg.arg))
                for arg in a.kwonlyargs:
                    self._bind(ch, arg.arg, ("param", ch, None, arg.arg))
                for arg in (a.vararg, a.kwarg):
                    if arg is not None:
                        self._bind(ch, arg.arg, ("other",))
                for d in ch.decorator_list + [x for x in a.defaults + a.kw_defaults if x is not None]:
                    self.scope_of[d] = scope
                    self._walk(d, scope, cls)
                for st in ch.body:
                    self.scope_of[st] = ch
                    self._walk_stmt(st, ch)
                continue
            if isinstance(ch, ast.ClassDef):
                self._bind(cls if cls is not None else scope, ch.name, ("other",))
                self._walk(ch, scope, ch)   # class bodies: names bound there do not reach methods
                continue
            if isinstance(ch, ast.Lambda):
                continue
            self._walk_node(ch, scope, cls)

    def _walk_stmt(self, st, scope):
        self._walk_node(st, scope, None)

    def _walk_node(self, ch, scope, cls):
        bscope = cls if cls is not None else scope   # bindings in a class body belong to the class
        if isinstance(ch, ast.Assign):
            for t in ch.targets:
                self._targets(bscope, t, ("assign", ch.value) if isinstance(t, ast.Name) else ("other",))
        elif isinstance(ch, (ast.AnnAssign, ast.AugAssign)):
            self._targets(bscope, ch.target, ("assign", ch.value) if isinstance(ch, ast.AnnAssign) and ch.value is not None else ("other",))
        elif isinstance(ch, (ast.With, ast.AsyncWith)):
            for it in ch.items:
                if it.optional_vars is not None:
                    self._targets(bscope, it.optional_vars, ("with", it.context_expr))
        elif isinstance(ch, (ast.For, ast.AsyncFor, ast.comprehension)):
            self._targets(bscope, ch.target, ("other",))
        elif isinstance(ch, (ast.Import, ast.ImportFrom)):
            for a in ch.names:
                if isinstance(ch, ast.Import):
                    local = a.asname or a.name.split(".")[0]
                    full = a.name if a.asname else a.name.split(".")[0]
                else:
                    if ch.level or not ch.module:
                        self._bind(bscope, a.asname or a.name, ("other",))
                        continue
                    local, full = a.asname or a.name, ch.module + "." + a.name
                self._bind(bscope, local, ("import", full))
        elif isinstance(ch, ast.NamedExpr):
            self._targets(bscope, ch.target, ("other",))
        elif isinstance(ch, (ast.Global, ast.Nonlocal)):
            for n in ch.names:
                self._bind(bscope, n, ("other",))
        elif isinstance(ch, ast.ExceptHandler) and ch.name:
            self._bind(bscope, ch.name, ("other",))
        self._walk(ch, scope, cls)

    def _lookup(self, name, scope):
        s = scope
        while s is not None:
            if name in self.binds.get(s, {}):
                return s, self.binds[s][name]
            s = self.parent_scope.get(s)
        return None, None

    def full_name(self, expr, scope):
        """'tqdm.auto.tqdm' for a Name/Attribute chain whose first name is an import, else None."""
        parts = []
        while isinstance(expr, ast.Attribute):
            parts.append(expr.attr)
            expr = expr.value
        if not isinstance(expr, ast.Name):
            return None
        _, bs = self._lookup(expr.id, scope)
        if not bs or len(bs) != 1 or bs[0][0] != "import":
            return None
        return ".".join([bs[0][1]] + list(reversed(parts)))

    def is_ctor_call(self, e, scope):
        return isinstance(e, ast.Call) and self.full_name(e.func, scope) in PROGRESS_CTORS

    def is_bar(self, name, scope, depth=0):
        s, bs = self._lookup(name, scope)
        if not bs or depth > 20:
            return False
        key = (id(s), name)
        if key in self._memo:
            return self._memo[key]
        self._memo[key] = False      # a cycle is not a trace
        ok = all(self._traced(b, s, depth) for b in bs)
        self._memo[key] = ok
        return ok

    def _traced(self, b, scope, depth):
        kind = b[0]
        if kind in ("assign", "with"):
            return self.is_ctor_call(b[1], scope)
        if kind == "param":
            func, idx, argname = b[1], b[2], b[3]
            sites = self._call_sites(func)
            if not sites:
                return False
            for call, cscope in sites:
                arg = None
                if idx is not None and idx < len(call.args) and not any(isinstance(x, ast.Starred) for x in call.args[:idx + 1]):
                    arg = call.args[idx]
                for kw in call.keywords:
                    if kw.arg == argname:
                        arg = kw.value
                if not self._is_bar_expr(arg, cscope, depth + 1):
                    return False
            return True
        return False

    def _is_bar_expr(self, e, scope, depth):
        if isinstance(e, ast.Name):
            return self.is_bar(e.id, scope, depth)
        return e is not None and self.is_ctor_call(e, scope)

    def _call_sites(self, func):
        """Calls `name(...)` in the file where `name` resolves to this function definition."""
        out = []
        for n in ast.walk(self.tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == func.name:
                sc = self.scope_of.get(n)
                s, bs = self._lookup(func.name, sc)
                if bs and all(b[0] == "def" for b in bs) and any(b[1] is func for b in bs) and len(bs) == 1:
                    out.append((n, sc))
                elif bs and any(b[0] == "def" and b[1] is func for b in bs):
                    return []     # the name is bound more than once: cannot be traced
        return out

    def stmt_is_progress(self, s):
        if not isinstance(s, ast.Expr):
            return False
        v = s.value.value if isinstance(s.value, ast.Await) else s.value
        if not isinstance(v, ast.Call):
            return False
        f = v.func
        scope = self.scope_of.get(s)
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
            return self.is_bar(f.value.id, scope)
        if isinstance(f, ast.Name):
            return self.is_bar(f.id, scope)       # alive_bar: `bar()`
        return False


def progress_statements(tree):
    """Statements that only move a traced progress bar (D-050)."""
    pa = _Progress(tree)
    return {s for s in ast.walk(tree) if isinstance(s, ast.Expr) and pa.stmt_is_progress(s)}
