#!/usr/bin/env bash
set -euo pipefail
umask 077
app_root="$HOME/selfview"
release_name="$1"
archive_path="$2"
previous_release=$(readlink -f "$app_root/current" 2>/dev/null || true)
partner_root="$app_root/spaces/partner"
partner_existed=0
if systemctl --user is-active --quiet selfview-partner.service; then partner_existed=1; fi
deploy_committed=0
nginx_changed=0
rollback() {
  code=$?
  if [ "$code" -ne 0 ] && [ "$deploy_committed" -eq 0 ] && [ -n "$previous_release" ] && [ -d "$previous_release" ]; then
    echo 'Release checks failed; restoring previous Self View release.' >&2
    ln -sfn "$previous_release" "$app_root/current"
    cp "$previous_release/tools/selfview.service" "$HOME/.config/systemd/user/selfview.service"
    if [ "$partner_existed" -eq 1 ] && [ -f "$previous_release/tools/selfview-partner.service" ]; then
      cp "$previous_release/tools/selfview-partner.service" "$HOME/.config/systemd/user/selfview-partner.service"
    else
      systemctl --user disable --now selfview-partner.service selfview-partner-backup.timer >/dev/null 2>&1 || true
    fi
    if [ "$nginx_changed" -eq 1 ] && [ -f "$app_root/releases/$release_name/.previous-nginx" ]; then
      sudo -n cp "$app_root/releases/$release_name/.previous-nginx" /etc/nginx/sites-available/selfview
      sudo -n nginx -t && sudo -n systemctl reload nginx
    fi
    systemctl --user daemon-reload
    systemctl --user restart selfview.service
    if [ "$partner_existed" -eq 1 ]; then systemctl --user restart selfview-partner.service; fi
  fi
  exit "$code"
}
trap rollback EXIT
mkdir -p "$app_root/releases/$release_name" "$app_root/data" "$app_root/secrets" "$HOME/.config/systemd/user"
chmod 700 "$app_root/data" "$app_root/secrets"
mkdir -p "$partner_root/data" "$partner_root/secrets"
chmod 700 "$app_root/spaces" "$partner_root" "$partner_root/data" "$partner_root/secrets"
tar -xzf "$archive_path" -C "$app_root/releases/$release_name"
if ! "$app_root/.venv/bin/python" -m pip --version >/dev/null 2>&1; then
  if [ -d "$app_root/.venv" ]; then mv "$app_root/.venv" "$app_root/.venv-incomplete-$release_name"; fi
  python_runtime=python3
  if [ -x "$HOME/.local/share/uv/python/cpython-3.11.15-linux-x86_64-gnu/bin/python3.11" ]; then
    python_runtime="$HOME/.local/share/uv/python/cpython-3.11.15-linux-x86_64-gnu/bin/python3.11"
  fi
  "$python_runtime" -m venv "$app_root/.venv"
fi
"$app_root/.venv/bin/python" -m pip install --disable-pip-version-check --index-url https://pypi.org/simple --retries 2 --timeout 30 -q -r "$app_root/releases/$release_name/requirements.lock"
if [ ! -f "$app_root/secrets/owner-password.txt" ]; then
  (cd "$app_root/releases/$release_name" && SELFVIEW_DB="$app_root/data/selfview.db" "$app_root/.venv/bin/python" -m server.manage init --output "$app_root/secrets/owner-password.txt")
fi
# Preserve a verified recovery point before any new code or migration starts.
if [ -f "$app_root/data/selfview.db" ]; then
  "$app_root/.venv/bin/python" "$app_root/releases/$release_name/tools/backup.py" --source "$app_root/data/selfview.db" --directory "$app_root/backups" --keep 14
fi
if [ -f "$partner_root/data/selfview.db" ]; then
  "$app_root/.venv/bin/python" "$app_root/releases/$release_name/tools/backup.py" --source "$partner_root/data/selfview.db" --directory "$partner_root/backups" --keep 14
elif [ ! -f "$partner_root/secrets/initial-password.txt" ]; then
  (cd "$app_root/releases/$release_name" && SELFVIEW_DB="$partner_root/data/selfview.db" "$app_root/.venv/bin/python" -m server.manage init --require-change --output "$partner_root/secrets/initial-password.txt")
