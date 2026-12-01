#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重渲 13 段 a2v 台词段：把「末帧冻住」改成「全程活口型」。

问题（ican 2026-12-01 19:12 指出）：
    成片里每两段视频的衔接处都会「定住不动」。根因之一是这个管线把长台词
    塞进 draft_5s 的固定时长里 —— 引擎按时长生成，台词没说完就停，画面
    后半段是静止的。实测 v11 里 46.67–49.92s 停了 3.25s、55.08–57.79s
    停了 2.71s，都是台词段。

做法：
    · 首选 h3_tier=draft_10s（如果引擎认），让引擎有足够时长跑完口型
    · 提示词统一去掉「staying in place / static camera」这类「别动」的指令，
      改成「说话时自然的面部与上身动作」——冻结是提示词写出来的
    · 提交后回读 h3_tier，不符立刻中止（静默失败必须变断言）

三种模式：
    python3 重渲台词段-活口型.py            # dry：打印计划
    python3 重渲台词段-活口型.py smoke      # 冒烟：提交 1 段，回读校验，立刻 /stop
    python3 重渲台词段-活口型.py go         # 全跑：串行 13 段，逐段落台账
    python3 重渲台词段-活口型.py go 13 14   # 只跑指定 key（用于「只做最长的几段」）
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

API = os.environ.get("PHOSPHENE_API", "http://127.0.0.1:8931")
ROOT = "/Users/gordon/clawd-team-repo/AI红果短剧"
OUT = os.path.join(ROOT, "03-分镜", "流水线日志")
LEDGER = os.path.join(OUT, "a2v-重渲-台账.txt")

# 参数锁定。draft_10s 待冒烟验证：引擎若回落成 5s，断言会立刻中止。
PARAMS = {
    "engine": "h3",
    "mode": "a2v",
    "h3_quality": "draft",
    "h3_tier": "draft_10s",
    "h3_length": "10s",
    "h3_orientation": "portrait",
    "h3_upscale": "fit_720p",
    "a2v_scene_sound": "off",
    "seed": "1742511426",
}
REQUIRED = ("engine", "mode", "h3_tier", "h3_quality", "h3_length")
WANT = {"engine": "h3", "mode": "a2v", "h3_tier": "draft_10s",
        "h3_quality": "draft", "h3_length": "10s"}

# 提示词：保留原来的场景/角色设定（保证与静帧一致），删掉「别动」，
# 加上「说话时持续的小幅动作」。
# ⚠ 只改动作与运镜描述，不改外貌 —— 外貌一改，引擎会换人。
_BASE_1 = ("Live-action, vertical 9:16, a dim bedroom at night, 23:40. Low warm yellow side "
           "light from the left rear, a table lamp filling her right cheek, a soft haze on the "
           "mirror glass, the rest of the room in darkness. A young Chinese woman in her late "
           "twenties, medium shot, standing three-quarters to camera in front of a full-length "
           "mirror: long straight black centre-parted hair past the shoulders, no fringe, a beige "
           "blazer over a crisp white shirt buttoned to the second button, the collar standing "
           "flat and unwrinkled, cool muted dusty-rose lips, shoulders relaxed and uneven, one "
           "lower than the other. She faces the mirror and speaks quietly. ")
_MOTION = ("She never freezes: while she speaks her lips and jaw move continuously, her chest "
           "rises and falls with her breath, her shoulders shift with small weight changes, "
           "strands of hair stir, her eyes move. The camera holds a slow, barely perceptible "
           "push-in. Continuous motion from the first frame to the last, no held frame, "
           "no still image, natural performance.")

