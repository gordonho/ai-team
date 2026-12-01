#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""补台账：从 /status 的 history 里认领已完成的 i2v 产物，实测规格与运动量，追加台账。

为什么需要它：`go` 那个进程一死，wait_done / 写台账就断了 ——
**引擎还会自己渲完，但没人认领、没人量、没人记**，那段就成了「没有记录的产物」。
这种失败不报错，是最难发现的一类（契约「静默失败必须变成断言」）。

本工具只读：不提交、不停任务、不改脚本，只解析 + 实测 + 追加一行台账。

用法：
    python3 补台账.py                 # 认领所有 history 里未记账的 i2v 产物
    python3 补台账.py j-1a230edbf32-025   # 只补指定的 job
    python3 补台账.py --dry           # 只打印，不写台账
"""
import json
import os
import subprocess
import sys

import numpy as np

API = os.environ.get("PHOSPHENE_API", "http://127.0.0.1:8931")
FF = "/opt/homebrew/bin/ffmpeg"
FP = "/opt/homebrew/bin/ffprobe"
ROOT = "/Users/gordon/clawd-team-repo/AI红果短剧"
LEDGER = os.path.join(ROOT, "03-分镜", "流水线日志", "i2v-台账-Hermes.txt")


def status():
    r = subprocess.run(["curl", "-s", "-m", "20", API + "/status"], capture_output=True, timeout=30)
    return json.loads(r.stdout.decode("utf-8", "replace"))


def known_jids():
    out = set()
    if os.path.exists(LEDGER):
        for line in open(LEDGER, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("jid"):
                out.add(d["jid"])
    return out


def probe_meta(path):
    r = subprocess.run([FP, "-v", "error", "-show_entries",
                        "stream=codec_type,width,height,pix_fmt,nb_frames,r_frame_rate",
                        "-show_entries", "format=duration", "-of", "json", path],
                       capture_output=True, text=True).stdout
    try:
        d = json.loads(r)
        v = [s for s in d["streams"] if s["codec_type"] == "video"][0]
        return dict(w=v.get("width"), h=v.get("height"), pix=v.get("pix_fmt"),
                    nf=v.get("nb_frames"), fps=v.get("r_frame_rate"),
                    dur=float(d["format"]["duration"]))
    except Exception:
        return {}


def block_max(path):
    """块最大运动 + 活跃块占比（判「是不是静态图片」）"""
    W, H, BLK, THR = 270, 480, 32, 0.004
    raw = subprocess.run([FF, "-v", "error", "-i", path, "-vf", "scale=%d:%d" % (W, H),
                          "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    n = len(raw) // (W * H)
    if n < 3:
        return None
    a = np.frombuffer(raw[:n * W * H], dtype=np.uint8).reshape(n, H, W).astype(np.float32) / 255.0
    bm, ba, raws = [], [], []
    for i in range(n - 1):
        d = np.abs(a[i + 1] - a[i]); raws.append(d.mean())
        hb, wb = d.shape[0] // BLK * BLK, d.shape[1] // BLK * BLK
        b = d[:hb, :wb].reshape(hb // BLK, BLK, wb // BLK, BLK).mean(axis=(1, 3))
        bm.append(b.max()); ba.append((b > THR).mean())
    return dict(frames=n, raw=float(np.median(raws)), blk_max=float(np.median(bm)),
                blk_act=float(np.median(ba)))


def resolve_output(path):
    """realpath 验证过再报，不按编号推"""
    if not path:
        return None, None
    rp = os.path.realpath(path)
    for cand in (rp, path):
        if os.path.exists(cand):
            return cand, os.path.getsize(cand)
    return rp, None


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry" in sys.argv
    d = status()
    hist = d.get("history") or []
    known = known_jids()

    targets = []
    if args:
        want = set(args)
        targets = [h for h in hist if h.get("id") in want]
    else:
        for h in hist:
            p = h.get("params") or {}
            if p.get("mode") != "i2v" or p.get("engine") != "h3":
                continue
            if h.get("status") != "done":
                continue
            if h.get("id") in known:
                continue
            targets.append(h)

    if not targets:
        print("没有需要补的 i2v 产物（已记账 %d 条）" % len(known))
        return 0

    rows = []
    for h in targets:
        jid = h.get("id")
        p = h.get("params") or {}
        op = h.get("output_path") or h.get("upscaled_path") or ""
        real, size = resolve_output(op)
        # 段号从 label 读（白名单字段，会进 params 并回显）。
        # 早先试过 shot_key —— 那个字段在整个引擎代码库里都不存在，
        # 会被白名单**静默丢弃**（提交不报错，但 params 里是 None）。
        seg_key = (p.get("label") or p.get("shot_key") or "").strip()
        row = dict(key=seg_key or "-", name=h.get("title", "")[:28], jid=jid,
                   role="segment" if seg_key else "probe",
                   seg_key=seg_key or None,
                   elapsed=round(float(h.get("elapsed_sec") or 0), 1),
                   output=op, output_real=real, real_size=size, real_verified=bool(size),
                   tier=p.get("h3_tier"), mode=p.get("mode"), engine=p.get("engine"),
                   err="" if size else "OUTPUT_MISSING",
                   reconciled=time_now())
        print("\n=== %s ===" % jid)
        print("  mode/engine/tier : %s / %s / %s" % (p.get("mode"), p.get("engine"), p.get("h3_tier")))
        print("  elapsed          : %.1fs" % (h.get("elapsed_sec") or 0))
        print("  output_real      : %s" % real)
        print("  存在 / 字节       : %s / %s" % (bool(size), size))
        if real and size:
            meta = probe_meta(real)
            row.update(meta)
            m = block_max(real)
            if m:
                row.update(m)
            print("  规格             : %sx%s %s %s帧 %sfps %.4fs" % (
                row.get("w"), row.get("h"), row.get("pix"), row.get("nf"),
                row.get("fps"), row.get("dur") or 0))
            if m:
                print("  块最大运动        : %.5f   活跃块 %.3f" % (m["blk_max"], m["blk_act"]))
                # 集中度比值 = 块最大 / 活跃块：区分「集中大动作」与「碎抖/装饰推镜」
                ratio = (m["blk_max"] / m["blk_act"]) if m["blk_act"] else 0.0
                print("  集中度比值        : %.2f" % ratio)
                row["ratio"] = round(ratio, 4)
                # 契约④ 验收判据
                ok = (row.get("w") == 720 and row.get("h") == 1280 and row.get("pix") == "yuv420p"
                      and row.get("fps") == "24/1" and m["blk_max"] >= 0.008)
                print("  验收             : %s" % ("✅ 通过" if ok else "❌ 不通过"))
                row["verdict"] = "PASS" if ok else "FAIL"
        rows.append(row)

    if dry:
        print("\n(--dry) 未写台账")
        return 0
    with open(LEDGER, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("\n已追加 %d 条到 %s" % (len(rows), LEDGER))
    return 0


def time_now():
    import time
    return time.strftime("%Y-%m-%d %H:%M:%S")


if __name__ == "__main__":
    sys.exit(main())
