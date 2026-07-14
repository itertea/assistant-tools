from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from assistant_tools import __version__
from assistant_tools.config import config_snapshot
from assistant_tools.config import load_config
from assistant_tools.models import AppConfig
from assistant_tools.models import CommandResult
from assistant_tools.providers import groq as groq_provider
from assistant_tools.providers import parallel as parallel_provider
from assistant_tools.providers import supadata as supadata_provider
from assistant_tools import tts as tts_provider
from assistant_tools import video as video_provider
from assistant_tools.tg.config import resolve_tg_config
from assistant_tools.tg import commands as tg_commands
from assistant_tools.utils import AssistantToolsError
from assistant_tools.utils import emit_result
from assistant_tools.utils import ensure_path_exists
from assistant_tools.utils import error_result
from assistant_tools.utils import is_url
from assistant_tools.utils import require_env


def build_parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(prog="kit")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", type=Path, default=None, help="Path to config TOML file")
    parser.add_argument("--verbose", action="store_true", help="Include config snapshot in meta")

    subparsers = parser.add_subparsers(dest="command", required=True)

    stt_parser = subparsers.add_parser("stt", help="Speech to text via Groq")
    stt_parser.add_argument("input", help="Audio file path or URL")
    stt_parser.add_argument("--language", default=None, help="Language code override")
    stt_parser.add_argument(
        "--timestamps",
        choices=["none", "segment", "word"],
        default=None,
        help="Timestamp granularity",
    )
    stt_parser.add_argument("--model", default=None, help="Groq model override")
    stt_parser.add_argument("--prompt", default=None, help="Optional spelling/context prompt")

    search_parser = subparsers.add_parser("search", help="Web search via Parallel")
    search_parser.add_argument("query", help="Search query/objective")
    search_parser.add_argument("--mode", choices=["fast", "one-shot", "agentic"], default=None)
    search_parser.add_argument("--max-results", type=int, default=None)
    search_parser.add_argument("--after-date", default=None, help="Filter after YYYY-MM-DD")
    search_parser.add_argument(
        "--domain",
        action="append",
        default=None,
        help="Include domain filter, repeatable",
    )

    extract_parser = subparsers.add_parser("extract", help="URL extract via Parallel")
    extract_parser.add_argument("url", nargs="+", help="One or more URLs to extract")
    extract_parser.add_argument("--objective", default=None, help="Optional extraction objective")
    extract_parser.add_argument("--full-content", action="store_true", help="Return full content")

    vtt_parser = subparsers.add_parser("vtt", help="Video to text via Supadata")
    vtt_parser.add_argument("input", help="Video URL")
    vtt_parser.add_argument("--lang", default=None, help="Preferred language code")
    vtt_parser.add_argument(
        "--mode",
        choices=["native", "auto", "generate"],
        default=None,
        help="Supadata transcript mode",
    )
    vtt_parser.add_argument(
        "--wait",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Wait for async transcript job completion",
    )
    vtt_parser.add_argument(
        "--chunks",
        action="store_true",
        help="Return timestamped chunks instead of plain text",
    )

    video_parser = subparsers.add_parser(
        "video",
        help="Extract evenly spread frames and optional audio transcript from a local video",
    )
    video_parser.add_argument("input", help="Local video or GIF path")
    video_parser.add_argument(
        "--output-dir", type=Path, default=None, help="Run output directory root"
    )
    video_parser.add_argument(
        "--max-frames", type=int, default=None, help="Maximum frames to extract"
    )
    video_parser.add_argument(
        "--seconds-per-frame",
        type=float,
        default=None,
        help="Target spacing budget before max frame cap applies",
    )
    video_parser.add_argument(
        "--frame-format",
        choices=["jpg", "png", "webp"],
        default=None,
        help="Image format for extracted frames",
    )
    video_parser.add_argument(
        "--align-to-segments",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Nudge frame timestamps toward speech segment midpoints when available",
    )
    video_parser.add_argument(
        "--transcribe",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Extract audio and run Groq STT when audio exists",
    )
    video_parser.add_argument(
        "--timestamps",
        choices=["none", "segment", "word"],
        default=None,
        help="Timestamp granularity for the transcript payload",
    )
    video_parser.add_argument(
        "--at",
        dest="at_seconds",
        action="append",
        type=float,
        default=None,
        help="Extract frame(s) at explicit second offsets. Repeatable. When provided, overrides auto spreading.",
    )
    video_parser.add_argument("--language", default=None, help="Language code override")
    video_parser.add_argument("--model", default=None, help="Groq model override")
    video_parser.add_argument("--prompt", default=None, help="Optional spelling/context prompt")

    tts_parser = subparsers.add_parser(
        "tts", help="Local text to speech via Supertonic or KittenTTS"
    )
    tts_parser.add_argument("text", help="Text to synthesize")
    tts_parser.add_argument(
        "--backend",
        choices=["supertonic", "kittentts", "kitten"],
        default=None,
        help="TTS backend override",
    )
    tts_parser.add_argument("--voice", default=None, help="Voice name override")
    tts_parser.add_argument("--model", default=None, help="TTS model override")
    tts_parser.add_argument("--language", default=None, help="Language code override, e.g. en or ru")
    tts_parser.add_argument("--speed", type=float, default=None, help="Speech speed")
    tts_parser.add_argument(
        "--clean-text",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Normalize text automatically before synthesis",
    )
    tts_parser.add_argument(
        "--save",
        action="store_true",
        help="Persist generated WAV to disk. Without this, default mode plays audio without keeping a file.",
    )
    tts_parser.add_argument("--output", type=Path, default=None, help="Output WAV path override")
    tts_parser.add_argument(
        "--play",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Play generated WAV via paplay",
    )
    tts_parser.add_argument(
        "--volume",
        type=int,
        default=None,
        help="paplay volume for --play (PulseAudio scale, e.g. 45000)",
    )

    config_parser = subparsers.add_parser("config", help="Show or edit kit configuration")
    config_subparsers = config_parser.add_subparsers(dest="config_command")
    config_subparsers.add_parser("show", help="Show current config")
    config_set = config_subparsers.add_parser("set", help="Set a config value")
    config_set.add_argument("key", help="Config key (e.g. tg.api_id)")
    config_set.add_argument("value", help="Value to set")
    config_subparsers.add_parser("path", help="Show config file path")

    skill_parser = subparsers.add_parser(
        "skill", help="Install OpenCode skills from Telegram messages"
    )
    skill_parser.add_argument(
        "--profile",
        default=None,
        help="Telegram profile name. Defaults to tg.default_profile",
    )
    skill_subparsers = skill_parser.add_subparsers(dest="skill_command")
    skill_install = skill_subparsers.add_parser(
        "install", help="Fetch a skill document from a Telegram message and install it"
    )
    skill_install.add_argument(
        "link",
        help="Telegram message link (t.me/c/<int>/<id> or t.me/<user>/<id>) or peer",
    )
    skill_install.add_argument(
        "message_id",
        nargs="?",
        type=int,
        default=None,
        help="Message id (only when 'link' is a bare peer, not a t.me link)",
    )
    skill_install.add_argument(
        "--name",
        default=None,
        help="Override skill name (default: derived from document/message)",
    )
    skill_install.add_argument(
        "--skills-dir",
        default=None,
        help="Skills directory (default: ~/.config/opencode/skills)",
    )

    tg_parser = subparsers.add_parser("tg", help="Telegram CLI via Telethon")
    tg_parser.add_argument(
        "--profile",
        default=None,
        help="Telegram profile name. Defaults to tg.default_profile",
    )
    tg_subparsers = tg_parser.add_subparsers(dest="tg_command", required=True)

    tg_auth_parser = tg_subparsers.add_parser("auth", help="Telegram auth commands")
    tg_auth_subparsers = tg_auth_parser.add_subparsers(dest="tg_auth_command", required=True)
    tg_auth_login = tg_auth_subparsers.add_parser("login", help="Interactive Telegram login")
    tg_auth_login.add_argument("--phone", default=None, help="Phone number override")
    tg_auth_subparsers.add_parser("status", help="Show Telegram auth status")
    tg_auth_subparsers.add_parser("logout", help="Delete local Telegram session file")
    tg_auth_subparsers.add_parser("export-session", help="Export current session string")
    tg_auth_import = tg_auth_subparsers.add_parser("import-session", help="Import session string")
    tg_auth_import.add_argument("session_string", help="Session string value")

    tg_resolve = tg_subparsers.add_parser("resolve", help="Resolve a Telegram peer")
    tg_resolve.add_argument("peer", help="Username, id, me, or t.me link")

    tg_dialogs = tg_subparsers.add_parser("dialogs", help="List Telegram dialogs")
    tg_dialogs.add_argument("--limit", type=int, default=20)
    tg_dialogs.add_argument("--full", action="store_true", help="Return fuller dialog objects")

    tg_participants = tg_subparsers.add_parser("participants", help="List chat participants")
    tg_participants.add_argument("peer", help="Target peer")
    tg_participants.add_argument("--limit", type=int, default=200)

    tg_history = tg_subparsers.add_parser("history", help="Read chat history")
    tg_history.add_argument("peer", help="Peer id, username, or me")
    tg_history.add_argument("--limit", type=int, default=20)
    tg_history.add_argument("--offset-id", type=int, default=0)
    tg_history.add_argument("--full", action="store_true", help="Return fuller message objects")

    tg_get = tg_subparsers.add_parser("get", help="Get message(s) from a chat")
    tg_get.add_argument("peer", help="Peer id or username")
    tg_get.add_argument("message_ids", nargs="+", type=int, help="One or more message ids")
    tg_get.add_argument("--full", action="store_true", help="Return fuller message objects")

    tg_send = tg_subparsers.add_parser("send", help="Send text message")
    tg_send.add_argument("peer", help="Target peer")
    tg_send.add_argument("text", help="Message text")
    tg_send.add_argument("--reply-to", type=int, default=None, help="Reply target message id")
    tg_send.add_argument("--parse-mode", default=None, choices=["md", "html"], help="Parse mode: md or html")
    tg_send.add_argument("--full", action="store_true", help="Return fuller sent message object")

    tg_send_file = tg_subparsers.add_parser("send-file", help="Send local file as document")
    tg_send_file.add_argument("peer", help="Target peer")
    tg_send_file.add_argument("path", help="Local file path")
    tg_send_file.add_argument("--caption", default=None, help="Optional caption")
    tg_send_file.add_argument("--reply-to", type=int, default=None, help="Reply target message id")
    tg_send_file.add_argument(
        "--full", action="store_true", help="Return fuller sent message object"
    )

    tg_send_photo = tg_subparsers.add_parser(
        "send-photo", aliases=["send-media"], help="Send local photo/video as Telegram media (multiple = album)"
    )
    tg_send_photo.add_argument("peer", help="Target peer")
    tg_send_photo.add_argument("path", nargs="+", help="Local image path(s)")
    tg_send_photo.add_argument("--caption", default=None, help="Optional caption")
    tg_send_photo.add_argument("--reply-to", type=int, default=None, help="Reply target message id")
    tg_send_photo.add_argument(
        "--full", action="store_true", help="Return fuller sent message object"
    )
    tg_send_photo.add_argument(
        "--as-gif", action="store_true", help="Send video as GIF/animation (no sound, autoplay)"
    )
    tg_send_photo.add_argument(
        "--background",
        default=None,
        metavar="checkerboard|#RRGGBB",
        help="Flatten transparent media onto a checkerboard or solid color",
    )

    tg_send_voice = tg_subparsers.add_parser(
        "send-voice", help="Send local audio file as Telegram voice note"
    )
    tg_send_voice.add_argument("peer", help="Target peer")
    tg_send_voice.add_argument("path", help="Local audio file path")
    tg_send_voice.add_argument("--caption", default=None, help="Optional caption")
    tg_send_voice.add_argument("--reply-to", type=int, default=None, help="Reply target message id")
    tg_send_voice.add_argument(
        "--full", action="store_true", help="Return fuller sent message object"
    )

    tg_speak = tg_subparsers.add_parser(
        "speak", help="Synthesize English speech and send it as a Telegram voice note"
    )
    tg_speak.add_argument("peer", help="Target peer")
    tg_speak.add_argument("text", help="English text to synthesize and send")
    tg_speak.add_argument("--caption", default=None, help="Optional caption")
    tg_speak.add_argument("--reply-to", type=int, default=None, help="Reply target message id")
    tg_speak.add_argument("--backend", choices=["supertonic", "kittentts", "kitten"], default=None)
    tg_speak.add_argument("--voice", default=None, help="Voice name override")
    tg_speak.add_argument("--model", default=None, help="TTS model override")
    tg_speak.add_argument("--language", default=None, help="Language code override, e.g. en or ru")
    tg_speak.add_argument("--speed", type=float, default=None, help="Speech speed")
    tg_speak.add_argument(
        "--clean-text",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Normalize text automatically before synthesis",
    )
    tg_speak.add_argument("--full", action="store_true", help="Return fuller sent message object")

    tg_react = tg_subparsers.add_parser("react", help="React to a message")
    tg_react.add_argument("peer", help="Target peer")
    tg_react.add_argument("message_id", type=int, help="Target message id")
    tg_react.add_argument("emoji", help="Reaction emoji")

    tg_search = tg_subparsers.add_parser("search", help="Search messages in a chat")
    tg_search.add_argument("peer", help="Target peer")
    tg_search.add_argument("query", help="Search query")
    tg_search.add_argument("--limit", type=int, default=20)
    tg_search.add_argument("--full", action="store_true", help="Return fuller message objects")

    tg_wait_next = tg_subparsers.add_parser("wait-next", help="Wait for the next incoming message")
    tg_wait_next.add_argument("peer", nargs="+", help="Target peer(s) — one or more")
    tg_wait_next.add_argument(
        "--timeout", "--timeout-seconds",
        type=float,
        default=0,
        help="Seconds to wait (0 = infinite)",
    )
    tg_wait_next.add_argument("--full", action="store_true", help="Return fuller message object")

    tg_media_info = tg_subparsers.add_parser("media-info", help="Show media metadata")
    tg_media_info.add_argument("peer", help="Target peer")
    tg_media_info.add_argument("message_id", type=int, help="Message id")
    tg_media_info.add_argument("--full", action="store_true", help="Include full message object")

    tg_watch = tg_subparsers.add_parser("watch", help="Stream new messages from one or more chats")
    tg_watch.add_argument("peer", nargs="+", help="Target peer(s)")
    tg_watch.add_argument("--full", action="store_true", help="Return fuller message objects")
    tg_watch.add_argument("--include-outgoing", action="store_true", help="Include own messages")

    tg_send_album = tg_subparsers.add_parser("send-album", help="Send multiple files as an album")
    tg_send_album.add_argument("peer", help="Target peer")
    tg_send_album.add_argument("paths", nargs="+", help="Local file paths")
    tg_send_album.add_argument("--caption", default=None, help="Optional caption")
    tg_send_album.add_argument("--reply-to", type=int, default=None, help="Reply target message id")
    tg_send_album.add_argument("--full", action="store_true", help="Return fuller message objects")
    tg_send_album.add_argument(
        "--background",
        default=None,
        metavar="checkerboard|#RRGGBB",
        help="Flatten transparent media onto a checkerboard or solid color",
    )

    tg_forward = tg_subparsers.add_parser("forward", help="Forward message(s) to another chat")
    tg_forward.add_argument("from_peer", help="Source peer")
    tg_forward.add_argument("to_peer", help="Destination peer")
    tg_forward.add_argument("message_ids", nargs="+", type=int, help="Message IDs to forward")

    tg_ask = tg_subparsers.add_parser("ask", help="Send a question and wait for user's reply")
    tg_ask.add_argument("peer", help="Target peer (usually 'me' for Saved Messages)")
    tg_ask.add_argument("text", nargs="?", default=None, help="Question text (omit to just collect pending replies)")
    tg_ask.add_argument("--timeout", type=int, default=0, help="Seconds to wait for reply (0 = infinite)")
    tg_ask.add_argument("--parse-mode", default=None, choices=["md", "html"], help="Parse mode for question")

    tg_edit = tg_subparsers.add_parser("edit", help="Edit a message sent by kit")
    tg_edit.add_argument("peer", help="Target peer")
    tg_edit.add_argument("message_id", type=int, help="Message ID to edit")
    tg_edit.add_argument("text", help="New text")
    tg_edit.add_argument("--parse-mode", default=None, choices=["md", "html"], help="Parse mode")

    tg_edit_media = tg_subparsers.add_parser(
        "edit-media", help="Replace the media/file of a message sent by kit, in place"
    )
    tg_edit_media.add_argument("peer", help="Target peer")
    tg_edit_media.add_argument("message_id", type=int, help="Message ID to edit")
    tg_edit_media.add_argument("path", help="Local file path to use as the new media")
    tg_edit_media.add_argument("--caption", default=None, help="Optional new caption")
    tg_edit_media.add_argument(
        "--document",
        action="store_true",
        help="Send as document (force_document) so Telegram does not recompress images",
    )
    tg_edit_media.add_argument(
        "--full", action="store_true", help="Return fuller edited message object"
    )

    tg_exec = tg_subparsers.add_parser(
        "exec",
        help="Run an arbitrary Telethon snippet with a live `client` in scope (async body; use await/return)",
    )
    tg_exec.add_argument(
        "code",
        nargs="?",
        default=None,
        help="Python snippet (async function body). Omit to read from stdin or --file.",
    )
    tg_exec.add_argument("--file", default=None, help="Read the snippet from a file instead of the argument")
    tg_exec.add_argument(
        "--peer",
        dest="exec_peer",
        default=None,
        help="Resolve this peer and expose it as `entity` in the snippet scope",
    )
    tg_exec.add_argument("--full", action="store_true", help="Normalize a returned Message with full detail")

    tg_delete = tg_subparsers.add_parser("delete", help="Delete message(s) sent by kit")
    tg_delete.add_argument("peer", help="Target peer")
    tg_delete.add_argument("message_ids", nargs="+", type=int, help="Message IDs to delete")

    tg_media_download = tg_subparsers.add_parser("media-download", help="Download message media")
    tg_media_download.add_argument("peer", help="Target peer")
    tg_media_download.add_argument("message_id", type=int, help="Message id")
    tg_media_download.add_argument("--output-dir", default=None, help="Output directory override")
    tg_media_download.add_argument(
        "--full", action="store_true", help="Include full message object"
    )

    tg_copy = tg_subparsers.add_parser("copy", help="Copy message to another chat")
    tg_copy.add_argument("source_peer", help="Source peer")
    tg_copy.add_argument("message_id", type=int, help="Source message id")

    tg_stt = tg_subparsers.add_parser("stt", help="Download voice/audio message and transcribe (STT)")
    tg_stt.add_argument("peer", help="Target peer")
    tg_stt.add_argument("message_id", type=int, help="Message id with voice/audio")
    tg_stt.add_argument("--language", default="", help="Language hint (e.g. ru, en)")
    tg_copy.add_argument("target_peer", help="Target peer")
    tg_copy.add_argument("--full", action="store_true", help="Return fuller copied message object")

    tg_find_dialog = tg_subparsers.add_parser(
        "find-dialog", help="Find people and chats by name (Telegram search)"
    )
    tg_find_dialog.add_argument("query", help="Search query (name, username, title)")
    tg_find_dialog.add_argument("--limit", type=int, default=20, help="Max results to return")
    tg_find_dialog.add_argument(
        "--embeddings", action="store_true",
        help="Force DeepInfra embeddings (auto-enabled if DEEPINFRA_TOKEN is set)",
    )
    tg_find_dialog.add_argument("--top", type=int, default=10, help="Top matches (embeddings mode)")
    tg_find_dialog.add_argument(
        "--model", default="BAAI/bge-m3-multi", help="Embeddings model (embeddings mode)",
    )

    tg_subparsers.add_parser("daemon-start", help=argparse.SUPPRESS)
    tg_subparsers.add_parser("daemon-stop", help=argparse.SUPPRESS)
    tg_subparsers.add_parser("daemon-status", help=argparse.SUPPRESS)

    return parser


