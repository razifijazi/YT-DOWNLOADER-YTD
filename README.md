# YT-DOWNLOADER-YTD

Web + script toolkit to download YouTube content (playlist or single video), with optional VMess/V2Ray proxy support.

## Features

- Download full playlist or selected playlist items
- Download single video from the same dashboard form
- In-dashboard job list + stop running job
- Realtime logs in dashboard
- File manager (preview, download selected/all ZIP, delete selected)
- Optional cookies JSON support (for bot-check / restricted pages)
- VMess/Xray management tab (save URI, restart service)

---

## Quick Install (One Command)

If repo is already cloned into `/opt/YT-DOWNLOADER-YTD`:

```bash
sudo bash /opt/YT-DOWNLOADER-YTD/install.sh
```

With VMess auto-setup:

```bash
sudo VMESS_URI='vmess://YOUR_BASE64_JSON' ALLOW_INSECURE=true bash /opt/YT-DOWNLOADER-YTD/install.sh
```

---

## 1) Requirements

On Ubuntu/Debian VPS:

```bash
sudo apt update
sudo apt install -y python3 python3-venv ffmpeg curl
```

Install latest `yt-dlp`:

```bash
sudo curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp -o /usr/local/bin/yt-dlp
sudo chmod a+rx /usr/local/bin/yt-dlp
yt-dlp --version
```

---

## 2) Run Dashboard

```bash
cd /root/.openclaw/workspace/ytd
python3 -m venv .venv
./.venv/bin/pip install flask
./.venv/bin/python dashboard_app.py
```

Open:

- `http://IP_VPS:8030`

---

## 3) (Recommended) Run as systemd service

Create `/etc/systemd/system/ytd-dashboard.service`:

```ini
[Unit]
Description=YTD Dashboard
After=network.target

[Service]
Type=simple
WorkingDirectory=/root/.openclaw/workspace/ytd
ExecStart=/root/.openclaw/workspace/ytd/.venv/bin/python /root/.openclaw/workspace/ytd/dashboard_app.py
Restart=always
RestartSec=2
Environment=YTD_DASH_HOST=0.0.0.0
Environment=YTD_DASH_PORT=8030

[Install]
WantedBy=multi-user.target
```

Enable + start:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now ytd-dashboard
sudo systemctl status ytd-dashboard
```

---

## 4) How to use VMess (Xray)

If you want downloads through VMess/V2Ray, install Xray client and expose local SOCKS `127.0.0.1:10808`.

### Install Xray

```bash
curl -fsSL https://raw.githubusercontent.com/XTLS/Xray-install/main/install-release.sh -o /tmp/install-xray.sh
sudo bash /tmp/install-xray.sh install
```

### Configure VMess

You have 2 options:

1. **From Dashboard VMess tab** (recommended)
   - Paste full `vmess://...`
   - Click **Save VMess & Restart Xray**

2. **Manual config file**
   - Edit: `/usr/local/etc/xray/config.json`

### Start/enable Xray

```bash
sudo systemctl enable --now xray
sudo systemctl status xray
```

### Verify proxy works

```bash
# VPS public IP
curl -s https://api.ipify.org ; echo

# IP via VMess SOCKS
curl --socks5-hostname 127.0.0.1:10808 -s https://api.ipify.org ; echo
```

If the IP is different, VMess proxy is active.

---

## 5) Cookies JSON format (optional)

You can paste cookies JSON in dashboard and save it. Supported input:

- array of cookies, or
- object with `cookies` key

Example:

```json
[
  {
    "domain": ".youtube.com",
    "name": "SID",
    "value": "...",
    "path": "/",
    "secure": true,
    "expirationDate": 1893456000
  }
]
```

---

## 6) CLI scripts (optional)

Playlist:

```bash
cd /root/.openclaw/workspace/ytd
export YTD_PROXY="socks5://127.0.0.1:10808"   # optional
./download_playlist.sh "https://www.youtube.com/playlist?list=YOUR_LIST_ID"
```

Single video:

```bash
cd /root/.openclaw/workspace/ytd
export YTD_PROXY="socks5://127.0.0.1:10808"   # optional
./download_one.sh "https://www.youtube.com/watch?v=VIDEO_ID"
```

---

## Notes

- Keep private data (cookies/token/vmess account) out of Git.
- This repo ignores runtime + local secret files via `.gitignore`.
- Use content responsibly and follow platform ToS/copyright rules.
