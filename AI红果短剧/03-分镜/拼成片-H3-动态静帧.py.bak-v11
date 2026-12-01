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
OUT_I2V = "/Users/gordon/clawd/media/out"
# i2v 动态段交付副本（720x1280 原生、无音轨）
I2V = {
    "01":  os.path.join(OUT_I2V, "段01_开场整理领口_i2v_draft3s.mp4"),
    "02":  os.path.join(OUT_I2V, "段02_镜1倒影抬头_i2v_draft3s.mp4"),
    "11":  os.path.join(OUT_I2V, "段11_镜3笑僵_i2v_draft3s.mp4"),
    # 09 用慢版重渲（j-1a23133062e-027）：旧版帧差峰值 5.26、大小交替（抖碎）；
    # 慢版峰值 1.98、曲线平滑单调，帧 41 后基本静止。手部区域清晰度还略高（12.9 vs 11.6）。
    "09":  os.path.join(OUT_I2V, "段09_镜3抬手贴镜_i2v_draft3s_slow.mp4"),
    "10a": os.path.join(OUT_I2V, "段10a_镜3掌穿出_i2v_draft3s.mp4"),
}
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
        P.append(("a2v", c, d, key, 0.0))
        return True

    def i2v(path, dur, note, start=0.0):
        """i2v 动态段：H3 产物 720x1280 原生、无音轨，靠 anullsrc 垫静音。
        时长按 nf/24 整帧算，不拿源片 3.0417s 直接用 —— 时间轴是算的，不是量的。
        start：从源片第几秒起取。前 0.8–1.0s 是引擎的起势（几乎静止，
        动作还没起来），直接取 0 会剪出一段「先不动再突然动」。
        起始点决定「动作在坑位里落在哪一帧」，所以必须显式给出。"""
        P.append(("i2v", path, dur, note, start))

    def still(png, dur, note):
        P.append(("still", png, dur, note, 0.0))

    def black(dur, note="黑场"):
        P.append(("black", None, dur, note, 0.0))

    # ---------- 镜 1 · 18.00s ----------
    # 0.00-1.60 i2v 整理领口（无台词）→ 暂无 i2v 素材，用 STILL-01 静帧顶
    i2v(I2V["01"], 1.60, "镜1 开场整理领口（i2v draft3s，源 0.90s 起取 38 帧）", 0.90)
    a2v("1");   still(f"{STILLS}/STILL-01_v1.png", 0.80, "停 0.80")
    a2v("2");   still(f"{STILLS}/STILL-01_v1.png", 1.20, "停 1.20")
    a2v("3");   i2v(I2V["02"], 2.00, "倒影晚半拍抬头（i2v draft3s，源 1.05s 起取 48 帧）", 1.05)
    a2v("4a");  still(f"{STILLS}/STILL-04A_v1.png", 0.60, "气口 0.60")
    a2v("4b");  still(f"{STILLS}/STILL-04A_v1.png", 0.26, "切点 0.26")

    # ---------- 镜 2 · 16.00s ----------
    still(f"{STILLS}/STILL-05.png", 4.12, "镜2 进门站定（STILL-05 推镜）")
    # 句1 同事画外音：静帧 + 画外音轨（嘴闭合）
    # ⚠ vo 的 path 必须是 (静帧, WAV) 二元组：画外音是「一张静帧顶着 WAV」，
    #   不是把 WAV 当视频输入（WAV 没有视频流，-loop 1 会直接失败）。
    _vo5 = f"{AUDIO}/speech_20261130_171400_实测-镜2句1.wav"
    P.append(("vo", (f"{STILLS}/STILL-05.png", _vo5), wav_dur(_vo5), "镜2句1 同事画外（静帧+画外音）", 0.0))
    still(f"{STILLS}/STILL-05.png", 0.80, "停 0.80")
    still(f"{STILLS}/STILL-05.png", 0.70, "空 0.70（慢半拍）")
    a2v("6");   still(f"{STILLS}/STILL-05.png", 1.20, "停 1.20")
    _vo7 = f"{AUDIO}/speech_20261130_171403_实测-镜2句3.wav"
    P.append(("vo", (f"{STILLS}/STILL-05.png", _vo7), wav_dur(_vo7), "镜2句3 同事画外（静帧+画外音）", 0.0))
    still(f"{STILLS}/STILL-05.png", 0.60, "停 0.60")
    a2v("8");   still(f"{STILLS}/STILL-05.png", 2.00, "纯留白 2.00")
    still(f"{STILLS}/STILL-05.png", 0.50, "切点 0.50（直接切黑）")

    # ---------- 镜 3 · 26.00s ----------
    still(f"{STILLS}/STILL-08_v2.png", 1.00, "镜3 建立 A 面")
    still(f"{STILLS}/STILL-09_v1.png", 1.00, "镜3 建立 B 面")
    a2v("9");   still(f"{STILLS}/STILL-08_v2.png", 1.00, "停 1.00")
    a2v("10");  still(f"{STILLS}/STILL-09_v1.png", 1.00, "停 1.00")
    a2v("11");  still(f"{STILLS}/STILL-09_v1.png", 1.10, "停 1.10")
    a2v("12");  i2v(I2V["11"], 1.50, "笑僵在脸上（i2v draft3s，源 0.90s 起取 36 帧）", 0.90)
    a2v("13");  i2v(I2V["09"], 1.50, "抬手，掌心贴镜面内侧（i2v draft3s，源 0.10s 起取 36 帧，§3.4 15.76-17.26）", 0.10)
    i2v(I2V["10a"], 1.50, "掌穿出，越过镜框边缘（i2v draft3s，源 0.55s 起取 36 帧，§3.4 17.26-19.26）", 0.55)
    still(f"{STILLS}/STILL-10_v2.png", 1.80, "手停在脸侧 3cm")
    a2v("14");  black(0.50, "说完同帧黑")
    black(0.92, "黑场静默")

    return P