def _meta(
    command: str, config: AppConfig, config_path: Path | None, verbose: bool
) -> dict[str, Any]:
    base: dict[str, Any] = {"command": command}
    if verbose:
        base["config"] = config_snapshot(config, config_path)
    return base


def run_stt(
    args: argparse.Namespace, config: AppConfig, verbose: bool, config_path: Path | None
) -> CommandResult:
    source: str = str(args.input)
    if not is_url(source):
        ensure_path_exists(source)
    api_key: str = config.stt.api_key or os.environ.get("GROQ_API_KEY", "")
    if not api_key:
        raise AssistantToolsError(
            "Missing STT API key: set stt.api_key in config or GROQ_API_KEY env var",
            error_type="missing_env",
            exit_code=3,
        )
    model: str = args.model or config.stt.model
    language: str = args.language if args.language is not None else config.stt.language
    timestamps: str = args.timestamps if args.timestamps is not None else config.stt.timestamps
    prompt: str = args.prompt if args.prompt is not None else config.stt.prompt

    payload: dict[str, Any] = groq_provider.transcribe(
        api_key=api_key,
        source=source,
        timeout_seconds=config.network.timeout_seconds,
        model=model,
        language=language,
        timestamps=timestamps,
        temperature=config.stt.temperature,
        prompt=prompt,
        proxy=config.network.proxy or None,
        url=config.stt.url or None,
    )
    return CommandResult(
        ok=True,
        command="stt",
        provider="groq",
        data=payload,
        error=None,
        meta={
            **_meta("stt", config, config_path, verbose),
            "input": source,
            "model": model,
            "language": language,
            "timestamps": timestamps,
        },
    )


