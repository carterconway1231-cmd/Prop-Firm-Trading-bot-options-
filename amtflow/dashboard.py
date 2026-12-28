"""One self-contained HTML page from saved result files. No network, no scripts from elsewhere."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import calendar as cal
from .config import DIR
from .tape import DataError

PAGE = Path(__file__).with_name("dashboard.html")
KINDS = {"selectivity": "hits", "proxy": "directional_value", "proxy_prop": "p_first_attempt_pass", "report": "splits", "experiments": "configs",
         "forward": "rule"}         # one field that only this kind of file has


def build(out: str | Path, now: datetime | None = None, **files: str | None) -> Path:
    """files: selectivity, proxy, proxy_prop, report, experiments, forward (JSON paths; leave out what does not exist yet)."""
    now = (now or datetime.now(timezone.utc)).astimezone(cal.NY)
    if unknown := files.keys() - KINDS.keys():
        raise ValueError(sorted(unknown))
    data = {k: json.loads(Path(v).read_text()) for k, v in files.items() if v}
    for k, d in data.items():
        if not all(isinstance(x, dict) and KINDS[k] in x for x in (d.values() if k == "selectivity" else [d])) or not d:
            raise DataError(f"{files[k]} is not a {k} file")
    data |= {"built": f"{now:%b} {now.day}, {now.year}, {now:%H:%M} New York",
             "changes": len(list((DIR / "experiments").glob("*.toml"))),
             "next": f"{(d := cal.next_eligible(now.date())):%a %b} {d.day}"}
    text = json.dumps(data, default=str).replace("<", "\\u003c")        # a "</script>" inside the data stays data
    Path(out).write_text(PAGE.read_text(encoding="utf-8").replace("__DATA__", text), encoding="utf-8")
    return Path(out)
