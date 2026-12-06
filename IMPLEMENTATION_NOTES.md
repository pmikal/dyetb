# IMPLEMENTATION_NOTES

What dyetb implements from five papers, what it defers, and what does not apply to a local tool, with the papers' own section numbers. Step 0 of SPEC Version 4.

**Rule for every other document:** dyetb says it does what Google or Meta do only where a row below, marked **implement**, backs it.

---

## 0. Sources and how they were read

| Key | Paper | Version read | Full text? |
|---|---|---|---|
| **TSE** | Petrović, Ivanković, Fraser, Just. *Practical Mutation Testing at Scale: A view from Google.* arXiv 2102.11378 | arXiv v2, 26 Feb 2021, 22 pp. incl. Appendix A (not the typeset IEEE TSE version) | **Yes** |
| **SEIP** | Petrović, Ivanković. *State of Mutation Testing at Google.* ICSE-SEIP 2018, DOI 10.1145/3183519.3183521 | research.google.com/pubs/archive/46584.pdf, 9 pp. incl. Appendix A | **Yes** |
| **ACH** | Foster, Gulati, Harman, Harper, Mao, Ritchey, Robert, Sengupta. *Mutation-Guided LLM-based Test Generation at Meta.* arXiv 2501.12862 (FSE Companion '25) | arXiv v1, 12 pp. | **Yes** (Fig. 2 is an image with no text; Fig. 1 rebuilt from its labels) |
| **H&C** | Harman, O'Hearn, Sengupta. *Harden and Catch for Just-in-Time Assured LLM-Based Software Testing: Open Research Challenges.* arXiv 2504.16472 (FSE Companion '25 keynote) | arXiv v2, 17 pp. | **Yes** (Fig. 1 Venn diagram is an image) |
| **VP** | Vera-Pérez, Danglot, Monperrus, Baudry. *A comprehensive study of pseudo-tested methods.* arXiv 1807.05030 (EMSE 2019) | arXiv v2, 33 pp. (not compared with the journal version) | **Yes** |

**Corrections to the owner's brief:**
- H&C has three authors (Harman, O'Hearn, Sengupta), not "Harman et al.".

**Process:**
- One reading session per paper group, plus one session that surveyed mutation engines.
- Each wrote detailed notes with verbatim quotes, now in `docs/sources/`:
  - `google.md`
  - `meta.md`
  - `vera-perez.md`
  - `engines.md`
- A separate session that wrote none of the notes then checked them (`docs/sources/check-report.md`):
  - It searched for all 500 quoted strings in the extracted text.
  - It compared each cited section number with the heading above the passage.
  - It re-read every **implement** item and every reported number.
- **Result of the check:**
  - The quotes, numbers and verdicts hold.
  - There was one inexact quote (VP §2.2; same meaning).
  - There were three mis-sectioned citations, all corrected below:
    - TSE's "eligible for mutation" sentence is in the §2 introduction.
    - SEIP's codebase size is in §2.2 and §3.
    - ACH's 32% figure is "classes with any TestGen-LLM test", not classes with a mutant-killing test.
  - It also flagged one inconsistency in a paper: ACH §5.3 says 61% of equivalent mutants are comment-only, but its Table 5 gives 93/137 ≈ 68%.
- The PDFs and extracted text are kept outside the repo (`scratch/step0/papers/`, not committed: copyright).

---

## 1. Google: mutation testing on changes → `dyetb check`

**Legend:** **I** = implement · **D** = defer · **N/A** = does not apply to a local tool. Row ids (G1…, M1…, V1…) are this file's own; paper keys are TSE, SEIP, ACH, H&C, VP.

### 1.1 What is broken

| # | Mechanism (paper's) | Where | dyetb | Reason |
|---|---|---|---|---|
| G1 | Mutate only lines changed in the change under review | TSE §1, §2.1; SEIP §3 | **I** | Core of `dyetb check --base`. Changed lines come from `git diff -U0`. |
| G2 | Only lines covered by at least one test; coverage is computed first | TSE §2 intro, §2.1–§2.2; SEIP §3 | **I** | Per-test coverage map from the Part A instrument's coverage contexts. Unreached changed lines are reported as such (the owner's rule; it matches the paper). |
| G3 | Run only the tests that cover the mutated line | TSE §2.1; SEIP §2.3.2 | **I** | Engine requirement E2. |
| G4 | At most **one mutant per line**. If it is killed, no other is tried. | TSE §2.2, §4.1, §5.3; SEIP §3 ("clutters the code review interface") | **I** | The owner asked for "at most one shown per line". The paper is stricter: one *generated* per line. dyetb follows the paper. |
| G5 | Operator for a line: shuffle the operators, use the first that applies | TSE §4.1 (Listing 2); SEIP §3 | **I** | The shuffle is seeded from file, line and line text, so re-runs show the same break (see G14). |
| G6 | Targeted operator order learned from history (MinHash over AST contexts); +40% survival, +50% "please fix" | TSE §4.2–§4.5, §5.5 | **D** | Needs millions of past mutants. A local tool starts with none. |
| G7 | Operators AOR, LCR, ROR, UOI, SBR (Mothra). Python UOI is written as a binary `+1`/`-1`. | TSE §2.2, Table 1; SEIP §3, Fig. 3 | **I** | Python `ast`: `BinOp`, `BoolOp`, `Compare`, `x±1` / `not b`, and statement → `pass`. |
| G8 | ABS dropped as unproductive | TSE §2.2; SEIP §3 | **I** | dyetb has no ABS operator. |

