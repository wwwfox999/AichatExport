"""断点状态（方案书 3.4.4 / 10 F7）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .sink import write_json_atomic


class HarvestState:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.list_cursor: Any = None
        self.done_convs: list[str] = []
        self.partial: dict[str, int] = {}
        self.totals: dict[str, int] = {}
        self.finished_lists: list[str] = []
        self.save_every = 1
        self._dirty = 0
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (json.JSONDecodeError, OSError):
            return
        self.list_cursor = data.get("list_cursor")
        self.done_convs = list(data.get("done_convs") or [])
        self.partial = {str(k): int(v) for k, v in (data.get("partial") or {}).items()}
        self.totals = {str(k): int(v) for k, v in (data.get("totals") or {}).items()}
        self.finished_lists = list(data.get("finished_lists") or [])

    @property
    def done_set(self) -> set[str]:
        return set(self.done_convs)

    def mark_done(self, conv_id: str) -> None:
        if conv_id not in self.done_convs:
            self.done_convs.append(conv_id)
        self.partial.pop(conv_id, None)
        self.touch()

    def mark_partial(self, conv_id: str, offset: int) -> None:
        self.partial[conv_id] = offset
        self.touch()

    def touch(self) -> None:
        self._dirty += 1
        if self._dirty >= self.save_every:
            self.save()

    def save(self) -> None:
        write_json_atomic(
            self.path,
            {
                "version": 1,
                "list_cursor": self.list_cursor,
                "done_convs": self.done_convs,
                "partial": self.partial,
                "totals": self.totals,
                "finished_lists": self.finished_lists,
            },
        )
        self._dirty = 0
