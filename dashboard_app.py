#!/usr/bin/env python3
from __future__ import annotations

import base64
import json
import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, send_file, url_for
import zipfile

BASE_DIR = Path(__file__).resolve().parent
SCAN_DIRS = [BASE_DIR / "downloads", BASE_DIR / "downloads_single"]
RUNS_DIR = BASE_DIR / "runs"
RUNS_DIR.mkdir(exist_ok=True)
COOKIE_STORE_FILE = BASE_DIR / "cookie_store.json"
VMESS_STORE_FILE = BASE_DIR / "vmess_store.json"
XRAY_CONFIG_PATH = Path("/usr/local/etc/xray/config.json")

MEDIA_EXTS = {
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v",
    ".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg",
}
VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".flv"}

YTDLP_BIN = Path("/usr/local/bin/yt-dlp") if Path("/usr/local/bin/yt-dlp").exists() else Path("/usr/bin/yt-dlp")
DEFAULT_PROXY = os.getenv("YTD_DEFAULT_PROXY", "socks5://127.0.0.1:10808").strip()

JOBS: list[dict] = []

MERGE_LOCK = threading.Lock()
MERGE_STATE = {
    "running": False,
    "progress_pct": 0.0,
    "processed_sec": 0.0,
    "total_sec": 0.0,
    "output": "",
    "error": "",
    "started_at": 0.0,
    "pid": 0,
}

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


def get_storage_stats(path: Path = BASE_DIR) -> dict:
    total, used, free = shutil.disk_usage(path)
    pct = (used / total * 100.0) if total else 0.0
    return {
        "total": fmt_size(total),
        "used": fmt_size(used),
        "free": fmt_size(free),
        "used_pct": f"{pct:.1f}%",
    }


def load_cookie_store() -> dict:
    try:
        if COOKIE_STORE_FILE.exists():
            data = json.loads(COOKIE_STORE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {"cookie_json": ""}


def save_cookie_store(cookie_json: str) -> None:
    payload = {
        "cookie_json": cookie_json or "",
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
    }
    COOKIE_STORE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def load_vmess_store() -> dict:
    try:
        if VMESS_STORE_FILE.exists():
            data = json.loads(VMESS_STORE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {"vmess_uri": "", "allow_insecure": True}


def save_vmess_store(vmess_uri: str, allow_insecure: bool) -> None:
    payload = {
        "vmess_uri": vmess_uri or "",
        "allow_insecure": bool(allow_insecure),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
    }
    VMESS_STORE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def decode_vmess_uri(vmess_uri: str) -> dict:
    raw = (vmess_uri or "").strip()
    if not raw.startswith("vmess://"):
        raise ValueError("Harus format vmess://")
    b64 = raw[len("vmess://"):].strip()
    padding = "=" * ((4 - len(b64) % 4) % 4)
    try:
        decoded = base64.b64decode((b64 + padding).encode("utf-8")).decode("utf-8")
        conf = json.loads(decoded)
    except Exception as e:
        raise ValueError(f"Gagal decode vmess uri: {e}")

    required = ["add", "port", "id", "net", "path", "host", "tls"]
    for k in required:
        if k not in conf:
            raise ValueError(f"Field vmess kurang: {k}")
    return conf


def build_xray_config_from_vmess(conf: dict, allow_insecure: bool) -> dict:
    return {
        "log": {"loglevel": "warning"},
        "inbounds": [
            {
                "tag": "socks-in",
                "listen": "127.0.0.1",
                "port": 10808,
                "protocol": "socks",
                "settings": {"udp": True},
            }
        ],
        "outbounds": [
            {
                "tag": "proxy",
                "protocol": "vmess",
                "settings": {
                    "vnext": [
                        {
                            "address": str(conf.get("add")),
                            "port": int(conf.get("port")),
                            "users": [
                                {
                                    "id": str(conf.get("id")),
                                    "alterId": int(conf.get("aid", 0) or 0),
                                    "security": "auto",
                                }
                            ],
                        }
                    ]
                },
                "streamSettings": {
                    "network": str(conf.get("net", "ws")),
                    "security": "tls" if str(conf.get("tls", "")).lower() == "tls" else "none",
                    "tlsSettings": {
                        "serverName": str(conf.get("host") or conf.get("add")),
                        "allowInsecure": bool(allow_insecure),
                    },
                    "wsSettings": {
                        "path": str(conf.get("path") or "/"),
                        "headers": {
                            "Host": str(conf.get("host") or conf.get("add")),
                        },
                    },
                },
            }
        ],
    }


def get_service_state(name: str) -> str:
    p = subprocess.run(["systemctl", "is-active", name], capture_output=True, text=True)
    return (p.stdout or p.stderr).strip() or "unknown"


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


def get_video_duration_sec(path: Path) -> float:
    try:
        p = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=nw=1:nk=1",
                str(path),
            ],
            capture_output=True,
            text=True,
        )
        if p.returncode != 0:
            return 0.0
        return float((p.stdout or "0").strip() or 0.0)
    except Exception:
        return 0.0


