#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EP01 镜3 三段 i2v —— 按《脚本交接契约》交付。

范围（不涉及镜2「进门」争议，剪辑稿明写这三段是 i2v）：
    · 镜3 抬手贴镜   STILL-09_v1.png   剪辑稿：「STILL-09，动作=抬手」
    · 镜3 掌穿出     STILL-10_v2.png   剪辑稿：「STILL-10，动作=掌穿出」
    · 镜3 手停脸侧   STILL-10_v2.png   （同一张首帧的后续手势）

参数（ican 拍板，与第一批三段完全一致，不改）：
    engine=h3  mode=i2v  h3_quality=draft  h3_tier=draft_3s
    h3_length=3s  h3_upscale=fit_720p  h3_orientation=portrait

三个模式：
    python3 镜3三段-H3.py            # dry：只打印计划（默认，不碰接口）
    python3 镜3三段-H3.py smoke      # 冒烟：提交第 1 段 → 回读校验 → 立刻 /stop
                                     #   验的是「参数有没有被静默回落」（约 40 秒，不烧满 15 分钟）
    python3 镜3三段-H3.py go         # 全跑：等 GPU 空闲 → 串行三段 → 逐段落台账

契约要求（分工.md「脚本交接契约（六条）」）：
    ① 参数锁定成常量，不靠口头约定
    ② 静默失败必须变成断言 —— 提交后回读 engine/mode/tier，不符立刻中止后续提交
    ③ 报路径必须 realpath 验证过再报，不按编号推
    ④ 台账逐段落盘，中断不丢已完成记录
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

SEGS = [
    dict(key="09", name="镜3抬手贴镜", still="STILL-09_v1.png",
         note="剪辑稿 §3.4「STILL-09，动作=抬手」；成片取前 ~1.2s（尺度比≤1.05）",
         prompt=("Live-action, vertical 9:16, a dim bedroom at night, medium shot of a young "
                 "Chinese woman seen through a full-length mirror. She raises her right hand from "
                 "waist height all the way up and presses the flat of her palm against the mirror "
                 "glass, fingers spread, then slides the hand slowly sideways across the surface; "
                 "her head turns to follow her own hand, her shoulder lifts with the reach, her "
                 "hair shifts. Large clear arm and shoulder movement with visible upward "
                 "displacement, continuous motion, no camera shake, cinematic low warm side "
                 "lighting, consistent character identity")),
    dict(key="10a", name="镜3掌穿出", still="STILL-10_v2.png",
         note="剪辑稿 §3.4「STILL-10，动作=掌穿出」；成片取前 ~1.2s",
         prompt=("Live-action, vertical 9:16, a dim bedroom at night, close on a young Chinese "
                 "woman's hand held against a full-length mirror. The palm pushes forward and "
                 "breaks through the glass surface, fingers first, the glass rippling and "
                 "distorting where the hand passes, her forearm follows through until the wrist "
                 "is level with the frame, and her body leans in with the push. Large clear "
                 "forward movement with visible hand and arm displacement, continuous motion, "
                 "no camera shake, cinematic low warm side lighting, consistent character "
                 "identity")),
    dict(key="10b", name="镜3手停脸侧[剪辑稿=静帧,不跑]", still="STILL-10_v2.png",
         skip=True,
         note="同一首帧的后续手势：手从镜外收回到脸侧停住",
         prompt=("Live-action, vertical 9:16, a dim bedroom at night, close on a young Chinese "
                 "woman. Her outstretched hand withdraws from the mirror and comes back to stop "
                 "beside her own face, fingers slightly curled, hovering a few centimetres from "
                 "her cheek; her head tilts into the hand and then straightens, her shoulders "
                 "settle, one slow breath. Clear hand and arm movement with visible displacement "
                 "towards her face, continuous motion, no camera shake, cinematic low warm side "
                 "lighting, consistent character identity")),
]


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


def submit(still_path, prompt, shot_key=""):
    sp = upload("image", still_path)
    if not sp:
        return "", "UPLOAD_FAIL"
    f = dict(PARAMS); f["image"] = sp; f["prompt"] = prompt
    if shot_key:
        # 引擎没有 shot_key 字段（全库零命中），会被白名单静默丢弃。
        # 正路是 label：白名单字段，进 params 并回显，队列卡片标题也用它。
        f["label"] = shot_key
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


