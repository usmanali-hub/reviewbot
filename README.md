# reviewbot

PR reviews with measured precision: a rule-based review bot over unified diffs that only comments on added Python lines, evaluated on 59 labelled synthetic PR diffs against a naive keyword-grep baseline. Python standard library only, no LLM.

## How it works

1. **Diff parser** (`reviewbot/diffparse.py`) — parses git-style unified diffs (also plain `---`/`+++` diffs) into files, hunks and added/removed/context lines with accurate old/new line numbers. Handles new/deleted/renamed/binary files, multiple hunks, `\ No newline at end of file`, and hunk headers without counts.
2. **Rules** (`reviewbot/rules.py`) — ten rules run on **added lines in `.py` files only**; removed and context lines are history, not the author's new code. Line rules run on a comment/string-stripped view of each line (length-preserving), so `eval(` inside a string or comment is not a finding. Whole-file rules use the diff's added+context lines; an AST pass catches mutable defaults in multi-line signatures that the single-line regex cannot see, and findings are deduped by `(file, line, rule)`.

   | Rule | Severity | Catches |
   |---|---|---|
   | `bare-except` | error | `except:` with no exception type |
   | `eval-exec` | error | `eval()` / `exec()` calls (not `obj.eval()`) |
   | `hardcoded-secret` | error | literal assigned to password/secret/api_key/token-style names, AWS access-key IDs, private-key headers; placeholders and env lookups excluded |
   | `sql-string-format` | error | SQL built by f-string, `%`, `.format()` or concatenation into `execute*()`, or f-string SQL assignment |
   | `mutable-default` | warning | `def f(x=[])`, `={}`, `=set()`/`list()`/`dict()` defaults, incl. multi-line signatures |
   | `missing-timeout` | warning | `requests`/`httpx`/`session`/`client` HTTP calls with no `timeout=` anywhere in the (possibly multi-line) call |
   | `long-function` | warning | added function body over the limit (default 40 lines) |
   | `unused-import` | warning | added import whose name never appears in the file's added/context lines (`__init__.py` re-exports, `noqa`, `__future__` excluded) |
   | `todo-fixme` | info | new `TODO`/`FIXME`/`XXX`/`HACK` markers |
   | `debug-print` | info | added `print()` outside test files |

   Every finding carries `file:line`, severity, rule, message and a concrete suggestion. `ReviewConfig` sets a minimum severity, disables rules, changes the function-length limit, and excludes path fragments.
3. **Output** (`reviewbot/review.py`, `reviewbot/cli.py`) — findings sorted error-first, rendered as a markdown review summary (counts by severity, table, suggestions) or JSON. The CLI exits 1 when an error-severity finding survives the filters, so it can gate CI.
4. **Evaluation** (`reviewbot/evaluate.py`) — 59 author-written synthetic diffs with exact gold `(file, line, rule)` labels: 38 gold findings, 25 clean diffs that must yield zero findings, tricky negatives (bad code in removed/context lines, keywords in strings/comments, secrets from the environment, parameterized SQL, timeouts present on a later line), and hard positives the rules are expected to miss (see failure modes), so recall is honest rather than a ceiling artifact. The baseline (`reviewbot/baseline.py`) is naive substring grep over the whole diff — added, removed and context lines, strings and comments included.
5. **Benchmark** (`reviewbot/benchmark.py`) — review latency on a generated 200-file / 20,000-added-line diff (721 KiB).

## Results

Labelled evaluation, fully deterministic. The diffs and labels are self-authored; this proves the rules behave as specified against known labels, not precision on real pull requests.

| System | TP | FP | FN | Precision | Recall | F1 | Clean diffs with zero findings |
|---|---|---|---|---|---|---|---|
| reviewbot | 31 | 3 | 7 | 0.912 | 0.816 | 0.861 | 22/25 |
| naive-grep | 28 | 24 | 10 | 0.538 | 0.737 | 0.622 | 8/25 |

Per rule (precision/recall/F1):

| Rule | reviewbot | naive-grep |
|---|---|---|
| bare-except | 1.00/1.00/1.00 | 1.00/1.00/1.00 |
| debug-print | 0.67/1.00/0.80 | 0.29/1.00/0.44 |
| eval-exec | 1.00/0.80/0.89 | 0.44/0.80/0.57 |
| hardcoded-secret | 1.00/0.67/0.80 | 0.50/0.83/0.62 |
| long-function | 1.00/0.50/0.67 | 1.00/0.00/0.00 |
| missing-timeout | 0.75/0.75/0.75 | 0.33/0.50/0.40 |
| mutable-default | 1.00/0.80/0.89 | 0.80/0.80/0.80 |
| sql-string-format | 1.00/0.83/0.91 | 0.62/0.83/0.71 |
| todo-fixme | 1.00/1.00/1.00 | 0.75/1.00/0.86 |
| unused-import | 0.67/1.00/0.80 | 1.00/0.00/0.00 |

Latency: the 200-file, 20,000-added-line generated diff (800 findings) reviews in a median of ~0.51 s over 5 runs on this machine (~39,000 added lines/sec; repeated runs 0.51–0.53 s). Absolute numbers vary by machine.

Reading the numbers honestly:

