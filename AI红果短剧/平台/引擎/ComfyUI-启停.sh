#!/usr/bin/env bash
# ComfyUI 启停脚本（宿主侧）
#
# 定位（Owner 2026-12-02 定）：
#   · ComfyUI 只做**平台层**：工作流编排 + API 节点走云
#   · 音视频渲染始终在 Phosphene 的 H3（本地 MLX）
#   · **不下载 H3 模型** —— ComfyUI 的模型目录保持空，
#     requirements.txt 只装 Python 包，不含任何权重下载逻辑
#     （权重要靠 ComfyUI Manager 手动拉，所以天然不会自动下 H3）
#
# 安装在外接盘：/Volumes/SSD-HFS/ComfyUI（165GB 可用，本机系统盘只剩 20GB）
#
# 用法：
#   bash 平台/引擎/ComfyUI-启停.sh 启动
#   bash 平台/引擎/ComfyUI-启停.sh 停止
#   bash 平台/引擎/ComfyUI-启停.sh 状态
#   bash 平台/引擎/ComfyUI-启停.sh 检查        # 前置条件全检（含"没有 H3 权重"）
set -uo pipefail

COMFY_HOME="${COMFY_HOME:-/Volumes/SSD-HFS/ComfyUI/ComfyUI}"
PY="$COMFY_HOME/.venv/bin/python"
PORT="${COMFY_PORT:-8188}"
FWD_PORT="${COMFY_FWD_PORT:-8189}"
FWD_PY="/Users/gordon/.hermes/cache/scratch/fwd.py"
LOG="/Users/gordon/.hermes/cache/scratch/comfyui.log"

cmd="${1:-状态}"

case "$cmd" in
  启动|start)
    if [ ! -x "$PY" ]; then
      echo "缺 $PY —— 先装依赖："
      echo "  cd $COMFY_HOME && /opt/homebrew/anaconda3/bin/python -m venv .venv"
      echo "  .venv/bin/pip install -r requirements.txt"
      exit 1
    fi
    # 确认没有本地 H3 权重（Owner 要求）
    heavy=$(find "$COMFY_HOME/models" -type f -size +100M 2>/dev/null | head -5)
    if [ -n "$heavy" ]; then
      echo "⚠ 发现本地大权重，先确认是不是 H3："
      echo "$heavy"
    fi
    # ComfyUI 只监听 127.0.0.1（安全），容器通过转发器访问
    cd "$COMFY_HOME" || exit 1
    nohup "$PY" main.py --listen 127.0.0.1 --port "$PORT" \
      --disable-auto-launch --disable-metadata > "$LOG" 2>&1 &
    echo "ComfyUI 启动中（127.0.0.1:$PORT），日志 $LOG"
    for i in $(seq 1 40); do
      if curl -s -m 3 -o /dev/null "http://127.0.0.1:$PORT/system_stats"; then
        echo "✓ ComfyUI 已就绪"
        break
      fi
      sleep 2
    done
    # 转发器：让容器能访问（重写 Host 头，否则 403）
    if [ -f "$FWD_PY" ]; then
      if lsof -nP -iTCP:$FWD_PORT -sTCP:LISTEN >/dev/null 2>&1; then
        echo "转发器 $FWD_PORT 已在跑"
      else
        nohup /opt/homebrew/bin/python3 "$FWD_PY" "$FWD_PORT" "$PORT" \
          > /Users/gordon/.hermes/cache/scratch/fwd_comfy.log 2>&1 &
        sleep 1
        echo "✓ 转发器起：127.0.0.1:$FWD_PORT → 127.0.0.1:$PORT（容器用这个）"
      fi
    else
      echo "⚠ 没有转发器 $FWD_PY —— 容器访问不到 ComfyUI"
    fi
    ;;

  停止|stop)
    pkill -f "main.py --listen 127.0.0.1 --port $PORT" 2>/dev/null && echo "ComfyUI 已停"
    pkill -f "fwd.py $FWD_PORT $PORT" 2>/dev/null && echo "转发器已停"
    ;;

  状态|status)
    printf "ComfyUI  : "
    curl -s -m 4 -o /dev/null -w "HTTP %{http_code}\n" "http://127.0.0.1:$PORT/system_stats" || echo "未响应"
    printf "转发器  : "
    curl -s -m 4 -o /dev/null -w "HTTP %{http_code}\n" "http://127.0.0.1:$FWD_PORT/system_stats" || echo "未响应"
    printf "端口占用: "
    lsof -nP -iTCP:$PORT -sTCP:LISTEN 2>/dev/null | tail -1 || echo "无"
    ;;

  检查)
    exec /opt/homebrew/bin/python3 "$(dirname "$0")/ComfyUI-接入.py" 检查
    ;;

  *)
    echo "用法: $0 {启动|停止|状态|检查}"
    exit 1
    ;;
esac
