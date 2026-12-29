# assistant-tools (kit) — Project Intent

## What
CLI tool for AI agents to interact with Telegram (and other services: STT, TTS, search, video).

## Architecture: Daemon

ALL Telegram operations go through a single persistent daemon process.

**Why daemon exists:**
1. Single Telegram session — no conflicts when multiple scripts/agents use kit simultaneously
2. Persistent connection — no reconnect overhead on every command (fast, no flood-wait)
3. Session file locking — only one process touches the .session file

**Daemon contract:**
- Auto-starts on first kit tg command
- Auto-restarts when kit binary changes (version hash check)
- Remains available until explicitly stopped and reconnects in the background
- Unix socket at `$XDG_RUNTIME_DIR/kit-tg-daemon.sock` when the private runtime
  directory is available, with `/tmp/kit-tg-daemon.sock` only as a fallback
- Uses a disposable Telethon session clone in the private runtime directory;
  persistent login/session and ownership databases are never deleted to recover
  from a full disk
- ALL tg commands proxy through daemon — no direct Telethon connections from CLI

**Commands that MUST go through daemon (no exceptions):**
- history, send, send-file, send-photo, send-voice, send-album
- ask, watch, wait-next
- forward, edit, delete, react
- find-dialog, get, media-info, media-download

## Config

`~/.config/assistant-tools/config.toml` — auto-created on first run with defaults.

```toml
[tg]
api_id = 2040          # Telegram Desktop public credentials (default)
api_hash = "b18441a1ff607e10a989891a5462e627"

[stt]
url = "https://api.groq.com/openai/v1/audio/transcriptions"  # default: Groq
api_key = ""           # GROQ_API_KEY env var as fallback
model = "whisper-large-v3"
# For OmniRoute: url = "http://HOST:20128/v1/audio/transcriptions", model = "groq/whisper-large-v3"
```

## Output Format

All commands return JSON: `{ok, command, provider, data, error, meta}`.
No --format text. Agents parse JSON natively.

## Video Handling

- send-photo/send-media: auto-detects video by extension
- Videos without audio: kit adds silent audio track (ffmpeg) to prevent Telegram gif conversion
- --as-gif flag: skip silent audio, send as animation
- ffmpeg validation: corrupted videos rejected before upload (imageio-ffmpeg bundled)

## Ask Protocol

- Collects ALL pending messages since last ask (baseline = last ask message ID)
- Puts 👀 reaction on every collected message
- If no pending: waits for new message (infinite by default)
- Session isolation via KIT_SESSION_ID, tty name, or the `default` fallback for
  non-interactive callers; it does not depend on the current working directory
- If pending messages already existed before the current `ask` call, returns them with explicit JSON metadata saying no fresh ask was sent and the caller should process or skip backlog before asking again

## Active Task

- `kit tg find-dialog <query>` must find dialogs already present in the current account by a case-insensitive substring of their displayed title, including private channels without usernames.
- Telegram global contact search may supplement local-dialog matches, but it must not be the only lookup path.
- Return each matching peer once and keep the existing normalized JSON result shape.
- `kit tg send-photo` / `send-media` must optionally flatten transparent PNG, WebP, WebM, and other alpha-capable media onto either a standard checkerboard or a caller-selected solid color before upload.
- The background option must be explicit; existing media sends without it remain byte-for-byte on the current path.
- The same option must work for one file and albums so agents do not need project-local compositing code.

## Agent-Verified Facts

- Real transparent WebP compositing onto `#1a2b3c` passes an ffmpeg decode-and-RGB assertion.
- ffmpeg's default VP9 decoder discards WebM alpha, while explicit `libvpx-vp9` decoding preserves it; real WebM-to-opaque-MP4 compositing now passes the same RGB assertion.
- Direct and daemon single/album paths remove generated temporary media when `client.send_file` raises; four failure-path regressions cover these cases.
- Both album CLI entry points (`send-photo` with multiple paths and explicit `send-album`) pass the selected background through direct and daemon execution.
- `scripts/update.sh --check` now resolves the installed package outside the repository cwd, so a stale copied tool install cannot masquerade as editable through import shadowing.
- The installed editable `kit` live-sent transparent WebP (`21283810`), WebM (`21283811`), and a mixed album (`21283812`, `21283813`) through the daemon; Telegram metadata confirms 64×64 photo/video media and a shared album group for the final pair.
- Live verification left no generated media or verifier directories in `/tmp`; `kit tg daemon-status` remained healthy afterward.
- Senya remained healthy after the `kit` changes: `senya-monitor.service` was active/running with PID `1006466`, zero restarts, and pinned message `4` showed a fresh `14.07.2026 17:05:25 МСК` update.
- The full pytest suite passes. Repository-wide Ruff and strict type checking still expose pre-existing diagnostics outside this task's changed lines, so those gates are not globally green.

## Agent Decisions / Notes

- Fix cleanup with resource-safe `try/finally`; upload exceptions must continue propagating unchanged.
- Keep real media assertions: decode the generated output and verify the requested opaque background rather than mocking ffmpeg arguments.
- Do not weaken the WebM assertion to accommodate an invalid alpha fixture.

## Active Task List

- No remaining tasks in the current media-background hardening and Senya recheck scope.
