"""Append-only journal. Every line is flushed to disk BEFORE the action it describes, so a crash is recoverable."""
from __future__ import annotations

import json
import os
from pathlib import Path


class Journal:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._repair()
        self.f = open(self.path, "a", encoding="utf-8")

    def _repair(self) -> None:
        """Drop a half-written last line left by a crash; damage anywhere else is an error."""
        if not self.path.exists():
            return
        raw = self.path.read_bytes()
        good = raw[: raw.rfind(b"\n") + 1]
        self._parse(good.decode("utf-8"))
        if good != raw:
            with open(self.path, "r+b") as f:                   # only ever shortened: a crash here cannot lose a finished line
                f.truncate(len(good))
                os.fsync(f.fileno())

    @staticmethod
    def _parse(text: str) -> list[dict]:
        return [json.loads(x) for x in text.splitlines() if x.strip()]                  # an editor may have added empty lines

    def write(self, kind: str, ts: int, **data) -> None:
        self.f.write(json.dumps({"kind": kind, "ts": int(ts), **data}, sort_keys=True) + "\n")
        self.f.flush()
        os.fsync(self.f.fileno())

    def read(self) -> list[dict]:
        return self._parse(self.path.read_text(encoding="utf-8"))

    def close(self) -> None:
        self.f.close()