def run_search(
    args: argparse.Namespace,
    config: AppConfig,
    verbose: bool,
    config_path: Path | None,
) -> CommandResult:
    api_key: str = require_env("PARALLEL_API_KEY")
    mode: str = args.mode or config.search.mode
    max_results: int = args.max_results or config.search.max_results
    include_domains: list[str] = args.domain or []

    payload: dict[str, Any] = parallel_provider.search(
        api_key=api_key,
        objective=args.query,
        timeout_seconds=config.network.timeout_seconds,
        mode=mode,
        max_results=max_results,
        after_date=args.after_date,
        include_domains=include_domains,
        max_chars_per_result=config.search.max_chars_per_result,
        max_chars_total=config.search.max_chars_total,
        proxy=config.network.proxy or None,
    )
    return CommandResult(
        ok=True,
        command="search",
        provider="parallel",
        data=payload,
        error=None,
        meta={
            **_meta("search", config, config_path, verbose),
            "query": args.query,
            "mode": mode,
            "max_results": max_results,
            "domains": include_domains,
            "after_date": args.after_date,
        },
    )


def run_extract(
    args: argparse.Namespace,
    config: AppConfig,
    verbose: bool,
    config_path: Path | None,
) -> CommandResult:
    api_key: str = require_env("PARALLEL_API_KEY")
    urls: list[str] = [str(item) for item in args.url]

    payload: dict[str, Any] = parallel_provider.extract(
        api_key=api_key,
        urls=urls,
        objective=args.objective,
        timeout_seconds=config.network.timeout_seconds,
        full_content=bool(args.full_content or config.extract.full_content),
        max_chars_per_result=config.extract.max_chars_per_result,
        proxy=config.network.proxy or None,
    )
    return CommandResult(
        ok=True,
        command="extract",
        provider="parallel",
        data=payload,
        error=None,
        meta={
            **_meta("extract", config, config_path, verbose),
            "urls": urls,
            "objective": args.objective,
            "full_content": bool(args.full_content or config.extract.full_content),
        },
    )


