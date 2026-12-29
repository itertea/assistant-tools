from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import errno
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from assistant_tools import cli
from assistant_tools.tg import daemon
from assistant_tools.tg.config import ResolvedTgConfig


@pytest.fixture
def profile(tmp_path, monkeypatch):
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    monkeypatch.setattr(daemon, "SOCKET_PATH", runtime / "d.sock")
    monkeypatch.setattr(daemon, "RUNTIME_DIR", runtime)
    monkeypatch.setattr(daemon, "LEGACY_SOCKET", tmp_path / "old.sock")
    monkeypatch.setattr(daemon, "STARTUP_TIMEOUT", 0.1)
    monkeypatch.setattr(daemon, "WATCHDOG_INTERVAL", 0.02)
    session = tmp_path / "login.session"
    session.write_bytes(b"canonical fixture")
    return ResolvedTgConfig("fixture", 1, "fixture", session, tmp_path, tmp_path,
                            None, None, False, 0, True)


class FakeTelegram:
    connected = True
    recovered: asyncio.Event
    sends = 0

    def is_connected(self):
        return self.connected

    async def connect(self):
        self.connected = True
        self.recovered.set()

    async def get_me(self):
        assert self.connected
        return SimpleNamespace(id=19, username=None, first_name="Fixture")

    async def send_message(self, *_args, **_kwargs):
        self.sends += 1
        return SimpleNamespace(id=29)


async def wait_until_listening():
    async def check():
        while not (await daemon.daemon_status())["ok"]:
            await asyncio.sleep(0.005)
    await asyncio.wait_for(check(), 2)


def test_startup_disk_full_recovers_without_a_second_command(profile, monkeypatch):
    async def exercise():
        attempts = 0
        names = []
        client = FakeTelegram()
        client.recovered = asyncio.Event()
        live_copy = asyncio.Event()
        failed = OSError(errno.ENOSPC, "injected fixture")
        original_copy = daemon.shutil.copyfile

        def copy(source, target):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise failed
            return original_copy(source, target)

        @asynccontextmanager
        async def client_factory(conf, **_kwargs):
            assert conf.session_file.is_relative_to(daemon.RUNTIME_DIR)
            assert conf.session_file.read_bytes() == profile.session_file.read_bytes()
            names.append(conf.session_file)
            live_copy.set()
            yield client

        monkeypatch.setattr(daemon.shutil, "copyfile", copy)
        monkeypatch.setattr(daemon, "telegram_client", client_factory)
        task = asyncio.create_task(daemon.run_daemon(profile, recover=True))
        try:
            await asyncio.wait_for(live_copy.wait(), 2)
            await wait_until_listening()
            assert attempts == 2
            # A second launcher must not get its own Telegram session.
            await daemon.run_daemon(profile, recover=True)
            assert len(names) == 1
            # No CLI transaction triggers this recover.
            client.connected = False
            await asyncio.wait_for(client.recovered.wait(), 2)
            assert (await daemon.daemon_request({"cmd": "whoami"}))["ok"]
            assert (await daemon.stop_daemon())["ok"]
            await asyncio.wait_for(task, 2)
            assert not names[0].exists()
            assert profile.session_file.read_bytes() == b"canonical fixture"
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(exercise())


def test_ping_timeout_never_unlinks_socket_or_starts_second_daemon(profile, monkeypatch):
    async def exercise():
        disconnected = asyncio.Event()

        async def accept(reader, writer):
            await reader.read()
            writer.close()
            await writer.wait_closed()
            disconnected.set()

        spawn = Mock(side_effect=AssertionError("must not launch"))
        monkeypatch.setattr(daemon.subprocess, "Popen", spawn)
        async with await asyncio.start_unix_server(accept, path=daemon.SOCKET_PATH):
            with pytest.raises(RuntimeError, match="unresponsive"):
                await daemon.ensure_daemon(profile)
            assert daemon.SOCKET_PATH.is_socket()
            assert not spawn.called
            await asyncio.wait_for(disconnected.wait(), 2)

    asyncio.run(exercise())


def test_full_ownership_db_does_not_hide_confirmed_send(profile, monkeypatch):
    async def exercise():
        client = FakeTelegram()

        @asynccontextmanager
        async def client_factory(_conf, **_kwargs):
            yield client

        async def resolve(*_args):
            return SimpleNamespace(id=19)

        def disk_full(*_args):
            error = sqlite3.OperationalError("database or disk is full")
            error.sqlite_errorcode = sqlite3.SQLITE_FULL
            raise error

        monkeypatch.setattr(daemon, "telegram_client", client_factory)
        monkeypatch.setattr(daemon, "_resolve_peer_entity", resolve)
        monkeypatch.setattr(daemon, "normalize_message", lambda message, **_: {"message_id": message.id})
        monkeypatch.setattr("assistant_tools.tg.sent_db.record_sent", disk_full)
        task = asyncio.create_task(daemon.run_daemon(profile))
        try:
            await wait_until_listening()
            response = await daemon.daemon_request({"cmd": "send", "peer": "me", "text": "fixture"})
            assert response["ok"] and response["data"]["message"]["message_id"] == 29
            assert "storage is full" in response["data"]["tracking_warning"]
            assert client.sends == 1
            assert (await daemon.daemon_request({"cmd": "whoami"}))["ok"]
        finally:
            await daemon.stop_daemon()
            await asyncio.wait_for(task, 2)

    asyncio.run(exercise())


def test_daemon_failure_does_not_fall_through_to_direct_send(profile, monkeypatch):
    async def ensure(*_args):
        pass

    async def broken_reply(_request):
        return {"ok": False, "error": "daemon not running (no socket)", "ipc": "absent"}

    monkeypatch.setattr(daemon, "ensure_daemon", ensure)
    monkeypatch.setattr(daemon, "daemon_request", broken_reply)
    args = cli.build_parser().parse_args(["tg", "send", "me", "fixture"])
    result = cli._daemon_middleware(args, profile)
    assert result is not None and not result.ok and result.provider == "daemon"
