from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from assistant_tools.tg import commands
from assistant_tools.tg.config import ResolvedTgConfig
from assistant_tools.tg.media_background import PreparedMedia


class UploadFailure(RuntimeError):
    pass


class FailingClient:
    async def send_file(self, *_args: object, **_kwargs: object) -> None:
        raise UploadFailure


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


def install_failing_client(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def fake_telegram_client(_config: ResolvedTgConfig):
        yield FailingClient()

    async def fake_resolve_peer_entity(_client: Any, _peer: str) -> Any:
        return SimpleNamespace(id=1, username="me")

    monkeypatch.setattr(commands, "telegram_client", fake_telegram_client)
    monkeypatch.setattr(commands, "_resolve_peer_entity", fake_resolve_peer_entity)


def test_single_upload_failure_removes_prepared_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.png"
    source.write_bytes(b"source")
    prepared = tmp_path / "prepared.png"
    prepared.write_bytes(b"prepared")
    install_failing_client(monkeypatch)
    monkeypatch.setattr(
        "assistant_tools.tg.media_background.prepare_media_background",
        lambda _path, _background: PreparedMedia(path=prepared, temporary=True),
    )

    with pytest.raises(UploadFailure):
        asyncio.run(
            commands.send_photo(
                config(tmp_path), "me", str(source), None, None, False, background="checkerboard"
            )
        )

    assert not prepared.exists()


def test_album_upload_failure_removes_every_prepared_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sources = [tmp_path / "one.png", tmp_path / "two.webp"]
    for source in sources:
        source.write_bytes(b"source")
    prepared_paths = [tmp_path / "one-prepared.png", tmp_path / "two-prepared.png"]
    for prepared in prepared_paths:
        prepared.write_bytes(b"prepared")
    prepared_iter = iter(prepared_paths)
    install_failing_client(monkeypatch)
    monkeypatch.setattr(
        "assistant_tools.tg.media_background.prepare_media_background",
        lambda _path, _background: PreparedMedia(path=next(prepared_iter), temporary=True),
    )

    with pytest.raises(UploadFailure):
        asyncio.run(
            commands.send_album(
                config(tmp_path),
                "me",
                [str(source) for source in sources],
                None,
                None,
                False,
                background="#1a2b3c",
            )
        )

    assert all(not prepared.exists() for prepared in prepared_paths)
