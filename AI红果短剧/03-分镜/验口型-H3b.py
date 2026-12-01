#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""H3 a2v 口型验收（逐帧相关口径，可直接判定"嘴有没有跟着音节动"）

为什么要第二个口径（2026-12-01 实测）：
  验口型-H3.py 用的是「有声段张嘴率 vs 静默段张嘴率」的对比度。这个口径
  有两个硬伤：
   ① 它不区分"整张脸在动"和"只有嘴在动"——LTX 那条已知嘴不动的正片
      （j-1a22c8572e4-027）在它下面照样拿 +13.1pt；
   ② 结论随缩放翻面：同一条 job-053，原生 384×640 判「对得上口型」
      (+23.8pt)，放大到 720×1280 就变成「嘴在动但和声音不同步」(+12.2pt)。
  0.96s 探针（已知假阳性）在它下面反而最高（+43.4pt）。所以它不能当验收线。

本脚本的口径（帧级，逐帧对齐）：
  1. 逐帧 Haar 跟踪脸框（画面会缩放位移，锁第 0 帧会滑出脸）
  2. 嘴区 ROI 取脸框 60%~86% 高、28%~72% 宽
  3. 两个嘴部信号：
     · 暗像素数（嘴张开露出口腔 → 暗像素变少）
     · 露齿像素数（HSV 低饱和+高明度 → 张嘴露牙 → 变多）
  4. 两个信号分别与音频 RMS 包络做逐帧相关（lag -12..+12 取最大）
  5. 置换检验（2000 次打乱音频包络）给出 p 值——这是"不是碰巧"的唯一证据
  6. 另报：口腔张开事件数、音节峰被张开事件命中的比例

判定建议（跟台账一致）：
  · p < 0.05 且 张开事件 ≥ 3 且 音节命中率 ≥ 25%  → 对得上
  · p < 0.05 但命中率低                          → 嘴动过，但没跟音节
  · p ≥ 0.05                                    → 没证据说嘴在跟声音动

用法：
  /opt/homebrew/bin/python3 03-分镜/验口型-H3b.py <clip.mp4> [更多.mp4]
  /opt/homebrew/bin/python3 03-分镜/验口型-H3b.py --ledger   # 按台账批量验