### 1.2 What is skipped (arid code)

| # | Mechanism (paper's) | Where | dyetb | Reason |
|---|---|---|---|---|
| G9 | **Unproductive** mutant: equivalent, or killable but not worth a test. **Arid** node: one whose mutants would be unproductive. | TSE §1, §2, App. A; SEIP §4 | **I** | The filter's definition. User-facing text says "not worth a test". |
| G10 | arid(N) = expert(N) for simple nodes. A compound node is arid iff all its parts are, so an `if` whose body is only logging is skipped, condition included. | TSE §3.1 Eq. 1; SEIP §4.1, App. A.1 | **I** | Bottom-up `ast` visitor. |
| G11 | Arid nodes are labelled **before** mutation and never generated | TSE §2.2 | **I** | The owner wrote "filter before reporting". The paper filters before generating, which is cheaper and gives the same result. dyetb does that. Feedback marks (G17) apply at report time. |
| G12 | Rules: logging (call name starts `log` or receiver is `logger`); time (sleep, deadlines, waits); flags; monitoring; low-level APIs (Python `os`, `shutil`); memory and capacity; stream flush and close; cached lookups; `x != 0`, null compares, float equality boundaries, `len(x) > 0`, `zip` args, infinity; trivial methods; `==` vs equivalence; acceptable bounds | TSE §3.2, App. A.1.1–A.1.24; SEIP App. A.1 | **I** for the rules with a direct Python form. **D** for memory and capacity, gate constants, early exit, `min`/`max` bounds and programming-model frameworks (unsound and guessy). | One rule file, `dyetb/filter_rules.py`. Each rule carries its paper reference, a category (G13) and whether it is sound or unsound (G16). |
| G13 | Four rule categories: uncompilable, equivalent, unproductive-but-killable, redundant | TSE §3.2, Table 2 | **I** | Category tags only. |
| G14 | Python-specific rules: `if __name__ == '__main__'`; `print`; `assert`; default argument values | SEIP App. A.2.5 | **I** | Default argument values become a rule that is on by default and can be turned off. SEIP says it may reflect Google's own style. |
| G15 | Python-specific rules: `NotImplementedError` in abstract methods; `AssertionError`; `sys.version_info` checks; explicit `return None` paths. Also blanket `ValueError` raises. | TSE App. A.4 | **I** for all except `ValueError`. **D** for `ValueError`. | Python projects often test `ValueError` on purpose with `pytest.raises`, so blanket suppression would hide useful findings. |
| G16 | Unsound rules (fuzzy name matching) are accepted and gave the biggest gains. Logging, time and flags rules alone took usefulness from about 15% to 80%. | TSE §3.2.5 | **I** | Rules are marked unsound where they are. The logging, time and flags rules ship first. |

