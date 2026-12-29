Before starting a Telegram operation, the daemon checks its Telethon client and
serializes connection restoration within the same daemon. It does not restart
the daemon, open another session writer or replay an operation already
dispatched. IPC ping (liveness/version) and shutdown do not use Telegram.
Failed reconnects return a readiness error before executing the request. The
client's existing connection retry behavior is not changed.

Evidence: [evidence](evidence.md). The host-composed wheel contains additional
features; a successful isolated source test does not authorize replacing that
wheel with a plain branch build.
