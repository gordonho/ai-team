#!/usr/bin/env bash
# 镜 1 五条 a2v 提交脚本 —— 写好待放行，默认不执行
#
# 参数口径：Owner 2026-11-30 21:08 固定 / 21:15 R2 翻案后修正
#   mode=a2v engine=ltx image=按 §4（见 case）width=576 height=1024
#   quality=standard enhance=false upscale=fit_720p seed=1742511426
#   a2v_scene_sound=off  —— 不带 frames（引擎按 5s 窗口固定）
#   audio_conditioning_scale=1.5 —— 21:15 新增（默认 1.0，治嘴动浅）
#   prompt 加明确说话动作描述 —— 21:15 新增
#   ⚠️ R2 判不合格：嘴动比 1.03、嘴滞后 5 帧；r 降为参考值，主判据改嘴动比门槛 1.4
#
# 用法：
#   bash 03-分镜/跑a2v-镜1.sh            # 只打印计划，不提交（dry-run，默认）
#   bash 03-分镜/跑a2v-镜1.sh 1          # 放行后：提交句 1（一条一条来）
#   bash 03-分镜/跑a2v-镜1.sh 2          # 句 2
#   bash 03-分镜/跑a2v-镜1.sh 3          # 句 3
#   bash 03-分镜/跑a2v-镜1.sh 4a         # 句 4a
#   bash 03-分镜/跑a2v-镜1.sh 4b         # 句 4b
#
# 纪律：一次只提交一条；渲完先报成片路径 + 核口型，再放行下一条。
# 提交前先查 /status，running=true 或 queue 非空就停，不抢 GPU。
set -uo pipefail

API=http://127.0.0.1:8930
PY=/opt/homebrew/bin/python3
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AUDIO_DIR="$ROOT/04-音频/EP01"
STILL="$ROOT/03-分镜/stills/out/STILL-01_v1.png"
STILL_4A="$ROOT/03-分镜/stills/out/STILL-04A_v1.png"   # 剪辑稿 §4：句4a
STILL_3="$ROOT/03-分镜/stills/out/STILL-03_v1.png"    # 剪辑稿 §4：句4b（Owner 点名 v1；定稿台账 03 正式版是 v2，出片前再确认）

# 镜1 卧室镜前画面 prompt —— 沿用 j-1a22c8572e4-027（STILL-01，口型 r=0.913 已过）
PROMPT='Live-action, vertical 9:16, a dim bedroom at night, 23:40. Low warm yellow side light from the left rear, a table lamp filling her right cheek, a soft haze on the mirror glass, the rest of the room in darkness. A young Chinese woman in her late twenties, medium shot, standing three-quarters to camera in front of a full-length mirror: long straight black centre-parted hair past the shoulders, no fringe, a beige blazer over a crisp white shirt buttoned to the second button, the collar standing flat and unwrinkled, cool muted dusty-rose lips, shoulders relaxed and uneven, one lower than the other. She faces the mirror and speaks, her mouth opening and closing clearly and visibly with every word, lips articulating each syllable with pronounced movement, jaw moving as she talks. She stays in place. Static camera, no camera movement.'

# WAV 映射：句1/2/3 是早期校准/试音命名，时长与剪辑稿 §9 核验记录吻合
WAV_1="$AUDIO_DIR/校准-我丈夫死了四天-13字.wav"          # 2.960s 我丈夫死了四天，警察说是意外。
WAV_2="$AUDIO_DIR/试音-林晚-serena-定制指令-12字.wav"    # 2.000s 可我去公司问一句都不行。
WAV_3="$AUDIO_DIR/校准-所以你来-4字.wav"                 # 1.840s 所以，你来。
WAV_4A="$AUDIO_DIR/speech_20261130_171335_实测-镜1句4a.wav"  # 2.880s 从今天起，你替我去上班。
WAV_4B="$AUDIO_DIR/speech_20261130_171343_实测-镜1句4b.wav"  # 1.860s 我去查他是怎么死的。
# 注意：speech_20261130_171358_实测-镜3句4.wav (0.96s) 是镜3句4，禁止用在这里。

