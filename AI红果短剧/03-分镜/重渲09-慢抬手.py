#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""段09「抬手贴镜」重渲 —— 慢动作版，治拖影。

为什么要重渲：段09 第一版（j-1a230edbf32-025）**手部从第 10 帧起就在累积拖影**，
第 20 帧已经明显，帧 0–9 是真干净（0.375s），做不完动作。
根因是渲染本身：**动作太快**，不是剪辑能救的。

提示词怎么改（原版 → 慢版）：
  原：raises ... all the way up and presses ... then slides the hand slowly sideways
      + head turns to follow + shoulder lifts            ← 三个快动作叠在一起
  改：very slow, unhurried / 手掌贴上后停住不动 / no fast or sudden motion
      / no quick gesture, no swinging / 头基本不动 / 行程短
  关键：模型吃「慢」这个正描述；「不糊」它不懂，不能写进提示词。

参数（ican 拍板，与前三段一致，不改）：
    engine=h3  mode=i2v  h3_quality=draft  h3_tier=draft_3s
    h3_length=3s  h3_upscale=fit_720p  h3_orientation=portrait

验收（分机械与目视两半）：
  机械：规格 720×1280/yuv420p/24fps/73帧/3.0417s；参数未回落；realpath 存在；
        尺度比 ≤1.05；块最大运动 ≥0.008
  目视：**自动生成接触表，人看一张图** —— 拖影没有量化闸门，试过三个指标
        （运动区清晰度比/早段冲击度/帧差平滑度）都分不开段09 和段10a。
        判据：接触表里从第几格开始出现手指重影 = 干净窗口的终点。

用法：
    python3 重渲09-慢抬手.py           # dry：只打印将要提交什么
    python3 重渲09-慢抬手.py smoke     # 冒烟：提交→回读校验→/stop（~40秒）
    python3 重渲09-慢抬手.py go        # 全跑：等 GPU 空闲→跑→自动出接触表+写台账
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
FP = "/opt/homebrew/bin/ffprobe"
ROOT = "/Users/gordon/clawd-team-repo/AI红果短剧"
STILLS = os.path.join(ROOT, "03-分镜", "stills", "out")
OUT = os.path.join(ROOT, "03-分镜", "流水线日志")
LEDGER = os.path.join(OUT, "i2v-台账-Hermes.txt")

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
REQUIRED = ("engine", "mode", "h3_tier", "h3_quality", "h3_length")

SEG = dict(
    key="09r",
    shot_key="09",
    name="镜3抬手贴镜(慢版重渲)",
    still="STILL-09_v1.png",
    note="治拖影：原版手部第10帧起累积重影，改慢动作",
    prompt=(
        "Live-action, vertical 9:16, a dim bedroom at night, medium shot of a young Chinese "
        "woman seen through a full-length mirror. Very slow, unhurried movement: her right hand "
        "rises slowly from her side, palm flat and facing the mirror, the fingers together and "
        "clearly separated, until the fingertips just reach the glass, and then the hand rests "
        "there and stays still for the rest of the shot. The whole movement is minimal and slow: "
        "the hand travels only a short distance, the wrist stays relaxed, there is no fast or "
        "sudden motion anywhere, no quick gesture, no swinging, no sweeping. Her shoulder lifts "
        "only slightly and her head stays almost still. Hair and clothes move only gently. "
        "Consistent character identity, cinematic low warm side lighting, continuous motion, "
        "no camera shake"),
)

# 慢版可用的干净窗口候选（目视确认后再定，这里只是自动接触表的默认区间）
VIEW = (0, 40)


