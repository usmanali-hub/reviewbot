import unittest

from reviewbot import ReviewConfig, review_diff
from reviewbot.evaluate import make_diff
from reviewbot.rules import strip_strings_and_comments


def rules_for(added, path="app.py", context=(), removed=(), config=None):
    diff, _ = make_diff(path, added=added, context=context, removed=removed)
    return review_diff(diff, config).findings


def rule_names(added, **kw):
    return [f.rule for f in rules_for(added, **kw)]


class TestLineRules(unittest.TestCase):
    def test_bare_except(self):
        self.assertEqual(rule_names(["except:"]), ["bare-except"])

    def test_specific_except_clean(self):
        self.assertEqual(rule_names(["except ValueError:"]), [])

    def test_mutable_list_and_dict(self):
        self.assertIn("mutable-default", rule_names(["def f(x=[]):"]))
        self.assertIn("mutable-default", rule_names(["def f(x={}):"]))

    def test_mutable_set_call(self):
        self.assertIn("mutable-default", rule_names(["def f(x=set()):"]))

    def test_immutable_default_clean(self):
        self.assertEqual(rule_names(["def f(x=None, n=0):", "    return x"]), [])

    def test_eval_and_exec(self):
        self.assertEqual(rule_names(["eval(x)"]), ["eval-exec"])
        self.assertEqual(rule_names(["exec(x)"]), ["eval-exec"])

    def test_method_named_eval_clean(self):
        self.assertEqual(rule_names(["parser.eval(node)"]), [])

    def test_eval_in_string_clean(self):
        self.assertEqual(rule_names(['msg = "never eval( input"']), [])

    def test_eval_in_comment_clean(self):
        self.assertEqual(rule_names(["# avoid eval( here", "x = 1"]), [])

    def test_secret_password(self):
        f = rules_for(['password = "hunter2x"'])
        self.assertEqual([x.rule for x in f], ["hardcoded-secret"])
        self.assertEqual(f[0].severity, "error")

    def test_secret_from_env_clean(self):
        self.assertEqual(rule_names(['password = os.environ["PW"]']), [])

    def test_secret_placeholder_clean(self):
        self.assertEqual(rule_names(['api_key = "your-api-key-here"']), [])
        self.assertEqual(rule_names(['api_key = "xxxxxxxx"']), [])

    def test_aws_key(self):
        self.assertIn("hardcoded-secret", rule_names(['k = "AKIAIOSFODNN7EXAMPLE"']))

    def test_sql_fstring(self):
        self.assertIn("sql-string-format",
                      rule_names(['cursor.execute(f"SELECT * FROM t WHERE id={i}")']))

    def test_sql_percent(self):
        self.assertIn("sql-string-format",
                      rule_names(['cursor.execute("SELECT * FROM t WHERE id=%s" % i)']))

    def test_sql_format_method(self):
        self.assertIn("sql-string-format",
                      rule_names(['cursor.execute("DELETE FROM t WHERE id={}".format(i))']))

    def test_sql_concat(self):
        self.assertIn("sql-string-format",
                      rule_names(['cursor.execute("SELECT * FROM t WHERE id=" + i)']))

    def test_parameterized_sql_clean(self):
        self.assertEqual(
            rule_names(['cursor.execute("SELECT * FROM t WHERE id = ?", (i,))']), [])

    def test_missing_timeout(self):
        self.assertEqual(rule_names(["requests.get(url)"]), ["missing-timeout"])

    def test_timeout_present_clean(self):
        self.assertEqual(rule_names(["requests.get(url, timeout=5)"]), [])

    def test_timeout_multiline_clean(self):
        self.assertEqual(rule_names(["requests.post(", "    url,", "    timeout=5)"]), [])

    def test_timeout_multiline_missing(self):
        self.assertEqual(rule_names(["httpx.post(", "    url,", "    json=p)"]),
                         ["missing-timeout"])

    def test_todo_and_fixme(self):
        self.assertEqual(rule_names(["# TODO: later"]), ["todo-fixme"])
        self.assertEqual(rule_names(["x = 1  # FIXME: wrong"]), ["todo-fixme"])

    def test_debug_print(self):
        f = rules_for(["print(value)"])
        self.assertEqual([x.rule for x in f], ["debug-print"])
        self.assertEqual(f[0].severity, "info")

    def test_print_in_test_file_clean(self):
        self.assertEqual(rule_names(["print(value)"], path="tests/test_app.py"), [])

    def test_print_in_string_clean(self):
        self.assertEqual(rule_names(['label = "print( here"']), [])

    def test_removed_bad_code_ignored(self):
        self.assertEqual(rule_names(["x = safe()"], removed=["eval(y)", "print(z)"]), [])

    def test_context_bad_code_ignored(self):
        self.assertEqual(rule_names(["x = safe()"], context=["eval(y)"]), [])

    def test_non_python_ignored(self):
        self.assertEqual(rule_names(["eval(y)"], path="app.js"), [])
        self.assertEqual(rule_names(['password = "hunter2x"'], path="config.txt"), [])