def assert_params(jid, want_label=None):
    """契约②：静默失败必须变成断言"""
    j = find_job(jid)
    if not j:
        return False, "NOT_FOUND"
    p = j.get("params") or {}
    got = tuple(p.get(k) for k in REQUIRED)
    want = tuple(PARAMS[k] for k in REQUIRED)
    if got != want:
        return False, "MISMATCH got=%s want=%s" % (got, want)
    # 提交前依赖的 label 必须真的回显 —— 不存在的字段会被白名单静默丢弃
    if want_label and (p.get("label") or "") != want_label:
        return False, "LABEL_LOST got=%r want=%r" % (p.get("label"), want_label)
    return True, "OK"


def stop_job(jid):
    """硬停：/stop?id= 只停当前这个，停不到返回 409"""
    out = curl(["-s", "-m", "30", "-X", "POST", "%s/stop?id=%s" % (API, jid)], timeout=40)
    return out


def wait_idle(max_wait=7200):
    t0 = time.time()
    while time.time() - t0 < max_wait:
        d = status()
        if not d.get("running"):
            return True
        cur = d.get("current") or {}
        p = cur.get("progress") or {}
        print("  GPU 忙：%s %s elapsed=%ss —— 等待" % (cur.get("id"), p.get("phase_label", ""),
                                                 int(p.get("elapsed_sec") or 0)), flush=True)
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


def resolve_output(path):
    """契约③：realpath 验证过再报，不按编号推"""
    if not path:
        return None, None
    rp = os.path.realpath(path)
    if os.path.exists(rp):
        return rp, os.path.getsize(rp)
    if os.path.exists(path):
        return path, os.path.getsize(path)
    return rp, None


