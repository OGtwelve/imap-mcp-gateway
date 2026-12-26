#!/usr/bin/env bash
# Runs inside Dockerfile.test with dist/mail-mcp mounted at /src. systemd and certbot are replaced by stubs.
set -euo pipefail
export DOMAIN=mail.test.example MAILBOX=owner@test.example IMAP_HOST=127.0.0.1 IMAP_PORT=1993
[[ -n ${PIP_INDEX:-} ]] && export PIP_INDEX
fails() { if "$@"; then echo "FAIL expected an error: $*"; exit 1; fi; }
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; exit 1; fi; }

cat > /usr/bin/systemctl <<'S'
#!/bin/bash
stop() { pkill -u mailmcp -f 'mail-mcp serve' || true; sleep 0.5; }
case "$*" in
  *"reload nginx") nginx -s reload ;;
  "restart mail-mcp") stop; (cd / && setsid runuser -u mailmcp -- /opt/mail-mcp/venv/bin/mail-mcp serve >>/var/log/app.log 2>&1 &) ;;
  *"is-active"*) pgrep -u mailmcp -f 'mail-mcp serve' >/dev/null ;;
  "disable --now mail-mcp") stop ;;
esac
S
cat > /usr/bin/certbot <<'S'
#!/bin/bash
set -e
echo proof > /var/www/mail-mcp-acme/.p; mkdir -p /var/www/mail-mcp-acme/.well-known/acme-challenge
echo proof > /var/www/mail-mcp-acme/.well-known/acme-challenge/t
[[ $(curl -fsS "http://$DOMAIN/.well-known/acme-challenge/t") == proof ]]
d=/etc/letsencrypt/live/$DOMAIN; mkdir -p "$d"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=$DOMAIN" -addext "subjectAltName=DNS:$DOMAIN" \
  -keyout "$d/privkey.pem" -out "$d/fullchain.pem" 2>/dev/null
cp "$d/fullchain.pem" /usr/local/share/ca-certificates/test.crt; update-ca-certificates >/dev/null 2>&1
S
chmod 755 /usr/bin/systemctl /usr/bin/certbot
# Pretend the certbot package is installed.
printf '\nPackage: certbot\nStatus: install ok installed\nVersion: 1\nArchitecture: all\nMaintainer: t\nDescription: t\n' >> /var/lib/dpkg/status
(cd / && setsid python3 -m http.server 1993 --bind 127.0.0.1 >/dev/null 2>&1 &)

echo 'server { listen 80 default_server; server_name old.example; location / { return 200 "old-site"; } }' > /etc/nginx/sites-available/default
nginx; before=$(sha256sum /etc/nginx/sites-available/default /etc/nginx/nginx.conf)
old() { [[ $(curl -s -H 'Host: old.example' http://127.0.0.1/) == old-site ]]; }

fails env -u DOMAIN bash /src/install.sh preflight >/tmp/o 2>&1
check "missing settings are refused" "grep -q 'set DOMAIN' /tmp/o"
fails env IMAP_PORT=70000 bash /src/install.sh preflight >/tmp/o 2>&1
check "a wrong port is refused" "grep -q 'must be a port number' /tmp/o"
fails env -u IMAP_PORT bash /src/install.sh preflight >/tmp/o 2>&1
check "the port is 993 unless set" "grep -q 'cannot reach 127.0.0.1:993' /tmp/o"
echo 'broken {' > /etc/nginx/sites-enabled/zz.conf
fails bash /src/install.sh install >/tmp/o 2>&1
check "a broken nginx stops the install" "grep -q 'has an error' /tmp/o && [[ ! -d /opt/mail-mcp ]]"
rm /etc/nginx/sites-enabled/zz.conf

printf 'a long test password\na long test password\n\n' | setsid -w bash /src/install.sh install > /tmp/install.log 2>&1 || { tail -20 /tmp/install.log; tail /var/log/app.log; exit 1; }
check "install finishes" "grep -q 'refuses anonymous access' /tmp/install.log"
check "metadata is public" "curl -fsS https://$DOMAIN/.well-known/oauth-authorization-server | grep -q '\"S256\"'"
check "resource matches" "curl -fsS https://$DOMAIN/.well-known/oauth-protected-resource/mcp | grep -q 'https://$DOMAIN/mcp'"
check "other paths are closed" "[[ \$(curl -s -o /dev/null -w '%{http_code}' https://$DOMAIN/register) == 404 ]]"
check "app listens on loopback only" "ss -ltnH 'sport = :18890' | grep -q '127.0.0.1:18890'"
check "state is private" "[[ \$(stat -c %a /var/lib/mail-mcp /var/lib/mail-mcp/credentials.json | tr '\n' ' ') == '700 600 ' ]]"
check "config is root-owned" "[[ \$(stat -c '%U %a' /etc/mail-mcp/config.toml) == 'root 640' ]]"
check "config has the mail server and port" "grep -q '^imap_port = 1993$' /etc/mail-mcp/config.toml && ! grep -q '@[A-Z_]*@' /etc/mail-mcp/config.toml"
check "existing site still works" old
saved=$(sha256sum /var/lib/mail-mcp/credentials.json)
bash /src/install.sh install </dev/null > /tmp/again.log 2>&1 || { tail -20 /tmp/again.log; exit 1; }
check "a second install keeps the login" "[[ \"\$(sha256sum /var/lib/mail-mcp/credentials.json)\" == '$saved' ]]"

# An upgrade of a live server keeps the mailbox settings and the paired connection.
sed -i 's/^engine = "fake"$/engine = "imap"/' /etc/mail-mcp/config.toml
db() { python3 -c "import sqlite3,sys; c=sqlite3.connect('/var/lib/mail-mcp/auth.sqlite3'); print(c.execute(sys.argv[1]).fetchall()); c.commit()" "$1"; }
db "INSERT INTO paired VALUES (1, 'kept-client')" >/dev/null
install -d -m 700 -o mailmcp -g mailmcp /var/lib/mail-mcp/engine
install -m 600 -o mailmcp -g mailmcp /tmp/again.log /var/lib/mail-mcp/engine/engine.sqlite3
state() { sha256sum /etc/mail-mcp/config.toml /var/lib/mail-mcp/credentials.json /var/lib/mail-mcp/engine/*; stat -c '%U %a %n' /var/lib/mail-mcp/engine/*; }
live=$(state)
bash /src/install.sh install </dev/null > /tmp/upgrade.log 2>&1 || { tail -20 /tmp/upgrade.log; exit 1; }
check "an upgrade keeps the mailbox settings" "[[ \"\$(state)\" == '$live' ]] && grep -q 'serves the real mailbox' /tmp/upgrade.log"
check "an upgrade keeps the paired connection" "db 'SELECT client FROM paired' | grep -q kept-client"
sed -i 's/^engine = "imap"$/engine = "fake"/' /etc/mail-mcp/config.toml

echo wrong > /tmp/wrong
fails setsid -w bash /src/install.sh go-live < /tmp/wrong > /tmp/live.log 2>&1
check "a failed mailbox login keeps fake mail" "grep -q 'login failed' /tmp/live.log && grep -q '^engine = \"fake\"' /etc/mail-mcp/config.toml"
bash /src/install.sh uninstall >/dev/null 2>&1
check "uninstall removes the site" "[[ ! -e /etc/nginx/sites-enabled/mail-mcp.conf && ! -e /opt/mail-mcp ]]"
check "existing site still works afterwards" old
check "other nginx files are unchanged" "[[ \"\$(sha256sum /etc/nginx/sites-available/default /etc/nginx/nginx.conf)\" == '$before' ]]"
echo INSTALL TEST OK
