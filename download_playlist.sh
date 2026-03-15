#!/usr/bin/env bash
set -euo pipefail

# YouTube Playlist Downloader (yt-dlp)
# Usage:
#   ./download_playlist.sh "https://www.youtube.com/playlist?list=..."
#
# Optional env vars:
#   YTD_PROXY="socks5://127.0.0.1:10808"
#   YTD_OUTPUT_DIR="./downloads"
#   YTD_COOKIES="./cookies.txt"
#   YTD_SLEEP_MIN="2"
#   YTD_SLEEP_MAX="8"

PLAYLIST_URL="${1:-}"
if [[ -z "$PLAYLIST_URL" ]]; then
  echo "Usage: $0 <playlist_url>"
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

OUTPUT_DIR="${YTD_OUTPUT_DIR:-./downloads}"
PROXY="${YTD_PROXY:-}"
COOKIES="${YTD_COOKIES:-}"
SLEEP_MIN="${YTD_SLEEP_MIN:-2}"
SLEEP_MAX="${YTD_SLEEP_MAX:-8}"

mkdir -p "$OUTPUT_DIR"

COMMON_ARGS=(
  --yes-playlist
  --ignore-errors
  --no-abort-on-error
  --continue
  --download-archive "$OUTPUT_DIR/archive.txt"
  --write-info-json
  --write-thumbnail
  --embed-metadata
  --embed-thumbnail
  --merge-output-format mp4
  --format "bv*+ba/b"
  --retries infinite
  --fragment-retries infinite
  --sleep-interval "$SLEEP_MIN"
  --max-sleep-interval "$SLEEP_MAX"
  --concurrent-fragments 1
  --js-runtimes "deno,node"
  --output "$OUTPUT_DIR/%(playlist_title|NA)s/%(playlist_index,upload_date)s - %(title)s [%(id)s].%(ext)s"
)

if [[ -n "$PROXY" ]]; then
  COMMON_ARGS+=(--proxy "$PROXY")
fi

if [[ -n "$COOKIES" ]]; then
  COMMON_ARGS+=(--cookies "$COOKIES")
fi

echo "[ytd] start: $(date -u +"%F %T UTC")"
echo "[ytd] target: $PLAYLIST_URL"
[[ -n "$PROXY" ]] && echo "[ytd] proxy: $PROXY"

"$YTDLP_BIN" "${COMMON_ARGS[@]}" "$PLAYLIST_URL"

echo "[ytd] done: $(date -u +"%F %T UTC")"