### 1.3 How findings are shown and fed back

| # | Mechanism (paper's) | Where | dyetb | Reason |
|---|---|---|---|---|
| G17 | Developers click "Please fix" or "Not useful". The rule owners **manually** generalise not-useful feedback into new rules. Automatic rule inference was future work in 2018 and is not reported as done in 2021. | TSE §2.4, §3.1, §5.1; SEIP §2.3.1, §4.1, §6 | **I** (manual form) | `dyetb mark <id> not-useful`, stored in `.dyetb/marks.jsonl` in the repo. A mark suppresses that finding id in later runs. dyetb may *suggest* a general rule, but a person accepts it into config. Any automatic generalisation would be dyetb's own, not Google's. |
| G18 | Cap on **reported** mutants: at most 7 × the number of files in the change, picked at random from the survivors | TSE §2.3 (not in SEIP) | **I** | `max_findings = 7 × changed files`, with a seeded random pick when there are more survivors than that. |
| G19 | Findings appear in code review next to the line and do not block submission | TSE §2.4; SEIP §3 | **I** in spirit; **N/A** for Critique itself | Plain text next to the file and line, plus JSON. The exit code is 1 when there are findings, so CI can *choose* to block. Google's default does not block; the README says so. |
| G20 | Mutation re-runs on every snapshot. Redundant mutants are suppressed so a finding does not alternate between variants. | TSE §3.2.4 | **I** | Deterministic choice per line (G5). Stable finding id = hash of file, enclosing function, operator and normalised line text. |
| G21x | SEIP warns that a separate binary the developer must run "drastically" reduces use | SEIP §5.4 | **D** | dyetb *is* a separate binary. A pre-commit or CI integration comes later. The README states this limit. |

### 1.4 How Google measured success

| # | Mechanism (paper's) | Where | dyetb | Reason |
|---|---|---|---|---|
| G22 | Usefulness = share of surfaced mutants *with feedback* marked useful: TSE 82% (80→89% after rollout); SEIP 75%. No survey, only clicks. | TSE §5.1; SEIP §5.4 | **I** as Step 4d's method | Step 4d marks drawn findings "worth writing a test for" or "not". That is the same question, asked of a sample instead of from clicks. |
| G23 | Python had the **lowest** usefulness of all languages: 70.6% against Java's 87.2% | TSE §5.4 | — | See §6, item 1. |
| G24 | Median mutants per change: 820 (all), 77 (one per line), **7** (arid filter plus one per line) | TSE §5.2, Table 5 | — | For the README. dyetb reports its own counts per commit in 4c. |
| G25 | Not described in either paper: per-mutant timeouts, flaky-test handling, wall-clock or CPU cost (SEIP says only "within minutes"), coupling to real faults (both only cite Just et al. 2014) | — | — | dyetb's own choices (§5). dyetb cannot cite Google for these. |
| G26 | Whole-codebase mutation score rejected as too expensive and "neither concrete nor actionable" | TSE §2; SEIP §2.2 | — | `dyetb audit` has **no** Google backing. Its first line lists sampled survivors and leads with no score. |

---

## 2. Meta: mutation-guided test acceptance → `dyetb keep`

