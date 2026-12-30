"""Review rules over the added lines of a parsed diff.

Design: line-oriented regexes on a comment/string-stripped view of each
added line (so ``print(`` inside a string or comment is not a finding),
plus whole-file checks (unused import, long function) over the diff's
added+context lines. AST is used where a fragment parses cleanly
(mutable defaults in multi-line signatures); regex is the fallback.
Only added lines in ``.py`` files are reviewed: removed and context
lines are history, not the author's new code.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass

from .diffparse import DiffLine, FileDiff

SEVERITIES = ("info", "warning", "error")
_SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    severity: str
    rule: str
    message: str
    suggestion: str

    @property
    def location(self) -> str:
        return f"{self.file}:{self.line}"


@dataclass
class ReviewConfig:
    min_severity: str = "info"
    disabled_rules: frozenset[str] = frozenset()
    max_function_lines: int = 40
    # Path fragments whose files are skipped entirely.
    exclude_path_parts: tuple[str, ...] = ()

    def allows(self, finding: Finding) -> bool:
        return (
            finding.rule not in self.disabled_rules
            and _SEV_RANK[finding.severity] >= _SEV_RANK[self.min_severity]
        )


RULE_SEVERITY = {
    "bare-except": "error",
    "mutable-default": "warning",
    "eval-exec": "error",
    "hardcoded-secret": "error",
    "sql-string-format": "error",
    "missing-timeout": "warning",
    "todo-fixme": "info",
    "debug-print": "info",
    "long-function": "warning",
    "unused-import": "warning",
}

_SUGGESTIONS = {
    "bare-except": "Catch a specific exception type (bare except also swallows KeyboardInterrupt/SystemExit).",
    "mutable-default": "Use None as the default and create the mutable value inside the function.",
    "eval-exec": "Remove eval/exec; parse the data (json/ast.literal_eval) or dispatch explicitly.",
    "hardcoded-secret": "Load the secret from an environment variable or secret manager; rotate the exposed value.",
    "sql-string-format": "Use parameterized queries (placeholders + parameters), never string formatting.",
    "missing-timeout": "Pass an explicit timeout= so a hung peer cannot block the caller forever.",
    "todo-fixme": "Resolve it now or file a tracked issue and reference it here.",
    "debug-print": "Remove the debug print or use logging at an appropriate level.",
    "long-function": "Split the function into smaller, named helpers.",
    "unused-import": "Remove the unused import (or use it).",
}


def _finding(f: FileDiff, line: int, rule: str, message: str) -> Finding:
    return Finding(f.path, line, RULE_SEVERITY[rule], rule, message, _SUGGESTIONS[rule])


# ---------------------------------------------------------------- views
def strip_strings_and_comments(line: str) -> str:
    """Blank out string literals and trailing comments, preserving length."""
    if "#" not in line and '"' not in line and "'" not in line:
        return line
    out = list(line)
    i, n = 0, len(line)
    while i < n:
        c = line[i]
        if c == "#":
            for j in range(i, n):
                out[j] = " "
            break
        if c in "\"'":
            # Prefix letters (f/r/b) stay; blank from the quote onward.
            triple = line[i : i + 3] == c * 3
            end = line.find(c * 3, i + 3) if triple else -1
            if triple and end != -1:
                stop = end + 3
            else:
                j = i + 1
                while j < n:
                    if line[j] == "\\":
                        j += 2
                        continue
                    if line[j] == c:
                        break
                    j += 1
                stop = min(j + 1, n)
            for j in range(i, stop):
                out[j] = " "
            i = stop
            continue
        i += 1
    return "".join(out)


def _is_test_file(path: str) -> bool:
    base = path.rsplit("/", 1)[-1]
    return base.startswith("test_") or base.endswith("_test.py") or "/tests/" in path


# ---------------------------------------------------------------- regexes
_BARE_EXCEPT = re.compile(r"^\s*except\s*:")
_EVAL_EXEC = re.compile(r"(?<![\w.])(eval|exec)\s*\(")
_MUTABLE_DEFAULT = re.compile(
    r"^\s*(?:async\s+)?def\s+\w+\s*\(.*=\s*(\[\s*\]|\{\s*\}|set\(\s*\)|list\(\s*\)|dict\(\s*\))"
)
_SECRET_ASSIGN = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|"
    r"private[_-]?key|client[_-]?secret)\b\s*=\s*([\"'])(.+?)\2"
)
_AWS_KEY = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_PRIVATE_KEY = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")
_PLACEHOLDER = re.compile(
    r"(?i)^(x+|\*+|changeme|change-me|placeholder|example.*|your[-_ ].*|<.*>|\$\{.*\}|"
    r"test|dummy|sample|redacted|none|null|todo)$"
)
_SQL_CALL = re.compile(r"\b(execute|executemany|executescript)\s*\(")
_SQL_KEYWORD = re.compile(r"(?i)\b(SELECT|INSERT INTO|UPDATE|DELETE FROM|DROP TABLE)\b")
_TODO = re.compile(r"#\s*(TODO|FIXME|XXX|HACK)\b")
_PRINT = re.compile(r"^\s*print\s*\(")
_HTTP_CALL = re.compile(
    r"\b(requests|httpx|session|client|self\.session|self\.client)\s*\.\s*"
    r"(get|post|put|patch|delete|head|options|request)\s*\("
)
_DEF = re.compile(r"^(\s*)(?:async\s+)?def\s+(\w+)\s*\(")
_IMPORT = re.compile(r"^\s*import\s+(.+)$")
_FROM_IMPORT = re.compile(r"^\s*from\s+[\w.]+\s+import\s+(.+)$")


def _check_line(f: FileDiff, ln: DiffLine, out: list[Finding]) -> None:
    text, no = ln.text, ln.new_lineno or 0
    code = strip_strings_and_comments(text)

    if _BARE_EXCEPT.match(code):
        out.append(_finding(f, no, "bare-except", "Bare `except:` catches everything, including KeyboardInterrupt."))
    m = _EVAL_EXEC.search(code)
    if m and not re.match(r"\s*def\s", code):
        out.append(_finding(f, no, "eval-exec", f"Use of `{m.group(1)}()` on (potentially untrusted) input."))
    if _MUTABLE_DEFAULT.search(code):
        out.append(_finding(f, no, "mutable-default", "Mutable default argument is shared across calls."))
    # Secrets need the string content, so scan the raw line.
    sm = _SECRET_ASSIGN.search(text)
    if sm and len(sm.group(3)) >= 4 and not _PLACEHOLDER.match(sm.group(3).strip()):
        out.append(_finding(f, no, "hardcoded-secret", f"Hardcoded value assigned to `{sm.group(1)}`."))
    elif _AWS_KEY.search(text) or _PRIVATE_KEY.search(text):
        out.append(_finding(f, no, "hardcoded-secret", "Hardcoded credential material in source."))
    # SQL built by formatting: f-string / % / .format / concatenation into execute,
    # or an f-string SQL assignment.
    if _SQL_CALL.search(code) and (
        re.search(r"\bf\s*[\"']", text) or ".format(" in code
        or re.search(r"%\s*(\(|[\w\"'])", code) or re.search(r"[\"']\s*\+|\+\s*\w+\s*\)?\s*$", text.strip())
        and "+" in code
    ):
        out.append(_finding(f, no, "sql-string-format", "SQL statement built by string formatting/concatenation."))
    elif re.search(r"=\s*f[\"']", text) and _SQL_KEYWORD.search(text):
        out.append(_finding(f, no, "sql-string-format", "SQL statement built with an f-string."))
    if _TODO.search(text):
        out.append(_finding(f, no, "todo-fixme", f"New {_TODO.search(text).group(1)} marker added."))
    if _PRINT.match(code) and not _is_test_file(f.path):
        out.append(_finding(f, no, "debug-print", "Debug `print()` in added code."))


def _check_http_timeouts(f: FileDiff, out: list[Finding]) -> None:
    """Flag requests-like calls with no timeout= anywhere in the call.

    Calls may span several added lines; join until parentheses balance.
    """
    added = f.added
    for idx, ln in enumerate(added):
        code = strip_strings_and_comments(ln.text)
        if not _HTTP_CALL.search(code):
            continue
        joined, depth, j = code, code.count("(") - code.count(")"), idx
        while depth > 0 and j + 1 < len(added) and j - idx < 10:
            j += 1
            nxt = strip_strings_and_comments(added[j].text)
            joined += " " + nxt
            depth += nxt.count("(") - nxt.count(")")
        if "timeout" not in joined:
            out.append(_finding(f, ln.new_lineno or 0, "missing-timeout",
                                 "HTTP call without an explicit timeout."))


def _check_long_functions(f: FileDiff, config: ReviewConfig, out: list[Finding]) -> None:
    added = f.added
    for idx, ln in enumerate(added):
        m = _DEF.match(ln.text)
        if not m:
            continue
        indent = len(m.group(1))
        count = 0
        for nxt in added[idx + 1:]:
            if nxt.text.strip() == "":
                count += 1
                continue
            n_indent = len(nxt.text) - len(nxt.text.lstrip())
            if n_indent <= indent:
                break
            count += 1
        if count > config.max_function_lines:
            out.append(_finding(f, ln.new_lineno or 0, "long-function",
                                 f"Function `{m.group(2)}` adds {count} body lines "
                                 f"(limit {config.max_function_lines})."))


def _imported_names(text: str) -> list[str]:
    names: list[str] = []
    m = _FROM_IMPORT.match(text)
    if m:
        rest = m.group(1).strip().strip("()")
        for part in rest.split(","):
            part = part.strip()
            if not part or part == "*":
                continue
            names.append(part.split(" as ")[-1].strip())
        return names
    m = _IMPORT.match(text)
    if m:
        for part in m.group(1).split(","):
            part = part.strip()
            if not part:
                continue
            if " as " in part:
                names.append(part.split(" as ")[-1].strip())
            else:
                names.append(part.split(".")[0].strip())
    return names


def _check_unused_imports(f: FileDiff, out: list[Finding]) -> None:
    if f.path.rsplit("/", 1)[-1] == "__init__.py":
        return  # re-exports look unused by construction
    # Usage corpus: every non-import added/context line in this file's diff.
    corpus_lines = [ln for ln in f.added + f.context
                    if not _IMPORT.match(ln.text) and not _FROM_IMPORT.match(ln.text)]
    corpus = "\n".join(strip_strings_and_comments(ln.text) for ln in corpus_lines)
    for ln in f.added:
        if "noqa" in ln.text or "__future__" in ln.text:
            continue
        for name in _imported_names(ln.text):
            if not re.search(rf"\b{re.escape(name)}\b", corpus):
                out.append(_finding(f, ln.new_lineno or 0, "unused-import",
                                     f"Imported name `{name}` is not used in the diff."))


def _ast_mutable_defaults(f: FileDiff, out: list[Finding]) -> None:
    """Catch multi-line signatures the single-line regex cannot see.

    Reconstructs the added lines, dedents, and parses; on SyntaxError the
    regex results stand alone. Findings are deduped by the caller.
    """
    added = [ln for ln in f.added if ln.text.strip()]
    if not added:
        return
    src_lines = [ln.text for ln in f.added]
    min_indent = min((len(l) - len(l.lstrip()) for l in src_lines if l.strip()), default=0)
    src = "\n".join(l[min_indent:] if len(l) >= min_indent else l for l in src_lines)
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return
    # Map AST line (1-based in src) back to the diff's new line number.
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defaults = list(node.args.defaults) + [d for d in node.args.kw_defaults if d]
            for d in defaults:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)) or (
                    isinstance(d, ast.Call) and isinstance(d.func, ast.Name)
                    and d.func.id in ("list", "dict", "set")
                ):
                    src_idx = d.lineno - 1
                    if 0 <= src_idx < len(f.added):
                        out.append(_finding(f, f.added[src_idx].new_lineno or 0,
                                            "mutable-default",
                                            "Mutable default argument is shared across calls."))


def review_file(f: FileDiff, config: ReviewConfig) -> list[Finding]:
    if f.is_binary or f.is_deleted or not f.path.endswith(".py"):
        return []
    if any(part in f.path for part in config.exclude_path_parts):
        return []
    out: list[Finding] = []
    for ln in f.added:
        _check_line(f, ln, out)
    _check_http_timeouts(f, out)
    _check_long_functions(f, config, out)
    _check_unused_imports(f, out)
    _ast_mutable_defaults(f, out)
    return out


def dedupe(findings: list[Finding]) -> list[Finding]:
    seen: set[tuple[str, int, str]] = set()
    result: list[Finding] = []
    for fd in findings:
        key = (fd.file, fd.line, fd.rule)
        if key not in seen:
            seen.add(key)
            result.append(fd)
    return result
