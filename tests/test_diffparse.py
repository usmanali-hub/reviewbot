import unittest

from reviewbot import parse_diff
from reviewbot.evaluate import make_diff


class TestParseDiff(unittest.TestCase):
    def test_single_file_paths(self):
        diff, _ = make_diff("pkg/app.py", added=["x = 1"])
        files = parse_diff(diff)
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].path, "pkg/app.py")
        self.assertEqual(files[0].old_path, "pkg/app.py")

    def test_added_line_numbers(self):
        diff, nos = make_diff("app.py", added=["a = 1", "b = 2"], context=["c = 0"], start=10)
        added = parse_diff(diff)[0].added
        self.assertEqual([ln.new_lineno for ln in added], nos)
        self.assertEqual(nos, [11, 12])

    def test_removed_and_context_numbers(self):
        diff, _ = make_diff("app.py", added=["new = 1"], context=["keep = 0"],
                            removed=["old = 1"], start=5)
        f = parse_diff(diff)[0]
        self.assertEqual(f.context[0].new_lineno, 5)
        self.assertEqual(f.context[0].old_lineno, 5)
        self.assertEqual(f.removed[0].old_lineno, 6)
        self.assertIsNone(f.removed[0].new_lineno)
        self.assertEqual(f.added[0].new_lineno, 6)

    def test_multiple_files(self):
        d1, _ = make_diff("a.py", added=["x = 1"])
        d2, _ = make_diff("b.py", added=["y = 2"])
        files = parse_diff(d1 + d2)
        self.assertEqual([f.path for f in files], ["a.py", "b.py"])

    def test_multiple_hunks(self):
        diff = (
            "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n"
            "@@ -1,1 +1,2 @@\n ctx\n+one = 1\n"
            "@@ -20,1 +21,2 @@\n ctx2\n+two = 2\n"
        )
        f = parse_diff(diff)[0]
        self.assertEqual(len(f.hunks), 2)
        self.assertEqual([ln.new_lineno for ln in f.added], [2, 22])

    def test_new_file(self):
        diff = ("diff --git a/new.py b/new.py\nnew file mode 100644\n"
                "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1,1 @@\n+x = 1\n")
        f = parse_diff(diff)[0]
        self.assertTrue(f.is_new)
        self.assertEqual(f.path, "new.py")
        self.assertEqual(f.added[0].new_lineno, 1)

    def test_deleted_file(self):
        diff = ("diff --git a/old.py b/old.py\ndeleted file mode 100644\n"
                "--- a/old.py\n+++ /dev/null\n@@ -1,1 +0,0 @@\n-x = 1\n")
        f = parse_diff(diff)[0]
        self.assertTrue(f.is_deleted)
        self.assertEqual(f.path, "old.py")

    def test_binary_file(self):
        diff = ("diff --git a/img.png b/img.png\n"
                "Binary files a/img.png and b/img.png differ\n")
        f = parse_diff(diff)[0]
        self.assertTrue(f.is_binary)
        self.assertEqual(f.added, [])

    def test_rename(self):
        diff = ("diff --git a/old.py b/new.py\nsimilarity index 90%\n"
                "rename from old.py\nrename to new.py\n"
                "--- a/old.py\n+++ b/new.py\n@@ -1,1 +1,1 @@\n x = 1\n")
        f = parse_diff(diff)[0]
        self.assertTrue(f.is_rename)
        self.assertEqual(f.path, "new.py")

    def test_no_newline_marker_ignored(self):
        diff, _ = make_diff("app.py", added=["x = 1"])
        diff += "\\ No newline at end of file\n"
        self.assertEqual(len(parse_diff(diff)[0].added), 1)

    def test_non_git_diff(self):
        diff = "--- a/app.py\n+++ b/app.py\n@@ -1,1 +1,2 @@\n ctx\n+x = 1\n"
        files = parse_diff(diff)
        self.assertEqual(files[0].path, "app.py")
        self.assertEqual(files[0].added[0].new_lineno, 2)

    def test_hunk_without_counts(self):
        diff = "--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-x = 0\n+x = 1\n"
        f = parse_diff(diff)[0]
        self.assertEqual(f.hunks[0].old_count, 1)
        self.assertEqual(f.added[0].new_lineno, 1)

    def test_empty_diff(self):
        self.assertEqual(parse_diff(""), [])

    def test_added_content_strips_marker_only(self):
        diff, _ = make_diff("app.py", added=["+not a marker", "-also content"])
        self.assertEqual([ln.text for ln in parse_diff(diff)[0].added],
                         ["+not a marker", "-also content"])

    def test_index_and_mode_lines_ignored(self):
        diff = ("diff --git a/app.py b/app.py\nindex 1234567..89abcde 100644\n"
                "--- a/app.py\n+++ b/app.py\n@@ -1,1 +1,2 @@\n ctx\n+x = 1\n")
        self.assertEqual(len(parse_diff(diff)[0].added), 1)


if __name__ == "__main__":
    unittest.main()
