#!/bin/sh
set -eu

if [ "$(id -u)" -ne 0 ]; then
  printf 'Run this script as root.\n' >&2
  exit 1
fi
source_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
app_dir=/opt/zhihu-answer-revisit
test -f "$source_dir/backend/main.py"

if ! id zhihu-revisit >/dev/null 2>&1; then
  useradd --system --home-dir /var/lib/zhihu-revisit --shell /usr/sbin/nologin zhihu-revisit
fi
install -d -m 0755 "$app_dir/backend"
install -d -m 0700 /etc/zhihu-revisit
install -d -o zhihu-revisit -g zhihu-revisit -m 0700 /var/lib/zhihu-revisit
if [ "$source_dir" != "$app_dir" ]; then
  install -m 0644 "$source_dir"/backend/*.py "$app_dir/backend/"
  install -m 0644 "$source_dir/backend/requirements.txt" "$app_dir/backend/requirements.txt"
fi
if [ ! -f /etc/zhihu-revisit/server.env ]; then
  install -m 0600 "$source_dir/deploy/server.env.example" /etc/zhihu-revisit/server.env
fi
python3 -m venv "$app_dir/.venv"
"$app_dir/.venv/bin/python" -m pip install --disable-pip-version-check -r "$app_dir/backend/requirements.txt"
install -m 0644 "$source_dir/deploy/zhihu-revisit.service" /etc/systemd/system/zhihu-revisit.service
systemctl daemon-reload
systemctl enable zhihu-revisit.service
systemctl restart zhihu-revisit.service
printf 'Installed. Configure /etc/zhihu-revisit/server.env, then restart zhihu-revisit.\n'
