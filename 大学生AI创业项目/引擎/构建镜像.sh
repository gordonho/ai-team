#!/bin/sh
# 本机 Docker Hub 不可达时，先从可用镜像源拉基础镜像再本地构建。
# 已有本地 python:3.12-slim 时可直接跳到 docker build。
set -e
MIRROR="${MIRROR:-docker.1ms.run}"
if ! docker image inspect python:3.12-slim >/dev/null 2>&1; then
  echo "→ 从 $MIRROR 拉取 python:3.12-slim"
  for i in 1 2 3 4 5; do
    docker pull "$MIRROR/library/python:3.12-slim" && break
    echo "  第 $i 次失败，重试…"; sleep 5
  done
  docker tag "$MIRROR/library/python:3.12-slim" python:3.12-slim
fi
cd "$(dirname "$0")"
docker build -t tripcheck:latest .
echo "→ 完成。启动："
echo "  docker run -d --name tripcheck -p 8000:8000 --read-only \\"
echo "    --tmpfs /tmp:size=64m --security-opt no-new-privileges \\"
echo "    -e DJANGO_SECRET_KEY=\$(python3 -c 'import secrets;print(secrets.token_urlsafe(50))') \\"
echo "    tripcheck:latest"
