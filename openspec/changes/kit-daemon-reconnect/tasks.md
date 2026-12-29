- [x] Reproduce stale socket/read failure and restore the currently installed
  service through the ordinary daemon lifecycle, then verify send and readback.
- [x] Verify pre-dispatch recovery and failure using neutral tests (31 passing).
- [ ] Publish only with the authorization required by this repository, then
  promote through the host's composition workflow and verify the actual wheel.

## Follow-up: unattended daemon recovery

- [x] Identify the exact live failure in the daemon logs and inspect the
  original installed wheel and runtime paths.
- [x] Isolate volatile state, enforce one daemon, and bound startup/reconnect.
- [x] Preserve confirmed text-send results and never replay after ambiguous failure.
- [x] Exercise unattended reconnect, disk-full startup and ownership writes, and
  a listening but unresponsive socket without mutating a live session.
- [x] Build and test an installed candidate that preserves the host composition;
  verify the ordinary CLI with the installed wheel and real Telegram readback.
- [ ] Deliver the source through its repository's review path and use the
  composed build as the basis for the next managed upgrade.
- [x] Remove stale self-references and session-log material from the project
  `AGENTS.md` while retaining its current daemon, CLI, and implementation
  contracts.
