#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""新旧两版 i2v 素材的同尺子对比 —— 量「干净窗口」有多长。

背景：段09 第一版手部从第 10 帧起累积拖影（Leader 独立复核：帧 1–5 是静止底噪
0.3–0.7，5→6 跳到 1.5，8→9 到 2.3，10→11 到 3.2，帧 30 前后出现「9.15 接着 0.68」
的大小交替 = 帧间抖碎）。**拖影没有量化闸门**（运动区清晰度比 / 早段冲击度 /
帧差平滑度三个指标都分不开 09 与 10a），所以这里量的不是「糊」，而是
**「画面什么时候开始不稳定」** —— 用来定干净窗口的终点。

口径（写死，保证新旧可比）：
  · 原生 720×1280 灰度，不缩放
  · d[i] = |frame[i+1] − frame[i]|，0–255 单位
  · 主口径 = 中央下区（x 0.25W~0.85W, y 0.45H~0.95H）均值 —— 人物/手部活动区
  · 辅口径 = 32×32 块最大（抓局部强变）
  · 交替指标 = 相邻 d 比值 > 4 且反复出现 —— 抖碎签名

用法：
    python3 比干净窗口.py <旧版.mp4> <新版.mp4>
"""
import json
import subprocess
import sys

import numpy as np

FF = "/opt/homebrew/bin/ffmpeg"
FP = "/opt/homebrew/bin/ffprobe"
BLK = 32
ALT_RATIO = 4.0
# 固定阈值（不按各片自己的底噪算，否则两版不可比）：
# 1.5 取自 Leader 的尺子 —— 旧版「帧1–5 静止底噪 0.3~0.7，5→6 跳到 1.5」那个 1.5。
FIXED_THR = 1.5
# 交替检测跳过开头 3 帧（初值瞬态，会被误判成抖碎）
ALT_SKIP = 3


def dims(p):
    d = json.loads(subprocess.run([FP, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                  "stream=width,height", "-of", "json", p],
                                 capture_output=True, text=True).stdout)
    s = d["streams"][0]
    return int(s["width"]), int(s["height"])


def load(p):
    W, H = dims(p)
    r = subprocess.run([FF, "-v", "error", "-i", p, "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                       capture_output=True).stdout
    n = len(r) // (W * H)
    return np.frombuffer(r[:n * W * H], dtype=np.uint8).reshape(n, H, W).astype(np.float32), W, H


def series(p):
    fs, W, H = load(p)
    d = np.abs(np.diff(fs, axis=0))
    x0, x1 = int(W * 0.25), int(W * 0.85)
    y0, y1 = int(H * 0.45), int(H * 0.95)
    main = d[:, y0:y1, x0:x1].mean(axis=(1, 2))
    hb, wb = H // BLK * BLK, W // BLK * BLK
    blk = np.stack([x[:hb, :wb].reshape(hb // BLK, BLK, wb // BLK, BLK).mean(axis=(1, 3)).max(axis=(0, 1))
                    for x in d])
    return main, blk, len(fs)


def clean_window(main):
    """干净窗口 = 持续抖碎出现之前的帧。

    两个量要分开，别混：
      · 动作起点（帧差越过固定阈值）—— 只是「动起来了」，不是缺陷
      · 不稳定起点（持续大小交替）—— 这才是拖影/抖碎的下界
    持续交替 = 连续两次相邻比值 > ALT_RATIO（单次可能是正常节律）。
    """
    m = [float(x) for x in main]
    thr = FIXED_THR
    out_idx = None
    for i in range(len(m) - 2):
        if m[i] > thr and m[i + 1] > thr and m[i + 2] > thr:
            out_idx = i
            break
    # 持续交替：连续两次交替
    alt_idx = None
    hits = 0
    for i in range(ALT_SKIP, len(m) - 1):
        a, b = m[i], m[i + 1]
        if max(a, b) / max(min(a, b), 1e-6) > ALT_RATIO:
            hits += 1
            if hits >= 2:
                alt_idx = i
                break
        else:
            hits = 0
    base = float(np.median(m[:5]))
    return base, thr, out_idx, alt_idx


def report(path, name):
    main, blk, n = series(path)
    base, thr, out_idx, alt_idx = clean_window(main)
    print("\n=== %s (%s) ===" % (name, path.split("/")[-1]))
    print("  帧数 %d   底噪(前5帧中位) %.3f   越界阈值 %.3f" % (n, base, thr))
    print("  d[0..14] 主口径: %s" % [round(float(x), 2) for x in main[:15]])
    print("  d[0..14] 块最大: %s" % [round(float(x), 1) for x in blk[:15]])
    print("  → 连续3帧越界的第一处: %s" % (("帧 %d（≈%.2fs）" % (out_idx, out_idx / 24)) if out_idx is not None else "无"))
    print("  → 大小交替(抖碎)第一处: %s" % (("帧 %d（≈%.2fs）" % (alt_idx, alt_idx / 24)) if alt_idx is not None else "无"))
    cand = alt_idx
    print("  → 持续抖碎(不稳定下界): %s" % (("帧 %d（≈%.2fs）" % (alt_idx, alt_idx / 24)) if alt_idx is not None else "全段未见持续抖碎"))
    print("  → 干净窗口 ≈ %s" % (("帧 0–%d（%.3fs）" % (cand, (cand + 1) / 24)) if cand is not None else "整段（%d 帧 / %.2fs）" % (n, n / 24)))
    print("  → 前30帧帧差中位 %.3f（速度指标）" % float(np.median(main[:30])))
    return dict(name=name, path=path, frames=n, base=round(base, 4), thr=thr,
                action_start=out_idx, first_alt=alt_idx,
                speed_med30=round(float(np.median(main[:30])), 4),
                clean_frames=(cand + 1) if cand is not None else n,
                clean_sec=round((cand + 1) / 24, 3) if cand is not None else round(n / 24, 3),
                d_main=[round(float(x), 3) for x in main[:40]],
                d_blk=[round(float(x), 2) for x in blk[:40]])


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 64
    rows = [report(sys.argv[1], "旧版"), report(sys.argv[2], "新版")]
    a, b = rows
    print("\n=== 对比 ===")
    print("  干净窗口：旧版 %.3fs → 新版 %.3fs   （%s）" % (
        a["clean_sec"], b["clean_sec"],
        "改善 %.2f×" % (b["clean_sec"] / max(a["clean_sec"], 1e-6)) if b["clean_sec"] > a["clean_sec"] else "没有改善"))
    print("  → 三档判读：")
    if b["clean_sec"] >= 1.0:
        print("     第一档：干净窗口 ≥1.0s —— 提示词治住了拖影，坑位可以谈")
    elif b["clean_sec"] >= 0.5:
        print("     第二档：0.5–1.0s —— 部分改善，可再调一次提示词")
    else:
        print("     第三档：仍在 0.3s 附近 —— 不是提示词快慢的问题，是 draft 档本身，")
        print("             按 Leader 判断：别再改提示词，直接上 high 档")
    with open("/Users/gordon/.hermes/cache/scratch/干净窗口对比.json", "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
