from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from assistant_tools.tg import daemon
from assistant_tools.tg.config import ResolvedTgConfig


class _FakeMessage:
    def __init__(self, message_id: int, text: str, *, out: bool = False) -> None:
        self.id = message_id
        self.date = None
        self.sender = None
        self.text = text
        self.photo = None
        self.video = None
        self.document = None
        self.audio = None
        self.voice = None
        self.file = None
        self.media = None
        self.grouped_id = None
        self.reply_to = None
        self.out = out
        self.mentioned = False
        self.noforwards = False
        self.action = None


class _AskClient:
    def is_connected(self) -> bool:
        return True

    def __init__(self) -> None:
        self.sent_messages: list[str] = []
        self.reacted_to: list[int] = []

    async def get_messages(self, _entity: Any, limit: int) -> list[_FakeMessage]:
        assert limit == 50
        return [_FakeMessage(101, "old reply one"), _FakeMessage(102, "old reply two")]

    async def send_message(self, _entity: Any, text: str, **_kwargs: object) -> _FakeMessage:
        self.sent_messages.append(text)
        return _FakeMessage(999, text, out=True)

    async def get_input_entity(self, entity: Any) -> Any:
        return entity

    async def __call__(self, request: Any) -> None:
        self.reacted_to.append(int(request.msg_id))


class _CapturingWriter:
    def __init__(self) -> None:
        self.data = bytearray()

    def write(self, data: bytes) -> None:
        self.data.extend(data)

    async def drain(self) -> None:
        return

    def close(self) -> None:
        return

    async def wait_closed(self) -> None:
        return


def _config(tmp_path: Path) -> ResolvedTgConfig:
    return ResolvedTgConfig(
        profile="default",
        api_id=1,
        api_hash="hash",
        session_file=tmp_path / "test.session",
        download_dir=tmp_path / "downloads",
        cache_dir=tmp_path / "cache",
        session_string=None,
        proxy=None,
        takeout=False,
        sleep_threshold=60,
        hide_password=False,
    )


def test_ask_marks_pending_messages_that_predate_the_current_ask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve_peer_entity(_client: Any, _peer: str) -> Any:
        return SimpleNamespace(id=1, username="me")

    async def fake_get_peer_id(_client: Any, _entity: Any) -> int:
        return 1

    monkeypatch.setattr(daemon, "_resolve_peer_entity", fake_resolve_peer_entity)
    monkeypatch.setattr(daemon, "_get_peer_id", fake_get_peer_id)
    monkeypatch.setattr("assistant_tools.tg.sent_db.get_last_ask", lambda *_args, **_kwargs: 100)
    monkeypatch.setattr("assistant_tools.tg.sent_db.record_ask", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("assistant_tools.tg.sent_db.record_sent", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("assistant_tools.tg.sent_db.is_own_message", lambda *_args, **_kwargs: False)

    async def run() -> tuple[dict[str, Any], _AskClient]:
        reader = asyncio.StreamReader()
        reader.feed_data(json.dumps({
            "cmd": "ask",
            "peer": "me",
            "text": "fresh question",
            "timeout": 0,
            "session_id": "session-1",
        }).encode() + b"\n")
        reader.feed_eof()
        writer = _CapturingWriter()
        client = _AskClient()
        await daemon.handle_client(reader, writer, client, _config(tmp_path), asyncio.Lock())
        payload = json.loads(bytes(writer.data))
        assert isinstance(payload, dict)
        return payload, client

    payload, client = asyncio.run(run())

    assert payload["ok"] is True
    data = payload["data"]
    assert [response["message_id"] for response in data["responses"]] == [102, 101]
    assert data["ask"] == {
        "mode": "pending_before_ask",
        "question_sent": False,
        "pending_before_ask": True,
        "pending_before_ask_count": 2,
        "session_id": "session-1",
        "next_action": "process_or_skip_pending_then_ask_again",
        "note": "Pending user messages already existed before this ask, so no fresh ask was sent. Process or intentionally skip these pending replies, then run ask again if you still need a new question.",
    }
    assert client.sent_messages == []
    assert client.reacted_to == [102, 101]


def test_collect_only_ask_still_returns_pending_backlog_instead_of_empty_responses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve_peer_entity(_client: Any, _peer: str) -> Any:
        return SimpleNamespace(id=1, username="me")

    async def fake_get_peer_id(_client: Any, _entity: Any) -> int:
        return 1

    monkeypatch.setattr(daemon, "_resolve_peer_entity", fake_resolve_peer_entity)
    monkeypatch.setattr(daemon, "_get_peer_id", fake_get_peer_id)
    monkeypatch.setattr("assistant_tools.tg.sent_db.get_last_ask", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr("assistant_tools.tg.sent_db.record_ask", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("assistant_tools.tg.sent_db.record_sent", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("assistant_tools.tg.sent_db.is_own_message", lambda *_args, **_kwargs: False)

    async def run() -> tuple[dict[str, Any], _AskClient]:
        reader = asyncio.StreamReader()
        reader.feed_data(json.dumps({
            "cmd": "ask",
            "peer": "me",
            "timeout": 0,
            "session_id": "session-2",
        }).encode() + b"\n")
        reader.feed_eof()
        writer = _CapturingWriter()
        client = _AskClient()
        await daemon.handle_client(reader, writer, client, _config(tmp_path), asyncio.Lock())
        payload = json.loads(bytes(writer.data))
        assert isinstance(payload, dict)
        return payload, client

    payload, client = asyncio.run(run())

    assert payload["ok"] is True
    data = payload["data"]
    assert [response["message_id"] for response in data["responses"]] == [102, 101]
    assert data["ask"]["mode"] == "pending_before_ask"
    assert data["ask"]["question_sent"] is False
    assert data["ask"]["pending_before_ask"] is True
    assert data["ask"]["pending_before_ask_count"] == 2
    assert client.sent_messages == []
