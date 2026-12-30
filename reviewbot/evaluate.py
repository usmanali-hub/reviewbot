"""Labelled evaluation: author-written synthetic PR diffs with gold findings.

Every case is a small unified diff plus the exact set of
``(file, line, rule)`` findings a careful reviewer should report.
The set deliberately includes clean diffs that must yield zero findings,
tricky negatives (bad code in removed/context lines, keywords inside
strings and comments, secrets from the environment, parameterized SQL,
timeouts present), and hard positives this rule set is expected to miss
(indirect eval, concatenated secrets, SQL assembled across lines) so the
recall number is honest rather than a ceiling artifact.

Synthetic and self-authored: this measures the rules against known
labels, not precision on real pull requests.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .baseline import baseline_review
from .review import review_diff


@dataclass
class Case:
    name: str
    diff: str
    gold: frozenset[tuple[str, int, str]]  # (file, new_lineno, rule)


def make_diff(path="app.py", added=(), context=(), removed=(), start=10):
    """Build a one-hunk diff; returns (diff_text, [new_lineno per added line])."""
    old_count = len(context) + len(removed)
    new_count = len(context) + len(added)
    lines = [
        f"diff --git a/{path} b/{path}",
        f"--- a/{path}",
        f"+++ b/{path}",
        f"@@ -{start},{old_count} +{start},{new_count} @@",
    ]
    lines += [" " + c for c in context]
    lines += ["-" + r for r in removed]
    lines += ["+" + a for a in added]
    added_nos = [start + len(context) + i for i in range(len(added))]
    return "\n".join(lines) + "\n", added_nos


def _case(name, added=(), gold=(), path="app.py", context=(), removed=(), start=10):
    diff, nos = make_diff(path, added, context, removed, start)
    gold_set = frozenset((path, nos[idx], rule) for rule, idx in gold)
    return Case(name, diff, gold_set)


def _long_function_case():
    added = ["def process(rows):"] + [f"    x{i} = rows[{i}]" for i in range(45)] + ["    return x0"]
    return _case("long-function", added, gold=[("long-function", 0)])


def _long_function_context_def_case():
    # Def line is context; only the body is added. Gold points at the def
    # line (start=10). The bot only measures added defs, so this is a
    # deliberate expected miss.
    diff, _ = make_diff("app.py", added=[f"    x{i} = {i}" for i in range(45)],
                        context=["def process(rows):"])
    return Case("long-function-context-def", diff,
                frozenset({("app.py", 10, "long-function")}))


CASES: list[Case] = [
    # ---- positives, one rule each -------------------------------------
    _case("bare-except", ["try:", "    run()", "except:", "    pass"],
          gold=[("bare-except", 2)]),
    _case("bare-except-nested", ["def f():", "    try:", "        g()", "    except:  # swallow",
                                 "        return None"], gold=[("bare-except", 3)]),
    _case("mutable-list", ["def add(item, bucket=[]):", "    bucket.append(item)"],
          gold=[("mutable-default", 0)]),
    _case("mutable-dict", ["def cache(key, store={}):", "    return store.get(key)"],
          gold=[("mutable-default", 0)]),
    _case("mutable-multiline", ["def collect(", "        items=[],", "        seen=set()):",
                                "    return items"],
          gold=[("mutable-default", 1), ("mutable-default", 2)]),
    _case("eval", ["result = eval(expr)"], gold=[("eval-exec", 0)]),
    _case("exec", ["exec(code)"], gold=[("eval-exec", 0)]),
    _case("eval-multiline", ["result = eval(", "    expr)"], gold=[("eval-exec", 0)]),
    _case("secret-password", ['password = "hunter2x"'], gold=[("hardcoded-secret", 0)]),
    _case("secret-api-key", ["api_key = 'sk-live-9f27aa41'"], gold=[("hardcoded-secret", 0)]),
    _case("secret-aws", ['aws_id = "AKIAIOSFODNN7EXAMPLE"'], gold=[("hardcoded-secret", 0)]),
    _case("sql-fstring", ['cursor.execute(f"SELECT * FROM users WHERE id = {uid}")'],
          gold=[("sql-string-format", 0)]),
    _case("sql-percent", ['cursor.execute("SELECT * FROM users WHERE id = %s" % uid)'],
          gold=[("sql-string-format", 0)]),
    _case("sql-format", ['cursor.execute("DELETE FROM t WHERE id = {}".format(uid))'],
          gold=[("sql-string-format", 0)]),
    _case("sql-concat", ['cursor.execute("SELECT * FROM users WHERE id = " + uid)'],
          gold=[("sql-string-format", 0)]),
    _case("sql-assign-fstring", ['query = f"INSERT INTO t VALUES ({value})"'],
          gold=[("sql-string-format", 0)]),
    _case("timeout-requests", ["resp = requests.get(url)"], gold=[("missing-timeout", 0)]),
    _case("timeout-httpx-multiline", ["resp = httpx.post(", "    url,", "    json=payload)"],
          gold=[("missing-timeout", 0)]),
    _case("timeout-session", ["session.delete(url)"], gold=[("missing-timeout", 0)]),
    _case("todo", ["# TODO: handle retries", "run()"], gold=[("todo-fixme", 0)]),
    _case("fixme", ["x = compute()  # FIXME: off by one"], gold=[("todo-fixme", 0)]),
    _case("debug-print", ["print('here', value)"], gold=[("debug-print", 0)]),
    _long_function_case(),
    _case("unused-import", ["import os", "x = 1"], gold=[("unused-import", 0)]),
    _case("unused-from-import",
          ["from collections import OrderedDict, defaultdict", "counts = defaultdict(int)"],
          gold=[("unused-import", 0)]),
    _case("multi-issue", ['password = "hunter2x"', "print(password)", "eval(user_input)"],
          gold=[("hardcoded-secret", 0), ("debug-print", 1), ("eval-exec", 2)]),
    _case("except-and-todo", ["try:", "    run()", "except:", "    pass  # TODO: log this"],
          gold=[("bare-except", 2), ("todo-fixme", 3)]),

    # ---- clean / tricky negatives: gold is empty ----------------------
    _case("clean-function",
          ["def fetch(url):", "    resp = requests.get(url, timeout=5)",
           "    return resp.json()"]),
    _case("clean-except", ["try:", "    run()", "except ValueError as e:", "    log(e)"]),
    _case("removed-bad-code", ["x = safe()"],
          removed=["eval(user_input)", 'password = "hunter2x"', "print('debug')"]),
    _case("context-bad-code", ["y = safe()"],
          context=["eval(user_input)", "print('old debug')"]),
    _case("keywords-in-strings",
          ['HELP = "never call eval( on input"', 'label = "print( is for debugging"']),
    _case("keywords-in-comment", ["# do not use eval( or exec( here", "x = 1"]),
    _case("secret-from-env", ['password = os.environ["DB_PASSWORD"]']),
    _case("secret-placeholder", ['api_key = "your-api-key-here"']),
    _case("timeout-multiline-ok", ["resp = requests.post(", "    url,", "    timeout=10)"]),
    _case("parameterized-sql", ['cursor.execute("SELECT * FROM users WHERE id = ?", (uid,))']),
    _case("immutable-defaults", ["def f(items=None, count=0, name='x'):", "    return items"]),
    _case("used-import", ["import json", "data = json.dumps(payload)"]),
    _case("init-reexport", ["from .core import Engine"], path="pkg/__init__.py"),
    _case("print-in-test", ["print(result)"], path="tests/test_app.py"),
    _case("todo-removed", ["run()"], removed=["# TODO: old note"]),
    _case("method-named-eval", ["score = parser.eval(node)"]),
    _case("short-function", ["def f():"] + [f"    x{i} = {i}" for i in range(8)] + ["    return x0"]),
    _case("token-from-call", ["token = get_token()"]),
    _case("sql-keyword-in-log", ['logger.info("SELECT finished")']),
    _case("noqa-import", ["import os  # noqa", "x = 1"]),
    _case("future-import", ["from __future__ import annotations", "x: int = 1"]),
    _case("clean-httpx", ["import httpx", "resp = httpx.get(url, timeout=3)"]),

    # ---- hard positives / known false positives (honest misses) -------
    _case("eval-indirect", ['result = getattr(__builtins__, "eval")(expr)'],
          gold=[("eval-exec", 0)]),
    _case("secret-concat", ['api_key = "sk-" + suffix'], gold=[("hardcoded-secret", 0)]),
    _case("secret-in-dict", ['config = {"password": "hunter2x"}'],
          gold=[("hardcoded-secret", 0)]),
    _case("sql-assembled", ['q = "SELECT * FROM users WHERE id = "', "q += uid",
                            "cursor.execute(q)"], gold=[("sql-string-format", 1)]),
    _case("mutable-shared-constant", ["def f(cache=DEFAULT_CACHE):", "    return cache"],
          gold=[("mutable-default", 0)]),
    _case("timeout-urllib", ["data = urllib.request.urlopen(url).read()"],
          gold=[("missing-timeout", 0)]),
    _long_function_context_def_case(),
    # Gold clean, bot flags: timeout arrives via **opts (context), print is
    # legitimate CLI output, import used only in a string annotation.
    _case("timeout-via-kwargs", ["resp = requests.get(url, **opts)"],
          context=["opts = {'timeout': 5}"]),
    _case("print-in-main", ['if __name__ == "__main__":', "    print(main())"]),
    _case("import-in-string-annotation",
          ["from typing import Optional", 'def f(x: "Optional[int]") -> None:', "    return None"]),
]


def _score(predicted: set, gold: set) -> tuple[int, int, int]:
    return len(predicted & gold), len(predicted - gold), len(gold - predicted)


def _prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return precision, recall, f1


def evaluate() -> dict:
    """Run bot and baseline over CASES; return overall + per-rule metrics."""
    results = {}
    for name, run in (
        ("reviewbot", lambda d: review_diff(d).findings),
        ("naive-grep", baseline_review),
    ):
        per_rule: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
        tp = fp = fn = 0
        clean_total = clean_ok = 0
        for case in CASES:
            predicted = {(f.file, f.line, f.rule) for f in run(case.diff)}
            c_tp, c_fp, c_fn = _score(predicted, set(case.gold))
            tp, fp, fn = tp + c_tp, fp + c_fp, fn + c_fn
            if not case.gold:
                clean_total += 1
                clean_ok += int(not predicted)
            for rule in {r for _, _, r in predicted | set(case.gold)}:
                p = {x for x in predicted if x[2] == rule}
                g = {x for x in case.gold if x[2] == rule}
                r_tp, r_fp, r_fn = _score(p, g)
                agg = per_rule[rule]
                agg[0], agg[1], agg[2] = agg[0] + r_tp, agg[1] + r_fp, agg[2] + r_fn
        precision, recall, f1 = _prf(tp, fp, fn)
        results[name] = {
            "tp": tp, "fp": fp, "fn": fn,
            "precision": precision, "recall": recall, "f1": f1,
            "clean_diffs": clean_total, "clean_ok": clean_ok,
            "per_rule": {
                rule: {"tp": a[0], "fp": a[1], "fn": a[2],
                       "precision": _prf(*a)[0], "recall": _prf(*a)[1], "f1": _prf(*a)[2]}
                for rule, a in sorted(per_rule.items())
            },
        }
    results["cases"] = len(CASES)
    results["gold_findings"] = sum(len(c.gold) for c in CASES)
    return results


def main() -> None:
    res = evaluate()
    print(f"{res['cases']} synthetic diffs, {res['gold_findings']} gold findings, "
          f"{res['reviewbot']['clean_diffs']} clean diffs (gold empty)")
    print()
    print(f"{'system':<12} {'TP':>4} {'FP':>4} {'FN':>4} {'precision':>10} "
          f"{'recall':>8} {'F1':>6} {'clean ok':>10}")
    for name in ("reviewbot", "naive-grep"):
        r = res[name]
        print(f"{name:<12} {r['tp']:>4} {r['fp']:>4} {r['fn']:>4} "
              f"{r['precision']:>10.3f} {r['recall']:>8.3f} {r['f1']:>6.3f} "
              f"{r['clean_ok']}/{r['clean_diffs']:>7}")
    print()
    print(f"{'rule':<20} {'bot P/R/F1':>22} {'grep P/R/F1':>22}")
    rules = sorted(set(res["reviewbot"]["per_rule"]) | set(res["naive-grep"]["per_rule"]))
    for rule in rules:
        cells = []
        for name in ("reviewbot", "naive-grep"):
            r = res[name]["per_rule"].get(rule)
            cells.append(f"{r['precision']:.2f}/{r['recall']:.2f}/{r['f1']:.2f}" if r else "-")
        print(f"{rule:<20} {cells[0]:>22} {cells[1]:>22}")


if __name__ == "__main__":
    main()