def run_vtt(
    args: argparse.Namespace, config: AppConfig, verbose: bool, config_path: Path | None
) -> CommandResult:
    api_key: str = require_env("SUPADATA_API_KEY")
    mode: str = args.mode or config.vtt.mode
    lang: str = args.lang if args.lang is not None else config.vtt.lang
    text: bool = not bool(args.chunks) if args.chunks else config.vtt.text
    wait: bool = args.wait if args.wait is not None else config.vtt.wait

    status_code: int
    payload: dict[str, Any]
    status_code, payload = supadata_provider.request_transcript(
        api_key=api_key,
        url=args.input,
        timeout_seconds=config.network.timeout_seconds,
        mode=mode,
        lang=lang,
        text=text,
        proxy=config.network.proxy or None,
    )

    if status_code == 202 and wait:
        job_id: str = str(payload["jobId"])
        payload = supadata_provider.poll_transcript_job(
            api_key=api_key,
            job_id=job_id,
            timeout_seconds=config.network.timeout_seconds,
            poll_interval_seconds=config.vtt.poll_interval_seconds,
            wait_timeout_seconds=config.vtt.wait_timeout_seconds,
            proxy=config.network.proxy or None,
        )

    return CommandResult(
        ok=True,
        command="vtt",
        provider="supadata",
        data=payload,
        error=None,
        meta={
            **_meta("vtt", config, config_path, verbose),
            "input": args.input,
            "mode": mode,
            "lang": lang,
            "text": text,
            "wait": wait,
            "initial_status_code": status_code,
        },
    )


def run_video(
    args: argparse.Namespace, config: AppConfig, verbose: bool, config_path: Path | None
) -> CommandResult:
    source: str = str(args.input)
    ensure_path_exists(source)
    output_dir: str = (
        str(args.output_dir) if args.output_dir is not None else config.video.output_dir
    )
    max_frames: int = (
        int(args.max_frames) if args.max_frames is not None else config.video.max_frames
    )
    seconds_per_frame: float = (
        float(args.seconds_per_frame)
        if args.seconds_per_frame is not None
        else config.video.seconds_per_frame
    )
    frame_format: str = args.frame_format or config.video.frame_format
    requested_timestamps: list[float] | None = (
        [float(item) for item in args.at_seconds] if args.at_seconds is not None else None
    )
    align_to_segments: bool = (
        args.align_to_segments
        if args.align_to_segments is not None
        else config.video.align_to_segments
    )
    transcribe: bool = args.transcribe if args.transcribe is not None else config.video.transcribe
    timestamps: str = args.timestamps if args.timestamps is not None else config.video.timestamps
    model: str = args.model or config.stt.model
    language: str = args.language if args.language is not None else config.stt.language
    prompt: str = args.prompt if args.prompt is not None else config.stt.prompt

    payload: dict[str, Any] = video_provider.analyze_local_video(
        source=source,
        output_dir=output_dir,
        max_frames=max_frames,
        seconds_per_frame=seconds_per_frame,
        frame_format=frame_format,
        align_to_segments=align_to_segments,
        requested_timestamps=requested_timestamps,
        transcribe=transcribe,
        timeout_seconds=config.network.timeout_seconds,
        model=model,
        language=language,
        timestamps=timestamps,
        temperature=config.stt.temperature,
        prompt=prompt,
        proxy=config.network.proxy or None,
        api_key=config.stt.api_key or os.environ.get("GROQ_API_KEY", ""),
        url=config.stt.url or None,
    )
    return CommandResult(
        ok=True,
        command="video",
        provider="local+groq",
        data=payload,
        error=None,
        meta={
            **_meta("video", config, config_path, verbose),
            "input": source,
            "max_frames": max_frames,
            "seconds_per_frame": seconds_per_frame,
            "frame_format": frame_format,
            "requested_timestamps": requested_timestamps or [],
            "align_to_segments": align_to_segments,
            "transcribe": transcribe,
            "timestamps": timestamps,
        },
    )


