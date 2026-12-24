import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from amtflow import __main__ as cli
from amtflow import dashboard

DOCS = Path(__file__).parents[2] / "docs" / "amtflow"
SAVED = dict(selectivity=DOCS / "selectivity-2026-12-24.json", proxy=DOCS / "result-2026-12-24-bar-proxy.json",
             proxy_prop=DOCS / "topstep-proxy-2026-12-24.json")


def data(path):
    return json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', path.read_text(), re.S)[1])


def test_page_holds_the_saved_results_and_loads_nothing(tmp_path):
    p = dashboard.build(tmp_path / "d.html", datetime(2026, 12, 24, 6, tzinfo=timezone.utc), **SAVED)
    d, text = data(p), p.read_text()
    assert d["proxy"] == json.loads(SAVED["proxy"].read_text()) and d["next"] == "Tue Dec 29" and d["built"].startswith("Dec 24, 2026, 01:00")
    assert re.findall(r"https?://[^\s\"']+", text) == ["http://www.w3.org/2000/svg"] and "innerHTML" not in text


def test_hostile_text_stays_data(tmp_path):
    bad = tmp_path / "r.json"
    bad.write_text(json.dumps({"x": "</script><script>alert(1)</script>"}))
    p = dashboard.build(tmp_path / "d.html", report=bad)
    assert data(p)["report"]["x"].startswith("</script>") and p.read_text().count("</script>") == 2
    with pytest.raises(ValueError):
        dashboard.build(tmp_path / "d.html", other=bad)


def test_cli_dashboard(tmp_path, capsys):
    assert cli.main(["dashboard", str(tmp_path / "d.html"), "--proxy", str(SAVED["proxy"])]) == 0
    assert "selectivity" not in data(tmp_path / "d.html") and data(tmp_path / "d.html")["changes"] == 17