| # | Mechanism (paper's) | Where | dyetb | Reason |
|---|---|---|---|---|
| M1 | Pipeline: concern text → LLM writes mutants → keep those that build and that existing tests do **not** catch → drop identical, then LLM-judged equivalent → LLM writes tests → keep tests that build, pass on the original and fail on the mutant → human code review | ACH §2, Fig. 1, Table 1 | **I** for the acceptance half (the plain command). **I, optional** for the mutant and judge half (model mode, off by default). | `dyetb keep` checks a test that someone else wrote: an agent or a person. dyetb writes no tests itself. |
| M2 | Three **boolean guarantees**: (1) builds; (2) passes, and consistently (non-flaky); (3) catches a fault no existing test catches | ACH §1; H&C §2.5 | **I** as hard gates | (1) The test file is collected. (2) It passes N times on the real code (N is dyetb's own choice, §5). (3) It fails on at least one break that the existing suite lets survive. |
| M3 | (3) holds **by construction**: only mutants the existing tests miss are used | ACH §1, Fig. 1 | **I** | The candidate's targets are the survivors of the existing suite on the code the test reaches. |
| M4 | Number of runs for "consistently": **not stated** in either paper | ACH §1; H&C §2.5 | — | dyetb's own choice (§5). |
| M5 | Aspirational, not gated: relevant to the concern; follows the existing test style | ACH §1 | **D** | Neither can be verified. Left to the human reviewer. |
| M6 | Coverage is reported, never required. 49% of the accepted mutant-killing tests added no line coverage. | ACH §1, §6, Table 8; H&C §2.5, §3.1 | **I** (information only) | |
| M7 | Show the killed mutant to the reviewer as an example of the fault the test catches | ACH §4.1–§4.2 | **I** | An accepted test prints the diff of each break it alone catches. |
| M8 | LLM writes **few, realistic** mutants tied to a concern, one per method in a whole-class rewrite, marked `// MUTANT <START>/<END>` | ACH §2–§3, Table 1 | **I, optional** (model mode) | **Differs:** one mutant per *function*, so that "which break did the test catch" has one answer. Without a model, dyetb uses Google's five operators (G7) plus VP's body replacements (V3). Meta does not describe a no-model mode. |
| M9 | Equivalent mutants: drop exact duplicates, then strip comments the generator added, then an LLM judge. Precision is valued over recall. Judge P/R: 0.79/0.47 (unsure counted as equivalent); 0.97/0.44 (unsure left out); 0.95/0.96 with identical-code and comment-stripping preprocessing. | ACH §5.2–§5.3, Tables 5–6 | **I**: syntax-tree comparison always. **I, optional**: the judge. | The syntax-tree comparison removes identical and comment-only mutants with no model. The judge discards only on a confident "yes"; "unsure" is kept, as in the 0.97-precision setting. The judge can label a break; it can never make dyetb accept a test. |
| M10 | Engineers review tests, not mutants. A mutant shown with an accepted test was killed, so it cannot be equivalent. | ACH §5.1 | **I** | Only survivor lists can contain equivalent breaks, and dyetb labels them "may be equivalent". |
| M11 | Stop after the first useful mutant per class | ACH §3, fn. 3 | **D** | A fleet-wide cost choice. `dyetb keep` checks every break in the reached code. |
| M12 | Relevance pre-screening was abandoned because engineers accepted "irrelevant" tests anyway | ACH §4.2 | **I** (the lesson) | dyetb does not reject a test that catches a break just because it looks unrelated. |
| M13 | Hardening vs catching. A test that **fails** on the current code may have caught a real bug: the "Regression Only Trap" and the regression oracle. | H&C §1, §3.3, §3.6 | **I** (wording) | The reason "fails on the real code" says: "either the test is wrong or it has found a real bug; a person decides." It does not call the test junk. |
| M14 | Weak vs strong hardening (Defs 6–7). A tool can check *weak* hardening: it passes now and fails on a plausible bad change. Whether the assertion is *right* needs an oracle. | H&C §3.3 | **I** (wording) | dyetb claims weak hardening only, relative to its breaks. Every `keep` output says it does not check that the assertion is correct. |
| M15 | "Does not regress" only holds if existing tests and code are untouched and tests are independent | H&C §2.2–§2.3, §3 | **I** | Basis for the agent hook's read-only protection. dyetb also runs the new test once inside the full suite to catch interference (dyetb's own addition). |
| M16 | Run the new test on the parent revision too: land / report / discard table | H&C §5.2, Table 3 | **D** | A strong candidate for after Step 4. `--base` support for `keep`. |
| M17 | Real-time budget: results before the first human review (median 1.75 h, about 8 h target) | H&C §2.4 | **N/A** | An agent hook needs seconds to a minute. Measured in 4e. |
| M18 | Engineer acceptance: 73% of 191 reviewed tests; about 36% privacy-relevant; WhatsApp 56%, Messenger 90% (text says 89%) | ACH §4.2, Table 4 | — | For the README, with the context (Kotlin, Android, privacy concerns). |
| M19 | Mutants made on the fly and discarded; LLM mutants are "bimodal" for equivalence; open problems | ACH §5.2, §8 | **I** (cache keyed on source hash) | |
| M20 | Precision metric R@P with p = 0.8; JiTTest categories; Research Challenges 1–4 | H&C §3.5, §4–§6 | **N/A** | Research items. |

