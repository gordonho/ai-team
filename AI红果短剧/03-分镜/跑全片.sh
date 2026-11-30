#!/usr/bin/env bash
# EP01 全片 a2v 流水线 —— 一条渲完自动提下一条
#
# 路线（Owner 21:52 定，22:46 放行「全跑完出第一集，不用给我确认」）：
#   先出片、后对口型。口型不合格的片仍作底片采用，不再卡验收。
#
# 参数口径：Owner 2026-11-30 21:08 固定 / 21:44 撤销 21:15 两项无效修正
#   mode=a2v engine=ltx width=576 height=1024 quality=standard enhance=false
#   upscale=fit_720p seed=1742511426 a2v_scene_sound=off —— 不带 frames
#   不带 audio_conditioning_scale（029 已证伪），短版 prompt。
#
# 映射按剪辑稿 §4 素材需求单 R2–R14。
#
# 用法：
#   bash 03-分镜/跑全片.sh            # dry-run，只打印计划
#   bash 03-分镜/跑全片.sh go         # 开始流水线（后台可长跑）
#   bash 03-分镜/跑全片.sh go 4a 4b   # 从指定条目开始，跳过前面已完成的
#
# 纪律：不抢 GPU（poll /status 等空闲）；单条失败重试 1 次，再失败记 failed 继续下一条。
set -uo pipefail

API=http://127.0.0.1:8930
PY=/opt/homebrew/bin/python3
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/03-分镜/流水线日志"
mkdir -p "$OUT"

PROMPT_1='Live-action, vertical 9:16, a dim bedroom at night, 23:40. Low warm yellow side light from the left rear, a table lamp filling her right cheek, a soft haze on the mirror glass, the rest of the room in darkness. A young Chinese woman in her late twenties, medium shot, standing three-quarters to camera in front of a full-length mirror: long straight black centre-parted hair past the shoulders, no fringe, a beige blazer over a crisp white shirt buttoned to the second button, the collar standing flat and unwrinkled, cool muted dusty-rose lips, shoulders relaxed and uneven, one lower than the other. She faces the mirror and speaks quietly, staying in place. Static camera, no camera movement.'
PROMPT_2='Live-action, vertical 9:16, a dim bedroom at night, 23:40. Low warm yellow side light, a soft haze on the mirror glass, the rest of the room in darkness. A young Chinese woman in her late twenties, medium shot, standing in front of a full-length mirror, facing her own reflection: long straight black centre-parted hair past the shoulders, no fringe, a beige blazer over a crisp white shirt. She speaks quietly to the mirror, staying in place. Static camera, no camera movement.'
PROMPT_3='Live-action, vertical 9:16, a dim bedroom at night. Low warm yellow side light, a soft haze on the mirror glass. A young Chinese woman in her late twenties, medium shot, in front of a full-length mirror: long straight black centre-parted hair, no fringe, a beige blazer over a crisp white shirt. She speaks quietly, staying in place. Static camera, no camera movement.'

S="$ROOT/03-分镜/stills/out"
A="$ROOT/04-音频/EP01"

# 条目: key|label|still|wav|prompt_group
ITEMS=(
"1|镜1句1|$S/STILL-01_v1.png|$A/校准-我丈夫死了四天-13字.wav|1"
"2|镜1句2|$S/STILL-01_v1.png|$A/试音-林晚-serena-定制指令-12字.wav|1"
"3|镜1句3|$S/STILL-01_v1.png|$A/校准-所以你来-4字.wav|1"
"4a|镜1句4a|$S/STILL-04A_v1.png|$A/speech_20261130_171335_实测-镜1句4a.wav|1"
"4b|镜1句4b|$S/STILL-03_v2.png|$A/speech_20261130_171343_实测-镜1句4b.wav|1"
"5|镜2句1同事画外|$S/STILL-05.png|$A/speech_20261130_171400_实测-镜2句1.wav|2"
"6|镜2句2|$S/STILL-05.png|$A/speech_20261130_171346_实测-镜2句2.wav|2"
"7|镜2句3同事画外|$S/STILL-05.png|$A/speech_20261130_171403_实测-镜2句3.wav|2"
"9|镜3句1|$S/STILL-08_v2.png|$A/speech_20261130_171355_实测-镜3句1.wav|3"
"10|镜3句2|$S/STILL-09_v1.png|$A/校准-问了三句-4字.wav|3"
"11|镜3句3|$S/STILL-09_v1.png|$A/speech_20261130_171348_实测-镜3句3.wav|3"
"12|镜3句4|$S/STILL-08_v2.png|$A/speech_20261130_171358_实测-镜3句4.wav|3"
"13|镜3句5|$S/STILL-09_v1.png|$A/试音-镜中人-serena-定制指令-10字.wav|3"
"14|镜3句6|$S/STILL-09_v1.png|$A/speech_20261130_171351_实测-镜3句6.wav|3"
)

# 镜2句4「没睡。」0.64s —— 剪辑稿 §4 无 R 编号，但要出；单列在最后
EXTRA="8|镜2句4|$S/STILL-05.png|$A/校准-没睡-2字.wav|2"

