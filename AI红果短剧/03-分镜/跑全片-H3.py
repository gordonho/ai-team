#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EP01 全片 H3 a2v 流水线 —— 音频驱动对口型（R2V）

依据（2026-12-01 实测，非推测）：
  · 对照实验 job j-1a22f3957fe-053：同一首帧+同一音频+同一 prompt，只换引擎。
    LTX 露齿像素全程 0（嘴没张开过），H3 在帧 11-24 露齿 57-75px，
    与音频能量最高窗（帧 12-26）重叠 12 帧 → H3 真在对口型。
  · ican 09:55 看片确认「口型声音对上了」，Owner 批准全量重渲。

为什么不用旧脚本的两个坑（另一个 agent 的 跑全片-H3.sh 已踩）：
  1. 端口变了：Phosphene 升级 v5.0.98 后从 8930 挪到 8931。
  2. /queue/add 的参数白名单会**静默丢参并回落 LTX**：必须 urlencoded
     （multipart/JSON 会被丢弃），且 engine=h3 + mode=a2v + h3_tier 三个
     字段必须同时给全，缺一个就回落。提交后必须回读校验。

用法：
  python3 03-分镜/跑全片-H3.py            # dry-run
  python3 03-分镜/跑全片-H3.py go         # 全跑
  python3 03-分镜/跑全片-H3.py go 2 4b    # 只跑指定 key
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

API = os.environ.get("PHOSPHENE_API", "http://127.0.0.1:8931")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "03-分镜", "流水线日志")
LEDGER = os.path.join(OUT, "h3-台账-Hermes.txt")
PY = "/opt/homebrew/bin/python3"

PROMPT_1 = ("Live-action, vertical 9:16, a dim bedroom at night, 23:40. Low warm yellow side "
            "light from the left rear, a table lamp filling her right cheek, a soft haze on the "
            "mirror glass, the rest of the room in darkness. A young Chinese woman in her late "
            "twenties, medium shot, standing three-quarters to camera in front of a full-length "
            "mirror: long straight black centre-parted hair past the shoulders, no fringe, a beige "
            "blazer over a crisp white shirt buttoned to the second button, the collar standing "
            "flat and unwrinkled, cool muted dusty-rose lips, shoulders relaxed and uneven, one "
            "lower than the other. She faces the mirror and speaks quietly, staying in place. "
            "Static camera, no camera movement.")
PROMPT_2 = ('Live-action, vertical 9:16, a corporate office lobby, the camera inside the lobby facing the entrance. '
            'Behind her a glass entrance door set in a dark metal frame boxes her in; empty desks and office chairs '
            'sit further back on the right. Flat cold white ceiling light spread evenly overhead, plain pale grey floor. '
            'A young Chinese woman in her late twenties, near full-body shot, small in frame with generous headroom '
            'above her head, standing still and centred in the doorway: long straight black centre-parted hair past '
            'the shoulders, no fringe, a beige blazer over a crisp white shirt buttoned to the second button, the '
            'collar standing flat and unwrinkled, deep dark red lips, level shoulders, both arms hanging straight down '
            'at her sides, eyes half-lowered. She speaks quietly, staying in place. Static camera, no camera movement.')

PROMPT_3 = ("Live-action, vertical 9:16, a dim bedroom at night. Low warm yellow side light, a "
            "soft haze on the mirror glass. A young Chinese woman in her late twenties, medium "
            "shot, in front of a full-length mirror: long straight black centre-parted hair, no "
            "fringe, a beige blazer over a crisp white shirt. She speaks quietly, staying in "
            "place. Static camera, no camera movement.")

S = os.path.join(ROOT, "03-分镜", "stills", "out")
A = os.path.join(ROOT, "04-音频", "EP01")

# 镜2 的两条同事画外音：按剪辑稿走「静帧 + 画外音、嘴闭合」，
# 不做 a2v 渲染（嘴动是错的）。成片拼接时用 vo 段。
VO_KEYS = {"5", "7"}

PROMPTS = {"1": PROMPT_1, "2": PROMPT_2, "3": PROMPT_3}

