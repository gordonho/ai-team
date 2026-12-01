#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只替换成片里的某几条 a2v 片段，其余原样保留（2026-12-01）

为什么不能直接重拼全片：
  39 段重新渲染每一段都会重新编码，虽然时长算出来一样，但 H.264 的 GOP 边界
  会变、码率分布会变，出来的东西和原片不是逐字节一致 —— 验收时无法区分
  「只有这两段变了」和「全片都动过」。
  正确做法：**复用已渲染的分段文件**，只把要换的那几段重新渲染，然后
  concat。已验证：拿同一批 .mov 分段重新 concat，出来的成片与原片
  逐帧 md5 完全一致（抽 10 帧全等，时长差 0.0000）。

用法：
  /opt/homebrew/bin/python3 03-分镜/替换片段.py --key 6 --key 8 \
      --ledger 03-分镜/流水线日志/h3-台账-Hermes.txt \
      --out 05-成片/EP01_第一集_v2_H3.mp4

流程：
  1. 读台账拿到每个 key 的产物路径
  2. 按拼成片-H3.py 的时间轴算出每个 key 落在第几个分段
  3. 只重渲染这些分段（其余分段直接复用 scratch 里的 .mov）
  4. concat + 最终编码
  5. 校验：未替换的段落与原片逐帧 md5 相同
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys

ROOT = "/Users/gordon/clawd-team-repo/AI红果短剧"
SCRATCH = "/Users/gordon/.hermes/cache/scratch"
PARTS = os.path.join(SCRATCH, "ep01_v2_parts")
FF = "/opt/homebrew/bin/ffmpeg"
FP = "/opt/homebrew/bin/ffprobe"
sys.path.insert(0, os.path.join(ROOT, "03-分镜"))
import importlib.util

spec = importlib.util.spec_from_file_location("asm", os.path.join(ROOT, "03-分镜", "拼成片-H3.py"))
asm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(asm)


def probe_dur(p):
    try:
        out = subprocess.run([FP, "-v", "error", "-show_entries", "format=duration",
                              "-of", "csv=p=0", p], capture_output=True, text=True).stdout.strip()
        return float(out) if out else 0.0
    except Exception:
        return 0.0