if [[ "${1:-}" != "go" ]]; then
  echo "=== EP01 全片 a2v 计划（dry-run，未提交）==="
  for it in "${ITEMS[@]}"; do
    IFS='|' read -r k lb st wv pg <<< "$it"
    [[ -f "$st" ]] && simg="OK" || simg="缺失!"
    [[ -f "$wv" ]] && swav="OK" || swav="缺失!"
    printf "  %-4s %-12s %-9s %-8s %s\n" "$k" "$lb" "$simg" "$swav" "$(basename "$wv")"
  done
  IFS='|' read -r k lb st wv pg <<< "$EXTRA"
  printf "  %-4s %-12s %-9s %-8s %s\n" "$k" "$lb" "$([[ -f $st ]] && echo OK || echo 缺失!)" "$([[ -f $wv ]] && echo OK || echo 缺失!)" "$(basename "$wv")"
  echo
  echo "共 14 条 a2v。参数：ltx 576x1024 standard seed=1742511426 scene_sound=off，默认 scale。"
  echo "放行：bash 03-分镜/跑全片.sh go [起始key...]"
  exit 0
fi

shift
SKIP=("$@")

busy() {
  local S
  S="$(curl -s -m 5 $API/status)"
  echo "$S" | "$PY" -c 'import sys,json;d=json.loads(sys.stdin.read(),strict=False);print("yes" if d.get("running") or d.get("queue") else "no")' 2>/dev/null
}

wait_idle() {
  local n=0
  while [[ "$(busy)" != "no" ]]; do
    sleep 20; n=$((n+1))
    (( n % 15 == 0 )) && echo "[$(date +%H:%M)] 等 GPU 空闲…"
  done
}

run_one() {
  local k="$1" lb="$2" st="$3" wv="$4" pg="$5"
  local prompt
  case "$pg" in 1) prompt="$PROMPT_1";; 2) prompt="$PROMPT_2";; *) prompt="$PROMPT_3";; esac
  [[ -f "$st" && -f "$wv" ]] || { echo "[$(date +%H:%M)] ✗ $k 素材缺失，跳过"; echo "$k FAILED missing" >> "$OUT/failed.txt"; return 1; }

  local attempt=1 img aud resp
  while (( attempt <= 2 )); do
    wait_idle
    local ij aj
    ij="$(curl -s -X POST $API/upload -F "image=@${st}")"
    img="$(echo "$ij" | "$PY" -c 'import sys,json;print(json.load(sys.stdin)["path"])' 2>/dev/null)"
    aj="$(curl -s -X POST $API/upload -F "audio=@${wv}")"
    aud="$(echo "$aj" | "$PY" -c 'import sys,json;print(json.load(sys.stdin)["path"])' 2>/dev/null)"
    if [[ -z "$img" || -z "$aud" ]]; then
      echo "[$(date +%H:%M)] ✗ $k upload 失败 (第 $attempt 次)"; attempt=$((attempt+1)); sleep 15; continue
    fi
    resp="$(curl -s -X POST $API/queue/add \
      --data-urlencode "mode=a2v" --data-urlencode "engine=ltx" \
      --data-urlencode "prompt=${prompt}" --data-urlencode "image=${img}" \
      --data-urlencode "audio=${aud}" --data-urlencode "a2v_scene_sound=off" \
      --data-urlencode "width=576" --data-urlencode "height=1024" \
      --data-urlencode "seed=1742511426" --data-urlencode "quality=standard" \
      --data-urlencode "enhance=false" --data-urlencode "upscale=fit_720p" \
      --data-urlencode "label=${lb}")"
    local id
    id="$(echo "$resp" | "$PY" -c 'import sys,json;d=json.load(sys.stdin);print(d.get("id",""))' 2>/dev/null)"
    if [[ -n "$id" ]]; then
      echo "[$(date +%H:%M)] ▶ $k $lb 已提交 id=$id"
      echo "$k|$lb|$id" >> "$OUT/submitted.txt"
      return 0
    fi
    echo "[$(date +%H:%M)] ✗ $k queue/add 失败: $resp (第 $attempt 次)"
    attempt=$((attempt+1)); sleep 15
  done
  echo "$k FAILED submit" >> "$OUT/failed.txt"
  return 1
}

# 已完成/已有可用片子的条目默认跳过（句1=R2、句2=R3 已出片，作底片采用）
DONE_DEFAULT="1 2"
for it in "${ITEMS[@]}" "$EXTRA"; do
  IFS='|' read -r k lb st wv pg <<< "$it"
  if (( ${#SKIP[@]} )); then
    match=0
    for s in "${SKIP[@]}"; do [[ "$s" == "$k" ]] && match=1; done
    (( match )) || continue
  fi
  skipme=0
  for d in $DONE_DEFAULT; do [[ "$d" == "$k" ]] && skipme=1; done
  (( skipme )) && { echo "[$(date +%H:%M)] ⤼ $k 已有片子，跳过"; continue; }
  # 断点续跑：submitted.txt 里已有的条目也跳过
  if [[ -f "$OUT/submitted.txt" ]] && grep -q "^$k|" "$OUT/submitted.txt"; then
    echo "[$(date +%H:%M)] ⤼ $k 已提交过，跳过"; continue
  fi
  run_one "$k" "$lb" "$st" "$wv" "$pg"
done

echo "[$(date +%H:%M)] 全部提交完毕。"
