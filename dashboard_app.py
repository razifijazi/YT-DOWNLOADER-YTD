#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from flask import Flask, abort, flash, redirect, render_template, request, send_file, url_for
import zipfile

BASE_DIR = Path(__file__).resolve().parent
SCAN_DIRS = [BASE_DIR / "downloads", BASE_DIR / "downloads_single"]
RUNS_DIR = BASE_DIR / "runs"
RUNS_DIR.mkdir(exist_ok=True)

MEDIA_EXTS = {
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v",
    ".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg",
}

YTDLP_BIN = Path("/usr/local/bin/yt-dlp") if Path("/usr/local/bin/yt-dlp").exists() else Path("/usr/bin/yt-dlp")
DEFAULT_PROXY = os.getenv("YTD_DEFAULT_PROXY", "socks5://127.0.0.1:10808").strip()

JOBS: list[dict] = []

app = Flask(__name__)
app.secret_key = os.getenv("YTD_DASH_SECRET", "ytd-dashboard-secret")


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


def build_download_zip(relpaths: list[str]) -> Path:
    ts = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    out_zip = RUNS_DIR / f"export-{ts}.zip"

    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rp in relpaths:
            try:
                p = safe_resolve_media(rp)
            except Exception:
                continue
            arcname = str(p.relative_to(BASE_DIR))
            zf.write(p, arcname=arcname)

    return out_zip


def inspect_playlist(playlist_url: str, proxy: str | None) -> dict:
    cmd = [str(YTDLP_BIN), "--flat-playlist", "--dump-single-json", "--no-warnings", playlist_url]
    if proxy:
        cmd.extend(["--proxy", proxy])

    p = subprocess.run(cmd, cwd=BASE_DIR, capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or "Failed to inspect playlist").strip())

    data = json.loads(p.stdout)
    entries = []
    for idx, e in enumerate(data.get("entries", []) or [], start=1):
        entries.append(
            {
                "idx": idx,
                "id": e.get("id", ""),
                "title": e.get("title") or f"Video {idx}",
                "duration": e.get("duration"),
                "channel": e.get("channel") or "-",
            }
        )

    return {
        "playlist_url": playlist_url,
        "title": data.get("title") or "Playlist",
        "entries": entries,
        "proxy": proxy or "",
    }


def start_download_job(playlist_url: str, proxy: str | None, selected_indices: list[int] | None) -> dict:
    ts = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    log_path = RUNS_DIR / f"download-{ts}.log"

    cmd = [
        str(YTDLP_BIN),
        "--yes-playlist",
        "--ignore-errors",
        "--no-abort-on-error",
        "--continue",
        "--download-archive", str(BASE_DIR / "downloads" / "archive.txt"),
        "--write-info-json",
        "--write-thumbnail",
        "--embed-metadata",
        "--embed-thumbnail",
        "--merge-output-format", "mp4",
        "--format", "bv*+ba/b",
        "--retries", "infinite",
        "--fragment-retries", "infinite",
        "--sleep-interval", "2",
        "--max-sleep-interval", "8",
        "--concurrent-fragments", "1",
        "--output", str(BASE_DIR / "downloads" / "%(playlist_title|NA)s/%(playlist_index,upload_date)s - %(title)s [%(id)s].%(ext)s"),
        playlist_url,
    ]

    if proxy:
        cmd.extend(["--proxy", proxy])

    if selected_indices:
        idx_spec = ",".join(str(i) for i in sorted(set(selected_indices)))
        cmd.extend(["--playlist-items", idx_spec])

    with open(log_path, "w", encoding="utf-8") as lf:
        lf.write(f"[start] {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        lf.write("[cmd] " + " ".join(cmd) + "\n\n")

    logf = open(log_path, "a", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        cwd=BASE_DIR,
        stdout=logf,
        stderr=subprocess.STDOUT,
        text=True,
        preexec_fn=os.setsid,
    )

    job = {
        "pid": proc.pid,
        "playlist_url": playlist_url,
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
        "log_rel": str(log_path.relative_to(BASE_DIR)),
    }
    JOBS.insert(0, job)
    del JOBS[20:]
    return job


def is_pid_running(pid: int) -> bool:
    return Path(f"/proc/{pid}").exists()


@app.get("/")
def index():
    files, total_size = scan_media()
    active_jobs = [j for j in JOBS if is_pid_running(j["pid"])]
    recent_jobs = JOBS[:10]
    return render_template(
        "dashboard.html",
        files=files,
        total_files=len(files),
        total_size=fmt_size(total_size),
        inspect_result=None,
        default_proxy=DEFAULT_PROXY,
        active_jobs=active_jobs,
        recent_jobs=recent_jobs,
    )


@app.post("/inspect-playlist")
def inspect_playlist_route():
    playlist_url = (request.form.get("playlist_url") or "").strip()
    proxy = (request.form.get("proxy") or "").strip() or DEFAULT_PROXY

    if not playlist_url:
        flash("Playlist URL wajib diisi", "error")
        return redirect(url_for("index"))

    try:
        result = inspect_playlist(playlist_url, proxy or None)
    except Exception as e:
        flash(f"Inspect gagal: {e}", "error")
        return redirect(url_for("index"))

    files, total_size = scan_media()
    active_jobs = [j for j in JOBS if is_pid_running(j["pid"])]
    recent_jobs = JOBS[:10]
    return render_template(
        "dashboard.html",
        files=files,
        total_files=len(files),
        total_size=fmt_size(total_size),
        inspect_result=result,
        default_proxy=DEFAULT_PROXY,
        active_jobs=active_jobs,
        recent_jobs=recent_jobs,
    )


@app.post("/download-playlist")
def download_playlist_route():
    playlist_url = (request.form.get("playlist_url") or "").strip()
    proxy = (request.form.get("proxy") or "").strip() or DEFAULT_PROXY
    mode = (request.form.get("mode") or "selected").strip()

    if not playlist_url:
        flash("Playlist URL kosong", "error")
        return redirect(url_for("index"))

    selected_indices = [int(x) for x in request.form.getlist("selected_items") if x.isdigit()]
    if mode == "selected" and not selected_indices:
        flash("Pilih minimal 1 video atau pakai mode ALL", "error")
        return redirect(url_for("index"))

    job = start_download_job(
        playlist_url=playlist_url,
        proxy=proxy or None,
        selected_indices=None if mode == "all" else selected_indices,
    )
    flash(f"Download started (PID {job['pid']}). Log: {job['log_rel']}", "success")
    return redirect(url_for("index"))


@app.post("/download-files")
def download_files_route():
    mode = (request.form.get("mode") or "selected").strip()

    if mode == "all":
        files, _ = scan_media()
        relpaths = [f["relpath"] for f in files]
    else:
        relpaths = [x for x in request.form.getlist("selected_files") if x.strip()]

    if not relpaths:
        flash("Pilih file dulu (atau pakai Download ALL)", "error")
        return redirect(url_for("index"))

    if len(relpaths) == 1:
        try:
            return send_file(safe_resolve_media(relpaths[0]), as_attachment=True)
        except Exception:
            flash("File tidak valid", "error")
            return redirect(url_for("index"))

    out_zip = build_download_zip(relpaths)
    return send_file(out_zip, as_attachment=True, download_name=out_zip.name)


@app.get("/log/<path:relpath>")
def view_log(relpath: str):
    f = (BASE_DIR / relpath).resolve()
    if BASE_DIR not in f.parents or not f.exists() or not f.is_file():
        abort(404)
    return send_file(f, mimetype="text/plain")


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
