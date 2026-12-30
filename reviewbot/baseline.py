"""Naive baseline: substring keyword grep over the whole diff text.

This is what a quick grep-based reviewer looks like: it scans every diff
line (added, removed AND context), matches raw substrings (so strings and
comments count), and has no notion of timeouts being present, imports
being used, or function length. It exists so the evaluation can show
what diff-awareness and code-awareness buy, on identical labels.
"""
from __future__ import annotations

from .diffparse import parse_diff
from .rules import Finding, RULE_SEVERITY, _SUGGESTIONS

# rule -> substrings that trigger it, anywhere in a diff line
_KEYWORDS: dict[str, tuple[str, ...]] = {
    "bare-except": ("except:",),
    "mutable-default": ("=[]", "= []", "={}", "= {}", "=set()", "= set()"),
    "eval-exec": ("eval(", "exec("),
    "hardcoded-secret": ("password", "secret", "api_key", "token"),
    "sql-string-format": ("SELECT", "INSERT INTO", "DELETE FROM"),
    "missing-timeout": ("requests.get", "requests.post", "requests.put",
                        "requests.delete", "httpx.get", "httpx.post"),
    "todo-fixme": ("TODO", "FIXME"),
    "debug-print": ("print(",),
    # No grep equivalent: long-function and unused-import are never found.
}


def baseline_review(diff_text: str) -> list[Finding]:
    findings: list[Finding] = []
    seen: set[tuple[str, int, str]] = set()
    for f in parse_diff(diff_text):
        if not f.path.endswith(".py"):
            continue
        for hunk in f.hunks:
            for ln in hunk.lines:
                # Removed lines have no new line number; grep still flags
                # them, attributed to the old number.
                lineno = ln.new_lineno if ln.new_lineno is not None else (ln.old_lineno or 0)
                for rule, needles in _KEYWORDS.items():
                    if any(n in ln.text for n in needles):
                        key = (f.path, lineno, rule)
                        if key not in seen:
                            seen.add(key)
                            findings.append(Finding(
                                f.path, lineno, RULE_SEVERITY[rule], rule,
                                f"keyword match for {rule}", _SUGGESTIONS[rule]))
    return findings
