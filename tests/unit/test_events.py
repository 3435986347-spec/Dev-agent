from __future__ import annotations

import json
from pathlib import Path

import pytest

from devagent.core.events import EventStore, read_events
from devagent.core.types import EventKind, Phase
from devagent.errors import StateError


def test_seq_is_monotonic_and_contiguous(tmp_path: Path) -> None:
    store = EventStore(tmp_path, "run-1")
    for index in range(3):
        event = store.append(
            EventKind.TOOL_CALL, phase=Phase.IMPLEMENT, step=index, payload={"i": index}
        )
        assert event.seq == index + 1

    events = read_events(tmp_path / "events.jsonl")
    assert [e.seq for e in events] == [1, 2, 3]


def test_reopen_continues_seq(tmp_path: Path) -> None:
    EventStore(tmp_path, "run-1").append(
        EventKind.PHASE_ENTERED, phase=Phase.CLARIFY, step=0
    )
    reopened = EventStore(tmp_path, "run-1")
    event = reopened.append(EventKind.PHASE_EXITED, phase=Phase.CLARIFY, step=1)
    assert event.seq == 2


def test_payload_is_redacted(tmp_path: Path) -> None:
    store = EventStore(tmp_path, "run-1")
    store.append(
        EventKind.LLM_CALL,
        phase=Phase.DESIGN,
        step=1,
        payload={"api_key": "sk-abcdef1234567890abcdef"},
    )
    raw = (tmp_path / "events.jsonl").read_text(encoding="utf-8")
    assert "sk-abcdef1234567890abcdef" not in raw


def test_corrupted_stream_raises(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    store = EventStore(tmp_path, "run-1")
    store.append(EventKind.RUN_STARTED, phase=Phase.CLARIFY, step=0)
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"seq": 2, "broken"\n')
    with pytest.raises(StateError):
        read_events(path)


def test_seq_gap_is_detected(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    store = EventStore(tmp_path, "run-1")
    store.append(EventKind.RUN_STARTED, phase=Phase.CLARIFY, step=0)
    record = json.loads(path.read_text(encoding="utf-8").strip())
    record["seq"] = 5
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    with pytest.raises(StateError, match="序号不连续"):
        read_events(path)
