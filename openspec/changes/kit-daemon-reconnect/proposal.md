## Why

A Telegram daemon can keep serving its Unix socket after its Telethon sender
has disconnected. The installed CLI passed local liveness checks but live reads
and writes returned “Cannot send requests while disconnected”.
