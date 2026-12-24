import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[2]), str(Path(__file__).parent)]


@pytest.fixture(autouse=True)
def looks(tmp_path, monkeypatch):
    """No test may write to the real log of looks at the sealed days."""
    from amtflow import report
    monkeypatch.setattr(report, "LOOKS", tmp_path / "looks.jsonl")
    return report.LOOKS
