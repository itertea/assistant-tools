Before starting a Telegram operation, the daemon checks its Telethon client and
serializes connection restoration within the same daemon. It does not restart
the daemon, open another session writer or replay an operation already
dispatched. IPC ping (liveness/version) and shutdown do not use Telegram.
Failed reconnects return a readiness error before executing the request. The
client's existing connection retry behavior is not changed.

Evidence: [evidence](evidence.md). The host-composed wheel contains additional
features; a successful isolated source test does not authorize replacing that
wheel with a plain branch build.

## Disk-full and unattended recovery

On Linux with a private XDG runtime directory, put the listener, single-owner
lock, and Telethon's disposable SQLite session copy there. The persisted
login and message/ask state stay in their original locations; never erase
or replace them to recover. Copy from the login before connecting, as before.
When no suitable runtime directory exists, retain the filesystem fallback
and report storage failures without attempting a second client.

The daemon periodically restores a lost connection even without requests.
It stays up until explicitly stopped, rather than exiting after the previous
idle timeout. That idle timeout made background recovery dependent on a caller.
The background runner retries transient startup or runtime failures on a
bounded cadence after the current instance has shut down; next ordinary CLI
use can start a missing runner. IPC probes and startup wait are bounded.
Never remove a listening socket or dispatch a command directly after an
uncertain daemon result. Keep a confirmed text-send receipt even if durable
ownership recording fails from disk exhaustion; ownership checks still fail
closed. There is no automatic replay or deletion to reclaim space. This
does not guarantee durable downloads/ask state on a full volume, or restart
a runner killed by the OS without another invocation.
