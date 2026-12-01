#!/usr/bin/env bash
# EP01 全片 —— H3 (MiniMax Hailuo 3.0) a2v 音频驱动对口型版
#
# 依据：2026-12-01 对照实验 job j-1a22f3957fe-053
#   同一首帧 + 同一音频 + 同一 prompt，只换引擎：
#   LTX 露齿像素全程 0（嘴没张开），H3 第 11-24 帧 57-75px，对上音频能量窗。
#   ican 2026-12-01 09:55 看片后定：「口型声音对上了，可以全部生成」。
#
# 参数口径（照抄 Hermes 验证过的那条 job-053，只把档位保持 draft_5s）：
#   mode=a2v engine=h3 h3_tier=draft_5s h3_quality=draft h3_length=5s
#   h3_orientation=portrait（档位表是横屏 640x384，portrait 旋转成 384x640）
#   h3_upscale=fit_720p a2v_scene_sound=off seed=1742511426
#   不带 h3_continuity 的正片连续性、不带 frames 以外的其他超参
#
# 帧数：H3 a2v 的时长取 h3_a2v_frames（= 提交时的 frames），不随档位走。
#   本集所有句 0.64-3.6s，5s 档 frames=124 足够装下全部台词。
#
# 用法：
#   bash 03-分镜/跑全片-H3.sh          # dry-run，只打印计划
#   bash 03-分镜/跑全片-H3.sh go       # 开始流水线（后台长跑，约 4.5 小时）
#   bash 03-分镜/跑全片-H3.sh go 5     # 从 key=5 开始
#
# 纪律：不抢 GPU（poll /status 等空闲）；单条失败重试 1 次，再失败记 failed 继续。
set -uo pipefail

API=http://127.0.0.1:8931
PY=/opt/homebrew/bin/python3
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/03-分镜/流水线日志"
mkdir -p "$OUT"
LOG="$OUT/h3-$(date +%Y%m%d-%H%M%S).log"

PROMPT_1='Live-action, vertical 9:16, a dim bedroom at night, 23:40. Low warm yellow side light from the left rear, a table lamp filling her right cheek, a soft haze on the mirror glass, the rest of the room in darkness. A young Chinese woman in her late twenties, medium shot, standing three-quarters to camera in front of a full-length mirror: long straight black centre-parted hair past the shoulders, no fringe, a beige blazer over a crisp white shirt buttoned to the second button, the collar standing flat and unwrinkled, cool muted dusty-rose lips, shoulders relaxed and uneven, one lower than the other. She faces the mirror and speaks quietly, staying in place. Static camera, no camera movement.'
PROMPT_2='Live-action, vertical 9:16, a dim bedroom at night, 23:40. Low warm yellow side light, a soft haze on the mirror glass, the rest of the room in darkness. A young Chinese woman in her late twenties, medium shot, standing in front of a full-length mirror, facing her own reflection: long straight black centre-parted hair past the shoulders, no fringe, a beige blazer over a crisp white shirt. She speaks quietly to the mirror, staying in place. Static camera, no camera movement.'
PROMPT_3='Live-action, vertical 9:16, a dim bedroom at night. Low warm yellow side light, a soft haze on the mirror glass. A young Chinese woman in her late twenties, medium shot, in front of a full-length mirror: long straight black centre-parted hair, no fringe, a beige blazer over a crisp white shirt. She speaks quietly, staying in place. Static camera, no camera movement.'

S="$ROOT/03-分镜/stills/out"
A="$ROOT/04-音频/EP01"

