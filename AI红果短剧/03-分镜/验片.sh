#!/usr/bin/env bash
# 验片：一条 clip 渲完先跑这个，达标才进下一条。
#
# 用法：
#   bash 03-分镜/验片.sh <clip.mp4>
#   bash 03-分镜/验片.sh <clip.mp4> --anchor <锚帧.png>
#
# 判据（红线 16，Owner 已裁定硬门槛）：
#   r >= 0.25          SYNC      通过
#   0.20 <= r < 0.25   listen    区间；不接受「听着还行」，建议重拍
#   r < 0.20           VOICEOVER 闭着嘴说，一律重拍，无例外
#
# 关键：必须用 /opt/homebrew/bin/python3。
# Hermes 自带的 python3.14 装的是 cv2 5.1.0，没有 CascadeClassifier，
# 跑起来直接 AttributeError —— 那是环境问题，不是片子的问题。
set -uo pipefail

PY=/opt/homebrew/bin/python3
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Phosphene 升级会挪版本目录，绑死版本号必失效（2026-12-02 v5.0.96 → v5.0.103 实测）。
# 跟随 current 软链，找不到再退回最新版本目录。
PH_APP="/Users/gordon/Library/Application Support/Phosphene/app"
SCRIPTS="$PH_APP/current/scripts"
if [[ ! -f "$SCRIPTS/lipsync_check.py" ]]; then
  SCRIPTS="$(ls -d "$PH_APP"/v*/scripts 2>/dev/null | sort -V | tail -1)"
fi
export LTX_FFMPEG=/opt/homebrew/bin/ffmpeg   # join_smooth 用它定位 ffprobe

CLIP="${1:-}"
ANCHOR=""
if [[ "${2:-}" == "--anchor" ]]; then ANCHOR="${3:-}"; fi
if [[ -z "$CLIP" ]]; then
  echo "用法: bash 03-分镜/验片.sh <clip.mp4> [--anchor <锚帧.png>]"
  exit 2
fi
if [[ ! -f "$CLIP" ]]; then echo "文件不存在: $CLIP"; exit 1; fi

# --- 红线 16：口型分 ---
echo "=== 口型检查（红线 16）==="
OUT="$("$PY" "$SCRIPTS/lipsync_check.py" "$CLIP" 2>&1)"
echo "$OUT"
R="$(echo "$OUT" | grep -o 'r=[+-][0-9.]*' | head -1 | cut -d= -f2)"
if [[ -z "$R" ]]; then
  echo "测不出口型分（画面里没找到脸，或没检测到语音）——按红线 16 视同不达标"
  R=0
fi
VERDICT="$(awk -v r="$R" 'BEGIN{
  if (r >= 0.25) print "通过";
  else if (r >= 0.20) print "存疑-需听";
  else print "重拍";
}')"
echo "口型分 r=$R  →  $VERDICT"

# --- 红线 2：台词密度（读 sidecar 里的 prompt） ---
SIDE="$(dirname "$CLIP")/$(basename "$CLIP" .mp4).json"
if [[ -f "$SIDE" ]]; then
  echo
  echo "=== 台词密度（红线 2）==="
  "$PY" - "$SIDE" <<'PYEOF'
import json, re, sys
d = json.load(open(sys.argv[1]))
p = d.get("prompt", "")
lines = re.findall(r"<d>\[English\](.*?)</d>", p, re.S)
words = [len(re.findall(r"[A-Za-z']+", l)) for l in lines]
total = sum(words)
dur = d.get("clip_sec") or (d.get("frames", 241) / 24.0)
print(f"台词 {len(lines)} 句，共 {total} 词，片段 {dur:.1f}s → {total/dur:.2f} 词/秒（上限 2.5）")
for i, (l, w) in enumerate(zip(lines, words), 1):
    print(f"  句{i} {w:2d} 词  {l.strip()[:64]}")
bad = [i for i, w in enumerate(words, 1) if w > 7]
if bad:
    print(f"  ⚠ 句 {bad} 超 7 词（红线 2）")
if total / dur > 2.5:
    print(f"  ⚠ 整体 {total/dur:.2f} 词/秒 超上限（红线 2）")
if "..." in p or "…" in p:
    print("  ⚠ prompt 里有省略号，红线 5")
if re.search(r"cut|edit|scene", p, re.I) and "<d>" in p:
    print("  ⚠ prompt 里有 cut/edit/scene 词，红线 6")
PYEOF
fi

# --- 红线 15：末帧闭嘴 + 下一段的锚帧 ---
echo
echo "=== 末帧闭嘴 / 锚帧（红线 15）==="
TMP="$(mktemp -t anchor).png"
if "$PY" "$HERE/选锚帧.py" "$CLIP" "$TMP" --window 2.5 2>&1 | tee /tmp/_anchor.log; then
  if [[ -n "$ANCHOR" ]]; then
    cp "$TMP" "$ANCHOR"
    echo "锚帧已写入 $ANCHOR"
  fi
else
  echo "锚帧提取失败——这一段末尾没有合适的说话帧，下一段首帧要另找"
fi
rm -f "$TMP"

# --- 结论 ---
echo
case "$VERDICT" in
  通过)      echo "结论: 通过，可进下一条 clip。"; exit 0 ;;
  存疑-需听) echo "结论: 存疑区间——Owner 已裁定不接受「听着还行」，建议重拍。"; exit 3 ;;
  重拍)      echo "结论: 重拍（红线 16 硬门槛 r<0.20，无例外）。"; exit 1 ;;
esac
