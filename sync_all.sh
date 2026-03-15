#!/usr/bin/env bash
set -euo pipefail

# Sync all playlists listed in playlists.txt (one URL per line)
BASE_DIR="$(cd "$(dirname "$0")" && pwd)"
LIST_FILE="${1:-$BASE_DIR/playlists.txt}"

if [[ ! -f "$LIST_FILE" ]]; then
  echo "File not found: $LIST_FILE"
  exit 1
fi

while IFS= read -r line; do
  url="$(echo "$line" | xargs)"
  [[ -z "$url" || "$url" == \#* ]] && continue
  "$BASE_DIR/download_playlist.sh" "$url"
done < "$LIST_FILE"
