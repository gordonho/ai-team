#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""H3 a2v 口型验收 —— 露齿口径

为什么不用旧的 03-分镜/a2v验收.py：
  旧脚本量的是「嘴部暗像素」，在 LTX 时代自洽（嘴基本不动，两个量都≈1），
  换到真会动的 H3 上就失效了 —— 嘴张开露出的是**牙齿（亮）**，嘴闭着时
  唇缝才是暗的，方向正好相反。实测：旧脚本给 H3 打 0.544、给 LTX 打 1.241，
  跟人眼看到的正好反过来。

本脚本的量（实测有效，2026-12-01）：
  1. 逐帧 Haar 跟踪脸框（画面会缩放位移，锁第 0 帧会滑出脸）
  2. 嘴区 ROI 内取 HSV「低饱和 + 高明度」像素 = 露齿
  3. 露齿像素 > 阈值 = 该帧嘴张开
  4. 判定：
     · 张嘴帧占比（有声段内）—— 嘴到底动不动
     · 张嘴帧与音频高能量帧的重合度 —— 对不对得上
  5. 对照：正片 LTX 版同一条（露齿应全程为 0）

用法：
  /opt/homebrew/bin/python3 03-分镜/验口型-H3.py <clip.mp4> [更多.mp4]
  /opt/homebrew/bin/python3 03-分镜/验口型-H3.py --ledger   # 按台账批量验