ITEMS=(
"1|镜1句1|$S/STILL-01_v1.png|$A/校准-我丈夫死了四天-13字.wav|1"
"2|镜1句2|$S/STILL-01_v1.png|$A/试音-林晚-serena-定制指令-12字.wav|1"
"3|镜1句3|$S/STILL-01_v1.png|$A/校准-所以你来-4字.wav|1"
"4a|镜1句4a|$S/STILL-04A_v1.png|$A/speech_20261130_171335_实测-镜1句4a.wav|1"
"4b|镜1句4b|$S/STILL-03_v2.png|$A/speech_20261130_171343_实测-镜1句4b.wav|1"
"5|镜2句1同事画外|$S/STILL-05.png|$A/speech_20261130_171400_实测-镜2句1.wav|2"
"6|镜2句2|$S/STILL-05.png|$A/speech_20261130_171346_实测-镜2句2.wav|2"
"7|镜2句3同事画外|$S/STILL-05.png|$A/speech_20261130_171403_实测-镜2句3.wav|2"
"8|镜2句4|$S/STILL-05.png|$A/校准-没睡-2字.wav|2"
"9|镜3句1|$S/STILL-08_v2.png|$A/speech_20261130_171355_实测-镜3句1.wav|3"
"10|镜3句2|$S/STILL-09_v1.png|$A/校准-问了三句-4字.wav|3"
"11|镜3句3|$S/STILL-09_v1.png|$A/speech_20261130_171348_实测-镜3句3.wav|3"
"12|镜3句4|$S/STILL-08_v2.png|$A/speech_20261130_171358_实测-镜3句4.wav|3"
"13|镜3句5|$S/STILL-09_v1.png|$A/试音-镜中人-serena-定制指令-10字.wav|3"
"14|镜3句6|$S/STILL-09_v1.png|$A/speech_20261130_171351_实测-镜3句6.wav|3"
)

get_prompt() { case "$1" in 1) echo "$PROMPT_1";; 2) echo "$PROMPT_2";; 3) echo "$PROMPT_3";; esac; }

upload() {  # upload <field> <file> → 返回服务器路径（field 必须是 image 或 audio）
  curl -sS -m 300 -F "$1=@$2" "$API/upload" \
    | $PY -c "import sys,json;d=json.loads(sys.stdin.read(),strict=False);print(d.get('path') or d.get('file') or '')" 2>/dev/null
}

submit() {  # submit <key> <label> <still> <wav> <prompt>
  local st="$3" wv="$4" pr="$5"
  local sp wp
  sp=$(upload image "$st"); wp=$(upload audio "$wv")
  [[ -z "$sp" || -z "$wp" ]] && { echo "UPLOAD_FAIL"; return 1; }
  $PY - "$sp" "$wp" "$pr" <<'PYEOF'
import sys,json,urllib.parse,urllib.request
sp,wp,pr=sys.argv[1],sys.argv[2],sys.argv[3]
# /queue/add 用 parse_qs 读 body -> 必须是 urlencoded；multipart / JSON 都会被静默丢弃并回落 LTX。
F={'mode':'a2v','engine':'h3','h3_tier':'draft_5s','h3_quality':'draft',
   'h3_length':'5s','h3_orientation':'portrait','h3_upscale':'fit_720p',
   'frames':'124','seed':'1742511426','a2v_scene_sound':'off',
   'image':sp,'audio':wp,'prompt':pr}
try:
    r=urllib.request.urlopen(urllib.request.Request(
        'http://127.0.0.1:8931/queue/add',
        data=urllib.parse.urlencode(F).encode(),
        headers={'Content-Type':'application/x-www-form-urlencoded'}),timeout=120)
    out=r.read().decode()
except Exception as e:
    out=''
    print('ERR:'+str(e)[:120]); raise SystemExit
print(json.loads(out or '{}',strict=False).get('id') or ('ERR:'+out[:200]))
PYEOF
}