_WAV_BY_KEY = {}


def wav_dur_for(key):
    return _WAV_BY_KEY.get(key, 0.0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--out", default=os.path.join(OUTDIR, "EP01_第一集_v3_动.mp4"))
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
    total = sum(ent[2] for ent in plan)
    print(f"=== EP01 v2 (H3) 时间轴：{len(plan)} 段，总时长 {total:.2f}s ===")
    miss = []
    for i, ent in enumerate(plan):
        kind, path, dur, note = ent[0], ent[1], ent[2], ent[3]
        mark = ""
        if kind == "vo":
            vpng, vwav = path
            if not (vpng and os.path.exists(vpng) and vwav and os.path.exists(vwav)):
                mark = "  ⚠ 缺素材"
                miss.append((i, kind, path))
        elif kind in ("a2v", "i2v"):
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



def still_vf(nf, dur, seed=0):
    """静帧加运动：慢推 + 呼吸。返回 ffmpeg -vf 链。

    zoompan 在放大的画布上推，避免抖；呼吸用缩放微调制。
    推镜幅度依剪辑稿：短段 2~3%，长段 4~8%，按段长自适应。
    """
    # 基准放大倍数：先放大到 2x 再 zoompan，抗锯齿更稳
    if dur >= 4.0:
        z_start, z_end = 1.00, 1.08      # 长段：8% 推
    elif dur >= 2.0:
        z_start, z_end = 1.00, 1.05      # 中段：5%
    else:
        z_start, z_end = 1.00, 1.03      # 短段：3%
    # 呼吸：±0.4% 缩放，周期约 4s
    zexpr = (f"{z_start}+({z_end}-{z_start})*on/{max(nf-1,1)}"
             f"+0.004*sin(on/24/4*2*PI)")
    vf = (f"scale=1440:2560:force_original_aspect_ratio=increase,"
          f"crop=1440:2560,"
          f"zoompan=z='{zexpr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
          f":d=1:s=720x1280:fps=24")
    return vf

def render(plan, out_path):
    """拼片。

    两条硬约束（都是实测踩出来的，2026-12-01）：
    1. 分段用 PCM 装 .mov，不要 AAC —— AAC 每段带 1024 样本编码器延迟
       （48k 下 21.3ms），39 段 concat -c copy 会累积成 ~0.8s 音频漂移，
       后段口型全部错位。AAC 只在成片那一步编一次。
    2. 每段的**视频帧数与音频样本数必须严格相等** —— 帧数取整到 24fps
       （nf = round(dur*24)，实际时长 d = nf/24），音频用 apad+atrim 强制
       补/裁到正好 d 秒。否则每段差几毫秒，40 秒累积又能飘掉 0.3s。
    """
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = os.path.join("/Users/gordon/.hermes/cache/scratch", "ep01_v2_parts_oa")
    os.makedirs(tmp, exist_ok=True)
    # 全局叠化时长：ican 2026-12-01 19:15 拍板「按建议走应急版」——
    # 每个衔接点 0.4s 交叉淡化，代价是总长缩短约 31×0.4/2≈6s。
    # 环境变量 XFADE 可覆盖（0 表示硬切）。
    TRANS = float(os.environ.get("XFADE", "0.333"))
    # 转场会让总长缩短：每个 xfade 吃掉 TRANS/2 的重叠，两端各半。
    # 所以每段（除最后一段）多渲 TRANS/2 的余量，拼接后总长仍等于剪辑稿。
    no_trans = os.environ.get("NO_TRANS") == "1"
    trans_at = [] if no_trans else [
        i for i in range(len(plan) - 1)
        if plan[i][0] != "black" and plan[i + 1][0] != "black"]
    # 每个 xfade 让总长净减 TRANS（转场区重叠）。要让拼接后总长仍等于剪辑稿，
    # 给每段补回 TRANS 的余量：补在**前一段**（转场发生处），最后一段不补。
    # 补出来的余量靠分段时的 tpad（克隆末帧）实现 —— a2v 源片短，-frames:v
    # 给不满 nf 帧，必须用 tpad 补。
    # NO_TRANS 时不补 pad（没有转场要抵消）
    pad = {i: (0.0 if no_trans else (TRANS if i in trans_at else 0.0)) for i in range(len(plan))}
    parts = []
    for i, ent in enumerate(plan):
        kind, path, dur, note = ent[0], ent[1], ent[2], ent[3]
        p = os.path.join(tmp, f"p{i:02d}.mov")
        nf = max(1, int(round((dur + pad[i]) * 24)))
        d = nf / 24.0                      # 实际时长：整帧（含转场余量）
        af = f"apad,atrim=start=0:end={d:.6f},asetpts=N/SR/TB"
        vs = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,fps=24"
        if kind == "a2v":
            # ⚠ a2v 段的源片比要渲的 nf 短（补转场余量后更短）。`-t` 会让
            # ffmpeg 在源用尽时提前结束，输出比 nf 少一截（实测少 0.333s/段，
            # 12 个 a2v 段全错 → 链式 xfade 的 offset 累积错位、视频流被截断）。
            # 解法：`-frames:v nf` 控视频帧数，音频靠 apad 补足，用 -shortest
            # 收尾（去掉 -t，避免源尽即止）。
            # a2v 段的源片比 nf 短（补转场余量后更短）。`-frames:v nf` 只给
            # 源能提供的帧数，源用尽即止 → 分段比 nf 短 0.333s，12 个 a2v 段
            # 全错 → 链式 xfade offset 累积错位、视频流被截断。
            # 解法：tpad 把视频补到 nf 帧（克隆末帧），音频靠 apad 补足，
            # 两条流各自定长 d 秒。
            cmd = [FF, "-y", "-v", "error", "-i", path,
                   "-vf", f"{vs},tpad=stop_mode=clone:stop_duration={d:.3f}",
                   "-frames:v", str(nf),
                   "-af", af,
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                   "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", p]
        elif kind == "vo":
            vpng, vwav = path
            cmd = [FF, "-y", "-v", "error", "-loop", "1", "-t", f"{d:.6f}", "-i", vpng,
                   "-i", vwav,
                   "-vf", still_vf(nf, d), "-frames:v", str(nf), "-t", f"{d:.6f}",
                   "-af", af,
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                   "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", p]
        elif kind == "i2v":
            # 源片 73 帧/3.0417s，目标 nf 帧。短则 tpad 克隆末帧，长则 trim。
            # i2v 没有音轨，用 anullsrc 垫，保证每段「帧数=样本数」不变式。
            st = float(ent[4] or 0.0)
            cmd = [FF, "-y", "-v", "error", "-ss", f"{st:.4f}", "-i", path,
                   "-f", "lavfi", "-t", f"{d:.6f}", "-i", "anullsrc=r=48000:cl=stereo",
                   "-vf", f"{vs},tpad=stop_mode=clone:stop_duration={d:.3f}",
                   "-frames:v", str(nf),
                   "-af", af,
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                   "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", p]
        elif kind == "still":
            cmd = [FF, "-y", "-v", "error", "-loop", "1", "-t", f"{d:.6f}", "-i", path,
                   "-f", "lavfi", "-t", f"{d:.6f}", "-i", "anullsrc=r=48000:cl=stereo",
                   "-vf", still_vf(nf, d), "-frames:v", str(nf), "-t", f"{d:.6f}",
                   "-af", af,
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                   "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", p]
        else:  # black
            cmd = [FF, "-y", "-v", "error", "-f", "lavfi", "-i",
                   f"color=c=black:s=720x1280:r=24:d={d:.6f}",
                   "-f", "lavfi", "-t", f"{d:.6f}", "-i", "anullsrc=r=48000:cl=stereo",
                   "-frames:v", str(nf), "-t", f"{d:.6f}",
                   "-af", af,
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                   "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", p]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print(f"  ✗ 段 {i} ({kind}) 渲染失败: {r.stderr[:300]}")
            return 1
        parts.append(p)
        print(f"  ✓ {i:02d} {kind:5s} {d:.3f}s ({nf}f)")

    # --no-trans：跳过 xfade，只渲分段 + 硬切 concat，产出「底片」。
    # 底片留给加转场-H3.py 单独加镜间过渡（那边只做 3 处镜级过渡，
    # 音频只裁 B 侧不交叉淡化，台词零损失 —— 全片 36 处叠化会把每句
    # 台词头尾都淡化掉，是错的）。
    # --- 镜头过渡：xfade 链式叠化（Owner 批「没有镜头的切换跟过渡」）---
    # 硬切 concat 观感生硬。每个切点给一段 8 帧（0.333s）叠化。
    # 黑场前后不叠化（黑场本来就是硬切语义）。
    cat = os.path.join(tmp, "concat.mov")
    if not trans_at:
        lst = os.path.join(tmp, "list.txt")
        with open(lst, "w") as f:
            for pp in parts:
                f.write(f"file '{pp}'\n")
        r = subprocess.run([FF, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst,
                            "-c", "copy", cat], capture_output=True, text=True)
        if r.returncode != 0:
            print("拼接失败:", r.stderr[:400])
            return 1
    else:
        durs = []
        for i, ent in enumerate(plan):
            kind, path, dur, note = ent[0], ent[1], ent[2], ent[3]
            durs.append(max(1, int(round((dur + pad[i]) * 24))) / 24.0)
        cmd = [FF, "-y", "-v", "error"]
        for pp in parts:
            cmd += ["-i", pp]
        # xfade 的 offset 是**相对被融合的那条流自身的时间轴**。
        # 链式叠加时，acc 流的时长 = 已累计长度 - 已消耗的重叠；
        # 新一段的 offset 必须落在 acc 流时长之内，否则 xfade 输出被截断
        # （踩过一次：offset 用累计总长，链到第 3 段就越界，视频流只剩 4.7s）。
        # xfade 的 offset 语义（实测）：**相对第一条流**，转场从 offset 开始，
        # 第二条流的剩余部分接在转场之后。
        #   L0 = durs[0]
        #   第 i 段：offset = L_acc - TRANS（在 acc 末尾开转场）
        #            输出长度 L_new = offset + TRANS + durs[i] - TRANS = offset + durs[i]
        #   ⇒ L_new = L_acc - TRANS + durs[i]（每加一段净减 TRANS）
        # 踩过的坑：offset 写成「累计总长 - TRANS/2」→ 链到第 3 段就越界，
        # 输出视频流被截断（3.0s / 72 帧，而期望 6.3s）。
        filters = []
        acc = "0:v"
        L = durs[0]
        for i in range(1, len(parts)):
            off = L - TRANS
            filters.append(f"[{acc}][{i}:v]xfade=transition=fade:"
                           f"duration={TRANS:.3f}:offset={off:.3f}[v{i}]")
            acc = f"v{i}"
            L = off + durs[i]
        # 音频同步缩短：各段 atrim 到自身时长 → concat → atrim 到视频总长
        total_v = L
        achain = []
        for i in range(len(parts)):
            achain.append(f"[{i}:a]atrim=0:{durs[i]:.6f},asetpts=N/SR/TB[a{i}]")
        acat = "".join(f"[a{i}]" for i in range(len(parts)))
        filters_all = filters + achain + [
            f"{acat}concat=n={len(parts)}:v=0:a=1[aout]",
            f"[aout]atrim=0:{total_v:.6f},asetpts=N/SR/TB[aout2]",
        ]
        cmd += ["-filter_complex", ";".join(filters_all), "-map", f"[{acc}]",
                "-map", "[aout2]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", cat]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print("xfade 拼接失败:", r.stderr[:600])
            return 1
        print(f"  过渡: {len(trans_at)} 个切点 × {TRANS:.2f}s 叠化")
    # 最终编码：视频流 copy（不重压），音频 PCM → AAC 只编一次（延迟恒定，不再累积）
    r = subprocess.run([FF, "-y", "-v", "error", "-i", cat,
                        "-map", "0:v:0", "-map", "0:a:0",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                        "-ar", "48000", "-ac", "2", "-movflags", "+faststart", out_path],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print("封装失败:", r.stderr[:400])
        return 1
    print(f"\n成片: {out_path}")
    probe = subprocess.run(["/opt/homebrew/bin/ffprobe", "-v", "error", "-show_entries",
                            "format=duration,size", "-of", "default=noprint_wrappers=1", out_path],
                           capture_output=True, text=True).stdout
    print(probe)
    return 0


if __name__ == "__main__":
    sys.exit(main())
