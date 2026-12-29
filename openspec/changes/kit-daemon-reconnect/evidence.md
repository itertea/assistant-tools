# Evidence — 2026-12-29 UTC

The installed host composition returned exit 0 for kit tg --help and reported a
listening daemon socket, but ordinary Saved Messages send and read both failed
with the daemon error “Cannot send requests while disconnected”. Socket
inspection identified one listener. Stopping that instance with the native
daemon-stop operation followed by ordinary CLI history restarted the service.
A new Saved Messages send returned a message ID and kit tg get read it back.
This is operational recovery, not deployment of the candidate guard.

The initial plain branch wheel did not preserve the host's recorded composition
origin. The original host wheel was restored and ordinary CLI history succeeded
again; subsequent tests must isolate installation and use the host composition
operator for any lasting promotion. No credentials or user message bodies are
stored here. The old report's alleged help hang was not reproduced; do not
equate the current daemon disconnection with that historical claim.

The source candidate now verifies transport connectivity before dispatch and
uses an async mutex in the existing daemon. Neutral tests cover two concurrent
operations sharing one successful reconnect and no dispatch if reconnect
fails. The full source test suite passed (31 tests).

Follow-up: the host daemon log records SQLite FULL while Telethon was fetching
updates and again while its disconnect path flushed the entity cache. The
listener previously stayed present while Telegram operations failed. This
establishes a real cache/storage failure and earlier observed false liveness,
not causation for every outage. Kosu audited /tmp before statfs checked the
remaining blocks; no user data was removed.

Candidate verification:
- The focused registered worktree passed 35 tests, including unattended
  reconnect after injected ENOSPC, single lock ownership, stale/unresponsive
  socket refusal, no direct fallback, and confirmed-send tracking when the
  ownership database is full.
- A copy of the current host composition source (including its history
  pagination and LLM additions) passed 37 tests and built a wheel. The wheel
  SHA-256 is recorded only in the local promotion evidence; it is not a
  published release artifact.
- Source candidate 1bf2809643da0ebeaf56503cb7702da444953d8e was installed from
  the locally tested composition without changing dependency versions. Exactly
  six Python modules differ from the old wheel and the other 18 are byte-for-byte
  identical. The ordinary installed executable's 24 modules matched the new wheel.
- On successful cutover the old daemon was stopped through the old installed
  CLI after confirming only the listening socket was present. The ordinary
  installed history command started the new instance; daemon-status reported
  one healthy transport listener and the OS readback confirmed the open SQLite
  clone on user runtime tmpfs with a private socket and lock. A real Saved
  Messages send and matching-ID readback both succeeded. Actual full-volume
  fault injection was isolated to tests, not performed against the live account.

### Local promotion and rollback

- Local release selection: `~/.local/state/kit-host-promotions/tg-recovery.K5T30OGw`,
  wheel SHA-256 `7f4bd0a105e0fddda6b9b52150ef8bc7982dbad3010ea63d989c6dd4754b3fd9`.
  Its private `previous-env` and `dependency-pins.txt` retain the original tool
  and exact dependency versions; the prior host composition is unchanged.
- Follow the contribution-series host rollback sequence: ensure no IPC callers,
  stop the current daemon via `kit tg daemon-stop`, then restore that saved tool
  environment to the original uv tool path (do not delete profile/session data).
  Verify ordinary `kit tg daemon-status` and a read from `me` after rollback.
  A locally promoted composition does not establish protected branch delivery.

## AGENTS.md cleanup in this candidate

The project `AGENTS.md` had a stale PR-authorization prohibition that conflicted
with the current repository workflow, a destructive `/tmp` daemon reset recipe,
the old cwd-derived session identity, and a historical PR-squash task dump. The
candidate replaces the reset recipe with the ordinary stop/install/readback
path, documents the runtime recovery contract, and removes only those stale
items. The live daemon/ask output contracts remain in the file; `PROJECT_INTENT`
now carries the matching runtime socket and session-identity facts.
