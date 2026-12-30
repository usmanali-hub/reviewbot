"""Command line: review a diff file (or stdin), print a markdown summary."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from .review import review_diff
from .rules import ReviewConfig


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="reviewbot", description=__doc__)
    parser.add_argument("diff", nargs="?", help="diff file path (default: stdin)")
    parser.add_argument("--min-severity", choices=("info", "warning", "error"),
                        default="info")
    parser.add_argument("--disable", action="append", default=[],
                        metavar="RULE", help="disable a rule (repeatable)")
    parser.add_argument("--max-function-lines", type=int, default=40)
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args(argv)

    if args.diff:
        with open(args.diff, encoding="utf-8") as fh:
            text = fh.read()
    else:
        text = sys.stdin.read()

    config = ReviewConfig(
        min_severity=args.min_severity,
        disabled_rules=frozenset(args.disable),
        max_function_lines=args.max_function_lines,
    )
    result = review_diff(text, config)
    if args.format == "json":
        print(json.dumps([asdict(f) for f in result.findings], indent=2))
    else:
        print(result.to_markdown(), end="")
    # Non-zero when any error-severity finding survives the filters,
    # so the bot can gate CI.
    return 1 if any(f.severity == "error" for f in result.findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
