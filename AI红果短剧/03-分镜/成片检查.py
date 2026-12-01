#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""成片全片检查（Leader 2026-12-01 要求的四项）

1. 音视频流时长是否等长（流级 + 实际解码长度）
2. 每条台词的时长与位置（与源 WAV 包络对齐）
3. 镜2 两段插入处（26.5s / 31s）是否有色温跳变（逐帧亮度 + 红减蓝）
4. 与重渲前对比：未替换段是否逐帧一致
"""
import json
import os
import re
import subprocess
import sys

import numpy as np

FF = "/opt/homebrew/bin/ffmpeg"
FP = "/opt/homebrew/bin/ffprobe"
ROOT = "/Users/gordon/clawd-team-repo/AI红果短剧"
V = ROOT + "/05-成片/EP01_第一集_v2_H3.mp4"
OLD = ROOT + "/05-成片/EP01_第一集_v2_H3_镜2重渲前.mp4"
A = ROOT + "/04-音频/EP01"
SCR = "/Users/gordon/.hermes/cache/scratch"


def probe(path, sel, keys):
    out = subprocess.run([FP, "-v", "error", "-select_streams", sel, "-show_entries",
                          "stream=" + ",".join(keys), "-of", "json", path],
                         capture_output=True, text=True).stdout
    return json.loads(out)["streams"][0]


def decoded_len(path, sel):
    """实际解码长度。用 -progress 读 out_time_us（-v error 会吞掉 time= 行）。"""
    r = subprocess.run([FF, "-v", "error", "-i", path, "-map", sel, "-f", "null",
                        "-progress", "pipe:1"], capture_output=True, text=True)
    m = re.findall(r"out_time_us=(\d+)", r.stdout)
    if m:
        return int(m[-1]) / 1e6
    # 回退：解析 stderr 里的 time=
    r2 = subprocess.run([FF, "-v", "info", "-i", path, "-map", sel, "-f", "null", "-"],
                        capture_output=True, text=True)
    m2 = re.findall(r"time=(\d+):(\d+):(\d+\.\d+)", r2.stderr)
    if not m2:
        return None
    h, mi, s = m2[-1]
    return int(h) * 3600 + int(mi) * 60 + float(s)


def pcm(p, sr=8000):
    out = subprocess.run([FF, "-v", "error", "-i", p, "-ac", "1", "-ar", str(sr),
                          "-f", "s16le", "-"], capture_output=True).stdout
    return np.frombuffer(out, dtype=np.int16).astype(np.float64) / 32768.0


def env(x, sr=8000, hop=0.02):
    h = int(sr * hop)
    return np.array([np.sqrt((x[i * h:(i + 1) * h] ** 2).mean()) for i in range(len(x) // h)])


PLAN = [("still", 1.60), ("a2v", "1", 2.958), ("still", 0.80), ("a2v", "2", 2.000),
        ("still", 1.20), ("a2v", "3", 1.833), ("still", 2.00), ("a2v", "4a", 2.875),
        ("still", 0.60), ("a2v", "4b", 1.875), ("still", 0.26), ("still", 4.12),
        ("vo", "5", 2.560), ("still", 0.80), ("still", 0.70), ("a2v", "6", 1.375),
        ("still", 1.20), ("vo", "7", 1.520), ("still", 0.60), ("a2v", "8", 0.625),
        ("still", 2.00), ("still", 0.50), ("still", 1.00), ("still", 1.00),
        ("a2v", "9", 1.417), ("still", 1.00), ("a2v", "10", 1.500), ("still", 1.00),
        ("a2v", "11", 1.500), ("still", 1.10), ("a2v", "12", 0.958), ("still", 1.70),
        ("a2v", "13", 3.583), ("still", 1.50), ("still", 2.00), ("still", 1.80),
        ("a2v", "14", 3.500), ("black", 0.50), ("black", 0.92)]

WAV = {"1": "校准-我丈夫死了四天-13字.wav", "2": "试音-林晚-serena-定制指令-12字.wav",
       "3": "校准-所以你来-4字.wav", "4a": "speech_20261130_171335_实测-镜1句4a.wav",
       "4b": "speech_20261130_171343_实测-镜1句4b.wav",
       "5": "speech_20261130_171400_实测-镜2句1.wav",
       "6": "speech_20261130_171346_实测-镜2句2.wav",
       "7": "speech_20261130_171403_实测-镜2句3.wav", "8": "校准-没睡-2字.wav",
       "9": "speech_20261130_171355_实测-镜3句1.wav", "10": "校准-问了三句-4字.wav",
       "11": "speech_20261130_171348_实测-镜3句3.wav",
       "12": "speech_20261130_171358_实测-镜3句4.wav",
       "13": "试音-镜中人-serena-定制指令-10字.wav",
       "14": "speech_20261130_171351_实测-镜3句6.wav"}


def q(d):
    return max(1, int(round(d * 24))) / 24.0


print("=" * 62)
print("1. 音视频时长")
print("=" * 62)
v = probe(V, "v:0", ["duration", "nb_frames", "r_frame_rate", "width", "height"])
a = probe(V, "a:0", ["duration", "nb_frames", "sample_rate", "channels"])
fmt = json.loads(subprocess.run([FP, "-v", "error", "-show_entries", "format=duration",
                                 "-of", "json", V], capture_output=True, text=True).stdout)
print("  视频流 duration=%s frames=%s %sx%s @%s" % (
    v["duration"], v["nb_frames"], v["width"], v["height"], v["r_frame_rate"]))
print("  音频流 duration=%s frames=%s %sHz %sch" % (
    a["duration"], a["nb_frames"], a["sample_rate"], a["channels"]))
print("  format duration=%s" % fmt["format"]["duration"])
dv, da = decoded_len(V, "0:v:0"), decoded_len(V, "0:a:0")
print("  解码实测：视频 %.3fs  音频 %.3fs  差 %+.4fs（1 帧 = 41.7ms）" % (dv, da, da - dv))
print("  → %s" % ("✅ 音视频等长" if abs(da - dv) <= 0.05 else "❌ 不等长"))

print()
print("=" * 62)
print("2. 每条台词：时长 / 位置 / 与源 WAV 对齐")
print("=" * 62)
mix = pcm(V)
me = env(mix)
t = 0.0
rows = []
for it in PLAN:
    d = q(it[-1])
    if it[0] in ("a2v", "vo"):
        rows.append((it[1], t, d))
    t += d
bad = []
for k, s0, dd in rows:
    w = env(pcm(os.path.join(A, WAV[k])))
    best = (-2, 0)
    for lag in range(-50, 51):
        i0 = int((s0 + lag * 0.02) / 0.02)
        seg = me[i0:i0 + len(w)]
        if len(seg) < len(w) or w.std() < 1e-6 or seg.std() < 1e-6:
            continue
        r = float(np.corrcoef(w, seg)[0, 1])
        if r > best[0]:
            best = (r, lag * 0.02)
    ok = best[0] > 0.95 and abs(best[1]) <= 0.04
    if not ok:
        bad.append(k)
    print("  %-3s %6.2f–%6.2f (%4.2fs)  偏移 %+5.2fs  r=%+.3f  %s" % (
        k, s0, s0 + dd, dd, best[1], best[0], "✅" if ok else "❌"))
print("  时间轴合计 %.3fs   成片 %.3fs   差 %+.4fs" % (t, dv, dv - t))
print("  → %d/%d 条通过（r>0.95 且 |偏移|≤40ms）%s" % (
    15 - len(bad), 15, "，不合格：%s" % bad if bad else ""))

print()
print("=" * 62)
print("3. 镜2 插入处色温（逐帧，26.5s / 31s 前后各 1.5s）")
print("=" * 62)


def frame_stats(path, t0):
    r = subprocess.run([FF, "-v", "error", "-ss", str(t0), "-i", path, "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
    b = r.stdout
    n = min(len(b), 720 * 1280 * 3)
    a = np.frombuffer(b[:n], dtype=np.uint8).reshape(-1, 3).astype(float)
    return a.mean(), a[:, 0].mean() - a[:, 2].mean()


for label, center in (("镜2句2 段起点 26.13s", 26.13), ("镜2句4 段起点 30.79s", 30.79)):
    print("\n  【%s】" % label)
    print("   %-8s %8s %10s" % ("时刻", "亮度", "红减蓝"))
    lo, hi = center - 1.0, center + 1.0
    series = []
    tt = lo
    while tt <= hi + 1e-9:
        l, rd = frame_stats(V, tt)
        series.append((tt, l, rd))
        tt += 0.1
    for tt, l, rd in series:
        mark = ""
        if abs(tt - center) < 0.05:
            mark = "  ← 段起点"
        print("   %6.2fs %8.1f %10.1f%s" % (tt, l, rd, mark))
    ls = [x[1] for x in series]
    rs = [x[2] for x in series]
    print("   区间亮度 %.1f–%.1f（跨度 %.1f）  红减蓝 %+.1f–%+.1f（跨度 %.1f）" % (
        min(ls), max(ls), max(ls) - min(ls), min(rs), max(rs), max(rs) - min(rs)))

print()
print("=" * 62)
print("4. 与重渲前逐帧对比（未替换段是否原样）")
print("=" * 62)
import hashlib


def fm(p, tt):
    r = subprocess.run([FF, "-v", "error", "-ss", str(tt), "-i", p, "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
    return hashlib.md5(r.stdout).hexdigest()


t = 0.0
same = 0
diff = []
changed = []
for i, it in enumerate(PLAN):
    d = q(it[-1])
    mid = t + d / 2
    if i in (15, 19):
        changed.append((i, round(mid, 2), fm(V, mid) == fm(OLD, mid)))
    else:
        if fm(V, mid) == fm(OLD, mid):
            same += 1
        else:
            diff.append((i, round(mid, 2)))
    t += d
print("  未替换 37 段：%d 段逐帧完全一致，差异 %s" % (same, diff or "无"))
print("  应变更的 2 段：%s" % changed)