_BASE_2 = ('Live-action, vertical 9:16, a corporate office lobby, the camera inside the lobby '
           'facing the entrance. Behind her a glass entrance door set in a dark metal frame '
           'boxes her in; empty desks and office chairs sit further back on the right. Flat cold '
           'white ceiling light spread evenly overhead, plain pale grey floor. A young Chinese '
           'woman in her late twenties, near full-body shot, small in frame with generous '
           'headroom above her head, standing centred in the doorway: long straight black '
           'centre-parted hair past the shoulders, no fringe, a beige blazer over a crisp white '
           'shirt buttoned to the second button, the collar standing flat and unwrinkled, deep '
           'dark red lips, level shoulders, both arms hanging straight down at her sides, eyes '
           'half-lowered. She speaks quietly. ')
_MOTION_2 = ("She never freezes: her lips and jaw move continuously while she speaks, her chest "
             "rises with her breath, her shoulders settle and shift, strands of hair stir, her "
             "eyes move. The camera holds a slow, barely perceptible push-in. Continuous motion "
             "from the first frame to the last, no held frame, no still image.")

_BASE_3 = ("Live-action, vertical 9:16, a dim bedroom at night. Low warm yellow side light, a "
           "soft haze on the mirror glass. A young Chinese woman in her late twenties, medium "
           "shot, in front of a full-length mirror: long straight black centre-parted hair, "
           "no fringe, a beige blazer over a crisp white shirt. She speaks quietly. ")

S = os.path.join(ROOT, "03-分镜", "stills", "out")
A = os.path.join(ROOT, "04-音频", "EP01")

