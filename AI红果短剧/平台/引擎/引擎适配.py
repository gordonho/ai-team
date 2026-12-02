#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""引擎适配层：统一 Phosphene 与 ComfyUI。

分工（Owner 2026-12-01 定）：
  · H3 渲染（音+视频）→ Phosphene 本机 MLX
      已装、已跑通 13/13；自带 TTS 语音模型（speech/base + customvoice），
      音频不出 Phosphene。
  · ComfyUI → 平台层编排 + 可选外部通道
      **不下 H3 权重**（本机磁盘 20GB / 权重仓库 535GB，且 32GB 内存跑不动官方路径）。

设计目标：上层调用方（平台 web、run.py）只认这一个接口，
换引擎不改上层代码。

Phosphene 接口（实测）：
  GET  /status                      引擎状态：running / queue / current / history
  POST /upload   (multipart field)  上传图片或音频，返回内部路径
  POST /queue/add (urlencoded!)      提交任务。**必须 urlencoded**，
                                    multipart/JSON 会被参数白名单静默丢弃并回落 LTX
  提交后必须回读 engine/mode/h3_tier 三个字段校验，否则回落了也不知道

ComfyUI 接口：
  GET  /system_stats                在线检测
  GET  /object_info                 节点清单
  POST /prompt                      提交工作流（API 节点走云，不需要本地权重）
  GET  /history/<prompt_id>         取结果
  GET  /view?filename=...           取产物