# 首帧按剪辑稿 §4（Owner 21:14 定，21:15 未撤销）：
#   句1/2/3→STILL-01_v1.png、句4a→STILL-04A_v1.png、句4b→STILL-03_v1.png。
# 口型验证阶段「五条统一 STILL-01」只适用于验证，正片按分镜各配各的。

KEY="${1:-}"

case "$KEY" in
  1)  WAV="$WAV_1";  IMG="$STILL"; LABEL='镜1句1 STILL-01' ;;
  2)  WAV="$WAV_2";  IMG="$STILL"; LABEL='镜1句2 STILL-01' ;;
  3)  WAV="$WAV_3";  IMG="$STILL"; LABEL='镜1句3 STILL-01' ;;
  4a) WAV="$WAV_4A"; IMG="$STILL_4A"; LABEL='镜1句4a STILL-04A' ;;  # 剪辑稿 §4: STILL-04A_v1
  4b) WAV="$WAV_4B"; IMG="$STILL_3";  LABEL='镜1句4b STILL-03' ;;   # 剪辑稿 §4: STILL-03_v1
  *)
    echo "=== 镜1 五条 a2v 计划（dry-run，未提交）==="
    for line in \
      "1   2.960s  $WAV_1  <- STILL-01" \
      "2   2.000s  $WAV_2  <- STILL-01" \
      "3   1.840s  $WAV_3  <- STILL-01" \
      "4a  2.880s  $WAV_4A <- STILL-04A_v1" \
      "4b  1.860s  $WAV_4B <- STILL-03_v1"; do
      echo "  $line"
    done
    echo
    echo "公共参数: mode=a2v engine=ltx width=576 height=1024 quality=standard"
    echo "          enhance=false upscale=fit_720p seed=1742511426 scene_sound=off"
    echo "          audio_conditioning_scale=1.5；不带 frames；image 按 case（句1/2/3 STILL-01、4a STILL-04A_v1、4b STILL-03_v1）"
    echo
    echo "放行后逐条提交: bash 03-分镜/跑a2v-镜1.sh <1|2|3|4a|4b>"
    exit 0
    ;;
esac

for f in "$STILL" "$WAV"; do
  [[ -f "$f" ]] || { echo "文件不存在: $f"; exit 1; }
done

# 抢 GPU 保护
STATUS="$(curl -s -m 5 $API/status)"
BUSY="$(echo "$STATUS" | "$PY" -c 'import sys,json;d=json.load(sys.stdin);print("yes" if d.get("running") or d.get("queue") else "no")' 2>/dev/null)"
[[ "$BUSY" == "yes" ]] && { echo "渲染服务忙（running 或 queue 非空），停。$STATUS"; exit 2; }

echo ">>> 提交 $LABEL"
echo "    静帧: $STILL"
echo "    音频: $WAV"

IMG_JSON="$(curl -s -X POST $API/upload -F "image=@${STILL}")"
IMG_URL="$(echo "$IMG_JSON" | "$PY" -c 'import sys,json;print(json.load(sys.stdin)["path"])' 2>/dev/null)"
AUD_JSON="$(curl -s -X POST $API/upload -F "audio=@${WAV}")"
AUD_URL="$(echo "$AUD_JSON" | "$PY" -c 'import sys,json;print(json.load(sys.stdin)["path"])' 2>/dev/null)"
[[ -z "$IMG_URL" || -z "$AUD_URL" ]] && { echo "upload 失败: $IMG_JSON / $AUD_JSON"; exit 3; }

RESP="$(curl -s -X POST $API/queue/add \
  --data-urlencode "mode=a2v" \
  --data-urlencode "engine=ltx" \
  --data-urlencode "prompt=${PROMPT}" \
  --data-urlencode "image=${IMG_URL}" \
  --data-urlencode "audio=${AUD_URL}" \
  --data-urlencode "a2v_scene_sound=off" \
  --data-urlencode "width=576" \
  --data-urlencode "height=1024" \
  --data-urlencode "seed=1742511426" \
  --data-urlencode "quality=standard" \
  --data-urlencode "enhance=false" \
  --data-urlencode "upscale=fit_720p" \
  --data-urlencode "audio_conditioning_scale=1.5" \
  --data-urlencode "label=${LABEL}")"

echo ">>> queue/add 返回: $RESP"
echo ">>> 下一步：等渲染完，报成片路径 + 核口型，通过后再放行下一条。"
