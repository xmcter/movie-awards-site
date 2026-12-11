#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOST="${DEPLOY_HOST:-8.134.173.91}"
USER="${DEPLOY_USER:-root}"
KEY="${DEPLOY_KEY:-$HOME/.ssh/aliyun_movieupdate}"
REMOTE_DIR="${REMOTE_DIR:-/var/www/movie-awards-site}"
SSH_OPTS=(-i "$KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new)
STAMP="$(TZ=Asia/Shanghai date +%Y%m%d%H%M%S)"
STAGE="${REMOTE_DIR}.next-${STAMP}"
BAK="${REMOTE_DIR}.bak-${STAMP}"

cd "$ROOT"
npm run build

# 首页延后加载的时间线其余事件，必须随静态资源发布。
test -f "$ROOT/out/data/timeline-rest-zh.json"
test -f "$ROOT/out/data/timeline-rest-en.json"

# Static export writes the /en home page as out/en.html (not out/en/index.html),
# so /en/ (trailing slash) 403s on nginx. Copy it so both /en and /en/ serve.
if [[ -f "$ROOT/out/en.html" ]]; then
  cp "$ROOT/out/en.html" "$ROOT/out/en/index.html"
fi

ssh "${SSH_OPTS[@]}" "${USER}@${HOST}" "mkdir -p '${STAGE}'"
# Prefer rsync when available; otherwise tar-over-ssh (box often lacks rsync).
if command -v rsync >/dev/null 2>&1; then
  rsync -az --delete -e "ssh -i ${KEY} -o BatchMode=yes -o StrictHostKeyChecking=accept-new" \
    "$ROOT/out/" "${USER}@${HOST}:${STAGE}/"
else
  tar -C "$ROOT/out" -czf - . | ssh "${SSH_OPTS[@]}" "${USER}@${HOST}" "tar -xzf - -C '${STAGE}'"
fi

ssh "${SSH_OPTS[@]}" "${USER}@${HOST}" \
  "REMOTE_DIR='${REMOTE_DIR}' STAGE='${STAGE}' BAK='${BAK}' bash -s" << 'REMOTE'
set -euo pipefail
if [[ -d "$REMOTE_DIR" ]]; then
  cp -a "$REMOTE_DIR" "$BAK"
fi
rm -rf "$REMOTE_DIR"
mv "$STAGE" "$REMOTE_DIR"
# hatch 默认 umask 007 会让构建产物成 660/640，rsync -a 原样同步后 nginx 读不到、现网 403（2026-11-08 海报全空即因此）；每次部署后统一放开读权限。
chmod -R a+rX "$REMOTE_DIR"
ls -1dt ${REMOTE_DIR}.bak-* 2>/dev/null | tail -n +4 | xargs -r rm -rf || true
CONF=/etc/nginx/sites-available/news.readcine.com
if [[ ! -f "$CONF" ]]; then
  cat > "$CONF" << 'NGINX'
server {
    listen 80;
    listen [::]:80;
    server_name news.readcine.com;

    root /var/www/movie-awards-site;
    index index.html;

    location / {
        # Next.js static export emits path.html (no trailingSlash):
        # /film/id/ -> /film/id, unknown paths -> site 404 page (not nginx default).
        # 尾斜杠直接 301 到 https（不要先落到 http:// 再跳一次）。
        rewrite ^/(.+)/$ https://$host/$1 permanent;
        try_files $uri $uri.html $uri/ =404;
        add_header Cache-Control "public, max-age=300";
    }

    error_page 404 /404.html;

    location /_next/static/ {
        add_header Cache-Control "public, max-age=31536000, immutable";
        try_files $uri =404;
    }
}
NGINX
  ln -sfn "$CONF" /etc/nginx/sites-enabled/news.readcine.com
fi
nginx -t && systemctl reload nginx
echo "Deployed; backup=$BAK"
REMOTE


# 内容更新邮件：2026-11-11 起默认关闭（资讯/资源都不发）。emit 脚本保留。
# 仅当 ECS 去掉 DISABLE_EMAIL 且显式 CONTENT_NOTIFY_DISABLE_EMAIL=0 时才调用发信。
ssh "${SSH_OPTS[@]}" "${USER}@${HOST}" 'bash -s' <<'NOTIFY'
set -euo pipefail
if [[ -x /opt/readcine-content-notify/notify.py && ! -f /opt/readcine-content-notify/DISABLE_EMAIL && "${CONTENT_NOTIFY_DISABLE_EMAIL:-1}" == "0" ]]; then
  python3 /opt/readcine-content-notify/hooks/news_emit_new.py \
    | python3 /opt/readcine-content-notify/notify.py --site news || true
else
  echo "content-notify email disabled, skip"
fi
NOTIFY

# 2026-11-14 Web Push：新影片先登记待推（等 25 分钟，期间若电影资源站已有同一部就不推）；
# 已在电影资源站的片直接跳过。幂等，失败不影响部署。到期的待推由 movie 采集 ticker 放出。
ssh "${SSH_OPTS[@]}" "${USER}@${HOST}" 'if [ -x /usr/local/bin/readcine-push-check ]; then timeout 120 /usr/local/bin/readcine-push-check news || echo "web-push news failed (non-fatal)"; fi' || true

echo "Deployed to ${USER}@${HOST}:${REMOTE_DIR}"
