import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from amtflow import __main__ as cli
from amtflow import dashboard
from amtflow.tape import DataError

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


def test_strategies_without_trades_and_wild_ranges_still_draw(tmp_path):
    """Needs the browser that comes with this environment; skipped where there is none."""
    import shutil
    import subprocess
    if not shutil.which("node") or subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode:
        pytest.skip("no browser")
    row = lambda lo, hi: {"opportunities": 9, "trades": 9, "win_rate": .5, "profit_factor": None, "net": 1, "max_drawdown": 2, "max_consecutive_losses": 1,
                          "months_positive": "1/1", "expectancy_r": {"mean": 0, "lo": lo, "hi": hi, "p": .5}}
    part = {"days": 20, "results": {"B/price": row(-3, 9e7), "B/reward": row(None, None), "A/price": {"opportunities": 4, "trades": 0, "days": 20, "trade_days": 0}},
            "skipped": {"A/price": {"spread": 4}}, "reward_vs_price": {"kept": 0, "rejected": 0, "note": "none"}}
    rep = {"config": {"name": "x"}, "instrument": "NQ", "days": 20, "synthetic": True, "breakdown": {"A/price": {}, "B/price": {"hour": {"10:00": {"trades": 9, "mean_r": -.4}}}},
           "walk_forward": {"trades": 7, "test_r": {"mean": -.2, "lo": None, "hi": None}, "folds": [{"test": "a to b", "pick": None, "train_r": None, "test_trades": 0, "test_r": None}]},
           "splits": {"development": part, "validation": part, "final": {"days": 4, "sealed": "x"}},
           "first_question": {"verdict": "INCONCLUSIVE", "trades": 470, "detectable_r": .19, "expectancy_r": {"mean": .12, "lo": -.07, "hi": .31}}}
    (tmp_path / "r.json").write_text(json.dumps(rep))
    fwd = {"rule": {"min_signals": 300, "min_days": 100}, "signals": 12, "days": 5, "verdict": "TOO EARLY: 12 of 300 signals", "move_ticks": {"mean": 4.2, "lo": None, "hi": None},
           "reward_vs_price": {"kept": 12, "rejected": 0, "note": "identical"}}
    (tmp_path / "f.json").write_text(json.dumps(fwd))
    (tmp_path / "e.json").write_text(json.dumps({"days": 3, "configs": {"baseline": {}, "overnight": {}}, "no_result": {"overnight": "no overnight tape"}}))
    page = dashboard.build(tmp_path / "d.html", report=tmp_path / "r.json", forward=tmp_path / "f.json", experiments=tmp_path / "e.json")
    js = """const {chromium} = require('playwright'); (async () => { const b = await chromium.launch(), p = await b.newPage({viewport: {width: 375, height: 800}}), bad = [];
      p.on('pageerror', e => bad.push(String(e))); await p.goto('file://' + process.argv[1], {timeout: 20000});
      const cut = await p.evaluate(() => { const c = [...document.querySelectorAll('section')].find(x => x.innerText.startsWith('The first question'));
        return [...c.querySelectorAll('*')].filter(x => x.scrollWidth > x.clientWidth + 1 && x.clientWidth || x.getBoundingClientRect().right > innerWidth - 16).map(x => x.innerText); });
      const lines = await p.locator('svg line').count(); await p.evaluate(() => document.querySelectorAll('details').forEach(x => x.open = true));
      const wide = await p.evaluate(() => document.documentElement.scrollWidth > innerWidth), text = await p.innerText('body');
      await p.getByLabel('Strategy').selectOption('A/price'); const none = await p.innerText('body');
      console.log(JSON.stringify({bad, cut, lines, wide, text, none})); await b.close(); })();"""
    r = subprocess.run(["node", "-e", js, str(page)], capture_output=True, text=True, timeout=60)
    d = json.loads(r.stdout)
    assert not d["bad"] and d["lines"] < 40 and not d["cut"] and not d["wide"]              # the answer that matters fits on a phone, without scrolling
    for x in ("12 of 300", "+4.2", "No result: overnight (no overnight tape).", "One strategy in full", "Max drawdown, trade by trade", "\u22120.40R", "Hour, New York",
              "7 trades on unseen days: \u22120.20R on average."):
        assert x in d["text"], x
    assert "No trade in this period." in d["none"] and "No trade in this period." not in d["text"]
    assert all(x in d["text"] for x in ("INCONCLUSIVE", "470", "+0.12R", "\u22120.07R to +0.31R", "+0.19R"))
    assert "Not enough trades for a range: Failed extension \u00b7 Reward (9), Edge rejection \u00b7 Price control (0)." in d["text"]


def test_hostile_text_stays_data(tmp_path):
    bad = tmp_path / "r.json"
    bad.write_text(json.dumps({"splits": {}, "x": "</script><script>alert(1)</script>"}))
    p = dashboard.build(tmp_path / "d.html", report=bad)
    assert data(p)["report"]["x"].startswith("</script>") and p.read_text().count("</script>") == 2
    with pytest.raises(ValueError):
        dashboard.build(tmp_path / "d.html", other=bad)
    for kind in ("proxy", "experiments", "selectivity", "forward"):                         # a file of another kind once gave an empty page
        with pytest.raises(DataError, match=f"is not a {kind} file"):
            dashboard.build(tmp_path / "d2.html", **{kind: bad})
    assert not (tmp_path / "d2.html").exists()


def test_cli_dashboard(tmp_path, capsys):
    assert cli.main(["dashboard", str(tmp_path / "d.html"), "--proxy", str(SAVED["proxy"])]) == 0
    assert "selectivity" not in data(tmp_path / "d.html") and data(tmp_path / "d.html")["changes"] == 24
