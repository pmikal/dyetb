# How test intelligence works, and where it can be wrong

## Data flow

```
pytest process ──► record file (immutable JSONL) ──► merge ──► index (SQLite) ──► select / reuse ──► plan ──► pytest
   any number, any machine                         any order        one file          compares the index with a tree
```

An **observation** is: test T, in environment E, gave outcome O, having depended on these *units* with these content hashes, these data files and folders.
Nothing is ever "invalidated". An observation either matches the tree asked about or it does not. So old, branched, rebased, out-of-order and duplicate records
are harmless; stale evidence only matches less often. Renaming a file makes its units new, and tests that used them run.

A **unit** is a top-level function or method (with the code nested in it), or a module's import-time code (`<module>`: everything outside function bodies, with function headers and class bodies).
Hashes are over tokens, so comments and formatting do not count. Function level was chosen over line level because line tracing cost several times more in our measurements and a line set is of no use once lines have moved.

## What counts for a test

- code that ran in its setup, call and teardown;
- code that ran in the fixtures of wider scope that it uses, in their setup and their teardown;
- import-time code of the modules that importing its file and its `conftest.py` files runs, with every function, file and variable that code used while it ran (`X = load()`). This is kept per module, so it counts for every test that has the module, whichever test file imported it first. Only what had run when the import ended belongs to it;
- the modules imported by import statements inside functions, for the tests that ran the function, and so on through what those imports run;
- modules that were loaded but that no import statement explains (loaded by name, by a plugin): they count for every test of the process;
- code that `conftest.py` hooks ran before and between tests: it counts for every test of the session;
- code that filled shared state it reads. A value computed once per process is computed in the first test that needs it, so what *that* function reached counts for every later test that can see the value. These forms are recognised: functions memoized by a decorator, functions that assign module globals, functions that look at a container or attribute and do work only when it is empty (`if k not in self.cache: ...`), also through a local name (`d = self.cache`), and functions that leave the filling to a function they call (`if not TABLE: load()`), when a function of the same file is seen to write what was checked or it is handed over as an argument. What a call makes for itself is not shared, unless an inner function that is handed out keeps it. When the cache is an attribute of an instance, it counts only for tests that used an instance made before they began;
- files it opened and folders it listed inside the repository; files that git ignores included;
- the pytest and dependency configuration, the interpreter, installed packages and pytest options.

## The `names` model

A change to a module's import-time code would affect every test that imports it. Under `--model names` the changed bindings are worked out, and a test is affected when code it ran, or import-time code it reaches, names one of them.
Names spread through assignments, base classes, decorators and import aliases. If the change is anything but a plain binding (an unknown decorator or call, a possibly registering base class, a star import, a new import of a project module), the whole module counts, as under `module`. Calls into standard library modules that only compute values, and making an instance of a plain dataclass of the same file, are plain bindings.

## Checks that use the index

`dyetb check` may use an old index, because there it only orders the tests: a detection is confirmed by running it again, with and without the break. An index settles more than order only when it is current for the tree, environment and options; then a surviving break can be called `survived_complete`: every test that the recorded dependencies cannot rule out was run. That claim has the limits below.

## What recording costs

Measured on one large public repo (6,531 tests of about 10 ms each, Python 3.12, one process, 9 runs): 15% more wall time (70 to 81 s), 38% more CPU time, 110 MB more memory. That is above our own target of 10%. The cost is per function and per test, so suites of slower tests pay a smaller share and suites of 1-3 ms tests a larger one. To pay it less often, record on the main branch only.

## Known limits

These can make `select` skip a test that would fail:

1. Shared objects changed by one function and read by *another* (a module-level list one test fills and the next one reads). The forms above are recognised; a cache filled by a function in another file, reached only through a plain call, is not.
2. Existence checks (`os.path.exists`, `stat`) made inside libraries. In project code they are recognised by name.
3. Behaviour that depends on line numbers, source text read without `open`, or on a module being enumerated by a library.
4. Failures that only follow from another test's failure or from the order of tests. The other test is then run and the change is still red, but the list of failures can be shorter than in a full run.
5. Extension modules, templates or services built from the repository's sources by a step outside the test run: only files opened from Python are seen.
6. Clocks, randomness and network: `select` assumes a test that passed keeps passing on unchanged code. `reuse` does not.

Tests that start other processes are never skipped: code in children is not recorded. Not counted as such: a process that a library starts while the library itself is imported, and those of the standard library's `platform` and `ctypes.util`.

A repository whose root `conftest.py` imports most of the package gains less: a change to the import-time code of those modules can affect every test.

Tests that must always run can be run in a separate step without a plan.