def run_merge_job(input_paths: list[Path], output_path: Path):
    ts = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    list_file = RUNS_DIR / f"merge-list-{ts}.txt"

    total_sec = sum(get_video_duration_sec(p) for p in input_paths)

    lines = []
    for p in input_paths:
        safe = str(p.resolve()).replace("'", "'\\''")
        lines.append(f"file '{safe}'")
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    cmd = [
        "ffmpeg",
        "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(list_file),
        "-fflags", "+genpts",
        "-map", "0:v:0",
        "-map", "0:a:0?",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "23",
        "-c:a", "aac",
        "-b:a", "128k",
        "-ac", "2",
        "-ar", "44100",
        "-movflags", "+faststart",
        "-progress", "pipe:1",
        "-nostats",
        str(output_path),
    ]

    with MERGE_LOCK:
        MERGE_STATE.update({
            "running": True,
            "progress_pct": 0.0,
            "processed_sec": 0.0,
            "total_sec": total_sec,
            "output": output_path.name,
            "error": "",
            "started_at": time.time(),
            "pid": 0,
        })

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=BASE_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            preexec_fn=os.setsid,
        )
        with MERGE_LOCK:
            MERGE_STATE["pid"] = int(proc.pid or 0)

        if proc.stdout:
            for line in proc.stdout:
                s = line.strip()
                if s.startswith("out_time_ms="):
                    try:
                        ms = float(s.split("=", 1)[1] or 0)
                        sec = ms / 1_000_000.0
                    except Exception:
                        sec = 0.0
                    with MERGE_LOCK:
                        MERGE_STATE["processed_sec"] = sec
                        total = float(MERGE_STATE.get("total_sec") or 0.0)
                        if total > 0:
                            MERGE_STATE["progress_pct"] = max(0.0, min(100.0, (sec / total) * 100.0))
                elif s.startswith("progress=end"):
                    with MERGE_LOCK:
                        MERGE_STATE["progress_pct"] = 100.0

        rc = proc.wait()
        if rc != 0:
            with MERGE_LOCK:
                if not MERGE_STATE.get("error"):
                    MERGE_STATE["error"] = f"FFmpeg merge failed (code {rc})"
    except Exception as e:
        with MERGE_LOCK:
            MERGE_STATE["error"] = str(e)
    finally:
        with MERGE_LOCK:
            MERGE_STATE["running"] = False
            MERGE_STATE["pid"] = 0
        try:
            list_file.unlink(missing_ok=True)
        except Exception:
            pass


