#!/bin/sh
# 容器入口：先用 root 修好卷的属主，再降权跑应用。
#
# 为什么要这一步：命名卷第一次挂上时属主是 root，而 gunicorn 以 appuser(10001)
# 跑，SQLite 打不开文件就会 "unable to open database file"。Dockerfile 里
# chown 只能改镜像层，改不了运行时新挂的卷。
set -e

if [ "$(id -u)" = "0" ]; then
  mkdir -p /data/留存 /data/db
  chown -R appuser:appuser /data/留存 /data/db
  exec gosu appuser "$0" "$@"
fi

# 到这里已经是 appuser
python manage.py migrate --noinput
exec gunicorn config.wsgi:application \
  --no-control-socket \
  --bind 0.0.0.0:8000 \
  --workers 2 \
  --threads 4 \
  --timeout 60 \
  --access-logfile - \
  --error-logfile -