---

## 3. Vera-Pérez: pseudo-tested methods → `dyetb audit` line 2

| # | Mechanism (paper's) | Where | dyetb | Reason |
|---|---|---|---|---|
| V1 | Pseudo-tested: "the test suite covers the method and does not assess any of its effects". In practice, no test fails when the body is removed. | §2.1 Def. 3; Abstract | **I** | Audit line 2, "code that only looks tested". |
| V2 | Covered = at least one test runs part of the body. Required = at least one effect is checked. | §2.1 Defs 2, 4 | **I** | dyetb never calls the complement "tested"; it says "at least one test notices". |
| V3 | Body stripped; each variant run separately; flagged only if **no** variant makes any covering test fail | §2.2, Alg. 1 | **I** | Runs stop at the first variant caught, because one is enough to make the function "required" (§5). |
| V4 | Values: void → strip; reference → null; boolean → true and false; integers → 0 and 1; float → 0.0 and 0.1; String → "" and "A"; array → empty array | §2.2, Table 1 | **I** with a Python mapping | `None` for functions that return nothing or anything not covered below. `True`/`False`; `0`/`1`; `0.0`/`0.1`; `""`/`"A"`. Empty list, tuple, set or dict where the annotation or the return expressions show a container: the paper has only arrays, so the other containers are dyetb's extension. Where there is no annotation, the type is inferred from the `return` expressions (dyetb's own; Java always has a type). |
| V5 | Exclusions: constructors and static initialisers; uncovered methods; `hashCode`; simple getters and setters; deprecated methods; empty void methods; methods returning a literal constant; compiler-generated methods | §3.3 | **I** | `__init__`/`__new__`/`__post_init__`; `__hash__`; `return self.x` / `self.x = v`; `@deprecated`; `pass`/`...`/docstring-only bodies; a single `return <literal>`; generated methods have no source anyway. The paper does **not** exclude `toString`/`equals`, so dyetb keeps `__repr__`/`__eq__`. |
| V6 | Not in the paper; dyetb's own skips | — | **I** (dyetb's own) | `@abstractmethod`, `@overload`, Protocol members, bodies that only `raise NotImplementedError`, and attribute dunders. Generators get an empty-generator variant. |
| V7 | Descartes, a PITest extension, runs only the covering tests | §2.2 | **N/A** (Java) | The design carries over through engine requirement E2. |
| V8 | Prevalence: 2,540 of 28,808 methods analysed (9%) in 21 Java projects; per project 1–46% | §4.1, Table 3 | — | The README must not present these as expected Python rates (§5 threat: Java only). |
| V9 | Developers judged **30 of 101** sampled pseudo-tested methods (30%) worth more testing. The authors say zero is not a reasonable target. | §4.4, Table 4 | **I** (framing) | Audit line 2 is a list of hints, not a CI failure. See §6, item 2. |
| V10 | Killed mutants inside pseudo-tested methods are mostly caught by a crash, not an assertion | §4.2.1 | **D** | A later report detail: "caught only by an error". |
| V11 | Unit and integration tests treated alike | §5 | **I** | All tests count, as Part A already does (DEV-006). |
| V12 | No runtime cost reported | — | — | dyetb measures its own (4e). |