- **The precision gap is the point.** Grep cannot tell added code from removed/context code, code from strings/comments, or a present timeout from an absent one, so it produces 24 false positives where reviewbot produces 3 — and it comments on 17 of the 25 clean diffs. That is the difference between a bot reviewers keep and one they mute.
- **Grep wins one rule on recall**: `hardcoded-secret` (0.83 vs 0.67), because substring `password` also fires inside a dict literal (`{"password": "hunter2x"}`) that the assignment-shaped rule misses. It pays for that with 0.50 precision on the same rule.
- **Two rules have no grep equivalent** (`long-function`, `unused-import`): grep recall is 0.00 by construction, shown rather than hidden.
- **Recall is deliberately not 1.00.** Seven gold findings are hard positives the rule shapes cannot see (listed under failure modes). A perfect score on self-authored labels would mean the labels were written to flatter the rules.

Reproduce: `python3 -m reviewbot.evaluate` and `python3 -m reviewbot.benchmark`

## Failure modes

False positives (all three in the evaluation set):

- **Timeout via `**opts`** — `requests.get(url, **opts)` where `opts = {'timeout': 5}` sits in a context line is flagged `missing-timeout`; the rule only reads the call itself.
- **Legitimate CLI print** — `print(main())` under `if __name__ == "__main__":` is flagged `debug-print`. Only test files are exempt; a CLI entry point is not detected.
- **Import used only in a string annotation** — `from typing import Optional` with `def f(x: "Optional[int]")` is flagged `unused-import`, because the usage corpus strips strings. The same applies to names used only via `getattr`/string dispatch, and any import used in a part of the file the diff does not show (context is only a few lines) can false-positive on real PRs — this is the rule most likely to annoy on real diffs.
- **`session.get` / `client.get` ambiguity** — a database session or cache client with a `.get()` method and no `timeout=` is flagged `missing-timeout`; the rule is name-based, not type-based.

False negatives (the seven missed gold findings, by shape):

- **Indirect eval** — `getattr(__builtins__, "eval")(expr)`; also `eval` imported under an alias.
- **Concatenated / assembled secrets** — `api_key = "sk-" + suffix`, and secrets in dict literals (`{"password": "..."}`) rather than assignments.
- **SQL assembled across lines** — `q = "SELECT ..."; q += uid; cursor.execute(q)`; each line alone looks clean.
- **Shared mutable constant default** — `def f(cache=DEFAULT_CACHE)` where the constant is a dict defined elsewhere.
- **Other HTTP clients** — `urllib.request.urlopen(url)` without a timeout; only requests/httpx-style names are covered.
- **Long function whose `def` line is context** — only added `def` lines are measured, so growing an existing function by 45 lines is missed.

General limits:

- **Rule-based, Python-focused, no LLM.** No semantic understanding: no data-flow, no type inference, no cross-file analysis. Non-Python files are skipped entirely, including secrets committed in config files.
- **Synthetic diffs.** 59 small self-authored cases with exact labels. Real PRs have partial context, generated code, vendored files and idioms this set does not model; real-world precision will differ, most likely downward on `unused-import`.
- **Line-oriented parsing.** Multi-line strings, exotic formatting and code generated inside strings can confuse the string/comment stripper; the AST pass only helps when the added fragment parses after dedenting.
- **Secret detection is name- and pattern-based.** A secret assigned to an innocuous name (`x = "sk-live-..."` with no known prefix) is invisible; a high-entropy scanner would be a different tool.

## Design decisions

- **Added lines only.** A review bot that re-flags pre-existing code (context) or code being deleted (removed) trains reviewers to ignore it. The baseline quantifies the cost of getting this wrong: 24 FP vs 3.
- **Strip strings/comments before matching, preserve length.** Keyword rules then match code, not prose about code. Secret/SQL rules that need literal content scan the raw line deliberately, and are shaped (assignment name, `execute(` call) to stay precise.
- **Severity is part of the finding, threshold is config.** Errors (eval, secrets, SQL injection shape, bare except) can gate CI; info findings (TODO, print) can be filtered out per repo without code changes.
- **Dedupe by `(file, line, rule)`.** The regex and AST passes overlap on purpose (AST for multi-line signatures); dedupe keeps one comment per issue.
- **Honest labels over flattering ones.** The evaluation includes cases the bot is known to fail, in both directions, and the README names them. Precision/recall against labels written to be passed would be marketing, not measurement.
- **Standard library only.** `re`, `ast`, `dataclasses`, `argparse`. Nothing to install, no network, deterministic output for a given diff and config.

## How to run

Requires Python 3.10+. No dependencies to install.

```bash
# Review a diff file (markdown summary; exit 1 on error findings)
python3 -m reviewbot examples/sample.diff
git diff main...HEAD | python3 -m reviewbot --min-severity warning

# JSON findings, one rule disabled
python3 -m reviewbot examples/sample.diff --format json --disable debug-print

# Labelled evaluation vs the naive grep baseline
python3 -m reviewbot.evaluate

# Latency benchmark on a 200-file / 20,000-line generated diff
python3 -m reviewbot.benchmark

# Demo on the sample diff
python3 examples/demo.py

# Tests (82)
python3 -m pytest
python3 -m unittest discover -s tests
```

As a library:

```python
from reviewbot import ReviewConfig, review_diff

result = review_diff(diff_text, ReviewConfig(min_severity="warning"))
for f in result.findings:
    print(f.location, f.severity, f.rule, "-", f.suggestion)
print(result.to_markdown())
```