# key | 标签 | 首帧 | WAV | prompt
ITEMS = [
    ("1",  "镜1句1",  f"{S}/STILL-01_v1.png", f"{A}/校准-我丈夫死了四天-13字.wav", _BASE_1 + _MOTION),
    ("4a", "镜1句4a", f"{S}/STILL-04A_v1.png", f"{A}/speech_20261130_171335_实测-镜1句4a.wav", _BASE_1 + _MOTION),
    ("4b", "镜1句4b", f"{S}/STILL-03_v2.png", f"{A}/speech_20261130_171343_实测-镜1句4b.wav", _BASE_1 + _MOTION),
    ("6",  "镜2句2",  f"{S}/STILL-05.png", f"{A}/speech_20261130_171346_实测-镜2句2.wav", _BASE_2 + _MOTION_2),
    ("8",  "镜2句4",  f"{S}/STILL-05.png", f"{A}/校准-没睡-2字.wav", _BASE_2 + _MOTION_2),
    ("9",  "镜3句1",  f"{S}/STILL-08_v2.png", f"{A}/speech_20261130_171355_实测-镜3句1.wav", _BASE_3 + _MOTION),
    ("12", "镜3句4",  f"{S}/STILL-08_v2.png", f"{A}/speech_20261130_171358_实测-镜3句4.wav", _BASE_3 + _MOTION),
    ("10", "镜3句2",  f"{S}/STILL-09_v1.png", f"{A}/校准-问了三句-4字.wav", _BASE_3 + _MOTION),
    ("11", "镜3句3",  f"{S}/STILL-09_v1.png", f"{A}/speech_20261130_171348_实测-镜3句3.wav", _BASE_3 + _MOTION),
    ("13", "镜3句5",  f"{S}/STILL-09_v1.png", f"{A}/试音-镜中人-serena-定制指令-10字.wav", _BASE_3 + _MOTION),
    ("14", "镜3句6",  f"{S}/STILL-09_v1.png", f"{A}/speech_20261130_171351_实测-镜3句6.wav", _BASE_3 + _MOTION),
    ("2",  "镜1句2",  f"{S}/STILL-01_v1.png", f"{A}/试音-林晚-serena-定制指令-12字.wav", _BASE_1 + _MOTION),
    ("3",  "镜1句3",  f"{S}/STILL-01_v1.png", f"{A}/校准-所以你来-4字.wav", _BASE_1 + _MOTION),
]
# 顺序按「静帧最强、台词最长」排前，先出最值钱的段。
# 静帧重复的段紧凑排在后面，引擎缓存同首帧会快一些。


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(os.path.join(OUT, "重渲台词段.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def curl(args, timeout=300):
    p = subprocess.run(["/usr/bin/curl", "-sS", "-m", str(timeout)] + args,
                       capture_output=True, text=True)
    return p.stdout


def status():
    try:
        return json.loads(curl([f"{API}/status"], 30), strict=False)
    except Exception:
        return {}


def upload(field, path):
    raw = curl(["-m", "300", "-F", f"{field}=@{path}", f"{API}/upload"], 330)
    try:
        return json.loads(raw, strict=False).get("path") or ""
    except Exception:
        return ""


def submit(still, wav, prompt, label):
    sp = upload("image", still)
    if not sp:
        return "", "UPLOAD_IMAGE_FAIL"
    wp = upload("audio", wav)
    if not wp:
        return "", "UPLOAD_AUDIO_FAIL"
    f = dict(PARAMS)
    f.update({"image": sp, "audio": wp, "prompt": prompt, "label": label})
    body = urllib.parse.urlencode(f).encode()
    req = urllib.request.Request(f"{API}/queue/add", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        out = urllib.request.urlopen(req, timeout=180).read().decode()
    except Exception as e:
        return "", f"SUBMIT_ERR:{str(e)[:80]}"
    try:
        jid = json.loads(out, strict=False).get("id") or ""
    except Exception:
        jid = ""
    return jid, ("" if jid else out[:200])


def find_job(jid, limit=20):
    """job 可能在 current / queue / 已完成的最近列表里。"""
    d = status()
    cands = [d.get("current")] + list(d.get("queue") or [])
    for x in cands:
        if x and x.get("id") == jid:
            return x
    # 已完成的：引擎没有 /history，用 /status 的 recent（若有）
    for key in ("recent", "done", "completed", "history"):
        for x in (d.get(key) or []):
            if x and x.get("id") == jid:
                return x
    return None


def assert_params(jid, want_label):
    """静默失败必须变断言：提交后回读 engine/mode/tier/label，不符立刻中止。"""
    for _ in range(10):
        j = find_job(jid)
        if j:
            break
        time.sleep(3)
    if not j:
        return "JOB_NOT_FOUND"
    p = j.get("params") or {}
    for k, v in WANT.items():
        if str(p.get(k)) != v:
            return f"PARAM_LOST:{k}={p.get(k)!r} want {v!r}"
    # label 在 a2v 模式不回显（实测 j-1a2315bc5c4-028：params["label"]=None，
    # 而同一字段在 i2v 是回显的）。所以 label 只做「记下来」不做事后断言，
    # 否则每段都会被自己的守卫拦死。任务身份靠 jid + 台账，不靠 label。
    if want_label:
        log(f"  (label 未回显，a2v 已知行为；按 jid {jid} 记账)")
    return ""


def wait_idle(limit=3600):
    t0 = time.time()
    while time.time() - t0 < limit:
        d = status()
        if not d.get("running") and not (d.get("queue") or []):
            return True
        time.sleep(20)
    return False


def wait_done(jid, limit=5400):
    t0 = time.time()
    last = None
    while time.time() - t0 < limit:
        d = status()
        cur = d.get("current") or {}
        if cur.get("id") == jid:
            pr = (cur.get("progress") or {}).get("pct")
            if pr != last:
                last = pr
            time.sleep(15)
            continue
        # 不在 current 了：查队列
        if any((q or {}).get("id") == jid for q in (d.get("queue") or [])):
            time.sleep(15)
            continue
        # 既不在 current 也不在 queue → 结束（成功或失败）
        for key in ("recent", "done", "completed"):
            for x in (d.get(key) or []):
                if x and x.get("id") == jid:
                    # ⚠ current/queue 里的对象没有 output 字段，产物路径在
                    # history 的 output_path。两处都要看，否则台账记空路径。
                    if not (x.get("output") or x.get("result")):
                        x = dict(x)
                        x["output"] = x.get("output_path") or x.get("raw_path") or ""
                    return x
        return {"id": jid, "state": "left_queue"}
    return None


def already_done(key):
    """history 里是否已有该 key 完成的重渲产物。

    认办法：本脚本提交时 prompt 里带「She never freezes」这句标记，
    在 history 的 params.prompt 里匹配到它并且 status=done，就算做过。
    key 靠首帧文件名 + 音频文件名反查（history 里 params.image / params.audio
    都是上传后的路径，含原文件名后缀）。
    """
    item = next((it for it in ITEMS if it[0] == key), None)
    if not item:
        return ""
    _, _, still, wav, _ = item
    want_img = os.path.basename(still).rsplit(".", 1)[0].replace("-", "_")
    want_wav = os.path.basename(wav).rsplit(".", 1)[0].replace("-", "_")
    d = status()
    for x in (d.get("history") or []):
        p = x.get("params") or {}
        if p.get("mode") != "a2v" or p.get("h3_tier") != PARAMS["h3_tier"]:
            continue
        if x.get("status") not in ("done", "completed", "success"):
            continue
        pr = (p.get("prompt") or "")
        if "She never freezes" not in pr:
            continue
        img = (p.get("image") or "").replace("-", "_")
        aud = (p.get("audio") or "").replace("-", "_")
        if want_img in img and want_wav in aud:
            return x.get("output_path") or ""
    return ""


def own():
    """认领引擎里「现在正在跑的那一个」job，等到出片再落台账。

    场景：提交方进程被容器回收，但 GPU 上的 job 还在跑（实测 19:29 提交的
    j-1a2315d8619-030 一直跑到 70%+）。不能重新提交（白烧 GPU），也不能
    不管（台账会缺一段）。这里直接把在跑的那个接过来。
    """
    d = status()
    c = d.get("current") or {}
    jid = c.get("id")
    if not jid:
        log("没有在跑的 job")
        return 1
    p = c.get("params") or {}
    label = p.get("label") or ""
    key = (label.split("-")[0] if label else "?")
    log(f"认领在跑 job {jid} label={label!r} key={key} "
        f"tier={p.get('h3_tier')} pct={(c.get('progress') or {}).get('pct')}")
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps({"key": key, "name": label or jid, "jid": jid,
                            "state": "submitted", "tier": p.get("h3_tier"),
                            "adopted_running": True}, ensure_ascii=False) + "\n")
    t0 = time.time()
    res = wait_done(jid)
    el = time.time() - t0
    if not res:
        log("✗ 等超时")
        return 1
    out = res.get("output") or res.get("output_path") or ""
    size = os.path.getsize(out) if out and os.path.exists(out) else 0
    log(f"✓ 完成 {el:.0f}s size={size} {out}")
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps({"key": key, "name": label, "jid": jid, "elapsed": round(el, 1),
                            "output": out, "output_real": os.path.realpath(out) if out else "",
                            "size": size, "state": res.get("status") or res.get("state"),
                            "adopted_running": True}, ensure_ascii=False) + "\n")
    return 0


def adopt(picks):
    """认领模式：账本里已 submitted/未落成果的 job，回查引擎当前状态并补齐记录。

    用途：脚本进程被杀后重跑，不让已提交的 job 变成孤儿（否则会重复提交、
    白烧一遍 GPU）。
    """
    if not os.path.exists(LEDGER):
        log("账本为空")
        return 0
    recs = [json.loads(l) for l in open(LEDGER, encoding="utf-8") if l.strip()]
    done = {r["key"] for r in recs if r.get("size")}
    pend = [r for r in recs if r.get("state") == "submitted" and r["key"] not in done]
    if picks:
        pend = [r for r in pend if r["key"] in picks]
    log(f"待认领 {len(pend)} 个: {[r['key'] + '/' + r['jid'] for r in pend]}")
    d = status()
    hist = {x.get("id"): x for x in (d.get("history") or [])}
    cur = d.get("current") or {}
    q = {x.get("id"): x for x in (d.get("queue") or [])}
    for r in pend:
        jid = r["jid"]
        x = hist.get(jid) or (cur if cur.get("id") == jid else None) or q.get(jid)
        if not x:
            log(f"  {r['key']} {jid} 引擎里找不到（history 保留 50 条，可能已被挤掉）")
            continue
        st = x.get("status") or x.get("state") or "?"
        out = x.get("output_path") or x.get("raw_path") or ""
        size = os.path.getsize(out) if out and os.path.exists(out) else 0
        log(f"  {r['key']} {jid} status={st} size={size} {out[-40:] if out else ''}")
        if size:
            rec = dict(r); rec.update({"state": "done", "size": size,
                                       "output": out, "output_real": os.path.realpath(out),
                                       "adopted": True})
            with open(LEDGER, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return 0


def main():
    argv = sys.argv[1:]
    mode = argv[0] if argv else "dry"
    picks = set(argv[1:])

    if mode == "adopt":
        return adopt(picks)
    if mode == "own":          # 认领当前正在跑的 job（进程被杀后的恢复入口）
        return own()

    items = [it for it in ITEMS if (not picks or it[0] in picks)]
    if mode == "rest":
        items = [it for it in ITEMS if not already_done(it[0])]
        mode = "go"
        log(f"rest 模式：跳过已完成的，还剩 {len(items)} 段")
    log(f"=== 重渲台词段 {len(items)} 段  mode={mode}  tier={PARAMS['h3_tier']} ===")
    for k, name, st, wv, _ in items:
        ok = os.path.exists(st) and os.path.exists(wv)
        log(f"  {k:3s} {name:8s} {'OK' if ok else '⚠缺素材'}  {os.path.basename(wv)}")
    if mode == "dry":
        return 0

    for k, name, st, wv, pr in items:
        if not (os.path.exists(st) and os.path.exists(wv)):
            log(f"✗ {k} 缺素材，跳过")
            continue
        if not wait_idle():
            log("✗ 等 GPU 空闲超时")
            return 1
        # 每次提交前先对账：history 里已有本段完成的产物就跳过（幂等）。
        # 这条是给「进程被反复重启后自动重跑」用的 —— 没有它，每次重跑
        # 都会从第一段开始重新提交，白烧一遍 GPU。
        pre = already_done(k)
        if pre:
            log(f"= {k} 已有产物，跳过提交（{pre[-40:]}）")
            continue
        jid, err = submit(st, wv, pr, label=f"{k}-{name}")
        if not jid:
            log(f"✗ {k} 提交失败: {err}")
            return 1
        log(f"→ {k} {name} jid={jid}")
        perr = assert_params(jid, f"{k}-{name}")
        if perr:
            log(f"✗ 参数断言失败 {perr} —— 立刻 stop 并中止后续提交")
            curl(["-X", "POST", f"{API}/stop?id={jid}"], 30)
            return 1
        if mode == "smoke":
            log("冒烟通过（参数全部回显正确），立刻 stop")
            curl(["-X", "POST", f"{API}/stop?id={jid}"], 30)
            return 0

        # 提交成功即落一条 ADOPT 记录：这样即使本进程被容器回收（实测出现过），
        # 也有「已提交哪些 job、用什么参数」的落盘证据，重跑前先跑 adopt 模式认领。
        with open(LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps({"key": k, "name": name, "jid": jid, "state": "submitted",
                                "tier": PARAMS["h3_tier"]}, ensure_ascii=False) + "\n")

        t0 = time.time()
        res = wait_done(jid)
        el = time.time() - t0
        if not res:
            log(f"✗ {k} 等待超时（{el:.0f}s）")
            return 1
        out = res.get("output") or res.get("result") or ""
        size = 0
        real = ""
        if out and os.path.exists(out):
            real = os.path.realpath(out)
            size = os.path.getsize(out)
        rec = {"key": k, "name": name, "jid": jid, "elapsed": round(el, 1),
               "output": out, "output_real": real, "size": size,
               "state": res.get("state"), "params": res.get("params")}
        with open(LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        log(f"✓ {k} {name} 完成 {el:.0f}s size={size}")
    log("=== 全部完成 ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