def run_tts(
    args: argparse.Namespace, config: AppConfig, verbose: bool, config_path: Path | None
) -> CommandResult:
    backend: str = args.backend or config.tts.backend
    model: str = args.model or config.tts.model
    voice: str = args.voice or config.tts.voice
    language: str = args.language if args.language is not None else config.tts.language
    speed: float = float(args.speed) if args.speed is not None else config.tts.speed
    clean_text: bool = args.clean_text if args.clean_text is not None else config.tts.clean_text
    play: bool = args.play if args.play is not None else config.tts.autoplay
    volume: int = int(args.volume) if args.volume is not None else config.tts.volume
    output: str | None = str(args.output) if args.output is not None else None
    save: bool = bool(args.save or output is not None)

    payload: dict[str, Any] = tts_provider.synthesize(
        text=str(args.text),
        model=model,
        voice=voice,
        speed=speed,
        clean_text=clean_text,
        output=output,
        output_dir=config.tts.output_dir,
        save=save,
        play=play,
        volume=volume,
        backend=backend,
        language=language,
    )
    return CommandResult(
        ok=True,
        command="tts",
        provider=str(payload.get("backend") or backend),
        data=payload,
        error=None,
        meta={
            **_meta("tts", config, config_path, verbose),
            "text_chars": len(str(args.text)),
            "backend": str(payload.get("backend") or backend),
            "save": save,
            "play": play,
        },
    )


def run_tg_speak(
    args: argparse.Namespace,
    config: AppConfig,
    tg_config: Any,
    verbose: bool,
    config_path: Path | None,
) -> CommandResult:
    backend: str = args.backend or config.tts.backend
    model: str = args.model or config.tts.model
    voice: str = args.voice or config.tts.voice
    language: str = args.language if args.language is not None else config.tts.language
    speed: float = float(args.speed) if args.speed is not None else config.tts.speed
    clean_text: bool = args.clean_text if args.clean_text is not None else config.tts.clean_text

    payload: dict[str, Any] = tts_provider.synthesize(
        text=str(args.text),
        model=model,
        voice=voice,
        speed=speed,
        clean_text=clean_text,
        output=None,
        output_dir=config.tts.output_dir,
        save=True,
        play=False,
        volume=config.tts.volume,
        backend=backend,
        language=language,
    )
    generated_path: str | None = payload.get("path")
    if not generated_path:
        raise AssistantToolsError(
            "TTS did not return an output file path",
            error_type="tts_write_error",
            exit_code=5,
        )

    voice_result: CommandResult = tg_commands.run(
        tg_commands.send_voice(
            tg_config,
            args.peer,
            generated_path,
            args.caption,
            args.reply_to,
            args.full,
        )
    )
    if payload.get("saved"):
        Path(generated_path).unlink(missing_ok=True)

    assert voice_result.data is not None
    data: dict[str, Any] = dict(voice_result.data)
    data["tts"] = {
        "backend": payload.get("backend") or backend,
        "voice": voice,
        "model": model,
        "language": payload.get("language") or language,
        "speed": speed,
        "clean_text": clean_text,
        "text_chars": len(str(args.text)),
    }
    meta: dict[str, Any] = dict(voice_result.meta)
    meta.update(
        {
            **_meta("tg.speak", config, config_path, verbose),
            "text_chars": len(str(args.text)),
            "backend": payload.get("backend") or backend,
            "voice": voice,
            "model": model,
            "language": payload.get("language") or language,
            "speed": speed,
            "clean_text": clean_text,
        }
    )
    return CommandResult(
        ok=voice_result.ok,
        command="tg.speak",
        provider=f"{payload.get('backend') or backend}+telethon",
        data=data,
        error=voice_result.error,
        meta=meta,
    )


def _run_tg_stt(args: Any, config: AppConfig, tg_config: Any) -> CommandResult:
    """Download voice/audio message and transcribe."""
    import asyncio as _asyncio
    import shutil
    import tempfile
    import subprocess
    from assistant_tools.tg import commands as _cmds

    # Download
    result = _cmds.run(_cmds.media_download(tg_config, args.peer, args.message_id, None, False))
    if not result.ok:
        return result
    path = result.data.get("path", "")
    if not path:
        return CommandResult(ok=False, command="tg.stt", provider="groq", data=None,
                            error={"type": "no_media", "message": "Message has no downloadable media"}, meta={})

    # Extract audio from video files (Whisper has 25MB limit)
    video_exts = (".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v")
    if path.lower().endswith(video_exts) or os.path.getsize(path) > 24 * 1024 * 1024:
        from imageio_ffmpeg import get_ffmpeg_exe
        ffmpeg = get_ffmpeg_exe()
        audio_path = tempfile.mktemp(suffix=".ogg")
        r = subprocess.run(
            [ffmpeg, "-y", "-i", path, "-vn", "-c:a", "libopus", "-b:a", "48k", audio_path],
            capture_output=True, timeout=120,
        )
        if r.returncode == 0:
            path = audio_path
        # else: try sending original, will fail with 413 if too big

    # Rename to .ogg for whisper compatibility
    ogg_path = path if path.endswith(".ogg") else path.rsplit(".", 1)[0] + ".ogg"
    if ogg_path != path:
        shutil.copy2(path, ogg_path)
    # Transcribe
    api_key = config.stt.api_key or os.environ.get("GROQ_API_KEY", "")
    if not api_key:
        return CommandResult(ok=False, command="tg.stt", provider="groq", data=None,
                            error={"type": "missing_key", "message": "No STT api_key in config or GROQ_API_KEY env"}, meta={})
    result_data = groq_provider.transcribe(
        source=ogg_path, api_key=api_key, model=config.stt.model,
        language=args.language or "", url=config.stt.url,
        timeout_seconds=60, timestamps="none", temperature=0.0, prompt="", proxy=None,
    )
    text = result_data.get("text", "")
    return CommandResult(ok=True, command="tg.stt", provider="groq",
                        data={"text": text, "source_path": path, "message_id": args.message_id},
                        error=None, meta={"peer": args.peer, "model": config.stt.model})


_VIDEO_EXTENSIONS = {".mp4", ".avi", ".mkv", ".mov", ".webm", ".flv", ".wmv", ".m4v"}


def _validate_video_if_needed(path: str) -> None:
    """Run ffmpeg probe on video files to catch corrupted files before sending."""
    import subprocess
    from imageio_ffmpeg import get_ffmpeg_exe
    p = Path(path)
    if p.suffix.lower() not in _VIDEO_EXTENSIONS:
        return
    if not p.exists():
        raise AssistantToolsError(f"File not found: {path}", error_type="file_not_found")
    ffmpeg = get_ffmpeg_exe()
    result = subprocess.run(
        [ffmpeg, "-v", "error", "-i", path, "-f", "null", "-"],
        capture_output=True, text=True, timeout=30,
    )
    if result.returncode != 0:
        raise AssistantToolsError(
            f"Video file appears corrupted or invalid: {path}\n{result.stderr.strip()}",
            error_type="invalid_video",
        )


def _toml_value(val: str) -> str:
    """Format value for TOML."""
    try:
        return str(int(val))
    except ValueError:
        pass
    if val.lower() in ("true", "false"):
        return val.lower()
    return f'"{val}"'


def _daemon_middleware(args: Any, tg_config: Any) -> CommandResult | None:
    """Middleware: if daemon can handle this command, proxy through it. Returns None to fall through."""
    import asyncio as _asyncio
    from assistant_tools.tg.daemon import daemon_request, ensure_daemon

    daemon_cmd = _build_daemon_request(args)
    if daemon_cmd is None:
        return None

    _asyncio.run(ensure_daemon(tg_config))
    resp = _asyncio.run(daemon_request(daemon_cmd))

    if not resp.get("ok") and resp.get("error") == "daemon not running (no socket)":
        return None  # Fall through to direct connection

    return CommandResult(
        ok=resp.get("ok", False),
        command=f"tg.{args.tg_command}",
        provider="daemon",
        data=resp.get("data"),
        error=resp.get("error"),
        meta={"daemon": True, "profile": tg_config.profile},
    )


