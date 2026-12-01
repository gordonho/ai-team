#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""逐帧精确比对：按帧序号对齐（不按时间戳采样，避免 -ss 落在不同帧上的假差异）。"""
import subprocess
import sys

FF = "/opt/homebrew/bin/ffmpeg"
ROOT = "/Users/gordon/clawd-team-repo/AI红果短剧"
V = ROOT + "/05-成片/EP01_第一集_v2_H3.mp4"
OLD = ROOT + "/05-成片/EP01_第一集_v2_H3_镜2重渲前.mp4"


def framemd5(path):
    r = subprocess.run([FF, "-v", "error", "-i", path, "-map", "0:v:0",
                        "-f", "framemd5", "-"], capture_output=True, text=True)
    out = []
    for line in r.stdout.split("\n"):
        if line.startswith("0,"):
            # 0,stream,dts,pts,duration,size,hash
            parts = line.split(",")
            out.append((parts[3], parts[-1].strip()))
    return out


a = framemd5(OLD)
b = framemd5(V)
print("重渲前帧数 %d   重渲后帧数 %d" % (len(a), len(b)))
n = min(len(a), len(b))
diff = [i for i in range(n) if a[i][1] != b[i][1]]
print("逐帧哈希不同的帧数: %d / %d" % (len(diff), n))
if diff:
    # 归成连续区间
    rngs = []
    s = diff[0]
    p = diff[0]
    for i in diff[1:]:
        if i == p + 1:
            p = i
        else:
            rngs.append((s, p))
            s = p = i
    rngs.append((s, p))
    print("差异帧区间（帧序号，含端点）:")
    for s, e in rngs:
        print("  %4d–%4d  (%d 帧)  时间 %.2f–%.2fs" % (
            s, e, e - s + 1, s / 24.0, (e + 1) / 24.0))
    # 时间轴分段表，算每段覆盖的帧
    PLAN = [("still", 1.60), ("a2v", "1", 2.958), ("still", 0.80), ("a2v", "2", 2.000),
            ("still", 1.20), ("a2v", "3", 1.833), ("still", 2.00), ("a2v", "4a", 2.875),
            ("still", 0.60), ("a2v", "4b", 1.875), ("still", 0.26), ("still", 4.12),
            ("vo", "5", 2.560), ("still", 0.80), ("still", 0.70), ("a2v", "6", 1.375),
            ("still", 1.20), ("vo", "7", 1.520), ("still", 0.60), ("a2v", "8", 0.625),
            ("still", 2.00), ("still", 0.50), ("still", 1.00), ("still", 1.00),
            ("a2v", "9", 1.417), ("still", 1.00), ("a2v", "10", 1.500), ("still", 1.00),
            ("a2v", "11", 1.500), ("still", 1.10), ("a2v", "12", 0.958), ("still", 1.70),
            ("a2v", "13", 3.583), ("still", 1.50), ("still", 2.00), ("still", 1.80),
            ("a2v", "14", 3.500), ("black", 0.50), ("black", 0.92)]
    t = 0.0
    seg = []
    for i, it in enumerate(PLAN):
        d = max(1, int(round(it[-1] * 24))) / 24.0
        f0 = int(round(t * 24))
        f1 = int(round((t + d) * 24))
        seg.append((i, it[0], it[-1] if it[0] != "a2v" and it[0] != "vo" else it[1],
                    f0, f1, t))
        t += d
    print()
    print("差异帧落在哪些段:")
    touched = set()
    for i, kind, note, f0, f1, t0 in seg:
        cnt = sum(1 for x in diff if f0 <= x < f1)
        if cnt:
            touched.add(i)
            print("  段 %2d  %-5s %-4s 帧 %4d–%4d (%.2fs)  差异 %d 帧" % (
                i, kind, note, f0, f1 - 1, t0, cnt))
    print()
    print("涉及段号: %s" % sorted(touched))
    print("应变更段: [15, 19]")
    others = sorted(touched - {15, 19})
    print("→ %s" % ("✅ 只有段 15/19 变了，其余 37 段逐帧完全一致" if not others
                    else "⚠ 额外变化段: %s" % others))
