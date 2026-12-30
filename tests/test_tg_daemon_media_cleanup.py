from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from assistant_tools.tg import daemon
from assistant_tools.tg.config import ResolvedTgConfig
from assistant_tools.tg.media_background import PreparedMedia


class UploadFailure(RuntimeError):
    pass


class FailingClient:
    def is_connected(self) -> bool:
        return True

    async def send_file(self, *_args: object, **_kwargs: object) -> None:
        raise UploadFailure


class ReconnectingClient(FailingClient):
    def __init__(self, *, succeeds: bool) -> None:
        self.succeeds = succeeds
        self.connect_calls = 0
        self.connected = False
        self.history_calls = 0

    def is_connected(self) -> bool:
        return self.connected

    async def connect(self) -> None:
        self.connect_calls += 1
        await asyncio.sleep(0)
        self.connected = self.succeeds

    async def iter_messages(self, *_args: Any, **_kwargs: Any):
        assert self.connected
        self.history_calls += 1
        for item in ():
            yield item


class CapturingWriter:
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


def config(tmp_path: Path) -> ResolvedTgConfig:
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


async def exchange(tmp_path: Path, client: Any, lock: asyncio.Lock, request: dict[str, object]):
    reader = asyncio.StreamReader()
    reader.feed_data(json.dumps(request).encode() + b"\n")
    reader.feed_eof()
    writer = CapturingWriter()
    await daemon.handle_client(reader, writer, client, config(tmp_path), lock)
    return json.loads(bytes(writer.data))


def run_daemon_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: dict[str, object],
) -> dict[str, object]:
    async def fake_resolve_peer_entity(_client: Any, _peer: str) -> Any:
        return SimpleNamespace(id=1, username="me")

    monkeypatch.setattr(daemon, "_resolve_peer_entity", fake_resolve_peer_entity)

    return asyncio.run(exchange(tmp_path, FailingClient(), asyncio.Lock(), request))


def test_daemon_single_upload_failure_removes_prepared_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.webp"
    source.write_bytes(b"source")
    prepared = tmp_path / "prepared.png"
    prepared.write_bytes(b"prepared")
    monkeypatch.setattr(
        "assistant_tools.tg.media_background.prepare_media_background",
        lambda _path, _background: PreparedMedia(path=prepared, temporary=True),
    )

    response = run_daemon_request(
        tmp_path,
        monkeypatch,
        {"cmd": "send_photo", "peer": "me", "path": str(source), "background": "checkerboard"},
    )

    assert response["ok"] is False
    assert not prepared.exists()


def test_daemon_album_upload_failure_removes_every_prepared_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sources = [tmp_path / "one.png", tmp_path / "two.webp"]
    for source in sources:
        source.write_bytes(b"source")
    prepared_paths = [tmp_path / "one-prepared.png", tmp_path / "two-prepared.png"]
    for prepared in prepared_paths:
        prepared.write_bytes(b"prepared")
    prepared_iter = iter(prepared_paths)
    monkeypatch.setattr(
        "assistant_tools.tg.media_background.prepare_media_background",
        lambda _path, _background: PreparedMedia(path=next(prepared_iter), temporary=True),
    )

    response = run_daemon_request(
        tmp_path,
        monkeypatch,
        {
            "cmd": "send_album",
            "peer": "me",
            "paths": [str(source) for source in sources],
            "background": "#1a2b3c",
        },
    )

    assert response["ok"] is False
    assert all(not prepared.exists() for prepared in prepared_paths)


def test_telegram_operation_reconnects_before_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def resolve(_client: Any, _peer: str) -> Any:
        return SimpleNamespace(id=1, username="me")

    monkeypatch.setattr(daemon, "_resolve_peer_entity", resolve)
    client = ReconnectingClient(succeeds=True)

    async def execute_requests():
        lock = asyncio.Lock()
        request = {"cmd": "history", "peer": "me", "limit": 1}
        return await asyncio.gather(
            exchange(tmp_path, client, lock, request),
            exchange(tmp_path, client, lock, request),
        )

    assert all(row == {"ok": True, "data": {"items": []}} for row in asyncio.run(execute_requests()))
    assert client.connect_calls == 1
    assert client.history_calls == 2


def test_failed_reconnect_returns_readiness_error_without_dispatch(
    tmp_path: Path,
) -> None:
    client = ReconnectingClient(succeeds=False)
    response = asyncio.run(exchange(
        tmp_path, client, asyncio.Lock(), {"cmd": "history", "peer": "me", "limit": 1},
    ))
    assert response == {"ok": False, "error": "Telegram daemon could not reconnect"}
    assert client.connect_calls == 1
    assert client.history_calls == 0
