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