"""
import glob
import os
import subprocess
import sys

import cv2
import numpy as np

FF = "/opt/homebrew/bin/ffmpeg"
FP = "/opt/homebrew/bin/ffprobe"
SCRATCH = "/Users/gordon/.hermes/cache/scratch"
_casc = None


def casc():
    global _casc
    if _casc is None:
        _casc = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    return _casc


def frames(clip, tag):
    d = f"{SCRATCH}/vf_{tag}"
    os.makedirs(d, exist_ok=True)
    for f in glob.glob(d + "/*.png"):
        os.unlink(f)
    subprocess.run([FF, "-v", "error", "-i", clip, "-y", f"{d}/f_%04d.png"], check=True)
    return sorted(glob.glob(d + "/*.png"))


def audio_rms(clip, fps=24.0):
    out = subprocess.run([FF, "-v", "error", "-i", clip, "-ac", "1", "-ar", "16000",
                          "-f", "s16le", "-"], capture_output=True).stdout
    a = np.frombuffer(out, dtype=np.int16).astype(np.float64) / 32768.0
    sr = 16000
    n = int(len(a) / sr * fps)
    rms = []
    for i in range(n):
        s = int(i * sr / fps)
        e = int((i + 1) * sr / fps)
        seg = a[s:e]
        rms.append(np.sqrt((seg ** 2).mean()) if len(seg) else 0.0)
    return np.array(rms)


def teeth_series(fs):
    """逐帧嘴部露齿像素数"""
    det = casc()
    boxes = []
    for f in fs:
        g = cv2.cvtColor(cv2.imread(f), cv2.COLOR_BGR2GRAY)
        ff = det.detectMultiScale(g, 1.15, 5, minSize=(50, 50))
        boxes.append(max(ff, key=lambda r: r[2] * r[3]) if len(ff) else None)
    valid = [b for b in boxes if b is not None]
    if not valid:
        return None
    mx = int(np.median([v[0] for v in valid]))
    my = int(np.median([v[1] for v in valid]))
    mw = int(np.median([v[2] for v in valid]))
    mh = int(np.median([v[3] for v in valid]))
    out = []
    for b in boxes:
        if b is None:
            b = (mx, my, mw, mh)
        else:
            b = (int(0.4 * b[0] + 0.6 * mx), int(0.4 * b[1] + 0.6 * my),
                 int(0.4 * b[2] + 0.6 * mw), int(0.4 * b[3] + 0.6 * mh))
        x, y, w, h = b
        g = cv2.cvtColor(cv2.imread(fs[len(out)]), cv2.COLOR_BGR2GRAY)
        # 嘴区在脸框下 63%~81%（实测 H3 构图：脸框 y=371 h=230，嘴在行 516-556，
        # 即 y+0.63h ~ y+0.81h）。原来取 0.60~0.86 把下巴和高光都圈进来了。
        my0 = int(y + 0.63 * h)
        mh0 = max(8, int(0.18 * h))
        mx0 = int(x + 0.30 * w)
        mw0 = int(0.40 * w)
        roi = g[my0:my0 + mh0, mx0:mx0 + mw0]
        if roi.size == 0:
            out.append(0)
            continue
        hsv = cv2.cvtColor(roi, cv2.COLOR_GRAY2BGR)
        hsv = cv2.cvtColor(hsv, cv2.COLOR_BGR2HSV)
        out.append(int(((hsv[:, :, 1] < 60) & (hsv[:, :, 2] > 150)).sum()))
    return np.array(out)


def analyse(clip, tag):
    fs = frames(clip, tag)
    if not fs:
        return None
    rms = audio_rms(clip)
    teeth = teeth_series(fs)
    if teeth is None:
        return {"error": "画面里没找到脸"}
    m = min(len(teeth), len(rms))
    teeth = teeth[:m]
    rms = rms[:m]
    # 自适应阈值：基线取 30 分位（嘴闭时的静态高光），阈值 = 基线 + 0.3×(峰-基线)。
    # 固定阈值不行 —— 不同片子的高光量差一个量级（H3 峰值 1552 / LTX 498）。
    base = float(np.percentile(teeth, 30))
    thr = base + 0.3 * float(teeth.max() - base)
    openm = teeth > thr
    voice = rms > max(rms.max() * 0.12, 1e-6)
    nvoice = int(voice.sum())
    nopen = int(openm.sum())
    nopen_voice = int((openm & voice).sum())
    # 与音频高能量窗的重合
    win = 14
    best = (0.0, 0, 0)
    for s in range(max(1, m - win)):
        seg = rms[s:s + win]
        if len(seg) < win:
            break
        e = seg.mean()
        if e > best[0]:
            best = (e, s, s + win)
    ov = max(0, min(m, best[2]) - max(0, best[1]))
    # 张嘴帧落在高能量窗内的比例
    in_win = openm[best[1]:best[2]].sum() if best[2] > best[1] else 0
    contrast = ((nopen_voice / max(nvoice, 1))
                - (int((openm & ~voice).sum()) / max(int((~voice).sum()), 1)))
    return {
        "frames": m, "teeth_peak": int(teeth.max()), "thr": thr,
        "open_frames": nopen, "voice_frames": nvoice,
        "open_in_voice": nopen_voice,
        "open_rate_voice": (nopen_voice / nvoice) if nvoice else 0.0,
        "open_rate_all": (nopen / m) if m else 0.0,
        "open_rate_silent": (int((openm & ~voice).sum()) / max(int((~voice).sum()), 1)),
        "contrast": contrast,
        "energy_window": (best[1], best[2]), "overlap": ov,
        "open_in_window": int(in_win),
        "verdict": ("对得上口型" if contrast > 0.20 else
                    ("嘴在动但和声音不同步" if contrast > 0.05 else "嘴几乎没动")),
        "seq": openm.astype(int).tolist(),
    }


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--ledger" in sys.argv:
        led = "/Users/gordon/clawd-team-repo/AI红果短剧/03-分镜/流水线日志/h3-台账-Hermes.txt"
        if not os.path.exists(led):
            print("台账还没有条目")
            return 1
        args = []
        for line in open(led, encoding="utf-8"):
            p = line.strip().split("|")
            if len(p) >= 5 and p[3] == "done" and p[4] and os.path.exists(p[4]):
                args.append(p[4])
                print(f"# {p[0]} {p[1]}")
    if not args:
        print(__doc__)
        return 2
    for i, clip in enumerate(args):
        tag = os.path.basename(clip).replace(".", "_")
        r = analyse(clip, tag)
        if not r or "error" in r:
            print(f"{os.path.basename(clip):48s} 测不出：{(r or {}).get('error')}")
            continue
        print(f"{os.path.basename(clip):46s} "
              f"帧{r['frames']:4d} | 有声段张嘴{r['open_rate_voice']*100:5.1f}% "
              f"静默段{r['open_rate_silent']*100:5.1f}% "
              f"对比度{r['contrast']*100:+6.1f}pt | {r['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
