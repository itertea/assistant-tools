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
    async def send_file(self, *_args: object, **_kwargs: object) -> None:
        raise UploadFailure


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


class DisconnectedClient:
    def is_connected(self) -> bool:
        return False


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


def run_daemon_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: dict[str, object],
) -> dict[str, object]:
    async def fake_resolve_peer_entity(_client: Any, _peer: str) -> Any:
        return SimpleNamespace(id=1, username="me")

    monkeypatch.setattr(daemon, "_resolve_peer_entity", fake_resolve_peer_entity)

    async def execute_request() -> CapturingWriter:
        reader = asyncio.StreamReader()
        reader.feed_data(json.dumps(request).encode() + b"\n")
        reader.feed_eof()
        writer: Any = CapturingWriter()
        client: Any = FailingClient()
        await daemon.handle_client(reader, writer, client, config(tmp_path))
        return writer

    writer = asyncio.run(execute_request())
    response: object = json.loads(bytes(writer.data))
    assert isinstance(response, dict)
    return response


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


def test_ping_does_not_advertise_a_disconnected_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def execute_request() -> CapturingWriter:
        reader = asyncio.StreamReader()
        reader.feed_data(b'{"cmd":"ping"}\n')
        reader.feed_eof()
        writer = CapturingWriter()
        await daemon.handle_client(reader, writer, DisconnectedClient(), config(tmp_path))
        return writer

    writer = asyncio.run(execute_request())
    response = json.loads(bytes(writer.data))
    assert response == {
        "ok": False,
        "error": "daemon disconnected",
        "version": daemon._DAEMON_VERSION,
    }
