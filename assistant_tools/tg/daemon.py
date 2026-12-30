"""Telegram daemon — single persistent connection, serves commands via unix socket."""
from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import replace
import errno
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from telethon import TelegramClient
from telethon.tl.types import InputPeerSelf

from assistant_tools.tg.client import make_client, telegram_client
from assistant_tools.tg.commands import (
    _get_peer_id,
    _resolve_peer_entity,
    normalize_message,
)
from assistant_tools.tg.config import ResolvedTgConfig
from assistant_tools.tg.normalize import normalize_chat


LEGACY_SOCKET = Path(os.environ.get("TMPDIR") or "/tmp") / "kit-tg-daemon.sock"


def _runtime_dir() -> Path | None:
    if not hasattr(os, "getuid"):
        return None
    path = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    try:
        info = path.lstat()
    except OSError:
        return None
    if path.is_absolute() and stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077:
        return path
    return None


RUNTIME_DIR = _runtime_dir()
SOCKET_PATH = RUNTIME_DIR / "kit-tg-daemon.sock" if RUNTIME_DIR else LEGACY_SOCKET
WATCHDOG_INTERVAL = 30  # retain the existing watchdog cadence
STARTUP_TIMEOUT = 3

# Version = hash of this file, changes on every update
import hashlib as _hashlib

def _compute_version() -> str:
    """Hash all package .py files to detect any code change."""
    pkg_dir = Path(__file__).parent.parent
    h = _hashlib.md5()
    for f in sorted(pkg_dir.rglob("*.py")):
        h.update(f.read_bytes())
    return h.hexdigest()[:8]

_DAEMON_VERSION = _compute_version()


async def restore_connection(client: TelegramClient, lock: asyncio.Lock) -> None:
    if client.is_connected():
        return
    async with lock:
        if not client.is_connected():
            try:
                await asyncio.wait_for(client.connect(), WATCHDOG_INTERVAL)
            except Exception:
                raise RuntimeError("Telegram daemon could not reconnect") from None
            if not client.is_connected():
                raise RuntimeError("Telegram daemon could not reconnect")