def build_cookies_file_from_json(cookie_json: str | None) -> Path | None:
    if not cookie_json or not cookie_json.strip():
        return None

    try:
        parsed = json.loads(cookie_json)
    except Exception as e:
        raise ValueError(f"Cookies JSON tidak valid: {e}")

    if isinstance(parsed, dict):
        cookies = parsed.get("cookies", [])
    elif isinstance(parsed, list):
        cookies = parsed
    else:
        raise ValueError("Cookies JSON harus array atau object dengan key 'cookies'")

    ts = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    out = RUNS_DIR / f"cookies-{ts}.txt"

    lines = [
        "# Netscape HTTP Cookie File",
        "# generated by ytd dashboard",
    ]

    for c in cookies:
        if not isinstance(c, dict):
            continue
        domain = str(c.get("domain", "")).strip()
        name = str(c.get("name", "")).strip()
        value = str(c.get("value", ""))
        path = str(c.get("path", "/")).strip() or "/"
        secure = "TRUE" if bool(c.get("secure", False)) else "FALSE"

        exp = c.get("expirationDate", c.get("expires", 0))
        try:
            exp_i = int(float(exp)) if exp else 0
        except Exception:
            exp_i = 0

        if not domain or not name:
            continue

        include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
        lines.append("\t".join([domain, include_subdomains, path, secure, str(exp_i), name, value]))

    if len(lines) <= 2:
        raise ValueError("Cookies JSON kosong / tidak ada cookie valid")

    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def inspect_playlist(playlist_url: str, proxy: str | None, cookies_file: Path | None = None) -> dict:
    cmd = [str(YTDLP_BIN), "--flat-playlist", "--dump-single-json", "--no-warnings", playlist_url]
    if proxy:
        cmd.extend(["--proxy", proxy])
    if cookies_file:
        cmd.extend(["--cookies", str(cookies_file)])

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
                "url": e.get("url") or (f"https://www.youtube.com/watch?v={e.get('id')}" if e.get("id") else ""),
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


def remove_video_ids_from_archive(video_ids: list[str], archive_path: Path | None = None) -> int:
    ids = {x.strip() for x in video_ids if x and x.strip()}
    if not ids:
        return 0

    ap = archive_path or (BASE_DIR / "downloads" / "archive.txt")
    if not ap.exists():
        return 0

    try:
        lines = ap.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:
        return 0

    kept = []
    removed = 0
    for ln in lines:
        s = ln.strip()
        matched = False
        for vid in ids:
            # common archive rows: "youtube <id>" or direct id tokens
            if s == f"youtube {vid}" or s.endswith(f" {vid}") or s == vid:
                matched = True
                break
        if matched:
            removed += 1
        else:
            kept.append(ln)

    if removed > 0:
        ap.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")

    return removed


def start_download_job(
    playlist_url: str,
    proxy: str | None,
    selected_indices: list[int] | None,
    cookies_file: Path | None = None,
) -> dict:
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
        "--js-runtimes", "node:/usr/bin/node",
        "--output", str(BASE_DIR / "downloads" / "%(playlist_title|NA)s/%(playlist_index,upload_date)s - %(title)s [%(id)s].%(ext)s"),
        playlist_url,
    ]

    if proxy:
        cmd.extend(["--proxy", proxy])
    if cookies_file:
        cmd.extend(["--cookies", str(cookies_file)])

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
        "cookies": bool(cookies_file),
    }
    JOBS.insert(0, job)
    del JOBS[20:]
    return job


def start_download_by_urls_job(video_urls: list[str], proxy: str | None, cookies_file: Path | None = None) -> dict:
    ts = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    log_path = RUNS_DIR / f"download-selected-{ts}.log"

    cmd = [
        str(YTDLP_BIN),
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
        "--js-runtimes", "node:/usr/bin/node",
        "--output", str(BASE_DIR / "downloads" / "Selected" / "%(upload_date,release_date)s - %(title)s [%(id)s].%(ext)s"),
    ]

    if proxy:
        cmd.extend(["--proxy", proxy])
    if cookies_file:
        cmd.extend(["--cookies", str(cookies_file)])

    cmd.extend(video_urls)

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
        "playlist_url": f"selected ({len(video_urls)} video)",
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
        "log_rel": str(log_path.relative_to(BASE_DIR)),
        "cookies": bool(cookies_file),
    }
    JOBS.insert(0, job)
    del JOBS[20:]
    return job


