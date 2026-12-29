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
- A composition-like copy of the current host source (including its history
  pagination and LLM additions) passed 37 tests and built a wheel. The wheel
  SHA-256 is recorded only in the local promotion evidence; it is not a
  published release artifact.
- The active host still runs the old wheel and legacy /tmp socket until the
  controlled stop/install/readback. No live daemon was disrupted during source
  tests.
