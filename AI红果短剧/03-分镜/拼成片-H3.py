#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EP01 成片拼接 —— H3 a2v 版

按《剪辑稿.md》§3 的时间轴，把 H3 a2v 片段（带台词、有口型）+ 静帧段（无台词）
拼成 60 秒竖屏成片。

为什么必须自己拼：
  a2v 片段自带音轨（就是那条 WAV），静帧段没有声音。
  上一版成片（EP01_第一集_v1_先出片.mp4）是 LTX 时代拼的，嘴没张开，
  本版用 H3 重渲后必须重拼。

时间轴来自剪辑稿 §3（镜1 18.00s / 镜2 16.00s / 镜3 26.00s = 60.00s）。

用法：
  python3 03-分镜/拼成片-H3.py --dry     # 只打印时间轴，不渲染
  python3 03-分镜/拼成片-H3.py           # 渲染成片
"""
import argparse
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTDIR = os.path.join(ROOT, "05-成片")
STILLS = os.path.join(ROOT, "03-分镜", "stills", "out")
AUDIO = os.path.join(ROOT, "04-音频", "EP01")
LEDGER = os.path.join(ROOT, "03-分镜", "流水线日志", "h3-台账-Hermes.txt")
FF = "/opt/homebrew/bin/ffmpeg"

# 台账里 job → 产物路径
def load_clips():
    clips = {}
    if not os.path.exists(LEDGER):
        return clips
    for line in open(LEDGER, encoding="utf-8"):
        p = line.strip().split("|")
        if len(p) >= 5 and p[3] == "done" and p[4]:
            clips[p[0]] = p[4]
    return clips

# 时间轴：(类型, 引用, 时长s, 运镜说明)
#   a2v  = H3 片段（自带音轨），时长取 WAV 实际长度
#   still= 静帧（无声），按剪辑稿给的时长
#   black= 黑场
def timeline(clips):
    T = []
    # ---- 镜 1 · 18.00s ----
    T.append(("still", f"{STILLS}/STILL-02_v2.png", 2.00, "倒影晚半拍抬头（推 100→102%）"))   # 占位，实际见下
    return T


def wav_dur(path):
    try:
        out = subprocess.run(
            ["/opt/homebrew/bin/ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", path], capture_output=True, text=True).stdout.strip()
        return float(out) if out else 0.0
    except Exception:
        return 0.0


def clip_dur(path):
    """产物实际时长（ffprobe）。

    H3 的 a2v 段是按**音频实际长度**出片的，不是按提交的 a2v_frames
    （job-005 提交 124 帧，实际只出 36 帧/1.50 秒）。所以时间轴必须逐条
    ffprobe 实测，不能拿 WAV 长度、更不能按固定 5 秒排。
    """
    try:
        out = subprocess.run(
            ["/opt/homebrew/bin/ffprobe", "-v", "error", "-show_entries",
             "format=duration", "-of", "csv=p=0", path],
            capture_output=True, text=True).stdout.strip()
        return float(out) if out else 0.0
    except Exception:
        return 0.0


def build_plan(clips):
    """返回 [(kind, path_or_key, dur, note)]，时长按剪辑稿 §3"""
    P = []

    def a2v(key, dur=None):
        c = clips.get(key)
        if not c or not os.path.exists(c):
            return False
        # 时长取产物实测值（ffprobe），WAV 长度只作兜底
        d = dur if dur else (clip_dur(c) or wav_dur_for(key))
        P.append(("a2v", c, d, key))
        return True

    def still(png, dur, note):
        P.append(("still", png, dur, note))

    def black(dur, note="黑场"):
        P.append(("black", None, dur, note))

    # ---------- 镜 1 · 18.00s ----------
    # 0.00-1.60 i2v 整理领口（无台词）→ 暂无 i2v 素材，用 STILL-01 静帧顶
    still(f"{STILLS}/STILL-01_v1.png", 1.60, "镜1 开场（整理领口，静帧顶）")
    a2v("1");   still(f"{STILLS}/STILL-01_v1.png", 0.80, "停 0.80")
    a2v("2");   still(f"{STILLS}/STILL-01_v1.png", 1.20, "停 1.20")
    a2v("3");   still(f"{STILLS}/STILL-02_v2.png", 2.00, "倒影晚半拍抬头（STILL-02 推镜）")
    a2v("4a");  still(f"{STILLS}/STILL-04A_v1.png", 0.60, "气口 0.60")
    a2v("4b");  still(f"{STILLS}/STILL-04A_v1.png", 0.26, "切点 0.26")

    # ---------- 镜 2 · 16.00s ----------
    still(f"{STILLS}/STILL-05.png", 4.12, "镜2 进门站定（STILL-05 推镜）")
    # 句1 同事画外音：静帧 + 画外音轨（嘴闭合）
    P.append(("vo", f"{AUDIO}/speech_20261130_171400_实测-镜2句1.wav",
              wav_dur(f"{AUDIO}/speech_20261130_171400_实测-镜2句1.wav"), "镜2句1 同事画外"))
    still(f"{STILLS}/STILL-05.png", 0.80, "停 0.80")
    still(f"{STILLS}/STILL-05.png", 0.70, "空 0.70（慢半拍）")
    a2v("6");   still(f"{STILLS}/STILL-05.png", 1.20, "停 1.20")
    P.append(("vo", f"{AUDIO}/speech_20261130_171403_实测-镜2句3.wav",
              wav_dur(f"{AUDIO}/speech_20261130_171403_实测-镜2句3.wav"), "镜2句3 同事画外"))
    still(f"{STILLS}/STILL-05.png", 0.60, "停 0.60")
    a2v("8");   still(f"{STILLS}/STILL-05.png", 2.00, "纯留白 2.00")
    still(f"{STILLS}/STILL-05.png", 0.50, "切点 0.50（直接切黑）")

    # ---------- 镜 3 · 26.00s ----------
    still(f"{STILLS}/STILL-08_v2.png", 1.00, "镜3 建立 A 面")
    still(f"{STILLS}/STILL-09_v1.png", 1.00, "镜3 建立 B 面")
    a2v("9");   still(f"{STILLS}/STILL-08_v2.png", 1.00, "停 1.00")
    a2v("10");  still(f"{STILLS}/STILL-09_v1.png", 1.00, "停 1.00")
    a2v("11");  still(f"{STILLS}/STILL-09_v1.png", 1.10, "停 1.10")
    a2v("12");  still(f"{STILLS}/STILL-11_v3.png", 1.70, "笑僵在脸上（STILL-11）")
    a2v("13");  still(f"{STILLS}/STILL-10_v3.png", 1.20, "抬手贴镜面（静帧顶 i2v）")
    still(f"{STILLS}/STILL-10_v3.png", 1.80, "手停在脸侧 3cm")
    a2v("14");  black(0.50, "说完同帧黑")
    black(0.92, "黑场静默")

    return P

_WAV_BY_KEY = {}


def wav_dur_for(key):
    return _WAV_BY_KEY.get(key, 0.0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--out", default=os.path.join(OUTDIR, "EP01_第一集_v2_H3.mp4"))
    args = ap.parse_args()

    clips = load_clips()
    # key → WAV（用于取 a2v 段时长）
    wavmap = {
        "1": f"{AUDIO}/校准-我丈夫死了四天-13字.wav",
        "2": f"{AUDIO}/试音-林晚-serena-定制指令-12字.wav",
        "3": f"{AUDIO}/校准-所以你来-4字.wav",
        "4a": f"{AUDIO}/speech_20261130_171335_实测-镜1句4a.wav",
        "4b": f"{AUDIO}/speech_20261130_171343_实测-镜1句4b.wav",
        "6": f"{AUDIO}/speech_20261130_171346_实测-镜2句2.wav",
        "8": f"{AUDIO}/校准-没睡-2字.wav",
        "9": f"{AUDIO}/speech_20261130_171355_实测-镜3句1.wav",
        "10": f"{AUDIO}/校准-问了三句-4字.wav",
        "11": f"{AUDIO}/speech_20261130_171348_实测-镜3句3.wav",
        "12": f"{AUDIO}/speech_20261130_171358_实测-镜3句4.wav",
        "13": f"{AUDIO}/试音-镜中人-serena-定制指令-10字.wav",
        "14": f"{AUDIO}/speech_20261130_171351_实测-镜3句6.wav",
    }
    for k, v in wavmap.items():
        _WAV_BY_KEY[k] = wav_dur(v)

    plan = build_plan(clips)
    total = sum(d for _, _, d, _ in plan)
    print(f"=== EP01 v2 (H3) 时间轴：{len(plan)} 段，总时长 {total:.2f}s ===")
    miss = []
    for i, (kind, path, dur, note) in enumerate(plan):
        mark = ""
        if kind in ("a2v", "vo"):
            if not path or not os.path.exists(path):
                mark = "  ⚠ 缺文件"
                miss.append((i, kind, path))
        if kind == "still" and (not path or not os.path.exists(path)):
            mark = "  ⚠ 缺静帧"
            miss.append((i, kind, path))
        print(f"  {i:2d} {kind:5s} {dur:6.2f}s  {note}{mark}")
    if miss:
        print(f"\n⚠ {len(miss)} 段缺素材，无法渲染")
        return 1
    if args.dry:
        return 0
    print("\n渲染中…")
    return render(plan, args.out)


def render(plan, out_path):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = os.path.join("/Users/gordon/.hermes/cache/scratch", "ep01_v2_parts")
    os.makedirs(tmp, exist_ok=True)
    parts = []
    for i, (kind, path, dur, note) in enumerate(plan):
        p = os.path.join(tmp, f"p{i:02d}.mp4")
        if kind == "a2v":
            # 片段自带音轨；裁到 dur，补静音尾
            cmd = [FF, "-y", "-v", "error", "-i", path,
                   "-t", f"{dur:.3f}", "-vf", "scale=720:1280:force_original_aspect_ratio=increase,"
                   "crop=720:1280,fps=24",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                   "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                   "-t", f"{dur:.3f}", p]
        elif kind == "vo":
            cmd = [FF, "-y", "-v", "error", "-loop", "1", "-t", f"{dur:.3f}", "-i", path,
                   "-i", path,
                   "-vf", "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,fps=24",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                   "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                   "-shortest", p]
        elif kind == "still":
            # 静帧段补一条同规格的静音轨：concat 要求每段音轨参数一致，
            # 否则拼接后音画会逐渐漂。
            cmd = [FF, "-y", "-v", "error", "-loop", "1", "-t", f"{dur:.3f}", "-i", path,
                   "-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo",
                   "-vf", "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,fps=24",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                   "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                   "-shortest", p]
        else:  # black
            cmd = [FF, "-y", "-v", "error", "-f", "lavfi", "-i",
                   f"color=c=black:s=720x1280:r=24:d={dur:.3f}",
                   "-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                   "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                   "-shortest", p]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print(f"  ✗ 段 {i} ({kind}) 渲染失败: {r.stderr[:200]}")
            return 1
        parts.append(p)
        print(f"  ✓ {i:02d} {kind:5s} {dur:.2f}s")

    lst = os.path.join(tmp, "list.txt")
    with open(lst, "w") as f:
        for p in parts:
            f.write(f"file '{p}'\n")
    r = subprocess.run([FF, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst,
                        "-c", "copy", "-movflags", "+faststart", out_path],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print("拼接失败:", r.stderr[:400])
        return 1
    print(f"\n成片: {out_path}")
    probe = subprocess.run(["/opt/homebrew/bin/ffprobe", "-v", "error", "-show_entries",
                            "format=duration,size", "-of", "default=noprint_wrappers=1", out_path],
                           capture_output=True, text=True).stdout
    print(probe)
    return 0


if __name__ == "__main__":
    sys.exit(main())
