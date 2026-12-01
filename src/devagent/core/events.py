"""事件流：append-only 的 JSONL，带单调序号与 fsync。

设计取舍：
- 每条事件立即 fsync：崩溃时最多丢最后一条，而不是丢整个阶段。
- 序号由文件内容推导（读最后一行），不依赖内存计数，重启后仍然连续。
- 事件是"可回放的事实"，state.json 只是加速恢复的缓存。
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

from devagent.core.redact import redact_obj
from devagent.core.types import Event, EventKind, Phase, utcnow
from devagent.errors import StateError


class EventSink(Protocol):
    """事件写入的最小契约。测试里可以用内存实现替换文件实现。"""

    def append(
        self,
        kind: EventKind,
        *,
        phase: Phase,
        step: int,
        payload: dict[str, Any] | None = None,
    ) -> Event: ...


def read_events(path: Path) -> list[Event]:
    """读取并校验事件流。任何一行损坏都视为状态不可信。"""
    if not path.exists():
        return []
    events: list[Event] = []
    expected = 1
    with path.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                event = Event.model_validate_json(line)
            except Exception as exc:
                raise StateError(f"{path}:{lineno} 事件解析失败: {exc}") from exc
            if event.seq != expected:
                raise StateError(
                    f"{path}:{lineno} 事件序号不连续：期望 {expected}，实际 {event.seq}"
                )
            events.append(event)
            expected += 1
    return events


class EventStore:
    """单个 run 的事件写入器。"""

    def __init__(self, run_dir: Path, run_id: str) -> None:
        self._path = run_dir / "events.jsonl"
        self._run_id = run_id
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._seq = self._last_seq()

    @property
    def path(self) -> Path:
        return self._path

    @property
    def last_seq(self) -> int:
        return self._seq

    def _last_seq(self) -> int:
        if not self._path.exists():
            return 0
        last = 0
        with self._path.open("r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    last = int(json.loads(stripped)["seq"])
                except (json.JSONDecodeError, KeyError, TypeError) as exc:
                    raise StateError(f"事件流末尾损坏，无法续写: {exc}") from exc
        return last

    def append(
        self,
        kind: EventKind,
        *,
        phase: Phase,
        step: int,
        payload: dict[str, Any] | None = None,
    ) -> Event:
        self._seq += 1
        event = Event(
            seq=self._seq,
            ts=utcnow(),
            run_id=self._run_id,
            kind=kind,
            phase=phase,
            step=step,
            payload=redact_obj(payload or {}),
        )
        line = event.model_dump_json()
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return event

    def iter_events(self) -> Iterator[Event]:
        yield from read_events(self._path)
