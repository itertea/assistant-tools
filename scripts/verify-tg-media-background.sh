#!/usr/bin/env bash
set -euo pipefail

PEER="${1:-me}"
WORK_DIR="$(mktemp -d /tmp/kit-media-background-verify.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

FFMPEG="$(uv run python -c 'from imageio_ffmpeg import get_ffmpeg_exe; print(get_ffmpeg_exe())')"
WEBP="$WORK_DIR/transparent.webp"
WEBM="$WORK_DIR/transparent.webm"

"$FFMPEG" -hide_banner -loglevel error -y \
  -f lavfi -i 'color=c=black@0.0:s=64x64:r=1,format=rgba' \
  -frames:v 1 -c:v libwebp -lossless 1 "$WEBP"

"$FFMPEG" -hide_banner -loglevel error -y \
  -f lavfi -i 'color=c=black@0.0:s=64x64:r=1,format=rgba' \
  -t 1 -c:v libvpx-vp9 -pix_fmt yuva420p "$WEBM"

verify_send() {
  local label="$1"
  shift
  local response
  response="$("$@")"
  RESPONSE="$response" LABEL="$label" uv run python - <<'PY'
import json
import os

response = json.loads(os.environ["RESPONSE"])
label = os.environ["LABEL"]
if not response.get("ok"):
    raise SystemExit(f"{label}: Telegram send failed: {response}")
if response.get("provider") != "daemon":
    raise SystemExit(f"{label}: expected daemon provider, got {response.get('provider')!r}")
data = response.get("data") or {}
messages = data.get("messages")
if messages is None:
    message = data.get("message") or {}
    message_ids = [message.get("message_id")]
else:
    message_ids = [message.get("message_id") for message in messages]
if not message_ids or any(message_id is None for message_id in message_ids):
    raise SystemExit(f"{label}: response has no sent message IDs: {response}")
print(json.dumps({"label": label, "provider": "daemon", "message_ids": message_ids}))
PY
}

verify_send webp kit tg send-photo "$PEER" "$WEBP" \
  --background checkerboard --caption "kit media background verification: WebP checkerboard"
verify_send webm kit tg send-photo "$PEER" "$WEBM" \
  --background '#1a2b3c' --caption "kit media background verification: WebM solid"
verify_send mixed-album kit tg send-album "$PEER" "$WEBP" "$WEBM" \
  --background checkerboard --caption "kit media background verification: mixed album"
