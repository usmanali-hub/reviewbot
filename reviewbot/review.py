"""Review orchestration and markdown summary rendering."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from .diffparse import parse_diff
from .rules import Finding, ReviewConfig, dedupe, review_file

_SEV_ORDER = {"error": 0, "warning": 1, "info": 2}


@dataclass
class ReviewResult:
    findings: list[Finding]
    files_reviewed: int
    added_lines: int

    @property
    def by_severity(self) -> Counter:
        return Counter(f.severity for f in self.findings)

    @property
    def by_rule(self) -> Counter:
        return Counter(f.rule for f in self.findings)

    def to_markdown(self) -> str:
        return render_markdown(self)


def review_diff(diff_text: str, config: ReviewConfig | None = None) -> ReviewResult:
    config = config or ReviewConfig()
    files = parse_diff(diff_text)
    findings: list[Finding] = []
    for f in files:
        findings.extend(review_file(f, config))
    findings = [f for f in dedupe(findings) if config.allows(f)]
    findings.sort(key=lambda f: (_SEV_ORDER[f.severity], f.file, f.line, f.rule))
    return ReviewResult(
        findings=findings,
        files_reviewed=sum(1 for f in files if f.path.endswith(".py") and not f.is_deleted),
        added_lines=sum(len(f.added) for f in files),
    )


def render_markdown(result: ReviewResult) -> str:
    lines = ["## reviewbot summary", ""]
    if not result.findings:
        lines.append(
            f"No findings. Reviewed {result.added_lines} added lines "
            f"across {result.files_reviewed} Python file(s)."
        )
        return "\n".join(lines) + "\n"
    sev = result.by_severity
    lines.append(
        f"**{len(result.findings)} finding(s)** in {result.added_lines} added lines "
        f"across {result.files_reviewed} Python file(s): "
        + ", ".join(f"{sev.get(s, 0)} {s}" for s in ("error", "warning", "info"))
        + "."
    )
    lines.append("")
    lines.append("| Severity | Location | Rule | Finding |")
    lines.append("|---|---|---|---|")
    for f in result.findings:
        lines.append(f"| {f.severity} | `{f.location}` | {f.rule} | {f.message} |")
    lines.append("")
    lines.append("### Suggestions")
    lines.append("")
    for f in result.findings:
        lines.append(f"- `{f.location}` ({f.rule}): {f.suggestion}")
    return "\n".join(lines) + "\n"
