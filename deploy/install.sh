#!/usr/bin/env bash
# Usage: sudo DOMAIN=mail.example.com MAILBOX=you@example.com IMAP_HOST=imap.example.com \
#          bash install.sh {preflight|install|go-live|uninstall}
# IMAP_PORT is optional (993). An existing /etc/mail-mcp/config.toml is kept as it is.
# Adds: user mailmcp, /opt/mail-mcp, /etc/mail-mcp, /var/lib/mail-mcp, one systemd unit, one nginx site.
# Never edits existing sites or services.
set -Eeuo pipefail

DOMAIN=${DOMAIN:-}
MAILBOX=${MAILBOX:-}
IMAP_HOST=${IMAP_HOST:-}
IMAP_PORT=${IMAP_PORT:-993}                            # must be encrypted from the start (TLS)
SERVER_IP=${SERVER_IP:-}                               # optional: checked against the DNS record
PIP_INDEX=${PIP_INDEX:-https://pypi.org/simple/}       # packages are hash-locked, so a mirror is fine
HERE=$(cd "$(dirname "$0")" && pwd)
SITE=/etc/nginx/sites-available/mail-mcp.conf
LINK=/etc/nginx/sites-enabled/mail-mcp.conf
# Stop apt from restarting other services on this machine.
export NEEDRESTART_SUSPEND=1 DEBIAN_FRONTEND=noninteractive

say() { printf '\n== %s\n' "$*"; }
trap 'echo "STOPPED: line $LINENO failed: $BASH_COMMAND" >&2' ERR
die() { printf '\nSTOPPED: %s\n' "$*" >&2; exit 1; }
render() { sed -e "s/@DOMAIN@/$DOMAIN/g" -e "s/@MAILBOX@/$MAILBOX/g" -e "s/@IMAP_HOST@/$IMAP_HOST/g" \
  -e "s/@IMAP_PORT@/$IMAP_PORT/g" "$HERE/$1"; }
as_app() { (cd / && runuser -u mailmcp -- /opt/mail-mcp/venv/bin/mail-mcp "$@"); }
address() { getent ahostsv4 "$1" | awk 'NR==1{print $1}'; }

preflight() {
  say "Preflight (changes nothing)"
  [[ $EUID -eq 0 ]] || die "run with sudo"
  local pattern='^[A-Za-z0-9.-]+$'
  [[ $DOMAIN =~ $pattern && $IMAP_HOST =~ $pattern && $MAILBOX =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$ ]] ||
    die "set DOMAIN, MAILBOX and IMAP_HOST"
  [[ $IMAP_PORT =~ ^[1-9][0-9]{0,4}$ && $IMAP_PORT -le 65535 ]] || die "IMAP_PORT must be a port number"
  # shellcheck disable=SC1091
  (. /etc/os-release && echo "os: $PRETTY_NAME") && echo "python: $(python3 --version)"
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || die "Python 3.12 or newer is required"
  echo "memory available: $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo) MB"
  echo "disk free: $(df -h --output=avail / | tail -1 | tr -d ' ')"
  nginx -t 2>/dev/null || die "the current nginx config has an error; fix it before adding a site"
  echo "nginx: config ok"
  if [[ -n $(ss -ltnH 'sport = :18890') ]] && ! systemctl is-active --quiet mail-mcp; then die "port 18890 is in use"; fi
  timeout 8 bash -c "</dev/tcp/$IMAP_HOST/$IMAP_PORT" 2>/dev/null || die "cannot reach $IMAP_HOST:$IMAP_PORT"
  echo "mail server: reachable"
  curl -fsS -m 10 -o /dev/null "${PIP_INDEX}pip/" || die "cannot reach $PIP_INDEX; set PIP_INDEX to a mirror"
  echo "package index: reachable"
  curl -fsS -m 15 -o /dev/null https://acme-v02.api.letsencrypt.org/directory || die "cannot reach Let's Encrypt"
  echo "certificate service: reachable"
  local have
  have=$(address "$DOMAIN" || true)
  [[ -n $have ]] || die "no DNS record for $DOMAIN; add an A record to this server, wait a few minutes, run again"
  [[ -z $SERVER_IP || $have == "$SERVER_IP" ]] || die "$DOMAIN points to $have, expected $SERVER_IP"
  echo "dns: $DOMAIN -> $have"
}

activate_site() { # activate_site <template>; restores the previous file if nginx rejects the new one
  local previous=""
  [[ -f $SITE ]] && previous=$(mktemp) && cp -p "$SITE" "$previous"
  render "$1" > "$SITE"; ln -sfn "$SITE" "$LINK"
  if ! nginx -t; then
    if [[ -n $previous ]]; then cp -p "$previous" "$SITE"; else rm -f "$SITE" "$LINK"; fi
    die "nginx rejected the new site; it was undone and nginx was not reloaded"
  fi
  systemctl reload nginx
  sleep 2 # the reload is asynchronous; old workers may still answer
}

install_all() {
  preflight
  say "Packages"
  local missing=()
  for p in python3-venv certbot; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
  if ((${#missing[@]})); then apt-get update -q; apt-get install -y -q --no-install-recommends "${missing[@]}"; fi

  say "Application"
  id mailmcp >/dev/null 2>&1 || useradd --system --home-dir /var/lib/mail-mcp --shell /usr/sbin/nologin mailmcp
  install -d -m 755 /opt/mail-mcp /etc/mail-mcp
  install -d -m 700 -o mailmcp -g mailmcp /var/lib/mail-mcp
  [[ -x /opt/mail-mcp/venv/bin/python ]] || python3 -m venv /opt/mail-mcp/venv
  local pip=(/opt/mail-mcp/venv/bin/python -m pip --disable-pip-version-check install -q)
  "${pip[@]}" -i "$PIP_INDEX" --require-hashes --only-binary :all: -r "$HERE/requirements.lock"
  local wheel # the newest, in case an older package was unpacked in the same folder
  wheel=$(printf '%s\n' "$HERE"/imap_mcp_gateway-*.whl | sort -V | tail -1)
  "${pip[@]}" --no-deps --no-index --force-reinstall "$wheel"
  if [[ ! -f /etc/mail-mcp/config.toml ]]; then
    render config.toml > /etc/mail-mcp/config.toml
    chown root:mailmcp /etc/mail-mcp/config.toml; chmod 640 /etc/mail-mcp/config.toml
  fi
  printf '#!/bin/sh\ncd / && exec runuser -u mailmcp -- /opt/mail-mcp/venv/bin/mail-mcp "$@"\n' > /usr/local/sbin/mail-mcp-admin
  chmod 755 /usr/local/sbin/mail-mcp-admin

  if [[ ! -f /var/lib/mail-mcp/credentials.json ]]; then
    say "Your login for the authorization page"
    as_app init
    echo; read -rp "Press Enter once the key is in your authenticator app. " _ || true
  fi

  say "Service"
  install -m 644 "$HERE/mail-mcp.service" /etc/systemd/system/mail-mcp.service
  systemctl daemon-reload
  systemctl enable -q mail-mcp
  systemctl restart mail-mcp
  for _ in $(seq 30); do curl -fsS -m 2 -o /dev/null -H "Host: $DOMAIN" http://127.0.0.1:18890/.well-known/oauth-authorization-server 2>/dev/null && break; sleep 0.5; done
  systemctl is-active --quiet mail-mcp || die "the service did not start; see: journalctl -u mail-mcp -n 50"

  if [[ ! -f /etc/letsencrypt/live/$DOMAIN/fullchain.pem ]]; then
    say "Certificate"
    install -d -m 755 /var/www/mail-mcp-acme
    activate_site nginx-http.conf
    certbot certonly --webroot -w /var/www/mail-mcp-acme -d "$DOMAIN" --non-interactive --agree-tos \
      --register-unsafely-without-email --deploy-hook "systemctl reload nginx"
  fi

  say "Public site"
  activate_site nginx-https.conf
  local code
  code=$(curl -sS -m 10 -o /dev/null -w '%{http_code}' --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/mcp" -X POST || true)
  [[ $code == 401 ]] || die "expected 401 from https://$DOMAIN/mcp without a login, got $code"
  echo "https://$DOMAIN/mcp answers and refuses anonymous access"
  if grep -q '^engine = "fake"$' /etc/mail-mcp/config.toml; then
    say "Done. It serves INVENTED mail until you run: sudo bash install.sh go-live"
  else
    say "Done. It serves the real mailbox. To test it: sudo mail-mcp-admin check"
  fi
}

go_live() {
  [[ $EUID -eq 0 ]] || die "run with sudo"
  say "Mailbox"
  as_app setup-mailbox
  as_app check || die "fix the problem above, then run go-live again; still serving invented mail"
  sed -i 's/^engine = "fake"$/engine = "imap"/' /etc/mail-mcp/config.toml
  systemctl restart mail-mcp
  sleep 2; systemctl is-active --quiet mail-mcp || die "the service did not start; see: journalctl -u mail-mcp -n 50"
  say "Now serving the real mailbox. To limit the folders, set readable_folders in /etc/mail-mcp/config.toml"
}

uninstall() {
  [[ $EUID -eq 0 ]] || die "run with sudo"
  systemctl disable --now mail-mcp 2>/dev/null || true
  rm -f "$LINK" "$SITE" /etc/systemd/system/mail-mcp.service /usr/local/sbin/mail-mcp-admin
  systemctl daemon-reload
  nginx -t && systemctl reload nginx
  rm -rf /opt/mail-mcp
  echo "Removed. Kept /etc/mail-mcp, /var/lib/mail-mcp (stored mail password) and the certificate."
  echo "To erase the password too: sudo rm -rf /var/lib/mail-mcp. Also revoke it at your mail provider."
}

case ${1:-} in
  preflight) preflight ;;
  install) install_all ;;
  go-live) go_live ;;
  uninstall) uninstall ;;
  *) sed -n 2,6p "$0"; exit 2 ;;
esac