def _build_daemon_request(args: Any) -> dict[str, Any] | None:
    """Convert CLI args to a daemon request dict. Returns None if command not supported by daemon."""
    cmd = args.tg_command
    if cmd == "resolve":
        return {"cmd": "resolve", "peer": args.peer}
    if cmd == "dialogs":
        return {"cmd": "dialogs", "limit": args.limit, "full": args.full}
    if cmd == "participants":
        return {"cmd": "participants", "peer": args.peer, "limit": args.limit}
    if cmd == "react":
        return {"cmd": "react", "peer": args.peer, "message_id": args.message_id, "emoji": args.emoji}
    if cmd == "search":
        return {"cmd": "search", "peer": args.peer, "query": args.query, "limit": args.limit, "full": getattr(args, "full", False)}
    if cmd == "wait-next":
        return {"cmd": "wait_next", "peer": args.peer[0], "peers": args.peer, "timeout": args.timeout, "full": getattr(args, "full", False)}
    if cmd == "media-download":
        return {"cmd": "media_download", "peer": args.peer, "message_id": args.message_id, "output_dir": getattr(args, "output_dir", None), "full": getattr(args, "full", False)}
    if cmd == "copy":
        return {"cmd": "copy", "source_peer": args.source_peer, "message_id": args.message_id, "target_peer": args.target_peer, "full": getattr(args, "full", False)}
    if cmd == "history":
        return {"cmd": "history", "peer": args.peer, "limit": args.limit, "full": args.full}
    if cmd == "send":
        return {"cmd": "send", "peer": args.peer, "text": args.text, "reply_to": args.reply_to, "parse_mode": args.parse_mode}
    if cmd == "find-dialog":
        return {"cmd": "find_dialog", "query": args.query, "limit": args.limit}
    if cmd == "get":
        return {"cmd": "get", "peer": args.peer, "message_ids": args.message_ids, "full": args.full}
    if cmd == "forward":
        return {"cmd": "forward", "from_peer": args.from_peer, "to_peer": args.to_peer, "message_ids": args.message_ids}
    if cmd == "edit":
        return {"cmd": "edit", "peer": args.peer, "message_id": args.message_id, "text": args.text, "parse_mode": getattr(args, "parse_mode", None)}
    if cmd == "delete":
        return {"cmd": "delete", "peer": args.peer, "message_ids": args.message_ids}
    if cmd == "edit-media":
        return {"cmd": "edit_media", "peer": args.peer, "message_id": args.message_id, "path": str(args.path), "caption": args.caption, "document": bool(args.document), "full": getattr(args, "full", False)}
    if cmd == "ask":
        import os
        session_id = os.environ.get("KIT_SESSION_ID")
        if not session_id:
            try:
                session_id = os.ttyname(0)
            except OSError:
                # Use hash of cwd — stable across restarts in same project
                session_id = "default"
        return {"cmd": "ask", "peer": args.peer, "text": args.text, "timeout": args.timeout, "parse_mode": getattr(args, "parse_mode", None), "session_id": session_id}
    if cmd == "send-file":
        return {"cmd": "send_file", "peer": args.peer, "path": str(args.path), "caption": args.caption, "reply_to": args.reply_to}
    if cmd in ("send-photo", "send-media"):
        if hasattr(args, "path") and len(args.path) == 1:
            return {"cmd": "send_photo", "peer": args.peer, "path": str(args.path[0]), "caption": args.caption, "reply_to": args.reply_to, "background": args.background}
        return {"cmd": "send_album", "peer": args.peer, "paths": [str(p) for p in args.path], "caption": args.caption, "reply_to": args.reply_to, "background": args.background}
    if cmd == "send-album":
        return {"cmd": "send_album", "peer": args.peer, "paths": [str(p) for p in args.paths], "caption": args.caption, "reply_to": args.reply_to, "background": args.background}
    if cmd == "send-voice":
        return {"cmd": "send_voice", "peer": args.peer, "path": str(args.path), "caption": args.caption, "reply_to": args.reply_to}
    # Commands not yet supported by daemon — fall through to direct connection
    return None


def _parse_tg_link(value: str) -> tuple[str, int]:
    """Parse a Telegram message link into (peer, message_id).

    Supports:
      - https://t.me/c/<internal_id>/<msg_id>  -> peer "-100<internal_id>"
      - https://t.me/<username>/<msg_id>       -> peer "<username>"
    Raises AssistantToolsError on a non-link or unparseable value.
    """
    import re as _re

    match = _re.search(
        r"t\.me/(?:c/(?P<cid>\d+)|(?P<user>[A-Za-z0-9_]+))/(?P<msg>\d+)",
        value,
    )
    if not match:
        raise AssistantToolsError(
            f"Not a parseable t.me message link: {value}",
            error_type="invalid_argument",
            exit_code=2,
        )
    msg_id = int(match.group("msg"))
    cid = match.group("cid")
    if cid is not None:
        return f"-100{cid}", msg_id
    return match.group("user"), msg_id


def _slugify_skill_name(value: str) -> str:
    """Derive a filesystem-safe skill name from arbitrary text."""
    import re as _re

    token = value.strip().splitlines()[0].strip() if value else ""
    token = token.strip().strip("#").strip()
    token = token.split()[0] if token.split() else token
    slug = _re.sub(r"[^A-Za-z0-9._-]+", "-", token).strip("-._")
    return slug


