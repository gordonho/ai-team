#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""看帧工具 —— 把一段视频拼成时间序列接触表，一眼看拖影从哪一帧开始。

为什么需要它：**拖影没有便宜的量化闸门。** 试过三个指标都分不开
（运动区清晰度比、早段冲击度、帧差曲线平滑度）—— 段09（明显糊）和段10a（好）
在任何一个指标上都不分上下，段01 甚至和段09 一样「冲得猛」。
唯一可靠的是用眼睛看帧序。工具的职责是把「看」的成本降到一张图。

用法：
    python3 看帧.py <视频>                      # 自动取 12 帧铺 4×3
    python3 看帧.py <视频> 起始帧 结束帧        # 指定区间，自动算帧数
    python3 看帧.py <视频> 0 29 --cols 4        # 指定区间和列数

输出：拼图写到 scratch，路径打印出来。
"""
import os
import subprocess
import sys

FF = "/opt/homebrew/bin/ffmpeg"
FP = "/opt/homebrew/bin/ffprobe"
SCRATCH = "/Users/gordon/.hermes/cache/scratch"


def frame_count(path):
    """帧数。用 ffprobe 的 -count_frames（ffmpeg 直接 -show_entries 拿不到）。"""
    r = subprocess.run([FP, "-v", "error", "-count_frames", "-select_streams", "v:0",
                        "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", path],
                       capture_output=True, text=True).stdout.strip()
    try:
        return int(r)
    except Exception:
        return 0


def build(path, start, end, cols, tile_h=480):
    n = end - start + 1
    if n < 1:
        raise SystemExit("区间为空")
    rows = (n + cols - 1) // cols
    tile = "%dx%d" % (cols, rows)
    # 等间隔取帧
    if n <= cols * rows:
        idxs = list(range(start, end + 1))
        # 补齐最后一格（重复最后一帧，避免黑格）
        while len(idxs) < cols * rows:
            idxs.append(idxs[-1])
    else:
        idxs = [start + round(i * (end - start) / (cols * rows - 1)) for i in range(cols * rows)]
    sel = "+".join("eq(n\\,%d)" % i for i in idxs)
    out = os.path.join(SCRATCH, "接触表_%s.png" % os.path.basename(path).replace(".mp4", ""))
    cmd = [FF, "-y", "-v", "error", "-i", path, "-vf",
           "select='%s',scale=-1:%d,tile=%s" % (sel, tile_h, tile),
           "-frames:v", "1", out]
    subprocess.run(cmd, check=True)
    return out, idxs


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 64
    path = sys.argv[1]
    total = frame_count(path)
    args = [a for a in sys.argv[2:] if not a.startswith("--")]
    cols = 4
    if "--cols" in sys.argv:
        cols = int(sys.argv[sys.argv.index("--cols") + 1])
    if len(args) >= 2:
        start, end = int(args[0]), int(args[1])
    else:
        start, end = 0, max(total - 1, 0)
    end = min(end, max(total - 1, 0))
    out, idxs = build(path, start, end, cols)
    print("总帧数 %d" % total)
    print("取帧区间 %d–%d" % (start, end))
    print("格子对应帧号: %s" % idxs)
    print("拼图: %s" % out)
    print()
    print("看这张图要回答的三个问题：")
    print("  1) 运动物体从第几格开始出现重影/拖影/涂抹？")
    print("  2) 脸有没有变形、五官有没有糊成一团？")
    print("  3) 手/肢体有没有多指、多肢、断裂？")
    return 0


if __name__ == "__main__":
    sys.exit(main())