---

## 4. Where dyetb differs from the papers (seed of the README section)

1. **Python only, local, one developer, no history.** Google's rules were tuned on Google code and feedback (TSE App. A). Meta's results are for Kotlin and Android with privacy concerns. VP's results are for Java.
2. **No learned operator order** (G6, deferred). The pick is a seeded shuffle, as in SEIP and TSE §4.1.
3. **Rule growth from feedback is manual**, as at Google (G17). Local marks suppress single findings.
4. **Not shown in code review** (G19). Findings go to the terminal, JSON and an exit code. Whether CI blocks is the user's choice.
5. **`dyetb keep` checks tests; it does not write them** (M1). The model mode is off by default. Without a model, breaks come from rules, not from an LLM.
6. **One mutant per function in model mode**, not Meta's whole-class rewrite (M8).
7. **The number of passing runs for "non-flaky" is dyetb's own.** Neither Meta paper gives one (M4).
8. **The "only repeats what other tests catch" reason is dyetb's own wording.** In Meta's design this case cannot occur, because the targets are already only survivors (M3). In dyetb it is the outcome when a test catches only breaks the existing suite already catches.
9. **`dyetb audit` is not a Google practice.** Google rejected whole-codebase scoring (G26). Audit lines 1, 3, 4 and 6 are dyetb's own. Line 2 is VP. Line 5 is the Part A instrument.
10. **Python body-replacement values and exclusions are adapted** from VP's Java table (V4–V6). The adaptations are marked as dyetb's own.
11. **Mutation runs a copy of the repo with one break applied at a time**, not a temporary version-control state (TSE §2.3). The effect is the same.

---

## 5. Choices the papers do not make (dyetb's own, stated as such)

| Choice | dyetb's value | Why |
|---|---|---|
| Passing runs required by `keep` on the real code | **5 runs**, all must pass, each in a new process | Meta says only "consistently" (M4). Five is cheap for a single test. |
| Flaky in `audit` | The result differs across **three** identical runs | The owner's definition (Step 3, line 4). |
| Caught | A covering test that passed on the real code fails, errors or times out with the break applied. Import errors caused by the break count as caught, but are labelled. | Standard practice. TSE is silent on timeouts (G25). |
| Per-break timeout | max(5 s, 10 × clean time of the tests being run) | Not in the papers. |
| Kill matrix | Every covering test is run against every break, with no stop at the first failure | Needed for E3, `keep` and audit line 3. Simple and correct before fast. `check` may stop at the first failure later as a speed option. |
| Audit sample sizes | Seeded and stated in the report | Owner: "sampled". |

---

## 6. Things the owner should know before Step 1 (no threshold is changed)

1. **The 16-of-20 target is above Google's own figure for Python.**
   - Google reports 82% useful over all languages, and **70.6% for Python**, the lowest of any language (TSE §5.4).
   - 16 of 20 is 80%.
   - Google reached its figures after years of rules tuned from more than 20,000 developers' feedback.
   - dyetb starts with a first rule set and no feedback.
   - The threshold stands as fixed. This is context for reading the result.
2. **Pseudo-tested findings are mostly not worth a test, per their own authors.** Developers judged 30% of sampled ones worth acting on (V9). Audit line 2 will be presented as hints.
3. **Equivalent breaks cannot be removed fully without a model.** Google prevents the common kinds with rules (TSE §3.2.2). Meta uses a judge (M9). Without a model, some survivors will be equivalent. dyetb labels them "may be equivalent".

---