wait_idle() {
  for _ in $(seq 1 900); do
    local s
    s=$(curl -sS -m 10 "$API/status" 2>/dev/null | $PY -c "
import sys,json
try: d=json.loads(sys.stdin.read(),strict=False)
except Exception: print('err'); raise SystemExit
print('busy' if d.get('running') or (d.get('queue') or []) else 'idle')" 2>/dev/null)
    [[ "$s" == "idle" ]] && return 0
    sleep 20
  done
  return 1
}

job_state() {  # job_state <jid> → done|failed|running
  curl -sS -m 10 "$API/status" 2>/dev/null | $PY -c "
import sys,json
try: d=json.loads(sys.stdin.read(),strict=False)
except Exception: print('running'); raise SystemExit
j='$1'
for x in (d.get('history') or []):
    if x.get('id')==j: print(x.get('status')); raise SystemExit
for x in (d.get('queue') or []):
    if x.get('id')==j: print('running'); raise SystemExit
c=d.get('current') or {}
print('running' if c.get('id')==j else 'unknown')" 2>/dev/null
}

stop_job() { curl -sS -m 20 -X POST "$API/stop?id=$1" >/dev/null 2>&1; }

if [[ "${1:-}" != "go" ]]; then
  echo "=== EP01 全片 H3 a2v 计划（dry-run，未提交）==="
  n=0
  for it in "${ITEMS[@]}"; do
    IFS='|' read -r k lb st wv pg <<< "$it"
    [[ -f "$st" ]] && si="OK" || si="缺失!"
    [[ -f "$wv" ]] && wi="OK" || wi="缺失!"
    d=$(/opt/homebrew/bin/ffprobe -v error -show_entries format=duration -of csv=p=0 "$wv" 2>/dev/null)
    printf "%-4s %-14s still=%-5s wav=%-5s %ss\n" "$k" "$lb" "$si" "$wi" "${d:-?}"
    n=$((n+1))
  done
  echo "共 $n 条 | draft_5s 384x640 → fit_720p | 单条约 1063s，合计约 $((n*1063/3600))h"
  exit 0
fi

START="${2:-}"
REACHED=1; [[ -z "$START" ]] && REACHED=0
: > "$OUT/h3-台账.txt"

for it in "${ITEMS[@]}"; do
  IFS='|' read -r k lb st wv pg <<< "$it"
  if [[ $REACHED -eq 0 ]]; then
    [[ "$k" == "$START" ]] && REACHED=1 || { echo "[skip] $lb"; continue; }
  fi
  pr=$(get_prompt "$pg")
  echo "[$(date +%H:%M:%S)] $lb → 等 GPU" | tee -a "$LOG"
  wait_idle || { echo "GPU 一直忙，退出"; exit 1; }

  jid=$(submit "$k" "$lb" "$st" "$wv" "$pr")
  echo "[$(date +%H:%M:%S)] $lb → $jid" | tee -a "$LOG"
  if [[ "$jid" == ERR:* || "$jid" == UPLOAD_FAIL || -z "$jid" ]]; then
    echo "$k|$lb|$jid||submitted_fail" >> "$OUT/h3-台账.txt"; continue
  fi

  # 回读校验：/queue/add 的字段白名单会静默丢参并回落 LTX，提交后必须当场验。
  sleep 4
  chk=$(curl -sS -m 15 "$API/status" 2>/dev/null | $PY -c "
import sys,json
try: d=json.loads(sys.stdin.read(),strict=False)
except Exception: print('parse_err'); raise SystemExit
j='$jid'
for x in ([d.get('current')] + (d.get('queue') or []) + (d.get('history') or [])):
    if x and x.get('id')==j:
        p=x.get('params') or {}
        print(p.get('engine'),p.get('mode'),p.get('h3_tier'),'%sx%s'%(p.get('width'),p.get('height')))
        raise SystemExit
print('not_found')" 2>/dev/null)
  echo "[$(date +%H:%M:%S)] $lb 回读: $chk" | tee -a "$LOG"
  if [[ "$chk" != h3* ]]; then
    echo "[$(date +%H:%M:%S)] $lb 参数未生效（回落 $chk），停掉" | tee -a "$LOG"
    stop_job "$jid"
    echo "$k|$lb|$jid||engine_fallback($chk)" >> "$OUT/h3-台账.txt"
    continue
  fi

  for _ in $(seq 1 2); do
    for _ in $(seq 1 400); do
      s=$(job_state "$jid")
      [[ "$s" == "done" || "$s" == "failed" || "$s" == "error" || "$s" == "cancelled" ]] && break
      sleep 20
    done
    [[ "$s" == "done" ]] && break
    echo "[$(date +%H:%M:%S)] $lb 状态 $s，重试" | tee -a "$LOG"
    wait_idle
    jid=$(submit "$k" "$lb" "$st" "$wv" "$pr")
  done

  ic=$(grep -c . "$OUT/h3-台账.txt" 2>/dev/null || echo 0)
  echo "$k|$lb|$jid|$ic|$s" >> "$OUT/h3-台账.txt"
  echo "[$(date +%H:%M:%S)] $lb → $s ($jid)" | tee -a "$LOG"
done

echo "[$(date +%H:%M:%S)] 全部完成" | tee -a "$LOG"