class TestWholeFileRules(unittest.TestCase):
    def test_long_function(self):
        added = ["def f():"] + [f"    x{i} = {i}" for i in range(45)]
        self.assertIn("long-function", rule_names(added))

    def test_short_function_clean(self):
        added = ["def f():"] + [f"    x{i} = {i}" for i in range(5)]
        self.assertEqual(rule_names(added), [])

    def test_long_function_threshold_config(self):
        added = ["def f():"] + [f"    x{i} = {i}" for i in range(12)]
        cfg = ReviewConfig(max_function_lines=10)
        self.assertIn("long-function", rule_names(added, config=cfg))

    def test_unused_import(self):
        self.assertEqual(rule_names(["import os", "x = 1"]), ["unused-import"])

    def test_used_import_clean(self):
        self.assertEqual(rule_names(["import os", "p = os.getcwd()"]), [])

    def test_unused_from_import_partial(self):
        findings = rules_for(["from collections import OrderedDict, defaultdict",
                              "c = defaultdict(int)"])
        self.assertEqual(len(findings), 1)
        self.assertIn("OrderedDict", findings[0].message)

    def test_import_alias_used(self):
        self.assertEqual(rule_names(["import numpy as np", "a = np.array([])"]), [])

    def test_init_reexport_clean(self):
        self.assertEqual(rule_names(["from .core import Engine"], path="pkg/__init__.py"), [])

    def test_noqa_import_clean(self):
        self.assertEqual(rule_names(["import os  # noqa", "x = 1"]), [])

    def test_future_import_clean(self):
        self.assertEqual(rule_names(["from __future__ import annotations", "x = 1"]), [])


class TestConfigAndStrip(unittest.TestCase):
    def test_min_severity_filters_info(self):
        cfg = ReviewConfig(min_severity="warning")
        self.assertEqual(rule_names(["print(x)", "# TODO: y"], config=cfg), [])

    def test_min_severity_keeps_error(self):
        cfg = ReviewConfig(min_severity="error")
        self.assertEqual(rule_names(["eval(x)", "print(y)"], config=cfg), ["eval-exec"])

    def test_disabled_rule(self):
        cfg = ReviewConfig(disabled_rules=frozenset({"debug-print"}))
        self.assertEqual(rule_names(["print(x)"], config=cfg), [])

    def test_exclude_path(self):
        cfg = ReviewConfig(exclude_path_parts=("generated/",))
        self.assertEqual(rule_names(["eval(x)"], path="generated/app.py", config=cfg), [])

    def test_strip_preserves_length(self):
        line = 'x = "hello"  # comment'
        self.assertEqual(len(strip_strings_and_comments(line)), len(line))

    def test_strip_blanks_string_and_comment(self):
        stripped = strip_strings_and_comments('x = "eval("  # print(')
        self.assertNotIn("eval", stripped)
        self.assertNotIn("print", stripped)

    def test_finding_location(self):
        f = rules_for(["eval(x)"])[0]
        self.assertEqual(f.location, "app.py:10")
        self.assertTrue(f.suggestion)


if __name__ == "__main__":
    unittest.main()