def running_peers(script_name):
    """找出正在跑本脚本的其它进程（排除自己与自己的祖先进程链）。

    macOS 的 pgrep -a 不打印命令行（那是 Linux 的行为），而且 pgrep 会匹配到
    调用它的那条 shell 命令自身 → 假阳性。这里用 ps 自己解析。
    """
    out = subprocess.run(["ps", "-eo", "pid=,ppid=,command="],
                         capture_output=True, text=True).stdout
    rows = []
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3:
            continue
        pid, ppid, cmd = parts[0], parts[1], parts[2]
        if script_name in cmd and "python" in cmd and "ps -eo" not in cmd:
            rows.append({"pid": pid, "ppid": ppid, "cmd": cmd})
    # 排除自己这条链：把自己和所有祖先的 pid 收掉
    tree = {str(os.getpid())}
    by_pid = {r["pid"]: r for r in rows}
    cur = str(os.getpid())
    for _ in range(12):
        line = [l for l in out.splitlines() if l.strip().split(None, 2)[:2] == [cur, None][:1] or
                (len(l.strip().split(None, 2)) >= 2 and l.strip().split(None, 2)[0] == cur)]
        if not line:
            break
        parts = line[0].strip().split(None, 2)
        if len(parts) < 3:
            break
        cur = parts[1]
        if cur in tree:
            break
        tree.add(cur)
    # 兜底：命令行里含本脚本路径但其实是本进程/祖先进程的，一律排除
    return [r for r in rows if r["pid"] not in tree and r["cmd"] != sys.argv[0]]


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "dry"
    os.makedirs(OUT, exist_ok=True)

    print("=== 镜3 三段 · 参数（锁定）===")
    for k, v in PARAMS.items():
        print("  %-22s %s" % (k, v))
    print("\n=== 待提交 %d 段 ===" % len(SEGS))
    for s in SEGS:
        p = os.path.join(STILLS, s["still"])
        print("  [%s] %-12s 首帧 %-18s %s" % (s["key"], s["name"], s["still"],
                                             "存在" if os.path.exists(p) else "❌缺失"))
        print("       %s" % s["note"])

    if mode == "dry":
        print("\n(dry) 用 smoke 做冒烟，用 go 全跑。")
        return 0

    if mode == "smoke":
        s = SEGS[0]
        print("\n=== 冒烟：提交第 1 段 → 回读校验 → /stop ===")
        d = status()
        if d.get("running"):
            print("  ⚠ GPU 正忙（%s），冒烟仍可提交但会排队" % (d.get("current") or {}).get("id"))
        jid, err = submit(os.path.join(STILLS, s["still"]), s["prompt"], s.get("key", ""))
        if not jid:
            print("  ❌ 提交失败：%s" % err); return 2
        print("  job_id %s" % jid)
        ok, why = assert_params(jid, s.get("key") or None)
        print("  回读校验：%s" % why)
        st = stop_job(jid)
        print("  /stop 返回：%s" % st[:120])
        time.sleep(3)
        j = find_job(jid)
        print("  停止后状态：%s" % ((j or {}).get("status") or "已不在队列"))
        rec = dict(mode="smoke", seq=s["key"], jid=jid, params_ok=ok, params_note=why,
                   gpu_before=bool(d.get("running")), at=time.strftime("%Y-%m-%d %H:%M:%S"))
        with open(os.path.join(OUT, "镜3冒烟记录.json"), "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=1)
        print("\n冒烟记录：%s/镜3冒烟记录.json" % OUT)
        print("→ %s" % ("✅ 参数没被回落，可以交接长跑" if ok else "❌ 参数不符，不许交接"))
        return 0 if ok else 3

    if mode != "go":
        print("未知模式 %r（用 dry / smoke / go）" % mode); return 1

    # 契约②之一：静默失败必须变成断言。
    # nohup 起长跑时，重复的 watcher 不会报错，只是「等 GPU」时多一份工作，
    # GPU 一空就重复提交 —— 纯静默失败。所以起之前必须查同名进程。
    #
    # 注意 macOS 的 pgrep -a 不打印命令行（那是 Linux 的行为），而且 pgrep 会
    # 匹配到调用它的那条 bash -lc 自身 → 假阳性。用 ps 自己解析，并排除
    # 自己与自己的祖先进程链。
    peers = running_peers(os.path.basename(__file__))
    if peers:
        print("❌ 已有同名进程在跑，拒绝重复启动：")
        for p in peers:
            print("   pid %-7s %s" % (p["pid"], p["cmd"][:120]))
        print("   （要先跑另一个 key，请等当前进程结束，或确认它已被清理）")
        return 4

    print("\n=== 等 GPU 空闲 ===")
    if not wait_idle():
        print("❌ 等待超时，未提交"); return 2

    want = sys.argv[2:]
    todo = [s for s in SEGS if (not want or s["key"] in want) and not s.get("skip")]
    if want:
        print("\n=== 只跑：%s ===" % ", ".join(want))
    for s in todo:
        print("\n--- [%s] %s ---" % (s["key"], s["name"]), flush=True)
        jid, err = submit(os.path.join(STILLS, s["still"]), s["prompt"], s.get("key", ""))
        if not jid:
            print("  ❌ 提交失败：%s" % err); continue
        print("  job_id %s" % jid)
        ok, why = assert_params(jid, s.get("key") or None)
        print("  回读校验：%s" % why)
        if not ok:
            print("  ⚠ 参数不符，中止后续提交")
            break
        t0 = time.time()
        jd = wait_done(jid)
        el = (jd or {}).get("elapsed_sec") or (time.time() - t0)
        op = (jd or {}).get("output_path") or ""
        real, size = resolve_output(op)
        row = dict(key=s["key"], name=s["name"], jid=jid, elapsed=round(el, 1),
                   output=op, output_real=real, real_size=size,
                   real_verified=bool(size), err="" if jd else "TIMEOUT")
        if real and size:
            row.update(probe_meta(real) or {})
            m = block_max(real)
            if m:
                row.update(m)
        print("  完成 %.0fs  %s (%s B)" % (el, real, size), flush=True)
        if row.get("blk_max"):
            print("  块最大运动 %.5f  活跃块 %.3f" % (row["blk_max"], row["blk_act"]))
        with open(LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print("\n台账：%s" % LEDGER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