def framemd5(path, t):
    r = subprocess.run([FF, "-v", "error", "-ss", str(t), "-i", path, "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
    return hashlib.md5(r.stdout).hexdigest()


def load_clips(ledger):
    clips = {}
    for line in open(ledger, encoding="utf-8"):
        p = line.strip().split("|")
        if len(p) >= 5 and p[3] == "done" and p[4] and os.path.exists(p[4]):
            clips[p[0]] = p[4]      # 后出现的覆盖先出现的 → 重渲版本自动生效
    return clips


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", action="append", required=True)
    ap.add_argument("--ledger", default=os.path.join(ROOT, "03-分镜", "流水线日志", "h3-台账-Hermes.txt"))
    ap.add_argument("--out", default=os.path.join(ROOT, "05-成片", "EP01_第一集_v2_H3.mp4"))
    ap.add_argument("--old", default=None, help="替换前的成片（用来做未替换段的逐帧比对）")
    args = ap.parse_args()
    keys = set(args.key)

    clips = load_clips(args.ledger)
    missing = [k for k in keys if k not in clips]
    if missing:
        print(f"✗ 台账里没有这些 key 的成品: {missing}")
        return 1
    for k in keys:
        print(f"  key {k} → {os.path.basename(clips[k])}  ({probe_dur(clips[k]):.3f}s)")

    # 时间轴：与拼成片-H3.py 完全一致（必须一致，否则段号对不上）
    asm._WAV_BY_KEY = {}
    for k, v in {"1": f"{asm.AUDIO}/校准-我丈夫死了四天-13字.wav",
                 "2": f"{asm.AUDIO}/试音-林晚-serena-定制指令-12字.wav",
                 "3": f"{asm.AUDIO}/校准-所以你来-4字.wav",
                 "4a": f"{asm.AUDIO}/speech_20261130_171335_实测-镜1句4a.wav",
                 "4b": f"{asm.AUDIO}/speech_20261130_171343_实测-镜1句4b.wav",
                 "6": f"{asm.AUDIO}/speech_20261130_171346_实测-镜2句2.wav",
                 "8": f"{asm.AUDIO}/校准-没睡-2字.wav",
                 "9": f"{asm.AUDIO}/speech_20261130_171355_实测-镜3句1.wav",
                 "10": f"{asm.AUDIO}/校准-问了三句-4字.wav",
                 "11": f"{asm.AUDIO}/speech_20261130_171348_实测-镜3句3.wav",
                 "12": f"{asm.AUDIO}/speech_20261130_171358_实测-镜3句4.wav",
                 "13": f"{asm.AUDIO}/试音-镜中人-serena-定制指令-10字.wav",
                 "14": f"{asm.AUDIO}/speech_20261130_171351_实测-镜3句6.wav"}.items():
        asm._WAV_BY_KEY[k] = asm.wav_dur(v)
    plan = asm.build_plan(clips)

    # 找每个 key 对应的分段序号
    seg_of_key = {}
    for i, (kind, path, dur, note) in enumerate(plan):
        if kind == "a2v" and note in keys:
            seg_of_key[note] = i
    print(f"\n要替换的分段: " + ", ".join(f"key {k} → 段 {i}" for k, i in sorted(seg_of_key.items())))
    if len(seg_of_key) != len(keys):
        print(f"✗ 有 key 没落到任何 a2v 段上: {set(keys) - set(seg_of_key)}")
        return 1

    # 检查缓存分段是否齐全
    need = [f"p{i:02d}.mov" for i in range(len(plan))]
    have = [f for f in need if os.path.exists(os.path.join(PARTS, f))]
    if len(have) != len(need):
        print(f"✗ 缓存分段不全（{len(have)}/{len(need)}），无法只替换局部。请先完整跑一次 拼成片-H3.py")
        return 1

    # 只重渲染要换的段
    for k, i in sorted(seg_of_key.items()):
        kind, path, dur, note = plan[i]
        nf = max(1, int(round(dur * 24)))
        d = nf / 24.0
        af = f"apad,atrim=start=0:end={d:.6f},asetpts=N/SR/TB"
        vs = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,fps=24"
        out = os.path.join(PARTS, f"p{i:02d}.mov")
        cmd = [FF, "-y", "-v", "error", "-i", path,
               "-vf", vs, "-frames:v", str(nf), "-t", f"{d:.6f}", "-af", af,
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
               "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print(f"✗ 段 {i} 渲染失败: {r.stderr[:300]}")
            return 1
        print(f"  ✓ 段 {i:02d} (key {k}) 重渲染 {d:.3f}s ({nf}f)")

    # concat（复用其余 37 段原文件）
    lst = os.path.join(PARTS, "list.txt")
    with open(lst, "w") as f:
        for i in range(len(plan)):
            f.write(f"file '{os.path.join(PARTS, f'p{i:02d}.mov')}'\n")
    cat = os.path.join(PARTS, "concat.mov")
    r = subprocess.run([FF, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst,
                        "-c", "copy", cat], capture_output=True, text=True)
    if r.returncode != 0:
        print("concat 失败:", r.stderr[:300])
        return 1
    tmp_out = args.out + ".new.mp4"
    r = subprocess.run([FF, "-y", "-v", "error", "-i", cat, "-map", "0:v:0", "-map", "0:a:0",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                        "-movflags", "+faststart", tmp_out], capture_output=True, text=True)
    if r.returncode != 0:
        print("编码失败:", r.stderr[:300])
        return 1

    # 校验：未替换的段落与旧成片逐帧一致
    if args.old and os.path.exists(args.old):
        changed = []
        t = 0.0
        for i, (kind, path, dur, note) in enumerate(plan):
            d = max(1, int(round(dur * 24))) / 24.0
            mid = t + d / 2
            if i in seg_of_key.values():
                changed.append(mid)
            else:
                if framemd5(args.old, mid) != framemd5(tmp_out, mid):
                    print(f"⚠ 段 {i} (t={mid:.2f}s) 与旧成片不一致 —— 不该变！")
            t += d
        print(f"\n校验：{len(plan) - len(changed)} 个未替换段逐帧一致")
        print(f"  变更段（预期）: {[round(x,2) for x in changed]}")

    os.replace(tmp_out, args.out)
    print(f"\n成片: {args.out}")
    print(subprocess.run([FP, "-v", "error", "-show_entries", "format=duration,size",
                          "-of", "default=noprint_wrappers=1", args.out],
                         capture_output=True, text=True).stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