def start_single_download_job(video_url: str, proxy: str | None, cookies_file: Path | None = None) -> dict:
    ts = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    log_path = RUNS_DIR / f"download-single-{ts}.log"

    cmd = [
        str(YTDLP_BIN),
        "--no-playlist",
        "--continue",
        "--retries", "infinite",
        "--fragment-retries", "infinite",
        "--concurrent-fragments", "1",
        "--format", "bv*+ba/b",
        "--merge-output-format", "mp4",
        "--js-runtimes", "node:/usr/bin/node",
        "--output", str(BASE_DIR / "downloads_single" / "%(title)s [%(id)s].%(ext)s"),
        video_url,
    ]

    if proxy:
        cmd.extend(["--proxy", proxy])
    if cookies_file:
        cmd.extend(["--cookies", str(cookies_file)])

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
        "playlist_url": video_url,
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
        "log_rel": str(log_path.relative_to(BASE_DIR)),
        "cookies": bool(cookies_file),
    }
    JOBS.insert(0, job)
    del JOBS[20:]
    return job


def is_pid_running(pid: int) -> bool:
    return Path(f"/proc/{pid}").exists()


def tail_lines(file_path: Path, limit: int = 200) -> list[str]:
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return [x.rstrip("\n") for x in lines[-limit:]]
    except Exception:
        return []


@app.get("/")
def index():
    files, total_size = scan_media()
    merge_candidates = [f for f in files if f.get("ext", "").lower() in {"mp4", "mkv", "webm", "mov", "avi", "m4v", "flv"}]
    active_jobs = [j for j in JOBS if is_pid_running(j["pid"])]
    recent_jobs = JOBS[:10]
    cookie_store = load_cookie_store()
    vmess_store = load_vmess_store()
    storage = get_storage_stats(BASE_DIR)
    return render_template(
        "dashboard.html",
        files=files,
        merge_candidates=merge_candidates,
        total_files=len(files),
        total_size=fmt_size(total_size),
        storage=storage,
        inspect_result=None,
        default_proxy=DEFAULT_PROXY,
        default_cookie_json=(cookie_store.get("cookie_json") or ""),
        default_vmess_uri=(vmess_store.get("vmess_uri") or ""),
        default_allow_insecure=bool(vmess_store.get("allow_insecure", True)),
        xray_status=get_service_state("xray"),
        active_jobs=active_jobs,
        recent_jobs=recent_jobs,
    )


@app.post("/save-cookies")
def save_cookies_route():
    cookie_json = (request.form.get("cookie_json") or "").strip()
    if not cookie_json:
        flash("Cookie JSON kosong", "error")
        return redirect(url_for("index"))

    try:
        # validate structure before save
        tmp = build_cookies_file_from_json(cookie_json)
        if tmp and tmp.exists():
            tmp.unlink(missing_ok=True)
        save_cookie_store(cookie_json)
        flash("Cookie JSON berhasil disimpan", "success")
    except Exception as e:
        flash(f"Cookie JSON invalid: {e}", "error")

    return redirect(url_for("index"))


@app.post("/xray-action")
def xray_action_route():
    action = (request.form.get("action") or "").strip().lower()
    if action not in {"start", "stop", "restart"}:
        flash("Aksi xray tidak valid", "error")
        return redirect(url_for("index"))

    p = subprocess.run(["systemctl", action, "xray"], capture_output=True, text=True)
    if p.returncode == 0:
        flash(f"xray {action}: OK", "success")
    else:
        flash(f"xray {action} gagal: {(p.stderr or p.stdout).strip()}", "error")
    return redirect(url_for("index"))


