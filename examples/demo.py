"""Demo: review the sample diff and print the markdown summary."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from reviewbot import review_diff

diff = (pathlib.Path(__file__).parent / "sample.diff").read_text(encoding="utf-8")
print(review_diff(diff).to_markdown(), end="")
