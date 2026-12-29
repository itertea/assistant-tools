## ADDED Requirements

### Requirement: Restore the daemon connection before dispatch

The Telegram daemon SHALL recover a disconnected client before dispatching
a Telegram operation without opening a second session writer or replaying
a previously started operation.

#### Scenario: Concurrent requests during a disconnect
- **WHEN** requests arrive while the Telegram sender is disconnected
- **THEN** reconnection is serialized and each operation is dispatched at most once.

#### Scenario: Reconnect fails
- **WHEN** the transport does not reconnect
- **THEN** the CLI receives a readiness error and its operation is not started.