"""
import glob
import os
import subprocess
import sys

import cv2
import numpy as np

FF = "/opt/homebrew/bin/ffmpeg"
SCRATCH = "/Users/gordon/.hermes/cache/scratch"
LEDGER = "/Users/gordon/clawd-team-repo/AI红果短剧/03-分镜/流水线日志/h3-台账-Hermes.txt"
_casc = None


def casc():
    global _casc
    if _casc is None:
        _casc = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    return _casc


def frames(clip, tag):
    d = f"{SCRATCH}/vb_{tag}"
    os.makedirs(d, exist_ok=True)
    for f in glob.glob(d + "/*.png"):
        os.unlink(f)
    subprocess.run([FF, "-v", "error", "-i", clip, "-y", f"{d}/f_%04d.png"], check=True)
    return sorted(glob.glob(d + "/*.png"))


def pcm(clip, sr=16000):
    out = subprocess.run([FF, "-v", "error", "-i", clip, "-ac", "1", "-ar", str(sr),
                          "-f", "s16le", "-"], capture_output=True).stdout
    return np.frombuffer(out, dtype=np.int16).astype(np.float64) / 32768.0


def rms_frames(a, fps=24.0, sr=16000):
    n = int(len(a) / sr * fps)
    out = []
    for i in range(n):
        s = int(i * sr / fps)
        e = int((i + 1) * sr / fps)
        seg = a[s:e]
        out.append(float(np.sqrt((seg ** 2).mean())) if len(seg) else 0.0)
    return np.array(out)


def mouth_signals(fs):
    det = casc()
    boxes = []
    for f in fs:
        g = cv2.cvtColor(cv2.imread(f), cv2.COLOR_BGR2GRAY)
        ff = det.detectMultiScale(g, 1.15, 5, minSize=(40, 40))
        boxes.append(max(ff, key=lambda r: r[2] * r[3]) if len(ff) else None)
    valid = [b for b in boxes if b is not None]
    if not valid:
        return None, None
    mx = int(np.median([v[0] for v in valid]))
    my = int(np.median([v[1] for v in valid]))
    mw = int(np.median([v[2] for v in valid]))
    mh = int(np.median([v[3] for v in valid]))
    dark, teeth, rois = [], [], []
    for i, f in enumerate(fs):
        g = cv2.cvtColor(cv2.imread(f), cv2.COLOR_BGR2GRAY)
        b = boxes[i]
        if b is None:
            b = (mx, my, mw, mh)
        else:
            b = (int(0.4 * b[0] + 0.6 * mx), int(0.4 * b[1] + 0.6 * my),
                 int(0.4 * b[2] + 0.6 * mw), int(0.4 * b[3] + 0.6 * mh))
        x, y, w, h = b
        y0 = int(y + 0.60 * h)
        hh = max(8, int(0.26 * h))
        x0 = int(x + 0.28 * w)
        ww = int(0.44 * w)
        roi = g[y0:y0 + hh, x0:x0 + ww]
        if roi.size == 0:
            dark.append(0)
            teeth.append(0)
            rois.append(None)
            continue
        hsv = cv2.cvtColor(cv2.cvtColor(roi, cv2.COLOR_GRAY2BGR), cv2.COLOR_BGR2HSV)
        dark.append(int((roi < 70).sum()))
        teeth.append(int(((hsv[:, :, 1] < 60) & (hsv[:, :, 2] > 150)).sum()))
        rois.append(roi)
    return np.array(dark, dtype=float), np.array(teeth, dtype=float), rois


def _z(x):
    return (x - x.mean()) / (x.std() + 1e-9)


def best_corr(x, y):
    best = (-2.0, 0)
    for lag in range(-12, 13):
        if lag >= 0:
            p, q = x[:len(x) - lag], y[lag:]
        else:
            p, q = x[-lag:], y[:len(y) + lag]
        if len(p) < 10:
            continue
        r = float(np.corrcoef(p, q)[0, 1])
        if r > best[0]:
            best = (r, lag)
    return best


def perm_p(x, y, lag, n=2000, seed=1):
    rng = np.random.default_rng(seed)

    def cc(a, b):
        a = a - a.mean()
        b = b - b.mean()
        d = np.sqrt((a * a).sum() * (b * b).sum())
        return float((a * b).sum() / d) if d > 1e-9 else 0.0

    if lag >= 0:
        p, q = x[:len(x) - lag], y[lag:]
    else:
        p, q = x[-lag:], y[:len(y) + lag]
    obs = cc(p, q)
    null = []
    for _ in range(n):
        qq = q.copy()
        rng.shuffle(qq)
        null.append(cc(p, qq))
    null = np.array(null)
    return float((1 + np.sum(np.abs(null) >= abs(obs))) / (n + 1))


def syllable_peaks(src, sr=16000):
    hop = int(0.005 * sr)
    w = int(0.02 * sr)
    env = np.array([np.sqrt((src[i:i + w] ** 2).mean()) for i in range(0, len(src) - w, hop)])
    pk = []
    for i in range(1, len(env) - 1):
        if env[i] > env[i - 1] and env[i] >= env[i + 1] and env[i] > env.max() * 0.22:
            if not pk or i - pk[-1] > 8:
                pk.append(i)
    return [p * 0.005 for p in pk]


def analyse(clip, tag, src_wav=None):
    fs = frames(clip, tag)
    if not fs:
        return None
    a = pcm(clip)
    rms = rms_frames(a)
    dark, teeth, rois = mouth_signals(fs)
    if dark is None:
        return {"error": "画面里没找到脸"}
    m = min(len(dark), len(rms))
    dark, teeth, rms = dark[:m], teeth[:m], rms[:m]
    r_dark, lag_dark = best_corr(_z(-dark), rms)
    r_teeth, lag_teeth = best_corr(_z(teeth), rms)
    p_dark = perm_p(_z(-dark), rms, lag_dark)
    p_teeth = perm_p(_z(teeth), rms, lag_teeth)
    # 口腔张开事件（暗像素显著低于基线）
    base = float(np.percentile(dark, 80))
    low = dark < base * 0.72
    events, i = [], 0
    while i < m:
        if low[i]:
            j = i
            while j + 1 < m and low[j + 1]:
                j += 1
            events.append((i, j))
            i = j + 1
        else:
            i += 1
    ev_sec = [(s + e) / 2 / 24.0 for s, e in events]
    # 音节峰命中率
    src = pcm(src_wav) if src_wav and os.path.exists(src_wav) else a
    pks = syllable_peaks(src)
    hit = sum(1 for p in pks if any(abs(e - p) <= 0.12 for e in ev_sec))
    rate = hit / max(len(pks), 1)
    # 嘴区帧差
    dm = []
    for i in range(len(rois) - 1):
        a1, a2 = rois[i], rois[i + 1]
        if a1 is None or a2 is None:
            continue
        h = min(a1.shape[0], a2.shape[0])
        w = min(a1.shape[1], a2.shape[1])
        if h and w:
            dm.append(float(np.abs(a1[:h, :w].astype(np.float32) -
                                   a2[:h, :w].astype(np.float32)).mean()))
    if p_teeth < 0.05 and len(events) >= 3 and rate >= 0.25:
        verdict = "对得上口型"
    elif p_teeth < 0.05:
        verdict = "嘴动过但没跟音节"
    else:
        verdict = "没证据嘴在跟声音动"
    return {
        "frames": m, "dur": round(len(a) / 16000, 3),
        "dark_span": int(dark.max() - dark.min()), "teeth_span": int(teeth.max() - teeth.min()),
        "r_dark": round(r_dark, 3), "p_dark": round(p_dark, 4), "lag_dark": lag_dark,
        "r_teeth": round(r_teeth, 3), "p_teeth": round(p_teeth, 4), "lag_teeth": lag_teeth,
        "events": len(events), "event_sec": [round(x, 2) for x in ev_sec],
        "syllables": len(pks), "hit": hit, "hit_rate": round(rate, 3),
        "mouth_framediff": round(float(np.mean(dm)), 3) if dm else 0.0,
        "verdict": verdict,
    }


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--ledger" in sys.argv:
        if not os.path.exists(LEDGER):
            print("台账还没有条目")
            return 1
        args = []
        for line in open(LEDGER, encoding="utf-8"):
            p = line.strip().split("|")
            if len(p) >= 5 and p[3] == "done" and p[4] and os.path.exists(p[4]):
                args.append(p[4])
                print(f"# {p[0]} {p[1]}")
    if not args:
        print(__doc__)
        return 2
    for clip in args:
        tag = os.path.basename(clip).replace(".", "_")
        r = analyse(clip, tag)
        if not r or "error" in r:
            print(f"{os.path.basename(clip):48s} 测不出：{(r or {}).get('error')}")
            continue
        print(f"{os.path.basename(clip):46s} {r['dur']:5.2f}s 帧{r['frames']:3d} | "
              f"暗像素跨度{r['dark_span']:5d} 露齿跨度{r['teeth_span']:5d} | "
              f"露齿vs音频 r={r['r_teeth']:+.3f}@lag{r['lag_teeth']:+d} p={r['p_teeth']:.4f} | "
              f"张开事件{r['events']} 音节命中{r['hit']}/{r['syllables']}={r['hit_rate']*100:.0f}% | "
              f"嘴区帧差{r['mouth_framediff']:.3f} | {r['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
