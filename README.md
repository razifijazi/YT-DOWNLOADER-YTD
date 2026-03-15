# ytd - YouTube Playlist Downloader

Project ini buat download **semua video dalam playlist** secara otomatis pakai `yt-dlp`.

## 1) Install dependency (Ubuntu/Debian)

```bash
sudo apt update
sudo apt install -y ffmpeg python3-pip
python3 -m pip install -U yt-dlp
```

> Kalau `yt-dlp` tidak masuk PATH, jalankan pakai: `python3 -m yt_dlp`

## 2) Download satu playlist

```bash
cd /root/.openclaw/workspace/ytd
./download_playlist.sh "https://www.youtube.com/playlist?list=YOUR_LIST_ID"
```

Output default ada di folder `./downloads`.

## 3) Pakai proxy (contoh V2Ray/VMess local)

Kalau V2Ray kamu expose local SOCKS (misal `127.0.0.1:10808`):

```bash
export YTD_PROXY="socks5://127.0.0.1:10808"
./download_playlist.sh "https://www.youtube.com/playlist?list=YOUR_LIST_ID"
```

## 4) Sync banyak playlist sekaligus

Isi `playlists.txt` (1 URL per baris):

```txt
https://www.youtube.com/playlist?list=AAA
https://www.youtube.com/playlist?list=BBB
# baris komentar diawali #
```

Lalu jalankan:

```bash
./sync_all.sh
```

## Dashboard hasil download

Aku tambahin dashboard ringan untuk lihat hasil download + ukuran file + play langsung.

Run:

```bash
cd /root/.openclaw/workspace/ytd
python3 -m venv .venv
./.venv/bin/pip install flask
./.venv/bin/python dashboard_app.py
```

Akses:
- `http://IP_VPS:8030`

Fitur:
- list file dari `downloads/` dan `downloads_single/`
- tampil ukuran file + waktu update + folder
- search cepat
- klik **Play** untuk preview video/audio

## 5) Opsi penting

Env vars yang didukung:

- `YTD_PROXY` → contoh `socks5://127.0.0.1:10808`
- `YTD_OUTPUT_DIR` → default `./downloads`
- `YTD_COOKIES` → path cookies.txt (buat konten age-restricted/member-only kalau kamu punya hak akses)
- `YTD_SLEEP_MIN` / `YTD_SLEEP_MAX` → jeda random antar request

Contoh:

```bash
export YTD_OUTPUT_DIR="/data/ytd"
export YTD_SLEEP_MIN=3
export YTD_SLEEP_MAX=10
./download_playlist.sh "https://www.youtube.com/playlist?list=YOUR_LIST_ID"
```

## Catatan

Gunakan sesuai Terms of Service platform dan hak cipta konten.