def curl(args, timeout=120):
    return subprocess.run(["curl"] + args, capture_output=True, timeout=timeout).stdout.decode("utf-8", "replace").strip()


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
    f = dict(PARAMS)
    f["image"] = sp
    f["prompt"] = prompt
    # 段号用 label 带（白名单字段，会进 params 并回显）。
    # shot_key 那类自定义键会被白名单**静默丢弃**：提交不报错，但 params 里是 None。
    f["label"] = SEG["shot_key"]
    body = urllib.parse.urlencode(f).encode()
    req = urllib.request.Request(API + "/queue/add", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        out = urllib.request.urlopen(req, timeout=180).read().decode()
    except Exception as e:
        return "", "SUBMIT_ERR:%s" % str(e)[:120]
    try:
        return (json.loads(out, strict=False).get("id") or ""), ("" if '"id"' in out else out[:200])
    except Exception:
        return "", out[:200]


def find_job(jid):
    d = status()
    pool = ([d.get("current")] if d.get("current") else []) + (d.get("queue") or []) + (d.get("history") or [])
    for x in pool:
        if x and x.get("id") == jid:
            return x
    return None


def assert_params(jid):
    """契约②：静默失败必须变成断言"""
    j = find_job(jid)
    if not j:
        return False, "NOT_FOUND"
    p = j.get("params") or {}
    got = tuple(p.get(k) for k in REQUIRED)
    want = tuple(PARAMS[k] for k in REQUIRED)
    if got != want:
        return False, "MISMATCH got=%s want=%s" % (got, want)
    return True, "OK"


def stop_job(jid):
    return curl(["-s", "-m", "30", "-X", "POST", "%s/stop?id=%s" % (API, jid)], timeout=40)


def wait_idle(max_wait=7200):
    t0 = time.time()
    while time.time() - t0 < max_wait:
        d = status()
        q = d.get("queue")
        if q is None:
            q = d.get("queued")
        busy = bool(d.get("running")) or bool(q)
        if not busy:
            return True
        cur = d.get("current") or {}
        pr = cur.get("progress") or {}
        print("  GPU 忙：running=%s queue=%s cur=%s %s elapsed=%ss —— 等待" % (
            d.get("running"), q, cur.get("id"), pr.get("phase_label", ""),
            int(pr.get("elapsed_sec") or 0)), flush=True)
        time.sleep(60)
    return False


def wait_done(jid, max_wait=7200):
    t0 = time.time()
    while time.time() - t0 < max_wait:
        j = find_job(jid)
        if j and j.get("status") in ("done", "failed", "error", "cancelled", "stopped"):
            return j
        time.sleep(30)
    return None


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


def scale_ratio(path):
    """全局尺度比（用顶部条带，手够不到）"""
    import cv2
    W, H = 360, 640
    raw = subprocess.run([FF, "-v", "error", "-i", path, "-vf", "scale=%d:%d" % (W, H),
                          "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    n = len(raw) // (W * H)
    if n < 3:
        return None
    fs = [f.astype(np.float32) for f in np.frombuffer(raw[:n * W * H], dtype=np.uint8).reshape(n, H, W)]
    strip = int(H * 0.30)
    ref = fs[0][:strip].copy()
    mask = np.full(ref.shape, 255, dtype=np.uint8)
    out = [1.0]
    crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 200, 1e-7)
    for i in range(1, n):
        M = np.eye(2, 3, dtype=np.float32)
        try:
            _, M = cv2.findTransformECC(ref, fs[i][:strip].copy(), M, cv2.MOTION_AFFINE,
                                        crit, mask, 5)
            out.append(float(np.hypot(M[0, 0], M[1, 0])))
        except cv2.error:
            out.append(float("nan"))
    return np.array(out)


def contact_sheet(path, start, end, cols=4):
    n = end - start + 1
    if n < 1:
        return None
    rows = (n + cols - 1) // cols
    idxs = list(range(start, end + 1))
    while len(idxs) < cols * rows:
        idxs.append(idxs[-1])
    sel = "+".join("eq(n\\,%d)" % i for i in idxs)
    out = os.path.join(OUT, "接触表_09r.png")
    subprocess.run([FF, "-y", "-v", "error", "-i", path, "-vf",
                    "select='%s',scale=-1:480,tile=%dx%d" % (sel, cols, rows),
                    "-frames:v", "1", out], check=True)
    return out


def resolve_output(path):
    if not path:
        return None, None
    rp = os.path.realpath(path)
    for cand in (rp, path):
        if os.path.exists(cand):
            return cand, os.path.getsize(cand)
    return rp, None


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "dry"
    print("=== 段09 慢版重渲 · 参数（锁定）===")
    for k, v in PARAMS.items():
        print("  %-22s %s" % (k, v))
    print("\n首帧 %s  %s" % (SEG["still"], "存在" if os.path.exists(os.path.join(STILLS, SEG["still"])) else "❌缺失"))
    print("提示词 %d 字符" % len(SEG["prompt"]))
    print("\n%s" % SEG["prompt"][:200] + " ...")

    if mode == "dry":
        print("\n(dry) 用 smoke 冒烟，用 go 全跑。")
        return 0

    if mode == "smoke":
        print("\n=== 冒烟：提交 → 回读校验 → /stop ===")
        jid, err = submit(os.path.join(STILLS, SEG["still"]), SEG["prompt"])
        if not jid:
            print("  ❌ 提交失败：%s" % err); return 2
        print("  job_id %s" % jid)
        ok, why = assert_params(jid)
        print("  回读校验：%s" % why)
        print("  /stop：%s" % stop_job(jid)[:120])
        with open(os.path.join(OUT, "09r冒烟记录.json"), "w", encoding="utf-8") as f:
            json.dump(dict(mode="smoke", jid=jid, params_ok=ok, params_note=why,
                           at=time.strftime("%Y-%m-%d %H:%M:%S")), f, ensure_ascii=False, indent=1)
        print("  → %s" % ("✅ 参数没被回落" if ok else "❌ 参数不符"))
        return 0 if ok else 3

    if mode != "go":
        print("未知模式 %r" % mode); return 1

    print("\n=== 等 GPU 空闲 ===")
    if not wait_idle():
        print("❌ 等待超时"); return 2
    jid, err = submit(os.path.join(STILLS, SEG["still"]), SEG["prompt"])
    if not jid:
        print("❌ 提交失败：%s" % err); return 2
    print("  job_id %s" % jid)
    ok, why = assert_params(jid)
    print("  回读校验：%s" % why)
    if not ok:
        return 3
    t0 = time.time()
    jd = wait_done(jid)
    el = (jd or {}).get("elapsed_sec") or (time.time() - t0)
    op = (jd or {}).get("output_path") or ""
    real, size = resolve_output(op)
    row = dict(key=SEG["key"], shot_key=SEG["shot_key"], name=SEG["name"], jid=jid,
               elapsed=round(el, 1), output=op, output_real=real, real_size=size,
               real_verified=bool(size), role="segment", rerender_of="j-1a230edbf32-025",
               err="" if jd else "TIMEOUT")
    if real and size:
        row.update(probe_meta(real) or {})
        m = block_max(real)
        if m:
            row.update(m)
        sc = scale_ratio(real)
        if sc is not None:
            row["scale_max_first29"] = round(float(np.nanmax(sc[:29])), 4)
            row["scale_max_all"] = round(float(np.nanmax(sc)), 4)
        cs = contact_sheet(real, VIEW[0], VIEW[1])
        row["contact_sheet"] = cs
        print("  完成 %.0fs  %s (%s B)" % (el, real, size))
        print("  块最大运动 %.5f  活跃块 %.3f" % (row.get("blk_max", 0), row.get("blk_act", 0)))
        print("  尺度比 前29帧最大 %.4f / 全段最大 %.4f  (限 1.05)" % (
            row.get("scale_max_first29", 0), row.get("scale_max_all", 0)))
        print("  接触表（拖影从第几格开始，看这张图）：%s" % cs)
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print("\n台账：%s" % LEDGER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
