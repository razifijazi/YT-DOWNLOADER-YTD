#!/usr/bin/env bash
set -euo pipefail

# YTD one-command installer
# Usage examples:
#   bash install.sh
#   VMESS_URI='vmess://....' ALLOW_INSECURE=true bash install.sh

REPO_DIR="${REPO_DIR:-/opt/YT-DOWNLOADER-YTD}"
YTD_DIR="$REPO_DIR"
SERVICE_NAME="ytd-dashboard"
DASH_PORT="${DASH_PORT:-8030}"
VMESS_URI="${VMESS_URI:-}"
ALLOW_INSECURE="${ALLOW_INSECURE:-true}"

log() { echo "[ytd-install] $*"; }

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || { echo "Missing command: $1"; exit 1; }
}

require_root() {
  if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    echo "Please run as root (sudo -i)"; exit 1
  fi
}

install_base() {
  log "Installing base packages..."
  apt-get update -y >/dev/null
  apt-get install -y python3 python3-venv python3-pip ffmpeg curl git >/dev/null
}

setup_app() {
  mkdir -p "$YTD_DIR"
  cd "$YTD_DIR"

  if [[ ! -f dashboard_app.py ]]; then
    log "dashboard_app.py not found in $YTD_DIR"
    log "Clone your repo first, e.g.:"
    log "  git clone https://github.com/razifijazi/YT-DOWNLOADER-YTD.git $YTD_DIR"
    exit 1
  fi

  log "Setting up virtualenv..."
  python3 -m venv .venv
  ./.venv/bin/pip install -q -U pip flask

  log "Installing latest yt-dlp..."
  curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp -o /usr/local/bin/yt-dlp
  chmod a+rx /usr/local/bin/yt-dlp
}

setup_dashboard_service() {
  log "Creating systemd service: $SERVICE_NAME"
  cat >/etc/systemd/system/${SERVICE_NAME}.service <<UNIT
[Unit]
Description=YTD Dashboard
After=network.target

[Service]
Type=simple
WorkingDirectory=$YTD_DIR
ExecStart=$YTD_DIR/.venv/bin/python $YTD_DIR/dashboard_app.py
Restart=always
RestartSec=2
Environment=YTD_DASH_HOST=0.0.0.0
Environment=YTD_DASH_PORT=$DASH_PORT

[Install]
WantedBy=multi-user.target
UNIT

  systemctl daemon-reload
  systemctl enable --now "$SERVICE_NAME"
}

install_xray() {
  if [[ -z "$VMESS_URI" ]]; then
    log "VMESS_URI not provided. Skipping Xray setup."
    return
  fi

  log "Installing Xray..."
  curl -fsSL https://raw.githubusercontent.com/XTLS/Xray-install/main/install-release.sh -o /tmp/install-xray.sh
  bash /tmp/install-xray.sh install >/dev/null

  log "Writing VMess into vmess_store.json..."
  cat >"$YTD_DIR/vmess_store.json" <<JSON
{
  "vmess_uri": ${VMESS_URI@Q},
  "allow_insecure": ${ALLOW_INSECURE},
  "updated_at": "$(date '+%Y-%m-%d %H:%M:%S')"
}
JSON

  log "Applying VMess config via dashboard parser (fallback manual write if needed)..."
  # If dashboard route is not running yet, do a minimal manual parse with python
  python3 - <<PY
import base64, json, pathlib
vmess = ${VMESS_URI@Q}.strip()
allow_insecure = str(${ALLOW_INSECURE@Q}).lower() in ("1","true","yes","on")
assert vmess.startswith('vmess://'), 'Invalid VMESS_URI'
b64 = vmess[len('vmess://'):]
b64 += '=' * ((4 - len(b64) % 4) % 4)
conf = json.loads(base64.b64decode(b64).decode())
out = {
  "log": {"loglevel": "warning"},
  "inbounds": [{"tag":"socks-in","listen":"127.0.0.1","port":10808,"protocol":"socks","settings":{"udp":True}}],
  "outbounds": [{
    "tag":"proxy",
    "protocol":"vmess",
    "settings":{"vnext":[{"address":conf.get("add"),"port":int(conf.get("port")),"users":[{"id":conf.get("id"),"alterId":int(conf.get("aid",0) or 0),"security":"auto"}]}]},
    "streamSettings":{
      "network":conf.get("net","ws"),
      "security":"tls" if str(conf.get("tls","")) == "tls" else "none",
      "tlsSettings":{"serverName":conf.get("host") or conf.get("add"),"allowInsecure":allow_insecure},
      "wsSettings":{"path":conf.get("path") or "/","headers":{"Host":conf.get("host") or conf.get("add")}}
    }
  }]
}
path = pathlib.Path('/usr/local/etc/xray/config.json')
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(out, indent=2), encoding='utf-8')
print('xray config written')
PY

  systemctl enable --now xray
}

show_result() {
  IP=$(curl -4 -s https://api.ipify.org || true)
  echo
  echo "✅ Installed."
  echo "Dashboard: http://$IP:$DASH_PORT"
  echo "Service: systemctl status $SERVICE_NAME"
  if systemctl is-active xray >/dev/null 2>&1; then
    echo "Xray: active (socks5://127.0.0.1:10808)"
  fi
}

require_root
need_cmd bash
install_base
setup_app
setup_dashboard_service
install_xray
show_result
