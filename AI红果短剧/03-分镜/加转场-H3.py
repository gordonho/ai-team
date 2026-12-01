#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在已验收成片上加镜间过渡（xfade），不重拼全片（2026-12-01）

为什么单独一个脚本、不动 拼成片-H3.py：
  Leader 明确要求「用我这版当底片去加，不要重拼」。所以本脚本吃的是
  已经拼好、已经验过音画对齐的成片，只在三个镜头边界上做交叉淡化。

三个设计点（都是踩出来的）：

1. **xfade 的 offset 是相对前一段的累积时间**，链式每多一处要再减一个 T。
   offset1 = d1 - T
   offset2 = (d1 + d2 - T) - T
   offset3 = (d1 + d2 + d3 - 2T) - T
   只减一次 T，后面几处就会错位，转场会出现在画面中间。

2. **音频只裁 B 侧（后一段）的头 T 秒，绝不交叉淡化**。
   xfade 的语义是：B 的前 T 帧被吃进 A 的后 T 帧的混合区，B 的其余部分
   往前挪了 T。所以正确的音频处理是
       音频 = A[0:len(A)] + B[T:len(B)]
   ——A 的音频**一个样本都不丢**，丢的是 B 的头 T 秒。
   本片三个 junction 的 B 侧全是静帧/黑场（静音），所以裁掉的是静音，
   一句台词都不会被吃掉。
   **交叉淡化（crossfade）会把这 T 秒做成 A尾+B头的混合，句6 的尾字会被
   淡入淡出削掉 —— 绝对不能这么做。**

3. **像素格式必须统一**。v3_动 里 15 段是 yuv420p（H.264 源）、24 段是
   yuv444p（PNG 源），xfade 会因为参数不一致报错。全片统一转 yuv420p
   ——a2v 段本来就是 420p（内容不变），静帧段从 444p 降下来，顺带解决
   解码时 "Reconfiguring filter graph because video parameters changed"
   的告警，也更兼容手机端。

用法：
  /opt/homebrew/bin/python3 03-分镜/加转场-H3.py --smoke          # 两段冒烟
  /opt/homebrew/bin/python3 03-分镜/加转场-H3.py                  # 三个 junction