# key | 标签 | 首帧 | WAV | prompt 组
ITEMS = [
    ("1",  "镜1句1",   f"{S}/STILL-01_v1.png", f"{A}/校准-我丈夫死了四天-13字.wav", "1"),
    ("2",  "镜1句2",   f"{S}/STILL-01_v1.png", f"{A}/试音-林晚-serena-定制指令-12字.wav", "1"),
    ("3",  "镜1句3",   f"{S}/STILL-01_v1.png", f"{A}/校准-所以你来-4字.wav", "1"),
    ("4a", "镜1句4a",  f"{S}/STILL-04A_v1.png", f"{A}/speech_20261130_171335_实测-镜1句4a.wav", "1"),
    ("4b", "镜1句4b",  f"{S}/STILL-03_v2.png", f"{A}/speech_20261130_171343_实测-镜1句4b.wav", "1"),
    ("5",  "镜2句1画外", f"{S}/STILL-05.png", f"{A}/speech_20261130_171400_实测-镜2句1.wav", "2"),
    ("6",  "镜2句2",   f"{S}/STILL-05.png", f"{A}/speech_20261130_171346_实测-镜2句2.wav", "2"),
    ("7",  "镜2句3画外", f"{S}/STILL-05.png", f"{A}/speech_20261130_171403_实测-镜2句3.wav", "2"),
    ("8",  "镜2句4",   f"{S}/STILL-05.png", f"{A}/校准-没睡-2字.wav", "2"),
    ("9",  "镜3句1",   f"{S}/STILL-08_v2.png", f"{A}/speech_20261130_171355_实测-镜3句1.wav", "3"),
    ("10", "镜3句2",   f"{S}/STILL-09_v1.png", f"{A}/校准-问了三句-4字.wav", "3"),
    ("11", "镜3句3",   f"{S}/STILL-09_v1.png", f"{A}/speech_20261130_171348_实测-镜3句3.wav", "3"),
    ("12", "镜3句4",   f"{S}/STILL-08_v2.png", f"{A}/speech_20261130_171358_实测-镜3句4.wav", "3"),
    ("13", "镜3句5",   f"{S}/STILL-09_v1.png", f"{A}/试音-镜中人-serena-定制指令-10字.wav", "3"),
    ("14", "镜3句6",   f"{S}/STILL-09_v1.png", f"{A}/speech_20261130_171351_实测-镜3句6.wav", "3"),
]


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(os.path.join(OUT, "h3-Hermes.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def curl(args, timeout=300):
    p = subprocess.run(["curl", "-sS", "-m", str(timeout)] + args,
                       capture_output=True, text=True)
    return p.stdout


def status():
    raw = curl(["-m", "20", f"{API}/status"], timeout=30)
    try:
        return json.loads(raw, strict=False)
    except Exception:
        return {}


def upload(field, path):
    raw = curl(["-m", "300", "-F", f"{field}=@{path}", f"{API}/upload"], timeout=330)
    try:
        d = json.loads(raw, strict=False)
        return d.get("path") or ""
    except Exception:
        return ""


def submit(still, wav, prompt):
    sp = upload("image", still)
    wp = upload("audio", wav)
    if not sp or not wp:
        return "", "UPLOAD_FAIL"
    fields = {
        "mode": "a2v", "engine": "h3",
        "h3_tier": "draft_5s", "h3_quality": "draft", "h3_length": "5s",
        "h3_orientation": "portrait", "h3_upscale": "fit_720p",
        "seed": "1742511426", "a2v_scene_sound": "off",
        "image": sp, "audio": wp, "prompt": prompt,
    }
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(f"{API}/queue/add", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        out = urllib.request.urlopen(req, timeout=120).read().decode()
    except Exception as e:
        return "", f"SUBMIT_ERR:{str(e)[:80]}"
    try:
        jid = json.loads(out, strict=False).get("id") or ""
    except Exception:
        jid = ""
    return jid, ("" if jid else out[:160])


def find_job(jid):
    d = status()
    for x in ([d.get("current")] or []) + (d.get("queue") or []) + (d.get("history") or []):
        if x and x.get("id") == jid:
            return x
    return None


def wait_idle(limit=1800):
    t0 = time.time()
    while time.time() - t0 < limit:
        d = status()
        if not d.get("running") and not (d.get("queue") or []):
            return True
        time.sleep(20)
    return False


def _norm(s):
    """把音频路径归一化成可比较的名字：去目录、去扩展名、'-' 与 '_' 统一。

    引擎给上传文件加时间戳前缀（1796091998822_试音_林晚_...），所以归一化后
    要用「后缀包含」而不是全等来匹配。
    """
    b = os.path.basename(s or "").rsplit(".", 1)[0]
    return b.replace("-", "_").replace(" ", "_")


def _same_audio(engine_audio, wav_path):
    a = _norm(engine_audio)
    w = _norm(wav_path)
    return bool(w) and (a == w or a.endswith(w))


def adopt_existing(done_keys):
    """扫描引擎 history/queue/current，把属于本脚本条目的 job 认领下来。

    认领一律按 job_id 走：面板的产物文件名是按 prompt 自动生成的，跟 job_id
    没有任何对应关系（句1 的两个产物文件名就完全看不出谁是谁），所以认领完
    必须从 /status 的 history 记录里取 output_path，绝不靠文件名匹配。

    同一个 key 可能有多个候选（句1 就有 job-053 和 job-004 两条），所以还要
    校验 prompt 完全一致：job-004 的 prompt 里带了 <d>[English] 对白标签，
    是另一种渲染条件（引擎自合成语音那一路），不是同一条的第二个产物。

    返回 {key: job} —— done 的直接进台账，running/queued 的由主循环等它。
    """
    out = {}
    d = status()
    jobs = ([d.get("current")] or []) + (d.get("queue") or []) + (d.get("history") or [])
    for k, lb, st, wv, pg in ITEMS:
        if k in done_keys:
            continue
        if k in VO_KEYS:
            # 镜2 两条同事画外音按剪辑稿走「静帧+画外音、嘴闭合」，
            # 引擎侧就算有同音频的 job 也不该进这条流水线的台账
            # （历史里那两条是 ltx 引擎的旧产物，不是 H3 a2v）。
            continue
        want = (PROMPTS.get(pg) or "").strip()
        cands = []
        for j in jobs:
            if not j:
                continue
            p = j.get("params") or {}
            if p.get("engine") != "h3" or p.get("mode") != "a2v":
                continue
            if not _same_audio(p.get("audio"), wv):
                continue
            if want and (p.get("prompt") or "").strip() != want:
                log(f"⤼ {k} 候选 {j.get('id')} 的 prompt 与本脚本不一致"
                    f"（不是同一条的渲染条件），不认领")
                continue
            cands.append(j)
        if not cands:
            continue
        done = [j for j in cands if j.get("status") == "done" and j.get("output_path")]
        pool = done if done else cands
        j = max(pool, key=lambda x: x.get("queued_at") or "")
        out[k] = j
        if j.get("status") == "done" and j.get("output_path"):
            with open(LEDGER, "a", encoding="utf-8") as f:
                f.write(f"{k}|{lb}|{j.get('id')}|done|{j.get('output_path')}\n")
            done_keys.add(k)
    return out


def main():
    os.makedirs(OUT, exist_ok=True)
    if len(sys.argv) < 2 or sys.argv[1] != "go":
        print("=== EP01 全片 H3 a2v 计划（dry-run，未提交）===")
        for k, lb, st, wv, pg in ITEMS:
            s = "OK" if os.path.exists(st) else "缺失!"
            w = "OK" if os.path.exists(wv) else "缺失!"
            dur = ""
            try:
                dur = subprocess.run(
                    ["/opt/homebrew/bin/ffprobe", "-v", "error", "-show_entries",
                     "format=duration", "-of", "csv=p=0", wv],
                    capture_output=True, text=True).stdout.strip()
            except Exception:
                pass
            print(f"  {k:4s} {lb:12s} still={s:4s} wav={w:4s} {dur:>6s}  {os.path.basename(wv)}")
        print(f"\n共 {len(ITEMS)} 条 | draft_5s 384x640 → fit_720p | 单条约 1063s，合计约 {len(ITEMS)*1063/3600:.1f}h")
        return 0

    want = set(sys.argv[2:])
    # 台账里已有的 done 条目不再重渲（句1 已有 ican 看过的那版 H3 成品）
    done_keys = set()
    if os.path.exists(LEDGER):
        for line in open(LEDGER, encoding="utf-8"):
            pp = line.strip().split("|")
            if len(pp) >= 5 and pp[3] == "done" and pp[4] and os.path.exists(pp[4]):
                done_keys.add(pp[0])
        if done_keys:
            log(f"台账已有成品，跳过: {','.join(sorted(done_keys))}")
    # 认领引擎侧已提交但还没记账的 job —— 脚本被回收后重启靠这个避免重复提交。
    # 引擎 history 里的 params.audio 是 uploads 路径，文件名把原名的 '-' 换成了 '_'，
    # 所以按归一化后的音频名匹配。
    adopted = adopt_existing(done_keys)
    if adopted:
        log(f"认领引擎侧已有 job: {adopted}")
    prompts = PROMPTS
    for k, lb, st, wv, pg in ITEMS:
        if want and k not in want:
            continue
        if k in VO_KEYS:
            log(f"⤼ {k} {lb} 是画外音（静帧+画外音、嘴闭合），不需要 a2v 渲染")
            continue
        if k in done_keys:
            log(f"⤼ {k} {lb} 已有成品，跳过")
            continue
        if k in adopted:
            j = adopted[k]
            jid = j.get("id")
            log(f"{lb} → 认领引擎侧 job {jid}（{j.get('status')}），等它渲完")
            t0 = time.time()
            stt = j.get("status")
            while time.time() - t0 < 3600:
                job = find_job(jid) or {}
                stt = job.get("status") or "unknown"
                if stt in ("done", "failed", "error", "cancelled"):
                    break
                time.sleep(20)
            outp = (job.get("output_path") or "")
            log(f"{lb} → {stt}  {jid}  {os.path.basename(outp) if outp else ''}")
            if stt == "done" and outp:
                with open(LEDGER, "a", encoding="utf-8") as f:
                    f.write(f"{k}|{lb}|{jid}|done|{outp}\n")
            continue
        if not (os.path.exists(st) and os.path.exists(wv)):
            log(f"✗ {k} {lb} 素材缺失，跳过")
            continue
        log(f"{lb} → 等 GPU 空闲")
        if not wait_idle():
            log("GPU 一直忙，超时退出")
            return 1
        jid, err = submit(st, wv, prompts[pg])
        if not jid:
            log(f"✗ {k} {lb} 提交失败: {err}")
            with open(LEDGER, "a", encoding="utf-8") as f:
                f.write(f"{k}|{lb}||{err}\n")
            continue
        time.sleep(5)
        job = find_job(jid) or {}
        p = job.get("params") or {}
        chk = f'{p.get("engine")}/{p.get("mode")}/{p.get("h3_tier")}/{p.get("width")}x{p.get("height")}'
        log(f"{lb} → {jid}  回读: {chk}")
        if not str(chk).startswith("h3/a2v"):
            log(f"✗ {k} {lb} 参数未生效（{chk}），停掉该任务")
            curl(["-m", "15", f"{API}/stop?id={jid}"])
            with open(LEDGER, "a", encoding="utf-8") as f:
                f.write(f"{k}|{lb}|{jid}||engine_fallback({chk})\n")
            continue
        # 等这一条渲完（不抢 GPU）
        t0 = time.time()
        st = "unknown"
        while time.time() - t0 < 3600:
            job = find_job(jid) or {}
            st = job.get("status") or "unknown"
            if st in ("done", "failed", "error", "cancelled"):
                break
            time.sleep(20)
        out = job.get("output_path") or ""
        log(f"{lb} → {st}  {jid}  {os.path.basename(out) if out else ''}")
        with open(LEDGER, "a", encoding="utf-8") as f:
            f.write(f"{k}|{lb}|{jid}|{st}|{out}\n")
    log("全部完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