"""
import json
import os
import subprocess
import time
import urllib.parse
import urllib.request

PHOSPHENE = os.environ.get("PHOSPHENE_API", "http://127.0.0.1:8931")
COMFY = os.environ.get("COMFY_API", "http://127.0.0.1:8188")
PY = "/opt/homebrew/bin/python3"

# Phosphene 的端口会变：面板启动时从 8930 起扫到 8999 找空口，不保证固定。
# 写死必然再坏 —— 所以先试环境变量，不通就把整个区间扫一遍。
# 容器内固定走 8931（转发器会自己跟上目标端口，见 引擎/转发器.py）。
PHOSPHENE_CANDIDATES = (
    [os.environ.get("PHOSPHENE_API", ""), "http://host.docker.internal:8931"]
    + ["http://127.0.0.1:8931"]
    + [f"http://127.0.0.1:{p}" for p in range(8930, 9000)]
)


def phosphene_base():
    """找出真正可用的 Phosphene 地址。返回 (url, 探测到的端口列表)。"""
    tried = []
    for base in PHOSPHENE_CANDIDATES:
        if not base:
            continue
        if base in tried:
            continue
        tried.append(base)
        if _get_json(f"{base}/status", timeout=6) is not None:
            return base, tried
    return PHOSPHENE, tried


def speech_capabilities():
    """Phosphene 语音（TTS）能力。读 /status 的 speech 段。

    音频不出 Phosphene：出词在面板里做，平台只读回 WAV 与 md5。
    """
    base, _ = phosphene_base()
    d = _get_json(f"{base}/status")
    if d is None:
        return {"can_do": [], "limits": ["Phosphene 离线"],
                "note": "无法读取 speech 能力"}
    sp = d.get("speech") or {}
    can = []
    if sp.get("capable") and sp.get("available"):
        can.append("TTS 配音（speech/base + customvoice）")
    return {
        "capable": sp.get("capable"),
        "available": sp.get("available"),
        "weights_ok": sp.get("weights_ok"),
        "venv_ok": sp.get("venv_ok"),
        "min_ram_gb": sp.get("min_ram_gb"),
        "pack_gb": sp.get("pack_gb"),
        "lipsync_max_sec": sp.get("lipsync_max_sec"),
        "words_per_second": sp.get("words_per_second"),
        "can_do": can,
        "limits": [f"单条上限 {sp.get('lipsync_max_sec')}s" if sp.get("lipsync_max_sec") else "单段最长 15s",
                   f"最低内存 {sp.get('min_ram_gb')}GB" if sp.get("min_ram_gb") else ""],
        "note": "音频不出 Phosphene：出词在面板里做，平台只读回 WAV 与 md5",
    }


def _get_json(url, timeout=10):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode(), strict=False)
    except Exception:
        return None


def _post_form(url, fields, timeout=120):
    """urlencoded POST —— Phosphene /queue/add 只认这个格式。"""
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode()
    except Exception as e:
        return f"__ERR__{e}"


# ---------------- Phosphene ----------------

def phosphene_status():
    base, tried = phosphene_base()
    d = _get_json(f"{base}/status")
    if d is None:
        return {"online": False, "api": base, "tried": tried}
    hist = d.get("history") or []
    h3 = [x for x in hist if (x.get("params") or {}).get("engine") == "h3"]
    cur = d.get("current") or {}
    return {
        "online": True,
        "api": base,
        "tried": tried,
        "running": bool(d.get("running")),
        "queue": len(d.get("queue") or []),
        "current": ({"id": cur.get("id"), "status": cur.get("status"),
                     "engine": (cur.get("params") or {}).get("engine"),
                     "mode": (cur.get("params") or {}).get("mode"),
                     "tier": (cur.get("params") or {}).get("h3_tier"),
                     "frames": (cur.get("params") or {}).get("frames")}
                    if cur else None),
        "h3_history": len(h3),
        "h3_done": len([x for x in h3 if x.get("status") == "done"]),
    }


def phosphene_upload(field, path):
    """上传文件到 Phosphene，返回内部路径。"""
    base, _ = phosphene_base()
    cmd = ["curl", "-sS", "-m", "300", "-F", f"{field}=@{path}", f"{base}/upload"]
    try:
        pr = subprocess.run(cmd, capture_output=True, text=True, timeout=330)
        d = json.loads(pr.stdout, strict=False)
        return d.get("path") or ""
    except Exception:
        return ""


def phosphene_submit(image_path, audio_path, prompt,
                     tier="draft_10s", quality="draft", length="10s",
                     orientation="portrait", upscale="fit_720p",
                     seed="1742511426", scene_sound="off"):
    """提交一条 a2v 任务。

    **三个字段必须同时给全**：engine=h3 + mode=a2v + h3_tier。
    缺任何一个就静默回落 LTX——所以提交后必须回读校验。
    """
    sp = phosphene_upload("image", image_path)
    wp = phosphene_upload("audio", audio_path)
    if not sp or not wp:
        return "", "UPLOAD_FAIL"
    fields = {
        "mode": "a2v", "engine": "h3",
        "h3_tier": tier, "h3_quality": quality, "h3_length": length,
        "h3_orientation": orientation, "h3_upscale": upscale,
        "seed": seed, "a2v_scene_sound": scene_sound,
        "image": sp, "audio": wp, "prompt": prompt,
    }
    base, _ = phosphene_base()
    raw = _post_form(f"{base}/queue/add", fields, timeout=120)
    if raw.startswith("__ERR__"):
        return "", raw[7:]
    try:
        jid = json.loads(raw, strict=False).get("id") or ""
    except Exception:
        jid = ""
    if not jid:
        return "", raw[:200]
    # 回读校验：确认没回落 LTX
    job = phosphene_find(jid)
    if job:
        p = job.get("params") or {}
        if p.get("engine") != "h3" or p.get("mode") != "a2v" or p.get("h3_tier") != tier:
            return jid, (f"回落了！engine={p.get('engine')} mode={p.get('mode')} "
                         f"h3_tier={p.get('h3_tier')}（期望 h3/a2v/{tier}）")
    return jid, ""


def phosphene_find(jid):
    base, _ = phosphene_base()
    d = _get_json(f"{base}/status")
    if not d:
        return None
    for x in ([d.get("current")] or []) + (d.get("queue") or []) + (d.get("history") or []):
        if x and x.get("id") == jid:
            return x
    return None


# ---------------- ComfyUI ----------------

def comfy_status():
    st = _get_json(f"{COMFY}/system_stats")
    if st is None:
        return {"online": False, "api": COMFY,
                "note": "未启动。ComfyUI 走 API 节点，不下 H3 权重"}
    objs = _get_json(f"{COMFY}/object_info") or {}
    h3_nodes = [k for k in objs if "Hailuo" in k or "LipSync" in k or "H3" in k]
    return {
        "online": True,
        "api": COMFY,
        "devices": [x.get("name") for x in (st.get("devices") or [])],
        "h3_nodes": h3_nodes,
        "h3_weights": False,
        "note": "API 节点走云；不下本地 H3 权重",
    }


def comfy_submit(prompt_graph, client_id="ai-team-platform"):
    """提交 ComfyUI 工作流。返回 (prompt_id, 错误信息)。"""
    payload = json.dumps({"prompt": prompt_graph, "client_id": client_id}).encode()
    req = urllib.request.Request(f"{COMFY}/prompt", data=payload,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.loads(r.read().decode(), strict=False)
            return d.get("prompt_id") or "", ""
    except Exception as e:
        return "", str(e)[:200]


def comfy_history(pid):
    return _get_json(f"{COMFY}/history/{pid}")


def comfy_outputs(hist):
    outs = []
    for nid, node in (hist.get("outputs") or {}).items():
        for kind in ("images", "gifs", "videos"):
            for f in (node.get(kind) or []):
                if f.get("filename"):
                    outs.append({"subfolder": f.get("subfolder", ""),
                                 "filename": f["filename"],
                                 "url": f"{COMFY}/view?filename={urllib.parse.quote(f['filename'])}"
                                        f"&subfolder={urllib.parse.quote(f.get('subfolder',''))}"
                                        f"&type={kind[:-1]}"})
    return outs


# ---------------- 统一入口 ----------------

def engine_overview():
    return {"phosphene": phosphene_status(), "comfyui": comfy_status(),
            "ts": time.time()}


def capabilities():
    """平台当前能做什么（给前端渲染能力矩阵）。"""
    ph = phosphene_status()
    cf = comfy_status()
    return {
        "磷城渲染": {
            "引擎": "Phosphene H3 (MLX, 本机)",
            "在线": ph.get("online"),
            "可做": ["a2v 对口型（参考图+参考音频）", "T2V 文生视频", "i2v 首帧驱动",
                     "TTS 配音（speech/base + customvoice）"],
            "限制": ["单段最长 15s", "分档 draft/standard/high", "长片需分段"],
            "端口": phosphene_base()[0],
        },
        "ComfyUI": {
            "引擎": "ComfyUI (平台层 + API 节点)",
            "在线": cf.get("online"),
            "可做": ["节点工作流编排", "API 节点走云（Lip Sync / Extend / Recast）"],
            "限制": ["不下本地 H3 权重", "Partner Node 需 Comfy 账户 credits > 0"],
            "端口": COMFY,
        },
    }
