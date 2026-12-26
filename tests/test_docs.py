import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_screens_cover_every_number_exactly_once():
    text = (ROOT / "docs/api/screens.md").read_text()
    numbers = [int(n) for n in re.findall(r"^\| (\d+) \|", text, flags=re.MULTILINE)]
    assert sorted(numbers) == list(range(1, 209))
