#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EP01 i2v 批量第一波（3 段）—— 只提交，不改任何配置。

ican 拍板的参数（照第一条探片 j-1a2305834b6-019）：
    engine=h3  mode=i2v  h3_tier=draft_3s  h3_length=3s
    h3_upscale=fit_720p  h3_orientation=portrait

三条硬规矩（都是踩过的坑）：
  1. `/queue/add` 必须 **urlencoded**，multipart/JSON 会被白名单静默丢参并回落 LTX。
     `engine` / `mode` / `h3_tier` 必须同时给全，缺一个就回落。
  2. 提交后 **必须回读 /status 核对** engine/mode/tier —— 这是唯一能看出有没有回落的环节。
  3. GPU 忙时不能提交：先等 `running=false`，否则会和试片抢卡。

首帧：每段用自己那段的 STILL（跨镜不接尾帧；「上一段尾帧接续」只用于同镜拆段）。
STILL 定稿版本：STILL-01_v1 / STILL-02_v2（唯一 PASS 的那版）/ STILL-11（不是 v3）。

用法：
    python3 提交i2v批量-H3.py          # dry-run，只打印将要提交什么
    python3 提交i2v批量-H3.py go       # 真提交（会先等 GPU 空闲）
    python3 提交i2v批量-H3.py go 01    # 只跑指定段
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import numpy as np

API = os.environ.get("PHOSPHENE_API", "http://127.0.0.1:8931")
FF = "/opt/homebrew/bin/ffmpeg"
ROOT = "/Users/gordon/clawd-team-repo/AI红果短剧"
STILLS = os.path.join(ROOT, "03-分镜", "stills", "out")
OUT = os.path.join(ROOT, "03-分镜", "流水线日志")
LEDGER = os.path.join(OUT, "i2v-台账-Hermes.txt")

# ---- 统一参数（ican 拍板，不要改）----
PARAMS = {
    "engine": "h3",
    "mode": "i2v",
    "h3_quality": "draft",
    "h3_tier": "draft_3s",
    "h3_length": "3s",
    "h3_upscale": "fit_720p",
    "h3_orientation": "portrait",
    "i2v_reference_mode": "anchor",
    "seed": "-1",
}

# 第一波 3 段：三个不同场景
SEGS = [
    dict(key="01", name="开场整理领口", still="STILL-01_v1.png",
         prompt=("Live-action, vertical 9:16, a dim bedroom at night. A young Chinese woman in her "
                 "late twenties stands before a full-length mirror and adjusts the collar of her "
                 "beige blazer: both hands come up to her collar, she pulls the lapels straight, "
                 "turns her shoulders left and then right to check the fit, shifts her weight from "
                 "one foot to the other and takes half a step, then lets her hands fall. Large clear "
                 "arm and shoulder movement, visible body displacement, hair and clothes move "
                 "naturally, continuous motion, no camera shake, cinematic low warm side lighting, "
                 "consistent character identity")),
    dict(key="02", name="镜1倒影抬头", still="STILL-02_v2.png",
         prompt=("Live-action, vertical 9:16, a dim bedroom at night. Over the shoulder of a young "
                 "Chinese woman, her reflection in the full-length mirror lifts its head: the "
                 "reflected face rises from looking down to meeting the lens, the chin lifts, the "
                 "eyes come up, the neck and shoulders turn slightly toward the mirror, she leans "
                 "in and then settles back. Clear head and neck movement with a visible upward "
                 "displacement, hair moves, continuous motion, no camera shake, cinematic low warm "
                 "side lighting, consistent character identity")),
    dict(key="11", name="镜3笑僵", still="STILL-11.png",
         prompt=("Live-action, vertical 9:16, a dim bedroom at night, medium close on a young "
                 "Chinese woman facing the mirror. Her smile freezes and then collapses: the corners "
                 "of the mouth hold, tremble, then drop, the jaw tightens, she swallows, her eyes "
                 "flick away and come back, her shoulders rise and fall with one slow breath, her "
                 "head tilts slightly and then straightens, one hand lifts toward her own face and "
                 "stops. Clear facial, head and shoulder movement with visible displacement, "
                 "continuous motion, no camera shake, cinematic low warm side lighting, consistent "
                 "character identity")),
]


def curl(args, timeout=120):
    r = subprocess.run(["curl"] + args, capture_output=True, timeout=timeout)
    return r.stdout.decode("utf-8", "replace").strip()


def status():
    try:
        return json.loads(curl(["-s", "-m", "20", API + "/status"], timeout=30))
    except Exception:
        return {}


def upload(field, path):
    raw = curl(["-m", "300", "-F", "%s=@%s" % (field, path), API + "/upload"], timeout=330)
    try:
        return json.loads(raw, strict=False).get("path") or ""
    except Exception:
        return ""


