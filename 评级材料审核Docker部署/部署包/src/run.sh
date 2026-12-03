#!/usr/bin/env sh
# 启动本地 Web 服务（macOS / Linux）
set -eu
cd "$(dirname "$0")"
exec python app.py
