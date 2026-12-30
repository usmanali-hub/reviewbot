"""Unified-diff parser (stdlib only).

Parses git-style unified diffs into files, hunks and lines with accurate
old/new line numbers. Only what a review bot needs: no patch application.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_GIT_RE = re.compile(r"^diff --git a/(.*) b/(.*)$")


@dataclass
class DiffLine:
    kind: str  # "added" | "removed" | "context"
    text: str  # content without the leading +/-/space marker
    old_lineno: int | None
    new_lineno: int | None


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    header: str
    lines: list[DiffLine] = field(default_factory=list)


@dataclass
class FileDiff:
    old_path: str | None
    new_path: str | None
    hunks: list[Hunk] = field(default_factory=list)
    is_new: bool = False
    is_deleted: bool = False
    is_binary: bool = False
    is_rename: bool = False

    @property
    def path(self) -> str:
        return self.new_path or self.old_path or "<unknown>"

    def lines_of(self, kind: str) -> list[DiffLine]:
        return [ln for h in self.hunks for ln in h.lines if ln.kind == kind]

    @property
    def added(self) -> list[DiffLine]:
        return self.lines_of("added")

    @property
    def removed(self) -> list[DiffLine]:
        return self.lines_of("removed")

    @property
    def context(self) -> list[DiffLine]:
        return self.lines_of("context")


def _clean_path(raw: str) -> str | None:
    raw = raw.strip()
    if raw == "/dev/null":
        return None
    # Strip a/ b/ prefixes and trailing timestamps (tab separated).
    raw = raw.split("\t")[0].strip().strip('"')
    if raw.startswith(("a/", "b/")):
        raw = raw[2:]
    return raw


def parse_diff(text: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    current: FileDiff | None = None
    hunk: Hunk | None = None
    old_no = new_no = 0

    def ensure_file() -> FileDiff:
        nonlocal current
        if current is None:
            current = FileDiff(old_path=None, new_path=None)
            files.append(current)
        return current

    for raw in text.splitlines():
        m = _GIT_RE.match(raw)
        if m:
            current = FileDiff(old_path=m.group(1), new_path=m.group(2))
            files.append(current)
            hunk = None
            continue
        if raw.startswith("--- "):
            # Start of a non-git file section if previous file already has hunks
            # or there is no current file; otherwise it refines the git header.
            if current is None or current.hunks:
                current = FileDiff(old_path=None, new_path=None)
                files.append(current)
                hunk = None
            current.old_path = _clean_path(raw[4:])
            if current.old_path is None:
                current.is_new = True
            continue
        if raw.startswith("+++ "):
            f = ensure_file()
            f.new_path = _clean_path(raw[4:])
            if f.new_path is None:
                f.is_deleted = True
            continue
        if raw.startswith("new file"):
            ensure_file().is_new = True
            continue
        if raw.startswith("deleted file"):
            ensure_file().is_deleted = True
            continue
        if raw.startswith(("rename from", "rename to", "similarity index")):
            ensure_file().is_rename = True
            continue
        if raw.startswith(("Binary files", "GIT binary patch")):
            ensure_file().is_binary = True
            continue
        hm = _HUNK_RE.match(raw)
        if hm:
            f = ensure_file()
            hunk = Hunk(
                old_start=int(hm.group(1)),
                old_count=int(hm.group(2) or 1),
                new_start=int(hm.group(3)),
                new_count=int(hm.group(4) or 1),
                header=raw,
            )
            f.hunks.append(hunk)
            old_no, new_no = hunk.old_start, hunk.new_start
            continue
        if hunk is None:
            continue  # index lines, mode lines, preamble, etc.
        if raw.startswith("\\"):
            continue  # "\ No newline at end of file"
        if raw.startswith("+"):
            hunk.lines.append(DiffLine("added", raw[1:], None, new_no))
            new_no += 1
        elif raw.startswith("-"):
            hunk.lines.append(DiffLine("removed", raw[1:], old_no, None))
            old_no += 1
        elif raw.startswith(" ") or raw == "":
            # Empty line inside a hunk is a context line with empty content
            # in sloppy diffs; treat as context.
            content = raw[1:] if raw.startswith(" ") else ""
            hunk.lines.append(DiffLine("context", content, old_no, new_no))
            old_no += 1
            new_no += 1
        # Anything else inside a hunk is ignored rather than fatal.
    return files
