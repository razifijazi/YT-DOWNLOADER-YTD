#!/usr/bin/env python3
from __future__ import annotations

import os
import time
from pathlib import Path

from flask import Flask, abort, render_template, send_file

BASE_DIR = Path(__file__).resolve().parent
SCAN_DIRS = [BASE_DIR / "downloads", BASE_DIR / "downloads_single"]

MEDIA_EXTS = {
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v",
    ".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg",
}

app = Flask(__name__)


def fmt_size(num: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(num)
    idx = 0
    while value >= 1024 and idx < len(units) - 1:
        value /= 1024
        idx += 1
    return f"{value:.2f} {units[idx]}"


def scan_media() -> tuple[list[dict], int]:
    rows: list[dict] = []
    total_size = 0

    for root in SCAN_DIRS:
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            if p.suffix.lower() not in MEDIA_EXTS:
                continue

            st = p.stat()
            total_size += st.st_size
            relpath = str(p.relative_to(BASE_DIR))
            rows.append(
                {
                    "name": p.name,
                    "relpath": relpath,
                    "folder": str(p.parent.relative_to(BASE_DIR)),
                    "size_bytes": st.st_size,
                    "size": fmt_size(st.st_size),
                    "mtime": st.st_mtime,
                    "updated": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
                    "ext": p.suffix.lower().lstrip("."),
                }
            )

    rows.sort(key=lambda x: x["mtime"], reverse=True)
    return rows, total_size


def safe_resolve_media(relpath: str) -> Path:
    candidate = (BASE_DIR / relpath).resolve()
    if BASE_DIR not in candidate.parents and candidate != BASE_DIR:
        raise ValueError("invalid path")
    if not candidate.exists() or not candidate.is_file():
        raise FileNotFoundError(relpath)
    return candidate


@app.get("/")
def index():
    files, total_size = scan_media()
    return render_template(
        "dashboard.html",
        files=files,
        total_files=len(files),
        total_size=fmt_size(total_size),
    )


@app.get("/media/<path:relpath>")
def media_file(relpath: str):
    try:
        f = safe_resolve_media(relpath)
    except (ValueError, FileNotFoundError):
        abort(404)
    return send_file(f)


if __name__ == "__main__":
    host = os.getenv("YTD_DASH_HOST", "0.0.0.0")
    port = int(os.getenv("YTD_DASH_PORT", "8030"))
    app.run(host=host, port=port)
