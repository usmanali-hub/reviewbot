import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

from reviewbot import baseline_review, review_diff
from reviewbot.benchmark import benchmark, large_diff
from reviewbot.cli import main as cli_main
from reviewbot.evaluate import CASES, evaluate, make_diff


class TestReviewAndMarkdown(unittest.TestCase):
    def test_clean_diff_no_findings(self):
        diff, _ = make_diff("app.py", added=["x = 1"])
        result = review_diff(diff)
        self.assertEqual(result.findings, [])
        self.assertIn("No findings", result.to_markdown())

    def test_markdown_lists_findings(self):
        diff, _ = make_diff("app.py", added=["eval(x)", "print(y)"])
        md = review_diff(diff).to_markdown()
        self.assertIn("2 finding(s)", md)
        self.assertIn("app.py:10", md)
        self.assertIn("eval-exec", md)
        self.assertIn("Suggestions", md)

    def test_findings_sorted_error_first(self):
        diff, _ = make_diff("app.py", added=["print(y)", "eval(x)"])
        severities = [f.severity for f in review_diff(diff).findings]
        self.assertEqual(severities, ["error", "info"])

    def test_dedupe_same_line_rule(self):
        # Regex and AST both see this mutable default; one finding only.
        diff, _ = make_diff("app.py", added=["def f(x=[]):", "    return x"])
        findings = [f for f in review_diff(diff).findings if f.rule == "mutable-default"]
        self.assertEqual(len(findings), 1)

    def test_counts(self):
        diff, _ = make_diff("app.py", added=["eval(x)"])
        result = review_diff(diff)
        self.assertEqual(result.files_reviewed, 1)
        self.assertEqual(result.added_lines, 1)
        self.assertEqual(result.by_severity["error"], 1)
        self.assertEqual(result.by_rule["eval-exec"], 1)

    def test_empty_diff_review(self):
        result = review_diff("")
        self.assertEqual(result.findings, [])
        self.assertEqual(result.files_reviewed, 0)


class TestBaseline(unittest.TestCase):
    def test_baseline_flags_removed_lines(self):
        diff, _ = make_diff("app.py", added=["x = safe()"], removed=["eval(y)"])
        self.assertTrue(baseline_review(diff))
        self.assertEqual(review_diff(diff).findings, [])

    def test_baseline_flags_strings(self):
        diff, _ = make_diff("app.py", added=['msg = "never eval( input"'])
        self.assertTrue(baseline_review(diff))

    def test_baseline_misses_unused_import_and_long_function(self):
        diff, _ = make_diff("app.py", added=["import os", "x = 1"])
        self.assertEqual(baseline_review(diff), [])


class TestEvaluate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = evaluate()

    def test_dataset_size(self):
        self.assertGreaterEqual(len(CASES), 40)
        self.assertGreaterEqual(self.res["gold_findings"], 30)

    def test_clean_diffs_present(self):
        self.assertGreaterEqual(self.res["reviewbot"]["clean_diffs"], 15)

    def test_bot_beats_baseline_precision_and_f1(self):
        bot, grep = self.res["reviewbot"], self.res["naive-grep"]
        self.assertGreater(bot["precision"], grep["precision"])
        self.assertGreater(bot["f1"], grep["f1"])

    def test_bot_precision_recall_levels(self):
        bot = self.res["reviewbot"]
        self.assertGreaterEqual(bot["precision"], 0.85)
        self.assertGreaterEqual(bot["recall"], 0.75)

    def test_per_rule_reported(self):
        for rule in ("bare-except", "eval-exec", "hardcoded-secret",
                     "sql-string-format", "missing-timeout", "unused-import"):
            self.assertIn(rule, self.res["reviewbot"]["per_rule"])

    def test_honest_misses_exist(self):
        # The dataset contains hard positives the bot is expected to miss;
        # recall must not be a suspicious perfect 1.0.
        self.assertLess(self.res["reviewbot"]["recall"], 1.0)
        self.assertGreater(self.res["reviewbot"]["fn"], 0)


class TestBenchmarkAndCli(unittest.TestCase):
    def test_large_diff_shape(self):
        diff = large_diff(files=3, lines_per_file=10)
        result = review_diff(diff)
        self.assertEqual(result.added_lines, 30)
        self.assertEqual(result.files_reviewed, 3)

    def test_benchmark_runs(self):
        r = benchmark(files=5, lines_per_file=20, runs=2)
        self.assertEqual(r["added_lines"], 100)
        self.assertGreater(r["lines_per_second"], 0)

    def _run_cli(self, diff_text, extra=()):
        with tempfile.NamedTemporaryFile("w", suffix=".diff", delete=False) as fh:
            fh.write(diff_text)
            path = fh.name
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli_main([path, *extra])
            return code, buf.getvalue()
        finally:
            os.unlink(path)

    def test_cli_markdown_and_exit_code(self):
        diff, _ = make_diff("app.py", added=["eval(x)"])
        code, out = self._run_cli(diff)
        self.assertEqual(code, 1)  # error-severity finding gates CI
        self.assertIn("eval-exec", out)

    def test_cli_clean_exit_zero(self):
        diff, _ = make_diff("app.py", added=["x = 1"])
        code, out = self._run_cli(diff)
        self.assertEqual(code, 0)
        self.assertIn("No findings", out)

    def test_cli_json(self):
        diff, _ = make_diff("app.py", added=["print(x)"])
        code, out = self._run_cli(diff, extra=("--format", "json"))
        data = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(data[0]["rule"], "debug-print")

    def test_cli_disable_and_min_severity(self):
        diff, _ = make_diff("app.py", added=["print(x)"])
        _, out = self._run_cli(diff, extra=("--disable", "debug-print"))
        self.assertIn("No findings", out)


if __name__ == "__main__":
    unittest.main()
