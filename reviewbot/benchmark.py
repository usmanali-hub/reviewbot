"""Review-latency benchmark on a large generated diff."""
from __future__ import annotations

import statistics
import time

from .evaluate import make_diff
from .review import review_diff


def large_diff(files: int = 200, lines_per_file: int = 100) -> str:
    """A generated PR: many files, mostly clean lines, a few real issues."""
    parts = []
    for fi in range(files):
        added = []
        for i in range(lines_per_file):
            if i % 50 == 49:
                added.append(f"print('debug {fi}-{i}')")
            elif i % 25 == 24:
                added.append(f"resp_{i} = requests.get(url_{i})")
            else:
                added.append(f"value_{fi}_{i} = compute_{i}(input_{i})")
        diff, _ = make_diff(f"pkg/module_{fi}.py", added=added, start=1)
        parts.append(diff)
    return "".join(parts)


def benchmark(files: int = 200, lines_per_file: int = 100, runs: int = 5) -> dict:
    diff = large_diff(files, lines_per_file)
    times, findings = [], 0
    for _ in range(runs):
        t0 = time.perf_counter()
        result = review_diff(diff)
        times.append(time.perf_counter() - t0)
        findings = len(result.findings)
    median = statistics.median(times)
    added = files * lines_per_file
    return {
        "files": files, "added_lines": added, "findings": findings,
        "median_seconds": median, "lines_per_second": added / median,
        "diff_bytes": len(diff.encode()),
    }


def main() -> None:
    r = benchmark()
    print(f"large diff: {r['files']} files, {r['added_lines']} added lines, "
          f"{r['diff_bytes'] / 1024:.0f} KiB, {r['findings']} findings")
    print(f"median review time over 5 runs: {r['median_seconds'] * 1000:.1f} ms "
          f"({r['lines_per_second']:,.0f} added lines/sec)")


if __name__ == "__main__":
    main()
