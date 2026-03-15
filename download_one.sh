#!/usr/bin/env bash
set -euo pipefail

# Download exactly one video URL
# Usage:
#   ./download_one.sh "https://www.youtube.com/watch?v=..."

VIDEO_URL="${1:-}"
if [[ -z "$VIDEO_URL" ]]; then
  echo "Usage: $0 <video_url>"
  exit 1
fi

YTDLP_BIN="${YTDLP_BIN:-/usr/local/bin/yt-dlp}"
if [[ ! -x "$YTDLP_BIN" ]]; then
  YTDLP_BIN="$(command -v yt-dlp || true)"
fi
if [[ -z "$YTDLP_BIN" || ! -x "$YTDLP_BIN" ]]; then
  echo "yt-dlp not found. Install it first."
  exit 1
fi

OUTPUT_DIR="${YTD_OUTPUT_DIR:-./downloads_single}"
PROXY="${YTD_PROXY:-}"
COOKIES="${YTD_COOKIES:-}"

mkdir -p "$OUTPUT_DIR"

ARGS=(
  --no-playlist
  --continue
  --retries infinite
  --fragment-retries infinite
  --concurrent-fragments 1
  --format "bv*+ba/b"
  --merge-output-format mp4
  --js-runtimes "deno,node"
  --output "$OUTPUT_DIR/%(title)s [%(id)s].%(ext)s"
)

if [[ -n "$PROXY" ]]; then
  ARGS+=(--proxy "$PROXY")
fi

if [[ -n "$COOKIES" ]]; then
  ARGS+=(--cookies "$COOKIES")
fi

echo "[ytd-one] start: $(date -u +"%F %T UTC")"
echo "[ytd-one] url: $VIDEO_URL"
[[ -n "$PROXY" ]] && echo "[ytd-one] proxy: $PROXY"

"$YTDLP_BIN" "${ARGS[@]}" "$VIDEO_URL"

echo "[ytd-one] done: $(date -u +"%F %T UTC")"