async def handle_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    client: TelegramClient,
    config: ResolvedTgConfig,
    reconnect_lock: asyncio.Lock,
    shutdown: asyncio.Event | None = None,
) -> None:
    cmd = None
    try:
        data = await reader.readline()
        if not data:
            return
        request = json.loads(data.decode())
        cmd = request.get("cmd")
        if cmd not in {"ping", "shutdown"}:
            # Before any Telegram operation. A failed operation is never
            # replayed: it may have reached Telegram before a disconnect.
            await restore_connection(client, reconnect_lock)
        result: dict[str, Any] = {"ok": False, "error": "unknown command"}

        if cmd == "ping":
            result = {"ok": True, "data": "pong", "version": _DAEMON_VERSION,
                      "connected": client.is_connected(), "profile": config.profile,
                      "session_file": str(config.session_file.resolve())}

        elif cmd == "whoami":
            me = await client.get_me()
            result = {"ok": True, "data": {"id": me.id, "username": me.username, "first_name": me.first_name}}

        elif cmd == "shutdown":
            result = {"ok": True, "data": "shutting down"}

        elif cmd == "history":
            peer = request["peer"]
            limit = request.get("limit", 10)
            entity = await _resolve_peer_entity(client, peer)
            items = []
            async for message in client.iter_messages(entity, limit=limit):
                items.append(normalize_message(message, chat_entity=entity, full=request.get("full", False)))
            result = {"ok": True, "data": {"items": items}}

        elif cmd == "send":
            peer = request["peer"]
            text = request["text"]
            entity = await _resolve_peer_entity(client, peer)
            kwargs: dict[str, Any] = {}
            if request.get("reply_to"):
                kwargs["reply_to"] = request["reply_to"]
            if request.get("parse_mode"):
                kwargs["parse_mode"] = request["parse_mode"]
            message = await client.send_message(entity, text, **kwargs)
            # Track sent message
            from assistant_tools.tg.sent_db import record_sent
            peer_id = await _get_peer_id(client, entity)
            msg_id = int(getattr(message, "id", 0) or 0)
            result = {"ok": True, "data": {"message": normalize_message(message, chat_entity=entity)}}
            if peer_id and msg_id:
                try:
                    record_sent(config, peer_id, msg_id)
                except (OSError, sqlite3.Error) as error:
                    if not _storage_full(error):
                        raise
                    result["data"]["tracking_warning"] = "Message sent; ownership was not saved because storage is full."

        elif cmd == "find_dialog":
            from telethon.tl.functions.contacts import SearchRequest
            from assistant_tools.tg.commands import local_dialog_matches
            query = request["query"]
            limit = request.get("limit", 20)
            dialogs = [dialog async for dialog in client.iter_dialogs()]
            matches = local_dialog_matches(dialogs, query, limit=limit)
            seen = {int(item["chat"]["id"]) for item in matches}
            r = await client(SearchRequest(q=query, limit=limit))
            for user in (r.users or []):
                chat = normalize_chat(user)
                if int(chat["id"]) not in seen and len(matches) < limit:
                    matches.append({"type": "user", "chat": chat})
                    seen.add(int(chat["id"]))
            for chat in (r.chats or []):
                normalized = normalize_chat(chat)
                if int(normalized["id"]) not in seen and len(matches) < limit:
                    matches.append({"type": "chat", "chat": normalized})
                    seen.add(int(normalized["id"]))
            result = {"ok": True, "data": {"matches": matches}}

        elif cmd == "get":
            peer = request["peer"]
            message_ids = request["message_ids"]
            entity = await _resolve_peer_entity(client, peer)
            messages = await client.get_messages(entity, ids=message_ids)
            items = []
            for msg in (messages if isinstance(messages, list) else [messages]):
                if msg:
                    items.append(normalize_message(msg, chat_entity=entity, full=request.get("full", False)))
            result = {"ok": True, "data": {"items": items}}

        elif cmd == "forward":
            from_entity = await _resolve_peer_entity(client, request["from_peer"])
            to_entity = await _resolve_peer_entity(client, request["to_peer"])
            messages = await client.forward_messages(to_entity, request["message_ids"], from_entity)
            items = []
            for msg in (messages if isinstance(messages, list) else [messages]):
                if msg:
                    items.append(normalize_message(msg, chat_entity=to_entity))
            result = {"ok": True, "data": {"messages": items}}

        elif cmd == "edit":
            peer = request["peer"]
            entity = await _resolve_peer_entity(client, peer)
            kwargs = {}
            if request.get("parse_mode"):
                kwargs["parse_mode"] = request["parse_mode"]
            message = await client.edit_message(entity, request["message_id"], request["text"], **kwargs)
            result = {"ok": True, "data": {"message": normalize_message(message, chat_entity=entity)}}

        elif cmd == "edit_media":
            from assistant_tools.tg.sent_db import is_own_message
            from assistant_tools.tg.normalize import normalize_media
            peer = request["peer"]
            entity = await _resolve_peer_entity(client, peer)
            peer_id = await _get_peer_id(client, entity)
            message_id = request["message_id"]
            if not is_own_message(config, peer_id, message_id):
                result = {"ok": False, "error": "Can only edit messages sent by kit"}
            else:
                message = await client.edit_message(
                    entity, message_id, request.get("caption"),
                    file=request["path"], force_document=bool(request.get("document", False)),
                )
                result = {"ok": True, "data": {
                    "path": request["path"],
                    "message_id": int(getattr(message, "id", message_id) or message_id),
                    "media": normalize_media(message),
                    "message": normalize_message(message, chat_entity=entity, full=request.get("full", False)),
                }}

        elif cmd == "delete":
            peer = request["peer"]
            entity = await _resolve_peer_entity(client, peer)
            await client.delete_messages(entity, request["message_ids"])
            result = {"ok": True, "data": {"deleted": request["message_ids"]}}

        elif cmd == "send_file":
            from assistant_tools.tg.sent_db import record_sent
            peer = request["peer"]
            path = request["path"]
            entity = await _resolve_peer_entity(client, peer)
            message = await client.send_file(
                entity, path, caption=request.get("caption"),
                reply_to=request.get("reply_to"), force_document=True,
            )
            peer_id = await _get_peer_id(client, entity)
            msg_id = int(getattr(message, "id", 0) or 0)
            if peer_id and msg_id:
                record_sent(config, peer_id, msg_id)
            result = {"ok": True, "data": {"message": normalize_message(message, chat_entity=entity)}}

        elif cmd == "send_photo":
            from assistant_tools.tg.media_background import prepare_media_background
            from assistant_tools.tg.media_background import prepare_video_upload
            from assistant_tools.tg.sent_db import record_sent
            peer = request["peer"]
            path = request["path"]
            entity = await _resolve_peer_entity(client, peer)

            # Add silent audio to videos without sound (prevents gif conversion)
            prepared = prepare_media_background(Path(path), request.get("background"))
            upload_path = str(prepared.path)
            tmp_paths = [upload_path] if prepared.temporary else []
            try:
                if path.lower().endswith((".mp4", ".mkv", ".avi", ".mov", ".webm")):
                    prepared_video = prepare_video_upload(prepared.path)
                    upload_path = str(prepared_video.path)
                    if prepared_video.temporary:
                        tmp_paths.append(upload_path)

                message = await client.send_file(
                    entity, upload_path, caption=request.get("caption"),
                    reply_to=request.get("reply_to"), force_document=False,
                    supports_streaming=True,
                )
                peer_id = await _get_peer_id(client, entity)
                msg_id = int(getattr(message, "id", 0) or 0)
                if peer_id and msg_id:
                    record_sent(config, peer_id, msg_id)
                result = {"ok": True, "data": {"message": normalize_message(message, chat_entity=entity)}}
            finally:
                for tmp_path in tmp_paths:
                    Path(tmp_path).unlink(missing_ok=True)

        elif cmd == "send_album":
            from assistant_tools.tg.media_background import PreparedMedia
            from assistant_tools.tg.media_background import prepare_media_background
            from assistant_tools.tg.media_background import prepare_video_upload
            from assistant_tools.tg.sent_db import record_sent
            peer = request["peer"]
            paths = request["paths"]
            entity = await _resolve_peer_entity(client, peer)

            # Add silent audio to videos without sound
            prepared_paths: list[PreparedMedia] = []
            upload_paths: list[str] = []
            temp_files: list[str] = []
            try:
                for path in paths:
                    prepared = prepare_media_background(Path(path), request.get("background"))
                    prepared_paths.append(prepared)
                    if prepared.temporary:
                        temp_files.append(str(prepared.path))

                for prepared in prepared_paths:
                    upload_path = str(prepared.path)
                    if upload_path.lower().endswith((".mp4", ".mkv", ".avi", ".mov", ".webm")):
                        prepared_video = prepare_video_upload(prepared.path)
                        upload_path = str(prepared_video.path)
                        if prepared_video.temporary:
                            temp_files.append(upload_path)
                    upload_paths.append(upload_path)

                messages = await client.send_file(
                    entity, upload_paths, caption=request.get("caption"),
                    reply_to=request.get("reply_to"),
                )
                peer_id = await _get_peer_id(client, entity)
                items = []
                for msg in (messages if isinstance(messages, list) else [messages]):
                    msg_id = int(getattr(msg, "id", 0) or 0)
                    if peer_id and msg_id:
                        record_sent(config, peer_id, msg_id)
                    items.append(normalize_message(msg, chat_entity=entity))
                result = {"ok": True, "data": {"messages": items}}
            finally:
                for temp_file in temp_files:
                    Path(temp_file).unlink(missing_ok=True)

        elif cmd == "send_voice":
            from assistant_tools.tg.sent_db import record_sent
            peer = request["peer"]
            path = request["path"]
            entity = await _resolve_peer_entity(client, peer)
            import mimetypes
            message = await client.send_file(
                entity, path, caption=request.get("caption"),
                reply_to=request.get("reply_to"), voice_note=True,
            )
            peer_id = await _get_peer_id(client, entity)
            msg_id = int(getattr(message, "id", 0) or 0)
            if peer_id and msg_id:
                record_sent(config, peer_id, msg_id)
            result = {"ok": True, "data": {"message": normalize_message(message, chat_entity=entity)}}

        elif cmd == "resolve":
            entity = await client.get_entity(request["peer"])
            result = {"ok": True, "data": {"chat": normalize_chat(entity)}}

        elif cmd == "dialogs":
            from assistant_tools.tg.normalize import normalize_dialog
            limit = request.get("limit", 20)
            full = request.get("full", False)
            items = []
            async for dialog in client.iter_dialogs(limit=limit):
                items.append(normalize_dialog(dialog, full=full))
            result = {"ok": True, "data": {"items": items}}

        elif cmd == "participants":
            from assistant_tools.tg.normalize import normalize_user
            peer = request["peer"]
            limit = request.get("limit", 100)
            entity = await _resolve_peer_entity(client, peer)
            participants = await client.get_participants(entity, limit=limit)
            items = [normalize_user(p) for p in participants]
            result = {"ok": True, "data": {"items": items}}

        elif cmd == "react":
            from telethon.tl.functions.messages import SendReactionRequest
            from telethon.tl.types import ReactionEmoji
            peer = request["peer"]
            message_id = request["message_id"]
            emoji = request.get("emoji", "👍")
            entity = await _resolve_peer_entity(client, peer)
            react_peer = await client.get_input_entity(entity)
            await client(SendReactionRequest(
                peer=react_peer, msg_id=message_id,
                reaction=[ReactionEmoji(emoticon=emoji)],
            ))
            result = {"ok": True, "data": {"reacted": True, "emoji": emoji, "message_id": message_id}}

        elif cmd == "search":
            peer = request["peer"]
            query = request["query"]
            limit = request.get("limit", 20)
            full = request.get("full", False)
            entity = await _resolve_peer_entity(client, peer)
            messages = await client.get_messages(entity, search=query, limit=limit)
            items = [normalize_message(m, chat_entity=entity, full=full) for m in (messages or [])]
            result = {"ok": True, "data": {"items": items}}

        elif cmd == "wait_next":
            peer = request["peer"]
            peers = request.get("peers", [peer] if peer else [])
            timeout = request.get("timeout", 0)
            full = request.get("full", False)
            import time
            me = await client.get_me()
            # Resolve peers and baselines
            peer_data = []
            for p in peers:
                entity = await _resolve_peer_entity(client, p)
                is_self = (getattr(entity, "id", None) == getattr(me, "id", None))
                latest = await client.get_messages(entity, limit=1)
                baseline_id = int(getattr(latest[0], "id", 0)) if latest else 0
                peer_data.append({"peer": p, "entity": entity, "is_self": is_self, "baseline_id": baseline_id})
            deadline = (time.time() + timeout) if timeout > 0 else None
            found = None
            while found is None:
                if deadline and time.time() >= deadline:
                    break
                for pd in peer_data:
                    msgs = await client.get_messages(pd["entity"], limit=50)
                    for msg in (msgs or []):
                        mid = int(getattr(msg, "id", 0) or 0)
                        if mid <= pd["baseline_id"]:
                            continue
                        if not pd["is_self"] and getattr(msg, "out", False):
                            continue
                        found = {"message": normalize_message(msg, chat_entity=pd["entity"], full=full)}
                        break
                    if found:
                        break
                if not found:
                    await asyncio.sleep(1.5)
            if found:
                result = {"ok": True, "data": found}
            else:
                result = {"ok": False, "error": f"Timed out waiting for the next incoming message after {timeout} seconds"}

        elif cmd == "media_download":
            peer = request["peer"]
            message_id = request["message_id"]
            output_dir = request.get("output_dir") or str(config.download_dir)
            full = request.get("full", False)
            target_dir = Path(output_dir).expanduser()
            target_dir.mkdir(parents=True, exist_ok=True)
            entity = await _resolve_peer_entity(client, peer)
            message = await client.get_messages(entity, ids=message_id)
            if not message:
                result = {"ok": False, "error": "Message not found"}
            elif not message.media:
                result = {"ok": False, "error": "Message has no media"}
            else:
                dl_path = await client.download_media(message, file=str(target_dir) + "/")
                result = {"ok": True, "data": {"path": dl_path, "message_id": message_id}}

        elif cmd == "copy":
            source_peer = request["source_peer"]
            message_id = request["message_id"]
            target_peer = request["target_peer"]
            full = request.get("full", False)
            source_entity = await _resolve_peer_entity(client, source_peer)
            target_entity = await _resolve_peer_entity(client, target_peer)
            message = await client.forward_messages(target_entity, message_id, source_entity)
            msg = message[0] if isinstance(message, list) else message
            result = {"ok": True, "data": {"message": normalize_message(msg, chat_entity=target_entity, full=full)}}

        elif cmd == "ask":
            from assistant_tools.tg.sent_db import record_ask, get_last_ask, record_sent, is_own_message
            peer = request["peer"]
            text = request.get("text")
            timeout = request.get("timeout", 0)  # 0 = infinite
            session_id = request.get("session_id", "default")
            entity = await _resolve_peer_entity(client, peer)
            peer_id = await _get_peer_id(client, entity)
            question_sent = False
            sent_question_message_id: int | None = None

            # Check for unreads from previous ask in this session
            last_ask_id = get_last_ask(config, peer_id, session_id)
            baseline_id = last_ask_id

            def _is_user_reply(msg: Any, mid: int) -> bool:
                """Check if message is a user reply (not sent by kit)."""
                if mid <= baseline_id:
                    return False
                if is_own_message(config, peer_id, mid):
                    return False
                return True

            # FIRST: collect any pending messages BEFORE sending ask
            responses: list[dict[str, Any]] = []
            messages_raw = await client.get_messages(entity, limit=50)
            for msg in reversed(list(messages_raw or [])):
                mid = int(getattr(msg, "id", 0) or 0)
                if _is_user_reply(msg, mid):
                    responses.append(normalize_message(msg, chat_entity=entity))
            pending_before_ask_count = len(responses)
            pending_before_ask = pending_before_ask_count > 0

            # Send question ONLY if no pending messages
            if text and not responses:
                session_tag = session_id.replace("/dev/pts/", "pts").replace("/", "_").replace("-", "_")
                formatted = f"❓ **#ask_{session_tag}**\n\n{text}"
                kwargs_ask: dict[str, Any] = {}
                sent_msg = await client.send_message(entity, formatted, **kwargs_ask)
                msg_id = int(getattr(sent_msg, "id", 0) or 0)
                question_sent = True
                sent_question_message_id = msg_id or None
                if peer_id and msg_id:
                    record_sent(config, peer_id, msg_id)
                    record_ask(config, peer_id, msg_id, session_id)
            elif responses and peer_id:
                # Have pending responses — update baseline, don't send question
                max_seen = max(r.get("message_id", 0) for r in responses)
                if max_seen:
                    record_ask(config, peer_id, max_seen, session_id)

            # If no text and no previous ask — nothing to wait for
            if responses:
                # Auto-react to show user the agent read the message
                from telethon.tl.functions.messages import SendReactionRequest
                from telethon.tl.types import ReactionEmoji, InputPeerUser
                react_peer = await client.get_input_entity(entity)
                for resp in responses:
                    try:
                        mid = resp.get("message_id")
                        if mid:
                            await client(SendReactionRequest(
                                peer=react_peer,
                                msg_id=mid,
                                reaction=[ReactionEmoji(emoticon="👀")],
                            ))
                    except Exception as react_err:
                        import traceback
                        print(f"REACT ERROR: {react_err}", file=sys.stderr)
                        traceback.print_exc(file=sys.stderr)
                result = {"ok": True, "data": {"responses": responses, "ask": _ask_result_meta(
                    mode="pending_before_ask" if pending_before_ask else "ready_without_wait",
                    question_sent=question_sent,
                    pending_before_ask=pending_before_ask,
                    pending_before_ask_count=pending_before_ask_count,
                    session_id=session_id,
                    sent_question_message_id=sent_question_message_id,
                )}}
            elif not text and baseline_id == 0:
                result = {"ok": True, "data": {"responses": [], "ask": _ask_result_meta(
                    mode="no_prior_ask_no_text",
                    question_sent=question_sent,
                    pending_before_ask=pending_before_ask,
                    pending_before_ask_count=pending_before_ask_count,
                    session_id=session_id,
                    sent_question_message_id=sent_question_message_id,
                )}}
            else:
                # Wait for response (infinite if timeout=0)
                import time
                deadline = (time.time() + timeout) if timeout > 0 else None
                while True:
                    if deadline is not None and time.time() >= deadline:
                        break
                    await asyncio.sleep(3)
                    try:
                        messages_raw = await client.get_messages(entity, limit=10)
                    except Exception:
                        await asyncio.sleep(5)
                        continue
                    for msg in reversed(list(messages_raw or [])):
                        mid = int(getattr(msg, "id", 0) or 0)
                        if _is_user_reply(msg, mid):
                            responses.append(normalize_message(msg, chat_entity=entity))
                            baseline_id = max(baseline_id, mid)
                    if responses:
                        break

                # Auto-react after getting responses from wait loop
                if responses:
                    from telethon.tl.functions.messages import SendReactionRequest as SR2
                    from telethon.tl.types import ReactionEmoji as RE2
                    react_peer2 = await client.get_input_entity(entity)
                    for resp in responses:
                        try:
                            mid = resp.get("message_id")
                            if mid:
                                await client(SR2(peer=react_peer2, msg_id=mid, reaction=[RE2(emoticon="👀")]))
                        except Exception:
                            pass

                if responses:
                    # Update baseline so next ask doesn't re-read these
                    max_resp_id = max(r.get("message_id", 0) for r in responses)
                    if peer_id and max_resp_id:
                        record_ask(config, peer_id, max_resp_id, session_id)
                    result = {"ok": True, "data": {"responses": responses, "ask": _ask_result_meta(
                        mode="sent_and_waited" if question_sent else "waited_without_sending",
                        question_sent=question_sent,
                        pending_before_ask=pending_before_ask,
                        pending_before_ask_count=pending_before_ask_count,
                        session_id=session_id,
                        sent_question_message_id=sent_question_message_id,
                    )}}
                else:
                    result = {"ok": False, "error": f"No response within {timeout}s", "data": {"ask": _ask_result_meta(
                        mode="timeout_after_send" if question_sent else "timeout_without_sending",
                        question_sent=question_sent,
                        pending_before_ask=pending_before_ask,
                        pending_before_ask_count=pending_before_ask_count,
                        session_id=session_id,
                        sent_question_message_id=sent_question_message_id,
                    )}}

        writer.write(json.dumps(result, ensure_ascii=False).encode())
        await writer.drain()
        writer.close()
        await writer.wait_closed()
        return
    except Exception as e:
        try:
            writer.write(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False).encode())
            await writer.drain()
        except Exception:
            pass
    finally:
        writer.close()
        with suppress(ConnectionError):
            await writer.wait_closed()
        if cmd == "shutdown" and shutdown is not None:
            shutdown.set()