"""
import argparse
import json
import os
import subprocess
import sys

FF = "/opt/homebrew/bin/ffmpeg"
FP = "/opt/homebrew/bin/ffprobe"
ROOT = "/Users/gordon/clawd-team-repo/AI红果短剧"
SCR = "/Users/gordon/.hermes/cache/scratch"
TRANS = 0.3

# 镜头边界（帧号，来自剪辑稿 §3 的时间轴）：
#   帧 0    – 430   镜1（开场整理领口 + 5 条台词 + 倒影抬头）
#   帧 431  – 813   镜2（进门站定 + 4 条台词 + 画外音）
#   帧 814  – 1402  镜3（建立 A/B 面 + 6 条台词 + 手穿镜面）
#   帧 1403 – 1436  黑场（说完同帧黑 0.50 + 黑场静默 0.92）
JUNCTIONS = [
    ("镜1→镜2", 0, 431),
    ("镜2→镜3", 1, 814),
    ("镜3→黑场", 2, 1403),
]
FPS = 24


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def probe(path):
    out = sh([FP, "-v", "error", "-show_entries",
              "format=duration,nb_streams", "-show_entries",
              "stream=codec_type,width,height,nb_frames,pix_fmt",
              "-of", "json", path]).stdout
    return json.loads(out)


def cut_chunks(src, cuts, dst_dir):
    """把成片按帧号切成 n 段（重编码，统一 yuv420p）。返回 [(name, dur_sec)]"""
    os.makedirs(dst_dir, exist_ok=True)
    info = probe(src)
    total_frames = int(info["streams"][0]["nb_frames"])
    bounds = [0] + [c[2] for c in cuts] + [total_frames]
    chunks = []
    for i in range(len(bounds) - 1):
        f0, f1 = bounds[i], bounds[i + 1]
        n = f1 - f0
        ss = f0 / FPS
        p = os.path.join(dst_dir, f"c{i}.mov")
        # -ss 放在 -i 之后（精确到帧）；音频同步切
        # ⚠ -frames:v 只限制视频，不限制音频：不加 -t 的话每段会带上
        #   「从这一帧到文件结尾」的全部音频，拼起来音频会远长于视频
        #   （实测：帧数对、总时长不对）。所以 -t 必须给，两流等长。
        cmd = [FF, "-y", "-v", "error", "-i", src, "-ss", f"{ss:.6f}",
               "-t", f"{n / FPS:.6f}", "-frames:v", str(n),
               "-vf", f"scale=720:1280,fps={FPS},format=yuv420p,setsar=1",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
               "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", p]
        r = sh(cmd)
        if r.returncode != 0:
            print(f"✗ 切段 {i} 失败: {r.stderr[:400]}")
            return None
        d = probe(p)
        chunks.append((p, n / FPS, n))
        print(f"  ✓ 段{i}: 帧 {f0}–{f1 - 1} ({n} 帧, {n / FPS:.3f}s)")
    return chunks


def build_xfade(chunks, out_path, n_trans):
    """链式 xfade + 音频按 B 侧裁头。"""
    T = TRANS
    # 各段时长
    durs = [c[1] for c in chunks]
    # xfade 的 offset：相对前一段累积，每处多减一个 T
    offsets = []
    acc = 0.0
    for i in range(n_trans):
        acc = acc + durs[i] - T if i > 0 else durs[i] - T
        offsets.append(acc)
        acc += T  # 下一段的起点 = 上一段结束处
    # 上面写法等价于：offset_k = sum(durs[:k+1]) - (k+1)*T
    offsets = [sum(durs[: k + 1]) - (k + 1) * T for k in range(n_trans)]

    fc = []
    for i, (p, d, n) in enumerate(chunks):
        fc.append(f"[{i}:v]scale=720:1280,fps={FPS},format=yuv420p,setsar=1,settb=AVTB[v{i}]")
    prev = "v0"
    for k in range(n_trans):
        nxt = f"v{k + 1}"
        out = f"x{k}"
        fc.append(f"[{prev}][{nxt}]xfade=transition=fade:duration={T}:offset={offsets[k]:.6f}[{out}]")
        prev = out
    fc.append(f"[{prev}]null[vout]")

    # 音频：A 侧全留；B 侧裁掉头 T 秒（B 都是静音段，裁掉不丢台词）
    for i, (p, d, n) in enumerate(chunks):
        start = T if i > 0 else 0.0
        fc.append(f"[{i}:a]atrim=start={start:.6f},asetpts=N/SR/TB[a{i}]")
    fc.append("".join(f"[a{i}]" for i in range(len(chunks))) +
              f"concat=n={len(chunks)}:v=0:a=1[aout]")

    cmd = [FF, "-y", "-v", "error"]
    for p, d, n in chunks:
        cmd += ["-i", p]
    cmd += ["-filter_complex", ";".join(fc), "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart", out_path]
    r = sh(cmd)
    if r.returncode != 0:
        print("✗ xfade 失败:", r.stderr[:800])
        return None
    return offsets


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=os.path.join(ROOT, "05-成片", "EP01_第一集_v3_动.mp4"))
    ap.add_argument("--out", default=os.path.join(ROOT, "05-成片", "EP01_第一集_v4_转场.mp4"))
    ap.add_argument("--smoke", action="store_true", help="只做前两个 junction 的冒烟测试")
    ap.add_argument("--work", default=os.path.join(SCR, "xfade_work"))
    args = ap.parse_args()

    cuts = JUNCTIONS[:2] if args.smoke else JUNCTIONS
    n_trans = len(cuts)

    info = probe(args.src)
    total_frames = int(info["streams"][0]["nb_frames"])
    src_dur = float(info["format"]["duration"])
    print(f"=== 底片 {os.path.basename(args.src)} ===")
    print(f"  {total_frames} 帧 / {src_dur:.3f}s / pix_fmt={info['streams'][0].get('pix_fmt')}")
    print(f"  过渡 {n_trans} 处 × {TRANS}s")

    print("\n切段…")
    chunks = cut_chunks(args.src, cuts, args.work)
    if not chunks:
        return 1

    print("\nxfade…")
    offsets = build_xfade(chunks, args.out, n_trans)
    if offsets is None:
        return 1
    print("  offset: " + ", ".join(f"{JUNCTIONS[k][0]}={offsets[k]:.3f}" for k in range(n_trans)))

    o = probe(args.out)
    od = float(o["format"]["duration"])
    of = int(o["streams"][0]["nb_frames"])
    print(f"\n=== 结果 ===")
    print(f"  底片 {src_dur:.3f}s → 成片 {od:.3f}s   差 {od - src_dur:+.3f}s")
    print(f"  预期 {src_dur:.3f} - {n_trans}×{TRANS} = {src_dur - n_trans * TRANS:.3f}s")
    print(f"  帧数 {of}  pix_fmt={o['streams'][0].get('pix_fmt')}")
    print(f"  {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
