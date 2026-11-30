#!/usr/bin/env python3
"""选 i2v 锚帧：从前一段 clip 里挑一张「正在说话、嘴张开」的帧，导出成 PNG。

背景（红线 15）：锚在闭嘴静默帧上，下一段的前两秒会延续「嘴闭着」的状态，
第一句就变成闭着嘴说。必须锚在说话中间（动嘴）的帧上。

判据与 scripts/lipsync_check.py 同一套：
  - OpenCV 正脸级联，每秒找一次脸
  - 取脸框下三分之一，统计比该框中位数暗 40 以上的像素占比 = 嘴张开程度
  - 再用 ffmpeg 取 16k 单声道 RMS，只有 RMS 有能量的帧才算「正在说话」

用法：
  python3 选锚帧.py <上一段.mp4> <输出.png> [--window 2.0] [--min-open 0.12]

--window  只在视频末尾 N 秒里找（默认 2.0）。要「上一段最后一句还没说完」的位置，
          把 window 调大；默认只在片尾找，因为切点通常在末尾。
--min-open 嘴张开程度的下限，低于这个值不算动嘴帧（默认 0.12）。
"""
import os
import subprocess
import sys

import cv2
import numpy as np

FF = os.environ.get("LTX_FFMPEG") or "/opt/homebrew/bin/ffmpeg"


def ffmpeg():
    if os.path.exists(FF):
        return FF
    for c in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg",
              os.path.expanduser("~/Library/Application Support/Phosphene/runtime/bin/ffmpeg")):
        if os.path.exists(c):
            return c
    return "ffmpeg"


def mouth_open_series(path):
    """每帧的嘴张开程度（0..1）。用正脸级联定位脸，取下三分之一。"""
    casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    series, box, i = [], None, 0
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        if box is None or i % int(fps) == 0:
            f = casc.detectMultiScale(g, 1.1, 5, minSize=(80, 80))
            if len(f):
                box = max(f, key=lambda b: b[2] * b[3])
        if box is None:
            series.append(np.nan)
        else:
            x, y, w, h = box
            roi = g[y + int(h * 0.62): y + h, x + int(w * 0.25): x + int(w * 0.75)]
            if roi.size == 0:
                series.append(np.nan)
            else:
                thr = np.median(roi) - 40
                series.append(float((roi < thr).mean()))
        i += 1
    cap.release()
    return np.array(series, dtype=float), fps


def rms_series(path, n, fps):
    p = subprocess.run([ffmpeg(), "-v", "error", "-i", path, "-vn", "-ac", "1",
                        "-ar", "16000", "-f", "s16le", "-"],
                       capture_output=True, check=True).stdout
    a = np.frombuffer(p, np.int16).astype(np.float32) / 32768
    spf = max(int(16000 / fps), 1)
    out = np.zeros(n, dtype=float)
    for j in range(n):
        seg = a[j * spf:(j + 1) * spf]
        if len(seg):
            out[j] = float(np.sqrt(np.mean(seg ** 2) + 1e-12))
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    window, min_open = 2.0, 0.12
    for a in sys.argv[1:]:
        if a.startswith("--window"):
            window = float(a.split("=", 1)[1]) if "=" in a else float(sys.argv[sys.argv.index(a) + 1])
        if a.startswith("--min-open"):
            min_open = float(a.split("=", 1)[1]) if "=" in a else float(sys.argv[sys.argv.index(a) + 1])
    if len(args) < 2:
        print(__doc__)
        return 2
    src, dst = args[0], args[1]

    open_s, fps = mouth_open_series(src)
    n = len(open_s)
    if n == 0:
        print("读不到帧", file=sys.stderr)
        return 1
    rms = rms_series(src, n, fps)
    voice = rms > max(0.02, np.percentile(rms, 55))

    start = max(0, n - int(window * fps))
    best, best_score = None, -1.0
    for i in range(start, n):
        if np.isnan(open_s[i]):
            continue
        score = open_s[i] + (0.05 if voice[i] else 0.0)
        if score > best_score:
            best_score, best = score, i

    if best is None:
        print("窗口内没有可用帧", file=sys.stderr)
        return 1
    # 末帧闭嘴检查（红线 15 的前置）：最后 5 帧嘴张开越小越好
    tail = open_s[max(0, n - 5):]
    tail = tail[~np.isnan(tail)]
    tail_mean = float(tail.mean()) if len(tail) else float("nan")
    print(f"末5帧嘴张开均值 {tail_mean:.3f}  " +
          ("（闭嘴，可直接作为下一段首帧）" if tail_mean < 0.05 else
           "（仍开着，下一段首帧必须改用 --window 找到的说话帧）"))
    if open_s[best] < min_open:
        print(f"警告：窗口内最开的一张嘴张开度只有 {open_s[best]:.3f} < {min_open}，"
              f"这段没有真正的动嘴帧；扩大 --window 或换一段。", file=sys.stderr)

    t = best / fps
    subprocess.run([ffmpeg(), "-v", "error", "-y", "-i", src, "-vf", f"select=eq(n\\,{best})",
                    "-vsync", "0", "-frames:v", "1", dst], check=True)
    print(f"锚帧已导出 {dst}  frame={best}/{n}  t={t:.2f}s  "
          f"嘴张开={open_s[best]:.3f}  有声={bool(voice[best])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
