#!/usr/bin/env python3
"""独立口型验收：720p 交付版 + 露齿/音频相关 + 置换检验 p 值。

与 Hermes 的 验口型-H3b.py 同一口径实现，用于交叉验证；两边结果不一致时
以本脚本（固定在 720p 交付版上量）为准。

用法：python3 验收-独立.py <video.mp4> [--json]
"""
import json
import subprocess
import sys

import numpy as np

try:
    import cv2
except ImportError:
    sys.exit("需要 opencv: ./ltx-2-mlx/env/bin/pip install opencv-python")

NPERM = 2000


def audio_rms(path, fps):
    """取单声道 16k 音频，按视频帧率分窗求 RMS 包络。"""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", "16000",
         "-f", "s16le", "-"],
        capture_output=True).stdout
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    if a.size == 0:
        return np.zeros(0)
    spf = 16000.0 / fps
    env = []
    for i in range(int(len(a) / spf)):
        seg = a[int(i * spf):int((i + 1) * spf)]
        env.append(float(np.sqrt((seg ** 2).mean())) if seg.size else 0.0)
    return np.asarray(env)


def teeth_series(path):
    """逐帧：Haar 找脸 -> 下半脸 ROI -> 数露齿像素（低饱和 + 高明度）。"""
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    cascade = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    teeth, boxes, grays = [], [], []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        grays.append(g)
        hsv = cv2.cvtColor(f, cv2.COLOR_BGR2HSV)
        found = cascade.detectMultiScale(g, 1.1, 5)
        if len(found):
            x, y, w, h = max(found, key=lambda b: b[2])
            boxes.append((x, y, w, h))
        else:
            boxes.append(boxes[-1] if boxes else None)
        b = boxes[-1]
        if b is None:
            teeth.append(0)
            continue
        x, y, w, h = b
        # 嘴区 ROI 取脸框 60%~86% 高、28%~72% 宽（与 验口型-H3b.py 同口径）。
        # 取宽了（如 50%~100% 高）会稀释帧差、吞掉露齿峰值。
        roi = hsv[int(y + h * 0.60):int(y + h * 0.86),
                  int(x + w * 0.28):int(x + w * 0.72)]
        if roi.size == 0:
            teeth.append(0)
            continue
        m = (roi[:, :, 1] < 60) & (roi[:, :, 2] > 150)
        teeth.append(int(m.sum()))
    cap.release()
    return fps, np.asarray(teeth, dtype=np.float64), boxes, grays


def perm_p(a, b, nperm=NPERM, seed=0, max_lag=10):
    """音频与画面之间存在固定延迟（编码/生成提前量），必须搜 lag 再取最优相关。

    返回 (best_r, best_p, best_lag)。零延迟直接算会严重低估真实同步性。
    """
    n = min(len(a), len(b))
    if n < 6:
        return 0.0, 1.0, 0
    a, b = a[:n], b[:n]
    if a.std() < 1e-9 or b.std() < 1e-9:
        return 0.0, 1.0, 0
    best = (0.0, 1.0, 0)
    for lag in range(-max_lag, max_lag + 1):
        if lag >= 0:
            x, y = a[lag:], b[:n - lag]
        else:
            x, y = a[:n + lag], b[-lag:]
        if len(x) < 6 or x.std() < 1e-9 or y.std() < 1e-9:
            continue
        r = float(np.corrcoef(x, y)[0, 1])
        if r <= best[0]:
            continue
        rng = np.random.default_rng(seed)
        null = [float(np.corrcoef(x, rng.permutation(y))[0, 1]) for _ in range(nperm)]
        p = (1 + sum(1 for v in null if v >= r)) / (nperm + 1)
        best = (r, p, lag)
    return best


def events(series, k=2.0):
    """峰值事件：高于 mean + k*std 的局部极大，做最小间隔合并。"""
    if series.std() < 1e-9:
        return []
    thr = series.mean() + k * series.std()
    idx = []
    for i in range(1, len(series) - 1):
        if series[i] >= thr and series[i] >= series[i - 1] and series[i] >= series[i + 1]:
            if not idx or i - idx[-1] > 2:
                idx.append(i)
    return idx


def syllable_hits(ev, env, tol=4):
    """音频能量峰值窗与张嘴事件的命中率。"""
    if not ev or env.size == 0:
        return 0, 0
    peak_thr = env.mean() + env.std()
    syl = [i for i in range(len(env)) if env[i] >= peak_thr]
    syl = [i for j, i in enumerate(syl) if j == 0 or i - syl[j - 1] > 2]
    if not syl:
        return 0, 0
    hit = sum(1 for s in syl if any(abs(e - s) <= tol for e in ev))
    return hit, len(syl)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    path = sys.argv[1]
    fps, teeth, boxes, grays = teeth_series(path)
    env = audio_rms(path, fps)
    r, p, lag = perm_p(teeth, env)
    # 事件检测与命中统计也在最优 lag 下对齐
    if lag >= 0:
        ev_series, env_al = teeth[lag:], env[:len(env) - lag]
    else:
        ev_series, env_al = teeth[:len(teeth) + lag], env[-lag:]
    ev = events(ev_series)
    hit, tot = syllable_hits(ev, env_al)
    md = 0.0
    if boxes and boxes[0] is not None and len(grays) > 1:
        x, y, w, h = boxes[0]
        r0, r1 = int(y + h * 0.60), int(y + h * 0.86)
        c0, c1 = int(x + w * 0.28), int(x + w * 0.72)
        diffs = [np.abs(grays[i][r0:r1, c0:c1].astype(float)
                        - grays[i - 1][r0:r1, c0:c1].astype(float)).mean()
                 for i in range(1, len(grays))]
        md = float(np.mean(diffs)) if diffs else 0.0
    verdict = "PASS" if (p < 0.05 and tot and hit / tot >= 0.40 and md >= 3.0) else "FAIL"
    out = {
        "video": path,
        "fps": fps,
        "frames": len(teeth),
        "teeth_r": round(r, 3),
        "p": round(p, 4),
        "lag": lag,
        "open_events": len(ev),
        "syllable_hits": f"{hit}/{tot}",
        "mouth_framediff": round(md, 1),
        "verdict": verdict,
    }
    if "--json" in sys.argv:
        print(json.dumps(out, ensure_ascii=False))
    else:
        print(f"{out['video'].split('/')[-1]}")
        print(f"  露齿vs音频 r={out['teeth_r']} lag={out['lag']}  p={out['p']}")
        print(f"  张开事件={out['open_events']}  音节命中={out['syllable_hits']}"
              f"  嘴区帧差={out['mouth_framediff']}")
        print(f"  => {out['verdict']}")


if __name__ == "__main__":
    main()
