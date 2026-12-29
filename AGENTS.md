# Kit (assistant-tools) — Agent Rules

## Why Daemon

Daemon exists because Telegram session (.session file) is a SINGLE-WRITER resource. If two processes open it simultaneously — corruption, auth conflicts, flood-wait. Daemon serializes all access through one persistent connection.

## Daemon First Rule

ALL Telegram commands go through the daemon. Never create direct Telethon connections from CLI dispatch. If a command isn't in daemon yet — add it there, don't bypass.

## No Python Pipe Rule

Never pipe kit JSON output through python/jq. Read JSON directly — it's the intended format for agents.

## Test After Install Rule

After changing daemon code, ALWAYS:
1. Stop the current instance through the ordinary `kit tg daemon-stop` command.
2. Install the tested host-composition wheel with `uv tool install --force`.
3. Run the ordinary installed `kit tg daemon-status` and a read-only Telegram
   command; verify the socket is under `$XDG_RUNTIME_DIR` when that private
   runtime directory is available.

The daemon runs from the INSTALLED binary, not from `uv run`. Never delete a
session, socket, lock, or profile database to recover from a full volume. The
daemon keeps a disposable Telethon session clone in the private runtime
directory and reports storage failures without replaying an uncertain request.

## Session ID

Session isolation uses `KIT_SESSION_ID` when supplied, then the tty name, and
finally `default` for non-interactive callers. It does not derive identity from
the current working directory.

## Kit-dev Session Lessons (2026-05-30)

Errors from this session that must not repeat:
- Never use `kit tg wait-next` for user interaction — always `ask`
- Never use python wrappers around kit output — read JSON directly
- Never report completion without verifying (test everything)
- When daemon code changes, daemon must auto-restart (version check)
- React code must be AFTER the break statement, not inside unreachable code
- `InputPeerSelf` doesn't work for reactions — use `get_input_entity(me)`
- Don't modify production services without testing on test first
- Don't ask user questions you can answer yourself (check programmatically)
- Don't use hardcoded exclusion lists — use single source of truth functions
- STT config belongs in kit config, not in AGENTS.md rules

## Kit-dev Session Lessons (2026-05-31)

Errors from this session that must not repeat:
- An explicit implementation/fix request authorizes one task-scoped Draft PR;
  never merge, release, or create a second PR without separate authorization.
- Never use python/jq pipes on kit output — read JSON directly
- Never test daemon code via `uv run` while installed daemon is running (different binary!)
- Always stop the daemon through `kit tg daemon-stop`, install the tested
  candidate, and verify the ordinary installed command before handoff
- Session ID must not depend on cwd — use "default" when no tty
- Don't claim "timing issue" or "API lag" without proof — investigate the real bug
- Don't trust subagent claims without verifying (e.g. "copy = forward duplicate")
- Don't invent problems that don't exist (e.g. "grace period needed", "duplicate bug")
- When user asks a direct question — answer it directly, don't deflect
- Squash means per-feature commits, not one giant commit
- NEVER use `git merge --squash` to collapse existing per-feature commits into one. Add new commits ON TOP of existing ones. If existing commits need updating — amend or rebase, don't destroy them.

## Kit Ask Pending-Backlog Contract

When `kit tg ask` finds pending user replies that already existed before the current ask call, the JSON response must say so explicitly. Do not make agents infer this from message timestamps or by guessing.

Required output shape in that case:
- `data.ask.question_sent = false`
- `data.ask.pending_before_ask = true`
- `data.ask.pending_before_ask_count = <count>`
- `data.ask.next_action = "process_or_skip_pending_then_ask_again"`
- A human-readable `data.ask.note` that says no fresh ask was sent because backlog already existed.

## Current daemon recovery contract

The daemon is the only Telegram session owner. It auto-starts from the
installed CLI, uses one private runtime socket/lock, keeps a disposable session
clone off the persistent profile, reconnects in the background, and retries
transient startup/storage failures on a bounded cadence. A listening but
unresponsive daemon is not replaced by a second client and commands do not
fall through to direct Telethon connections. Confirmed Telegram sends are
returned even when ownership bookkeeping cannot be written because storage is
full; the caller must not replay an uncertain request.