fi
if [ ! -f "$partner_root/data/selfview.db" ]; then echo 'Partner database initialization incomplete.' >&2; exit 1; fi
ln -sfn "$app_root/releases/$release_name" "$app_root/current"
cp "$app_root/current/tools/selfview.service" "$HOME/.config/systemd/user/selfview.service"
cp "$app_root/current/tools/selfview-partner.service" "$HOME/.config/systemd/user/selfview-partner.service"
systemctl --user daemon-reload
systemctl --user enable --now selfview.service
systemctl --user restart selfview.service
systemctl --user enable --now selfview-partner.service
systemctl --user restart selfview-partner.service
for attempt in $(seq 1 15); do if curl -fsS http://127.0.0.1:47865/healthz >/dev/null 2>&1; then break; fi; sleep 1; done
curl -fsS http://127.0.0.1:47865/healthz | PYTHONPATH="$app_root/current" "$app_root/.venv/bin/python" -c 'import json,sys; from server.space import VERSION; d=json.load(sys.stdin); assert d["version"]==VERSION and d["space_id"]=="owner"; print("Owner health verified")'
for attempt in $(seq 1 15); do if curl -fsS http://127.0.0.1:47866/healthz >/dev/null 2>&1; then break; fi; sleep 1; done
curl -fsS http://127.0.0.1:47866/healthz | PYTHONPATH="$app_root/current" "$app_root/.venv/bin/python" -c 'import json,sys; from server.space import VERSION; d=json.load(sys.stdin); assert d["version"]==VERSION and d["space_id"]=="partner"; print("Partner health verified")'
vhost=/etc/nginx/sites-available/selfview
if sudo -n test -f "$vhost" && ! sudo -n grep -q 'Managed by Self View' "$vhost"; then
  echo 'Existing unrelated Nginx configuration found; refusing to overwrite.' >&2; exit 1
fi
if sudo -n test -f "$vhost"; then
  sudo -n cat "$vhost" > "$app_root/releases/$release_name/.previous-nginx"
  chmod 600 "$app_root/releases/$release_name/.previous-nginx"
fi
nginx_changed=1
sudo -n mkdir -p /var/www/selfview-acme/.well-known/acme-challenge
if ! sudo -n test -f /etc/letsencrypt/live/selfview.tiantaishiju.top/fullchain.pem; then
  sudo -n tee "$vhost" >/dev/null <<'NGINX'
# Managed by Self View
server {
  listen 80;
  listen [::]:80;
  server_name selfview.tiantaishiju.top;
  location ^~ /.well-known/acme-challenge/ { root /var/www/selfview-acme; }
  location / { proxy_pass http://127.0.0.1:47865; proxy_set_header Host $host; }
}
NGINX
  sudo -n ln -sfn "$vhost" /etc/nginx/sites-enabled/selfview
  sudo -n nginx -t
  sudo -n systemctl reload nginx
  sudo -n certbot certonly --webroot -w /var/www/selfview-acme -d selfview.tiantaishiju.top --non-interactive --keep-until-expiring
fi
sudo -n tee "$vhost" >/dev/null <<'NGINX'
# Managed by Self View
server {
  listen 80;
  listen [::]:80;
  server_name selfview.tiantaishiju.top;
  location ^~ /.well-known/acme-challenge/ { root /var/www/selfview-acme; }
  location / { return 301 https://$host$request_uri; }
}
server {
  listen 443 ssl;
  listen [::]:443 ssl;
  server_name selfview.tiantaishiju.top;
  ssl_certificate /etc/letsencrypt/live/selfview.tiantaishiju.top/fullchain.pem;
  ssl_certificate_key /etc/letsencrypt/live/selfview.tiantaishiju.top/privkey.pem;
  ssl_protocols TLSv1.2 TLSv1.3;
  add_header Strict-Transport-Security 'max-age=15552000' always;
  client_max_body_size 2m;
  access_log off;
  location = /.well-known/oauth-protected-resource/s/partner/mcp {
    proxy_pass http://127.0.0.1:47866/.well-known/oauth-protected-resource;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto https;
  }
  location = /.well-known/oauth-authorization-server/s/partner {
    proxy_pass http://127.0.0.1:47866/.well-known/oauth-authorization-server;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto https;
  }
  location = /s/partner { return 308 /s/partner/; }
  location ^~ /s/partner/ {
    proxy_pass http://127.0.0.1:47866/;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header Connection '';
    proxy_buffering off;
    proxy_read_timeout 60s;
  }
  location = /mcp {
    proxy_pass http://127.0.0.1:47865;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header Connection '';
    proxy_buffering off;
    proxy_read_timeout 60s;
  }
  location / {
    proxy_pass http://127.0.0.1:47865;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto https;
    proxy_read_timeout 45s;
  }
}
NGINX
sudo -n nginx -t
sudo -n systemctl reload nginx
sudo -n mkdir -p /etc/letsencrypt/renewal-hooks/deploy
sudo -n tee /etc/letsencrypt/renewal-hooks/deploy/selfview-reload-nginx >/dev/null <<'RENEW'
#!/bin/sh
# Managed by Self View
if [ "$RENEWED_LINEAGE" = /etc/letsencrypt/live/selfview.tiantaishiju.top ]; then
  /usr/sbin/nginx -t && /usr/bin/systemctl reload nginx
fi
RENEW
sudo -n chmod 755 /etc/letsencrypt/renewal-hooks/deploy/selfview-reload-nginx
systemctl --user is-active selfview.service
systemctl --user show selfview.service -p MemoryCurrent -p CPUUsageNSec
cp "$app_root/current/tools/selfview-backup.service" "$app_root/current/tools/selfview-backup.timer" "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now selfview-backup.timer
systemctl --user start selfview-backup.service
cp "$app_root/current/tools/selfview-partner-backup.service" "$app_root/current/tools/selfview-partner-backup.timer" "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now selfview-partner-backup.timer
systemctl --user start selfview-partner-backup.service
deploy_committed=1
echo 'Self View deployment complete.'