def _ask_result_meta(
    *,
    mode: str,
    question_sent: bool,
    pending_before_ask: bool,
    pending_before_ask_count: int,
    session_id: str,
    sent_question_message_id: int | None,
) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "mode": mode,
        "question_sent": question_sent,
        "pending_before_ask": pending_before_ask,
        "pending_before_ask_count": pending_before_ask_count,
        "session_id": session_id,
    }
    if sent_question_message_id is not None:
        meta["sent_question_message_id"] = sent_question_message_id
    if pending_before_ask:
        meta["next_action"] = "process_or_skip_pending_then_ask_again"
        meta["note"] = (
            "Pending user messages already existed before this ask, so no fresh ask was sent. "
            "Process or intentionally skip these pending replies, then run ask again if you still need a new question."
        )
    return meta


def _storage_full(error: BaseException) -> bool:
    return (
        isinstance(error, OSError) and error.errno in {errno.ENOSPC, errno.EDQUOT}
        or isinstance(error, sqlite3.Error) and getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL
    )


def _owned_socket(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise PermissionError("Refusing unexpected Telegram daemon socket path")
    return True


async def _health_loop(
    client: TelegramClient, lock: asyncio.Lock, shutdown: asyncio.Event,
) -> None:
    while not shutdown.is_set():
        await asyncio.sleep(WATCHDOG_INTERVAL)
        with suppress(RuntimeError):
            await restore_connection(client, lock)


async def _serve(config: ResolvedTgConfig) -> None:
    # Open the persisted login read-only. Telethon writes only to a private
    # disposable clone, on tmpfs when XDG_RUNTIME_DIR is available.
    with tempfile.TemporaryDirectory(prefix="kit-tg-session-", dir=RUNTIME_DIR) as directory:
        session = Path(directory) / "daemon.session"
        if not config.session_string:
            shutil.copyfile(config.session_file, session)
            session.chmod(0o600)
        async with telegram_client(replace(config, session_file=session), connect_timeout=WATCHDOG_INTERVAL) as client:
            if await asyncio.wait_for(client.get_me(), WATCHDOG_INTERVAL) is None:
                raise RuntimeError("Telegram daemon login required")
            reconnect_lock = asyncio.Lock()
            shutdown = asyncio.Event()
            handlers: set[asyncio.Task[None]] = set()

            def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
                task = asyncio.create_task(handle_client(reader, writer, client, config, reconnect_lock, shutdown))
                handlers.add(task)
                task.add_done_callback(handlers.discard)

            server = await asyncio.start_unix_server(accept, path=str(SOCKET_PATH))
            watchdog = asyncio.create_task(_health_loop(client, reconnect_lock, shutdown))
            try:
                SOCKET_PATH.chmod(0o600)
                await shutdown.wait()
            finally:
                server.close()
                watchdog.cancel()
                pending = (watchdog, *handlers)
                for task in handlers:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                await server.wait_closed()
                SOCKET_PATH.unlink(missing_ok=True)


async def run_daemon(config: ResolvedTgConfig, *, recover: bool = False) -> None:
    import fcntl

    # Only the instance holding this lock can create/remove the socket or open
    # the volatile session. Never replace a listening or foreign socket.
    lock_path = SOCKET_PATH.with_suffix(".lock")
    flags = os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR
    with os.fdopen(os.open(lock_path, flags, 0o600), "r+b") as lock_file:
        info = os.fstat(lock_file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("Refusing unexpected Telegram daemon lock path")
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return

        while True:
            try:
                if SOCKET_PATH != LEGACY_SOCKET and await _listening(LEGACY_SOCKET):
                    raise PermissionError("Stop the old Telegram daemon before relocating its socket")
                if await _listening(SOCKET_PATH):
                    return
                if _owned_socket(SOCKET_PATH):
                    SOCKET_PATH.unlink()
                await _serve(config)
                return  # explicit stop is not a failure
            except (OSError, sqlite3.Error) as error:
                if not recover or not (
                    _storage_full(error) or isinstance(error, (ConnectionError, TimeoutError))
                ):
                    raise
                with suppress(OSError):
                    print(f"Telegram daemon temporarily unavailable ({type(error).__name__}); retrying", file=sys.stderr)
                await asyncio.sleep(WATCHDOG_INTERVAL)


async def _connect(path: Path) -> tuple[asyncio.StreamReader, asyncio.StreamWriter] | None:
    if not _owned_socket(path):
        return None
    try:
        return await asyncio.wait_for(asyncio.open_unix_connection(str(path)), STARTUP_TIMEOUT)
    except (FileNotFoundError, ConnectionRefusedError):
        return None


async def _listening(path: Path) -> bool:
    streams = await _connect(path)
    if streams is None:
        return False
    streams[1].close()
    with suppress(ConnectionError):
        await streams[1].wait_closed()
    return True


async def daemon_request(
    request: dict[str, Any], *, path: Path | None = None, timeout: float | None = None,
) -> dict[str, Any]:
    """Do not reconnect or retry after a request may have been dispatched."""
    destination = path or SOCKET_PATH
    try:
        streams = await _connect(destination)
    except (OSError, TimeoutError):
        return {"ok": False, "error": "cannot connect to Telegram daemon", "ipc": "unresponsive"}
    if streams is None:
        return {"ok": False, "error": "daemon not running (no socket)", "ipc": "absent"}
    reader, writer = streams

    async def exchange() -> dict[str, Any]:
        writer.write(json.dumps(request, ensure_ascii=False).encode() + b"\n")
        await writer.drain()
        # The server closes the connection after its one reply.
        data = bytearray()
        while chunk := await reader.read(65536):
            data.extend(chunk)
            if len(data) > 1 << 20:
                raise ValueError("oversized daemon response")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError("invalid daemon response")
        return result

    try:
        return await asyncio.wait_for(exchange(), timeout)
    except (OSError, ValueError, TimeoutError):
        return {"ok": False, "error": "Telegram daemon response unavailable; operation outcome unknown",
                "ipc": "unresponsive"}
    finally:
        writer.close()
        with suppress(ConnectionError):
            await writer.wait_closed()


async def daemon_status() -> dict[str, Any]:
    return await daemon_request({"cmd": "ping"}, timeout=STARTUP_TIMEOUT)


async def stop_daemon() -> dict[str, Any]:
    result = await daemon_request({"cmd": "shutdown"}, timeout=STARTUP_TIMEOUT)
    if not result.get("ok"):
        return result
    end = asyncio.get_running_loop().time() + STARTUP_TIMEOUT
    while await _listening(SOCKET_PATH):
        if asyncio.get_running_loop().time() >= end:
            return {"ok": False, "error": "Telegram daemon has not stopped yet"}
        await asyncio.sleep(0.1)
    return result


async def ensure_daemon(config: ResolvedTgConfig, config_path: Path | None = None) -> None:
    """Launch the same configured profile, never bypass its daemon."""
    def verify_profile(reply: dict[str, Any]) -> None:
        if reply.get("profile") != config.profile or reply.get("session_file") != str(config.session_file.resolve()):
            raise RuntimeError("A different Telegram daemon profile is active")

    reply = await daemon_status()
    if reply.get("ok"):
        verify_profile(reply)
        if reply.get("version") == _DAEMON_VERSION:
            return
        if not (await stop_daemon()).get("ok"):
            raise RuntimeError("Outdated Telegram daemon has not stopped")
    elif reply.get("ipc") != "absent":
        raise RuntimeError("Telegram daemon is unresponsive; no second client started")

    args = [sys.executable, "-m", "assistant_tools.tg.daemon_runner", "--profile", config.profile]
    if config_path is not None:
        args.extend(("--config", str(config_path.expanduser().resolve())))
    if SOCKET_PATH != LEGACY_SOCKET and await _listening(LEGACY_SOCKET):
        raise RuntimeError("Stop the old Telegram daemon before relocating its socket")
    # A blocked diagnostic write must not keep the daemon from starting.
    try:
        log = os.fdopen(os.open(SOCKET_PATH.with_suffix(".log"),
                               os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600), "a")
    except OSError:
        log = None
    try:
        process = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                   stderr=log if log is not None else subprocess.DEVNULL,
                                   start_new_session=True)
    finally:
        if log is not None:
            log.close()
    end = asyncio.get_running_loop().time() + STARTUP_TIMEOUT
    while asyncio.get_running_loop().time() < end:
        reply = await daemon_status()
        if reply.get("ok"):
            verify_profile(reply)
            if reply.get("version") == _DAEMON_VERSION:
                return
        await asyncio.sleep(0.1)
    process.poll()
    raise RuntimeError("Telegram daemon did not become ready; no operation was sent")