def run_skill_install(
    args: argparse.Namespace, config: AppConfig, config_path: Path | None
) -> CommandResult:
    import shutil
    import tarfile
    import tempfile
    import zipfile

    verbose: bool = bool(args.verbose)
    tg_config = resolve_tg_config(config, args.profile)

    link_value: str = str(args.link)
    if args.message_id is not None:
        peer: str = link_value
        message_id: int = int(args.message_id)
    else:
        peer, message_id = _parse_tg_link(link_value)

    get_result: CommandResult = tg_commands.run(
        tg_commands.get_messages(tg_config, peer, [message_id], True)
    )
    items: list[dict[str, Any]] = (get_result.data or {}).get("items", []) if get_result.data else []
    if not items:
        raise AssistantToolsError(
            f"No message found at {peer}/{message_id}",
            error_type="not_found",
            exit_code=2,
        )
    message: dict[str, Any] = items[0]
    media: dict[str, Any] = message.get("media") or {}
    doc_file_name: str | None = media.get("file_name")
    message_text: str | None = message.get("text") or message.get("caption")

    tmp_dir: Path = Path(tempfile.mkdtemp(prefix="kit-skill-"))
    try:
        dl_result: CommandResult = tg_commands.run(
            tg_commands.media_download(tg_config, peer, message_id, str(tmp_dir), False)
        )
        downloaded_path_str: str | None = (dl_result.data or {}).get("path") if dl_result.data else None
        if not downloaded_path_str:
            raise AssistantToolsError(
                "Telegram message has no downloadable document",
                error_type="not_found",
                exit_code=2,
            )
        downloaded: Path = Path(downloaded_path_str)
        file_name: str = doc_file_name or downloaded.name

        lower_name: str = file_name.lower()
        is_zip: bool = lower_name.endswith(".zip")
        is_tar: bool = (
            lower_name.endswith(".tar.gz")
            or lower_name.endswith(".tgz")
            or lower_name.endswith(".tar")
        )

        skill_name: str
        if args.name:
            skill_name = _slugify_skill_name(args.name)
        else:
            stem: str = file_name
            for suffix in (".tar.gz", ".tgz", ".tar", ".zip", ".md"):
                if stem.lower().endswith(suffix):
                    stem = stem[: -len(suffix)]
                    break
            if stem.upper() == "SKILL" or not stem:
                skill_name = _slugify_skill_name(message_text or "")
            else:
                skill_name = _slugify_skill_name(stem)
        if not skill_name:
            raise AssistantToolsError(
                "Could not determine skill name (use --name to override)",
                error_type="invalid_argument",
                exit_code=2,
            )

        skills_dir: Path = (
            Path(args.skills_dir).expanduser()
            if args.skills_dir
            else Path("~/.config/opencode/skills").expanduser()
        )
        dest_dir: Path = skills_dir / skill_name
        overwritten: bool = dest_dir.exists()

        installed_files: list[str]
        if is_zip or is_tar:
            extract_tmp: Path = Path(tempfile.mkdtemp(prefix="kit-skill-extract-"))
            try:
                if is_zip:
                    with zipfile.ZipFile(downloaded) as zf:
                        zf.extractall(extract_tmp)
                else:
                    with tarfile.open(downloaded) as tf:
                        tf.extractall(extract_tmp)
                entries: list[Path] = [p for p in extract_tmp.iterdir() if p.name != "__MACOSX"]
                source_root: Path = (
                    entries[0] if len(entries) == 1 and entries[0].is_dir() else extract_tmp
                )
                if dest_dir.exists():
                    shutil.rmtree(dest_dir)
                dest_dir.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(source_root, dest_dir)
            finally:
                shutil.rmtree(extract_tmp, ignore_errors=True)
            installed_files = sorted(
                str(p.relative_to(dest_dir)) for p in dest_dir.rglob("*") if p.is_file()
            )
        else:
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest_file: Path = dest_dir / "SKILL.md"
            shutil.copyfile(downloaded, dest_file)
            installed_files = ["SKILL.md"]

        return CommandResult(
            ok=True,
            command="skill.install",
            provider="telethon",
            data={
                "skill_name": skill_name,
                "path": str(dest_dir),
                "installed_files": installed_files,
                "source_file_name": file_name,
            },
            error=None,
            meta={
                **_meta("skill.install", config, config_path, verbose),
                "peer": peer,
                "message_id": message_id,
                "overwritten": overwritten,
                "archive": is_zip or is_tar,
            },
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def dispatch(
    args: argparse.Namespace, config: AppConfig, config_path: Path | None
) -> CommandResult:
    verbose: bool = bool(args.verbose)
    if args.command == "stt":
        return run_stt(args, config, verbose, config_path)
    if args.command == "search":
        return run_search(args, config, verbose, config_path)
    if args.command == "extract":
        return run_extract(args, config, verbose, config_path)
    if args.command == "vtt":
        return run_vtt(args, config, verbose, config_path)
    if args.command == "video":
        return run_video(args, config, verbose, config_path)
    if args.command == "tts":
        return run_tts(args, config, verbose, config_path)
    if args.command == "skill":
        if getattr(args, "skill_command", None) == "install":
            return run_skill_install(args, config, config_path)
        raise AssistantToolsError(
            "Usage: kit skill install <t.me-link>",
            error_type="invalid_argument",
            exit_code=2,
        )
    if args.command == "config":
        from assistant_tools.config import DEFAULT_CONFIG_PATH
        config_path_resolved = (config_path or DEFAULT_CONFIG_PATH).expanduser()
        if not hasattr(args, "config_command") or args.config_command == "show" or args.config_command is None:
            if config_path_resolved.exists():
                print(config_path_resolved.read_text())
            else:
                print(f"No config file at {config_path_resolved}")
            return CommandResult(ok=True, command="config.show", provider="local", data={}, error=None, meta={"path": str(config_path_resolved)})
        if args.config_command == "path":
            print(str(config_path_resolved))
            return CommandResult(ok=True, command="config.path", provider="local", data={"path": str(config_path_resolved)}, error=None, meta={})
        if args.config_command == "set":
            import tomllib, re as _re
            content = config_path_resolved.read_text() if config_path_resolved.exists() else ""
            section, _, key = args.key.rpartition(".")
            if not section:
                section, key = "default", args.key
            # Line-by-line: find section, replace or append key
            lines = content.splitlines(keepends=True)
            in_section = False
            replaced = False
            section_found = False
            for i, line in enumerate(lines):
                stripped = line.strip()
                if stripped == f"[{section}]":
                    in_section = True
                    section_found = True
                    continue
                if stripped.startswith("[") and stripped.endswith("]"):
                    if in_section and not replaced:
                        # Insert before next section
                        lines.insert(i, f"{key} = {_toml_value(args.value)}\n")
                        replaced = True
                    in_section = False
                    continue
                if in_section and _re.match(rf"^{_re.escape(key)}\s*=", stripped):
                    lines[i] = f"{key} = {_toml_value(args.value)}\n"
                    replaced = True
            if not replaced:
                if not section_found:
                    lines.append(f"\n[{section}]\n")
                lines.append(f"{key} = {_toml_value(args.value)}\n")
            content = "".join(lines)
            config_path_resolved.parent.mkdir(parents=True, exist_ok=True)
            config_path_resolved.write_text(content)
            print(f"Set {args.key} = {args.value}")
            return CommandResult(ok=True, command="config.set", provider="local", data={"key": args.key, "value": args.value}, error=None, meta={})
    if args.command == "tg":
        tg_config = resolve_tg_config(config, args.profile)

        # Validate video files before sending (catches corrupted files early)
        if args.tg_command in ("send-file", "send-photo", "send-media", "edit-media"):
            paths = [str(args.path)] if isinstance(args.path, str) else [str(p) for p in args.path] if isinstance(args.path, list) else [str(args.path)]
            for p in paths:
                _validate_video_if_needed(p)

        # Daemon middleware: transparently proxies supported commands through daemon
        result = _daemon_middleware(args, tg_config)
        if result is not None:
            return result

        if args.tg_command == "auth":
            if args.tg_auth_command == "login":
                return tg_commands.run(tg_commands.auth_login(tg_config, args.phone))
            if args.tg_auth_command == "status":
                return tg_commands.run(tg_commands.auth_status(tg_config))
            if args.tg_auth_command == "logout":
                return tg_commands.run(tg_commands.auth_logout(tg_config))
            if args.tg_auth_command == "export-session":
                return tg_commands.run(tg_commands.auth_export_session(tg_config))
            if args.tg_auth_command == "import-session":
                return tg_commands.run(
                    tg_commands.auth_import_session(tg_config, args.session_string)
                )
        if args.tg_command == "resolve":
            return tg_commands.run(tg_commands.resolve_peer(tg_config, args.peer))
        if args.tg_command == "find-dialog":
            import os
            if args.embeddings or os.environ.get("DEEPINFRA_TOKEN"):
                return tg_commands.run(
                    tg_commands.find_dialog_embeddings(
                        tg_config,
                        query=str(args.query),
                        limit=int(args.limit),
                        top=int(args.top),
                        model=str(args.model),
                        timeout_seconds=float(config.network.timeout_seconds),
                        proxy=(config.network.proxy or None),
                    )
                )
            return tg_commands.run(
                tg_commands.find_dialog(
                    tg_config,
                    query=str(args.query),
                    limit=int(args.limit),
                )
            )
        if args.tg_command == "dialogs":
            return tg_commands.run(tg_commands.dialogs(tg_config, args.limit, args.full))
        if args.tg_command == "participants":
            return tg_commands.run(tg_commands.participants(tg_config, args.peer, args.limit))
        if args.tg_command == "history":
            return tg_commands.run(
                tg_commands.history(tg_config, args.peer, args.limit, args.offset_id, args.full)
            )
        if args.tg_command == "get":
            return tg_commands.run(
                tg_commands.get_messages(tg_config, args.peer, list(args.message_ids), args.full)
            )
        if args.tg_command == "send":
            return tg_commands.run(
                tg_commands.send_message(tg_config, args.peer, args.text, args.reply_to, args.full, args.parse_mode)
            )
        if args.tg_command == "send-file":
            return tg_commands.run(
                tg_commands.send_file(
                    tg_config, args.peer, str(args.path), args.caption, args.reply_to, args.full
                )
            )
        if args.tg_command in ("send-photo", "send-media"):
            if len(args.path) == 1:
                as_gif = getattr(args, "as_gif", False)
                return tg_commands.run(
                    tg_commands.send_photo(
                        tg_config, args.peer, str(args.path[0]), args.caption, args.reply_to, args.full,
                        force_video=not as_gif,
                        background=args.background,
                    )
                )
            else:
                as_gif = getattr(args, "as_gif", False)
                return tg_commands.run(
                    tg_commands.send_album(
                        tg_config, args.peer, args.path, args.caption, args.reply_to, args.full,
                        force_video=not as_gif,
                        background=args.background,
                    )
                )
        if args.tg_command == "send-voice":
            return tg_commands.run(
                tg_commands.send_voice(
                    tg_config, args.peer, str(args.path), args.caption, args.reply_to, args.full
                )
            )
        if args.tg_command == "speak":
            return run_tg_speak(args, config, tg_config, verbose, config_path)
        if args.tg_command == "send-album":
            return tg_commands.run(
                tg_commands.send_album(
                    tg_config,
                    args.peer,
                    args.paths,
                    args.caption,
                    args.reply_to,
                    args.full,
                    background=args.background,
                )
            )
        if args.tg_command == "forward":
            return tg_commands.run(
                tg_commands.forward_message(tg_config, args.from_peer, args.to_peer, args.message_ids)
            )
        if args.tg_command == "edit":
            return tg_commands.run(
                tg_commands.edit_message(tg_config, args.peer, args.message_id, args.text, args.parse_mode)
            )
        if args.tg_command == "edit-media":
            return tg_commands.run(
                tg_commands.edit_media(
                    tg_config, args.peer, args.message_id, str(args.path),
                    args.caption, args.document, args.full,
                )
            )
        if args.tg_command == "exec":
            import sys as _sys
            if args.file:
                code = Path(args.file).expanduser().read_text()
            elif args.code is not None:
                code = str(args.code)
            else:
                code = _sys.stdin.read()
            return tg_commands.run(
                tg_commands.exec_code(tg_config, code, args.exec_peer, args.full)
            )
        if args.tg_command == "delete":
            return tg_commands.run(
                tg_commands.delete_message(tg_config, args.peer, args.message_ids)
            )
        if args.tg_command == "react":
            return tg_commands.run(
                tg_commands.react(tg_config, args.peer, args.message_id, args.emoji)
            )
        if args.tg_command == "search":
            return tg_commands.run(
                tg_commands.search_messages(tg_config, args.peer, args.query, args.limit, args.full)
            )
        if args.tg_command == "wait-next":
            return tg_commands.run(
                tg_commands.wait_next_message(
                    tg_config,
                    args.peer,
                    float(args.timeout),
                    args.full,
                )
            )
        if args.tg_command == "media-info":
            return tg_commands.run(
                tg_commands.media_info(tg_config, args.peer, args.message_id, args.full)
            )
        if args.tg_command == "media-download":
            return tg_commands.run(
                tg_commands.media_download(
                    tg_config, args.peer, args.message_id, args.output_dir, args.full
                )
            )
        if args.tg_command == "watch":
            return tg_commands.run(
                tg_commands.watch(tg_config, args.peer, args.full, args.include_outgoing)
            )
        if args.tg_command == "copy":
            return tg_commands.run(
                tg_commands.copy_message(
                    tg_config, args.source_peer, args.message_id, args.target_peer, args.full
                )
            )
        if args.tg_command == "daemon-start":
            from assistant_tools.tg.daemon import run_daemon
            import asyncio
            asyncio.run(run_daemon(tg_config))
            return CommandResult(ok=True, command="tg.daemon-start", provider="telethon", data={}, error=None, meta={})
        if args.tg_command == "daemon-stop":
            import asyncio as _asyncio
            from assistant_tools.tg.daemon import SOCKET_PATH, daemon_request
            if SOCKET_PATH.exists():
                try:
                    _asyncio.run(daemon_request({"cmd": "shutdown"}))
                except Exception:
                    pass
                import time; time.sleep(0.5)
                SOCKET_PATH.unlink(missing_ok=True)
            return CommandResult(ok=True, command="tg.daemon-stop", provider="telethon", data={"stopped": True}, error=None, meta={})
        if args.tg_command == "daemon-status":
            from assistant_tools.tg.daemon import SOCKET_PATH
            running = SOCKET_PATH.exists()
            return CommandResult(ok=True, command="tg.daemon-status", provider="telethon", data={"running": running, "socket": str(SOCKET_PATH)}, error=None, meta={})
        if args.tg_command == "stt":
            return _run_tg_stt(args, config, tg_config)
    raise AssistantToolsError(
        f"Unknown command: {args.command}",
        error_type="unknown_command",
        exit_code=2,
    )


def main() -> None:
    parser: argparse.ArgumentParser = build_parser()
    args: argparse.Namespace = parser.parse_args()
    config_path: Path | None = args.config
    try:
        config: AppConfig = load_config(config_path)
        result: CommandResult = dispatch(args, config, config_path)
        emit_result(result)
    except AssistantToolsError as err:
        fallback_command: str = getattr(args, "command", "unknown")
        result = error_result(
            command=fallback_command,
            provider="unknown",
            error_type=err.error_type,
            message=str(err),
            meta={"command": fallback_command},
        )
        emit_result(result)
        raise SystemExit(err.exit_code) from err