## 7. Engine decision

**Requirements:** see SPEC §4.
- **E1:** breaks limited to given lines or functions.
- **E2:** only the tests that reach the broken code are run.
- **E3:** a record of which test caught which break.
- **E4:** one new test run against chosen breaks.

**Survey:** `docs/sources/engines.md`. Tools read in source and, where possible, run in Docker.

| Tool | E1 | E2 | E3 | E4 | Notes |
|---|---|---|---|---|---|
| mutmut 3.9.0 | partly (functions yes; lines can only be excluded) | yes, per function | **no**: `.meta` keeps only exit code and duration; tests run with `-x`; the source has a TODO for this | **no**: only a config hack that resets other results | Phase 0's "regenerates every run" is **wrong** for 3.9.0: unchanged files are skipped. The other two Phase 0 findings hold. |
| cosmic-ray 8.9.0 | partly (lines) | no | no | yes, one mutant at a time | Rewrites the file on disk |
| pytest-gremlins 1.15.0 | partly (files) | yes, per line | **no**: `killing_test` is always "unknown" | partly | Import hook, one subprocess per mutant |
| poodle 1.4.0, mutation 0.6.0 | partly | no | no | partly | |
| mutatest, MutPy, mutahunter | — | — | — | — | Crashes on 3.12; or unmaintained (≤3.7); or AGPL and needs an LLM |

**Decision: a thin engine in dyetb. No existing tool is used as the engine.**
- No tool meets E3.
- mutmut, the closest, fails E3 and E4 and cannot choose lines (E1 partly).
- Using it for `check` alone and a second engine for `keep` would mean two sets of operators and two notions of "caught".
- What dyetb takes from mutmut instead: nothing at run time. The operator list follows G7 and V4, not mutmut's.

**The thin engine:**
1. **Map.** One instrumented pytest run with per-test coverage contexts. This reuses the Part A instrument's coverage switching, run in trace mode with nothing blocked. It gives line → covering tests, each test's clean result and its duration.
2. **Breaks.** Python `ast` operators: G7's five, plus VP's body replacements for audit line 2. The arid filter (G10–G16) runs before generation. Each break is one node change, written back with `ast.unparse` of the changed function only, so the rest of the file keeps its text. Breaks that fail to compile are discarded (TSE §3.2.1).
3. **Run.** For each break:
   - work on a private copy of the repo (never the subject's tracked files);
   - write the broken file;
   - run the covering tests by node id in a new pytest process, with `PYTHONDONTWRITEBYTECODE=1` and a fresh `PYTHONPYCACHEPREFIX`, so stale bytecode can never mask a break;
   - record each test's outcome (E3);
   - restore the file.
4. **Keep.** Run the candidate test 5 times on the real code. Then run it alone against the survivors of the existing suite within the code it reaches (E4), using the same runner.
5. **Budget.** Breaks run in a seeded order until the time budget is used. The report states breaks tried out of breaks possible.

**Measured speed** (engine survey, toy project; Apple Silicon Mac, Docker Desktop 10 CPU / 8 GB; the Docker VM had load around 3, so absolute figures carry ±2–3×):

| Method | Seconds per break |
|---|---|
| Plain `pytest` on one test file | 0.47 |
| Thin engine (rewrite plus one pytest process per break) | 0.34 |
| Fork from a parent that has already imported pytest | 0.11 |
| In-process re-run | 0.035 |
| mutmut | about 29 breaks per second (fork plus trampolines) |

On real repos the cost is dominated by importing the project and its test setup. The fork server is the known speed-up and is **deferred** until the engine is correct. Real-repo speed is reported in Step 4e.

---

## 8. Open after Step 0

- SPEC V4-1 (engine): decided above, subject to the owner's go.
- SPEC V4-2 (caps and filter rules): 7 × changed files (row G18); one per line (G4); rules per §1.2.
- The model mode's provider, prompts and cost are fixed when Step 2 is built. Off by default.