@app.post("/save-vmess")
def save_vmess_route():
    vmess_uri = (request.form.get("vmess_uri") or "").strip()
    allow_insecure = request.form.get("allow_insecure") == "on"

    if not vmess_uri:
        flash("VMess URI kosong", "error")
        return redirect(url_for("index"))

    try:
        conf = decode_vmess_uri(vmess_uri)
        xray_cfg = build_xray_config_from_vmess(conf, allow_insecure=allow_insecure)
        XRAY_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        XRAY_CONFIG_PATH.write_text(json.dumps(xray_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        save_vmess_store(vmess_uri, allow_insecure)

        p = subprocess.run(["systemctl", "restart", "xray"], capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError((p.stderr or p.stdout or "gagal restart xray").strip())

        flash("VMess config disimpan & xray direstart", "success")
    except Exception as e:
        flash(f"Save VMess gagal: {e}", "error")

    return redirect(url_for("index"))


@app.post("/inspect-playlist")
def inspect_playlist_route():
    playlist_url = (request.form.get("playlist_url") or "").strip()
    proxy = (request.form.get("proxy") or "").strip() or DEFAULT_PROXY
    cookie_json = (request.form.get("cookie_json") or "").strip()
    if not cookie_json:
        cookie_json = (load_cookie_store().get("cookie_json") or "").strip()

    if not playlist_url:
        flash("Playlist URL wajib diisi", "error")
        return redirect(url_for("index"))

    try:
        cookies_file = build_cookies_file_from_json(cookie_json) if cookie_json else None
        result = inspect_playlist(playlist_url, proxy or None, cookies_file)
        result["cookie_json"] = cookie_json
    except Exception as e:
        flash(f"Inspect gagal: {e}", "error")
        return redirect(url_for("index"))

    files, total_size = scan_media()
    merge_candidates = [f for f in files if f.get("ext", "").lower() in {"mp4", "mkv", "webm", "mov", "avi", "m4v", "flv"}]
    active_jobs = [j for j in JOBS if is_pid_running(j["pid"])]
    recent_jobs = JOBS[:10]
    vmess_store = load_vmess_store()
    storage = get_storage_stats(BASE_DIR)
    return render_template(
        "dashboard.html",
        files=files,
        merge_candidates=merge_candidates,
        total_files=len(files),
        total_size=fmt_size(total_size),
        storage=storage,
        inspect_result=result,
        default_proxy=DEFAULT_PROXY,
        default_cookie_json=cookie_json,
        default_vmess_uri=(vmess_store.get("vmess_uri") or ""),
        default_allow_insecure=bool(vmess_store.get("allow_insecure", True)),
        xray_status=get_service_state("xray"),
        active_jobs=active_jobs,
        recent_jobs=recent_jobs,
    )


@app.post("/download-single")
def download_single_route():
    video_url = (request.form.get("video_url") or request.form.get("playlist_url") or "").strip()
    proxy = (request.form.get("proxy") or "").strip() or DEFAULT_PROXY
    cookie_json = (request.form.get("cookie_json") or "").strip()
    if not cookie_json:
        cookie_json = (load_cookie_store().get("cookie_json") or "").strip()

    if not video_url:
        flash("Video URL kosong", "error")
        return redirect(url_for("index"))

    try:
        cookies_file = build_cookies_file_from_json(cookie_json) if cookie_json else None
    except Exception as e:
        flash(f"Cookies invalid: {e}", "error")
        return redirect(url_for("index"))

    job = start_single_download_job(video_url=video_url, proxy=proxy or None, cookies_file=cookies_file)
    flash(f"Single download started (PID {job['pid']}). Log: {job['log_rel']}", "success")
    return redirect(url_for("index"))


@app.post("/redownload-playlist")
def redownload_playlist_route():
    playlist_url = (request.form.get("playlist_url") or "").strip()
    proxy = (request.form.get("proxy") or "").strip() or DEFAULT_PROXY
    cookie_json = (request.form.get("cookie_json") or "").strip()
    if not cookie_json:
        cookie_json = (load_cookie_store().get("cookie_json") or "").strip()

    if not playlist_url:
        flash("Playlist URL kosong", "error")
        return redirect(url_for("index"))

    selected_indices = [int(x) for x in request.form.getlist("selected_items") if x.isdigit()]
    if not selected_indices:
        flash("Pilih minimal 1 video untuk re-download", "error")
        return redirect(url_for("index"))

    try:
        cookies_file = build_cookies_file_from_json(cookie_json) if cookie_json else None
    except Exception as e:
        flash(f"Cookies invalid: {e}", "error")
        return redirect(url_for("index"))

    try:
        inspected = inspect_playlist(playlist_url, proxy or None, cookies_file)
        idx_to_id = {int(e.get("idx", 0)): (e.get("id") or "") for e in inspected.get("entries", [])}
        ids = [idx_to_id.get(i, "") for i in selected_indices]
        removed = remove_video_ids_from_archive(ids)
        flash(f"Archive cleanup: removed {removed} entr(y/ies)", "success")
    except Exception as e:
        flash(f"Inspect/cleanup gagal: {e}", "error")
        return redirect(url_for("index"))

    try:
        idx_to_url = {int(e.get("idx", 0)): (e.get("url") or "") for e in inspected.get("entries", [])}
        urls = [idx_to_url.get(i, "") for i in selected_indices]
        urls = [u for u in urls if u]
        if not urls:
            flash("Tidak ada URL valid dari item terpilih", "error")
            return redirect(url_for("index"))
    except Exception as e:
        flash(f"Build URL selected gagal: {e}", "error")
        return redirect(url_for("index"))

    job = start_download_by_urls_job(
        video_urls=urls,
        proxy=proxy or None,
        cookies_file=cookies_file,
    )
    flash(f"Re-download started (PID {job['pid']}). Log: {job['log_rel']}", "success")
    return redirect(url_for("index"))


@app.post("/download-playlist")
def download_playlist_route():
    playlist_url = (request.form.get("playlist_url") or "").strip()
    proxy = (request.form.get("proxy") or "").strip() or DEFAULT_PROXY
    cookie_json = (request.form.get("cookie_json") or "").strip()
    if not cookie_json:
        cookie_json = (load_cookie_store().get("cookie_json") or "").strip()
    mode = (request.form.get("mode") or "selected").strip()

    if not playlist_url:
        flash("Playlist URL kosong", "error")
        return redirect(url_for("index"))

    selected_indices = [int(x) for x in request.form.getlist("selected_items") if x.isdigit()]
    if mode == "selected" and not selected_indices:
        flash("Pilih minimal 1 video atau pakai mode ALL", "error")
        return redirect(url_for("index"))

    try:
        cookies_file = build_cookies_file_from_json(cookie_json) if cookie_json else None
    except Exception as e:
        flash(f"Cookies invalid: {e}", "error")
        return redirect(url_for("index"))

    if mode == "all":
        job = start_download_job(
            playlist_url=playlist_url,
            proxy=proxy or None,
            selected_indices=None,
            cookies_file=cookies_file,
        )
    else:
        try:
            inspected = inspect_playlist(playlist_url, proxy or None, cookies_file)
            idx_to_url = {int(e.get("idx", 0)): (e.get("url") or "") for e in inspected.get("entries", [])}
            urls = [idx_to_url.get(i, "") for i in selected_indices]
            urls = [u for u in urls if u]
            if not urls:
                flash("Tidak ada URL valid dari item terpilih", "error")
                return redirect(url_for("index"))
        except Exception as e:
            flash(f"Inspect selected gagal: {e}", "error")
            return redirect(url_for("index"))

        job = start_download_by_urls_job(
            video_urls=urls,
            proxy=proxy or None,
            cookies_file=cookies_file,
        )

    flash(f"Download started (PID {job['pid']}). Log: {job['log_rel']}", "success")
    return redirect(url_for("index"))


@app.post("/stop-job")
def stop_job_route():
    pid_raw = (request.form.get("pid") or "").strip()
    if not pid_raw.isdigit():
        flash("PID tidak valid", "error")
        return redirect(url_for("index"))

    pid = int(pid_raw)
    if not is_pid_running(pid):
        flash(f"PID {pid} tidak running", "error")
        return redirect(url_for("index"))

    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
        time.sleep(1)
        if is_pid_running(pid):
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        flash(f"PID {pid} stopped", "success")
    except Exception as e:
        flash(f"Gagal stop PID {pid}: {e}", "error")

    return redirect(url_for("index"))


@app.get("/merge-status")
def merge_status_route():
    with MERGE_LOCK:
        data = dict(MERGE_STATE)
    if data.get("running") and data.get("started_at"):
        data["elapsed_sec"] = int(time.time() - float(data.get("started_at") or 0.0))
    else:
        data["elapsed_sec"] = 0
    return jsonify(data)


@app.post("/merge-cancel")
def merge_cancel_route():
    with MERGE_LOCK:
        pid = int(MERGE_STATE.get("pid") or 0)
        running = bool(MERGE_STATE.get("running"))

    if not running or pid <= 0:
        flash("Tidak ada merge yang sedang berjalan", "error")
        return redirect(url_for("index"))

    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
        with MERGE_LOCK:
            MERGE_STATE["running"] = False
            MERGE_STATE["pid"] = 0
            MERGE_STATE["error"] = "Cancelled by user"
        flash("Merge dibatalkan", "success")
    except Exception as e:
        flash(f"Gagal cancel merge: {e}", "error")

    return redirect(url_for("index"))


@app.post("/merge-videos")
def merge_videos_route():
    relpaths = [x for x in request.form.getlist("merge_files") if x.strip()]
    output_name = (request.form.get("output_name") or "").strip()

    if len(relpaths) < 2:
        flash("Pilih minimal 2 video untuk merge", "error")
        return redirect(url_for("index"))

    with MERGE_LOCK:
        if MERGE_STATE.get("running"):
            flash("Merge masih berjalan. Tunggu selesai dulu.", "error")
            return redirect(url_for("index"))

    if not output_name:
        output_name = f"merged_{int(time.time())}.mp4"
    output_name = output_name.replace("/", "_").replace("\\", "_").strip()
    if "." not in output_name:
        output_name += ".mp4"

    out_path = BASE_DIR / "downloads" / output_name
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path = BASE_DIR / "downloads" / f"{Path(output_name).stem}_{int(time.time())}.mp4"

    input_paths: list[Path] = []
    for rp in relpaths:
        try:
            p = safe_resolve_media(rp)
        except Exception:
            flash(f"File tidak valid: {rp}", "error")
            return redirect(url_for("index"))
        if p.suffix.lower() not in VIDEO_EXTS:
            flash(f"Bukan file video: {p.name}", "error")
            return redirect(url_for("index"))
        input_paths.append(p)

    threading.Thread(target=run_merge_job, args=(input_paths, out_path), daemon=True).start()
    flash(f"Merge dimulai: {out_path.name}", "success")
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


@app.post("/delete-files")
def delete_files_route():
    relpaths = [x for x in request.form.getlist("selected_files") if x.strip()]
    if not relpaths:
        flash("Pilih file yang mau dihapus dulu", "error")
        return redirect(url_for("index"))

    deleted = 0
    failed = 0
    for rp in relpaths:
        try:
            p = safe_resolve_media(rp)
            p.unlink(missing_ok=False)
            deleted += 1
        except Exception:
            failed += 1

    if deleted:
        flash(f"Berhasil hapus {deleted} file dari VPS", "success")
    if failed:
        flash(f"{failed} file gagal dihapus", "error")
    return redirect(url_for("index"))


@app.get("/log/<path:relpath>")
def view_log(relpath: str):
    f = (BASE_DIR / relpath).resolve()
    if BASE_DIR not in f.parents or not f.exists() or not f.is_file():
        abort(404)
    return send_file(f, mimetype="text/plain")


@app.get("/log-tail")
def log_tail_api():
    relpath = (request.args.get("path") or "").strip()
    try:
        limit = max(20, min(600, int(request.args.get("limit", "200"))))
    except Exception:
        limit = 200

    if not relpath:
        return jsonify({"lines": []})

    f = (BASE_DIR / relpath).resolve()
    if BASE_DIR not in f.parents or not f.exists() or not f.is_file():
        return jsonify({"lines": []})

    return jsonify({"lines": tail_lines(f, limit=limit)})


@app.get("/media/<path:relpath>")
def media_file(relpath: str):
    try:
        f = safe_resolve_media(relpath)
    except (ValueError, FileNotFoundError):
        abort(404)
    return send_file(f)


@app.get("/download/<path:relpath>")
def download_file(relpath: str):
    try:
        f = safe_resolve_media(relpath)
    except (ValueError, FileNotFoundError):
        abort(404)
    return send_file(f, as_attachment=True)


if __name__ == "__main__":
    host = os.getenv("YTD_DASH_HOST", "0.0.0.0")
    port = int(os.getenv("YTD_DASH_PORT", "8030"))
    app.run(host=host, port=port)
