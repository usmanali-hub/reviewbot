"""reviewbot: PR reviews with measured precision.

Rule-based review of unified diffs (added Python lines only), with a
labelled synthetic-diff evaluation against a naive grep baseline.
Standard library only; no LLM.
"""
from .baseline import baseline_review
from .diffparse import DiffLine, FileDiff, Hunk, parse_diff
from .review import ReviewResult, review_diff
from .rules import Finding, ReviewConfig

__all__ = [
    "DiffLine", "FileDiff", "Finding", "Hunk", "ReviewConfig",
    "ReviewResult", "baseline_review", "parse_diff", "review_diff",
]
__version__ = "0.1.0"
