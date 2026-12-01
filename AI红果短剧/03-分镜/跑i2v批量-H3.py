#!/opt/homebrew/bin/python3
"""跑 i2v 批量：把静帧段改成 H3 i2v 动态画面。

用法：
  python3 跑i2v批量-H3.py --list          # 只列出计划，不提交
  python3 跑i2v批量-H3.py --batch 1      # 提交第一批（3 段）
  python3 跑i2v批量-H3.py --check        # 看当前 GPU 状态

设计要点（都是踩过坑记下来的）：
- /queue/add 只吃 application/x-www-form-urlencoded，JSON 会被静默丢弃并回落成
  t2v engine=ltx draft_3s 768x448。提交后必须回读 /status 核对 engine/mode/tier，
  这是唯一失败可见点。
- /upload 字段名必须是 image，返回 {"ok":true,"path":...}。
- i2v 只有 3s/5s/10s 档，统一按 3 秒生成，剪辑时裁到需要帧数。
- 串行：每段跑完再提交下一段，不抢 GPU。
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

PANEL = "http://127.0.0.1:8931"
HERE = os.path.dirname(os.path.abspath(__file__))
STILLS = os.path.join(HERE, "stills", "out")

# 统一参数：ican 2026-12-01 16:00 拍板，按第一条试片的参数走
BASE_PARAMS = {
    "engine": "h3",
    "h3_tier": "draft_3s",
    "h3_length": "3s",
    "h3_upscale": "fit_720p",
    "h3_orientation": "portrait",
}

# 动作句写法：动作要写实、有身体位移，不能只写「站定」「微微移动」
# 参考第一条试片的写法（那条 ican 认了，说「走动幅度很大」）
CAM_MOVE = "no camera shake, no camera movement, no pan, no push-in, no zoom, fixed camera, cinematic lighting, consistent character identity"

SHOTS = [
    # batch 1
    dict(batch=1, key="A1", still="STILL-01_v1.png", sec=1.60, seg="镜1 开场整理领口",
         prompt=(
             "A young Chinese woman in a dim bedroom at night stands before a full-length mirror. "
             "She lifts both hands to her collar and straightens it with deliberate movements, "
             "her fingers working along the fabric, then she lowers her hands, turns her head "
             "and looks up at her own reflection, holding the look. Her chest rises and falls "
             "with slow breaths, her hair and jacket shift as she moves. "
             + CAM_MOVE)),
    dict(batch=1, key="A2", still="STILL-02_v2.png", sec=2.00, seg="镜1 倒影晚半拍抬头",
         prompt=(
             "Over-the-shoulder shot in a dim bedroom at night: the back of a young Chinese woman "
             "stands in the lower third of frame facing a full-length mirror; her reflection fills "
             "the upper two-thirds. She raises her head slowly toward the glass, then turns and "
             "tips her chin; half a beat later the reflection independently raises its eyes toward "
             "the lens. Both figures breathe, hair and shoulders moving subtly with the motion. "
             + CAM_MOVE)),
    dict(batch=1, key="A3", still="STILL-11.png", sec=1.70, seg="镜3 笑僵",
         prompt=(
             "Seen straight on from inside a mirror: a young Chinese woman in a tailored dark suit "
             "buttoned to the top stands facing the camera, posed like a mannequin, a faint smile "
             "already frozen on her face. She shifts her weight slightly from one leg to the other, "
             "her chest rising with a slow breath, her shoulders easing; the frozen smile stays "
             "exactly as it is, her eyes stay wide and fixed on the lens without blinking. "
             + CAM_MOVE)),
]


def status():
    with urllib.request.urlopen(PANEL + "/status", timeout=15) as r:
        return json.loads(r.read().decode(), strict=False)


def upload(path):
    boundary = "----i2vboundary"
    with open(path, "rb") as f:
        data = f.read()
    name = os.path.basename(path)
    body = b""
    body += ("--%s\r\n" % boundary).encode()
    body += ('Content-Disposition: form-data; name="image"; filename="%s"\r\n' % name).encode()
    body += b"Content-Type: image/png\r\n\r\n"
    body += data + b"\r\n"
    body += ("--%s--\r\n" % boundary).encode()
    req = urllib.request.Request(
        PANEL + "/upload", data=body,
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode(), strict=False)


def submit(img_path, prompt):
    params = dict(BASE_PARAMS, mode="i2v", image=img_path, prompt=prompt)
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(
        PANEL + "/queue/add", data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode(), strict=False)


def verify(job_id, expect_tier):
    """提交后回读，核对 engine/mode/tier —— 唯一的失败可见点。"""
    d = status()
    cur = d.get("current") or {}
    p = cur.get("params") or {}
    return dict(
        id=cur.get("id"), running=d.get("running"),
        engine=p.get("engine"), mode=p.get("mode"), tier=p.get("h3_tier"),
        ok=(cur.get("id") == job_id and p.get("engine") == "h3"
            and p.get("mode") == "i2v" and p.get("h3_tier") == expect_tier))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--batch", type=int, default=0)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--no-wait", action="store_true", help="提交后不等它跑完")
    a = ap.parse_args()

    if a.check or a.list:
        d = status()
        cur = d.get("current") or {}
        print("running %s  current %s  queue %d" % (
            d.get("running"), cur.get("id"), len(d.get("queue") or [])))
        for s in SHOTS:
            print("  batch%d %s %-22s %s  %.2fs" % (
                s["batch"], s["key"], s["seg"], s["still"], s["sec"]))
        return

    todo = [s for s in SHOTS if not a.batch or s["batch"] == a.batch]
    if not todo:
        print("no shots for batch", a.batch)
        return

    for s in todo:
        d = status()
        if d.get("running"):
            print("GPU busy (%s), waiting..." % (d.get("current") or {}).get("id"))
            while status().get("running"):
                time.sleep(30)

        png = os.path.join(STILLS, s["still"])
        if not os.path.exists(png):
            print("MISSING still:", png)
            continue

        up = upload(png)
        if not up.get("ok"):
            print("upload failed:", up)
            continue
        r = submit(up["path"], s["prompt"])
        job = r.get("id")
        if not r.get("ok") or not job:
            print("submit failed:", r)
            continue

        time.sleep(3)
        v = verify(job, BASE_PARAMS["h3_tier"])
        print("%s %-22s job=%s  verify: engine=%s mode=%s tier=%s  %s" % (
            s["key"], s["seg"], job, v["engine"], v["mode"], v["tier"],
            "OK" if v["ok"] else "!!! MISMATCH — 任务可能回落成 LTX，立刻 /stop"))
        if not v["ok"]:
            sys.exit(1)

        if not a.no_wait:
            t0 = time.time()
            while True:
                cur = (status().get("current") or {})
                if cur.get("id") != job:
                    break
                time.sleep(30)
            print("  done in %.1f min" % ((time.time() - t0) / 60))


if __name__ == "__main__":
    main()