def submit(still_path, prompt):
    sp = upload("image", still_path)
    if not sp:
        return "", "UPLOAD_FAIL"
    fields = dict(PARAMS)
    fields["image"] = sp
    fields["prompt"] = prompt
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(API + "/queue/add", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        out = urllib.request.urlopen(req, timeout=180).read().decode()
    except Exception as e:
        return "", "SUBMIT_ERR:%s" % str(e)[:120]
    try:
        jid = json.loads(out, strict=False).get("id") or ""
    except Exception:
        jid = ""
    return jid, ("" if jid else out[:200])


def find_job(jid):
    d = status()
    pool = ([d.get("current")] if d.get("current") else []) + (d.get("queue") or []) + (d.get("history") or [])
    for x in pool:
        if x and x.get("id") == jid:
            return x
    return None


def verify(jid):
    """回读 /status 核对：engine/mode/tier 有没有被静默改掉"""
    j = find_job(jid)
    if not j:
        return None, "NOT_FOUND"
    p = j.get("params") or {}
    got = (p.get("engine"), p.get("mode"), p.get("h3_tier"), p.get("h3_quality"), p.get("h3_length"))
    want = (PARAMS["engine"], PARAMS["mode"], PARAMS["h3_tier"], PARAMS["h3_quality"], PARAMS["h3_length"])
    return j, ("OK" if got == want else "MISMATCH got=%s want=%s" % (got, want))


def wait_idle(max_wait=7200):
    t0 = time.time()
    while time.time() - t0 < max_wait:
        d = status()
        cur = d.get("current")
        if not d.get("running"):
            return True
        el = ((cur or {}).get("progress") or {}).get("elapsed_sec")
        print("  GPU 忙：%s %s  elapsed=%ss  —— 等待" % (
            (cur or {}).get("id"),
            ((cur or {}).get("progress") or {}).get("phase_label", ""),
            int(el) if el else "?"), flush=True)
        time.sleep(60)
    return False


def wait_done(jid, max_wait=7200):
    t0 = time.time()
    while time.time() - t0 < max_wait:
        j = find_job(jid)
        if j and j.get("status") in ("done", "failed", "error", "cancelled"):
            return j
        time.sleep(30)
    return None


def block_max(path):
    """块最大运动 + 活跃块占比（判「是不是静态图片」用）"""
    W, H, BLK, THR = 270, 480, 32, 0.004
    raw = subprocess.run([FF, "-v", "error", "-i", path, "-vf", "scale=%d:%d" % (W, H),
                          "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    n = len(raw) // (W * H)
    if n < 3:
        return None
    a = np.frombuffer(raw[:n * W * H], dtype=np.uint8).reshape(n, H, W).astype(np.float32) / 255.0
    bm, ba, raws = [], [], []
    for i in range(n - 1):
        d = np.abs(a[i + 1] - a[i])
        raws.append(d.mean())
        hb, wb = d.shape[0] // BLK * BLK, d.shape[1] // BLK * BLK
        b = d[:hb, :wb].reshape(hb // BLK, BLK, wb // BLK, BLK).mean(axis=(1, 3))
        bm.append(b.max())
        ba.append((b > THR).mean())
    return dict(frames=n, raw=float(np.median(raws)),
                blk_max=float(np.median(bm)), blk_act=float(np.median(ba)))


def probe_meta(path):
    r = subprocess.run(["/opt/homebrew/bin/ffprobe", "-v", "error", "-show_entries",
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


def main():
    go = len(sys.argv) > 1 and sys.argv[1] == "go"
    only = sys.argv[2:] if len(sys.argv) > 2 else None
    os.makedirs(OUT, exist_ok=True)
    segs = [s for s in SEGS if not only or s["key"] in only]

    print("=== 参数（ican 拍板，不改）===")
    for k, v in PARAMS.items():
        print("  %-22s %s" % (k, v))
    print("\n=== 待提交 %d 段 ===" % len(segs))
    for s in segs:
        p = os.path.join(STILLS, s["still"])
        print("  [%s] %-14s 首帧 %-18s %s" % (
            s["key"], s["name"], s["still"], "存在" if os.path.exists(p) else "❌缺失"))
        print("       prompt %d 字符" % len(s["prompt"]))
    if not go:
        print("\n(dry-run) 加 go 才真提交。不加会先等 GPU 空闲。")
        return 0

    print("\n=== 等 GPU 空闲 ===")
    if not wait_idle():
        print("❌ 等待超时，未提交")
        return 2
    print("  GPU 空闲，开始串行提交")

    results = []
    for s in segs:
        p = os.path.join(STILLS, s["still"])
        print("\n--- [%s] %s ---" % (s["key"], s["name"]), flush=True)
        jid, err = submit(p, s["prompt"])
        if not jid:
            print("  ❌ 提交失败：%s" % err)
            results.append(dict(key=s["key"], name=s["name"], jid="", err=err))
            continue
        print("  job_id %s" % jid)
        j, vres = verify(jid)
        print("  回读校验：%s" % vres)
        if vres != "OK":
            print("  ⚠ 参数不符，停止本段之后的提交")
            results.append(dict(key=s["key"], name=s["name"], jid=jid, err=vres))
            break
        t0 = time.time()
        jd = wait_done(jid)
        el = (jd or {}).get("elapsed_sec") or (time.time() - t0)
        out = (jd or {}).get("output_path") or ""
        print("  完成 %.0fs  %s" % (el, out), flush=True)
        row = dict(key=s["key"], name=s["name"], jid=jid, elapsed=round(el, 1),
                   output=out, err="" if jd else "TIMEOUT")
        if out and os.path.exists(out):
            row.update(probe_meta(out) or {})
            m = block_max(out)
            if m:
                row.update(m)
                print("  块最大运动 %.5f  活跃块 %.3f  （死帧=0，交付版a2v段 0.0014–0.0067，探片 0.0491）"
                      % (m["blk_max"], m["blk_act"]))
        results.append(row)
        # 逐段写台账：中途被打断也不丢已完成的记录
        with open(LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print("  台账已写", flush=True)

    # 台账
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write("\n===== i2v 第一波 %s =====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("\n=== 汇总 ===")
    for r in results:
        print("  [%s] %-14s %s  %ss  块最大 %s  %s" % (
            r["key"], r["name"], r.get("jid", ""), r.get("elapsed", "-"),
            ("%.5f" % r["blk_max"]) if r.get("blk_max") else "-", r.get("err", "")))
    print("\n台账：%s" % LEDGER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
