#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ComfyUI 接入层：工作流模板 + 提交 + 取产物。

Owner 2026-12-02 定：**不下载 H3 模型**。
  · ComfyUI 只做平台层：工作流编排 + API 节点走云
  · 音视频渲染始终在 Phosphene 的 H3（本地 MLX）
  · 本机 ComfyUI 装在外接盘 /Volumes/SSD-HFS/ComfyUI

宿主引擎可达性（容器 → 宿主机）：
  ComfyUI 默认只 LISTEN 127.0.0.1:8188，容器到不了；
  且它校验 Host 头（防 DNS rebinding），容器的 Host: host.docker.internal:8188 会被拒。
  所以用转发器：`python3 fwd.py 8189 8188`，
  转发器把 Host 改写成 127.0.0.1:8188。容器只连 8189。

用法：
  python3 平台/引擎/ComfyUI-接入.py 检查            # 前置条件全检
  python3 平台/引擎/ComfyUI-接入.py 模板             # 列出可用模板
  python3 平台/引擎/ComfyUI-接入.py 提交 <模板>      # 提交一个工作流
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
COMFY = os.environ.get("COMFY_API", "http://127.0.0.1:8188")
COMFY_TPL = os.environ.get("COMFY_TEMPLATES",
                            "/Volumes/SSD-HFS/ComfyUI/ComfyUI/user/default/workflows")
COMFY_HOME = os.environ.get("COMFY_HOME", "/Volumes/SSD-HFS/ComfyUI/ComfyUI")
PY = "/opt/homebrew/bin/python3"


def _get(url, timeout=10):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode(), strict=False)
    except urllib.error.HTTPError as e:
        return {"__http_error__": e.code, "body": e.read().decode()[:200]}
    except Exception:
        return None


def check():
    """前置条件全检。逐条如实报告，不假装。"""
    print("=== ComfyUI 前置条件检查 ===")
    ok = True

    print(f"[1] 服务 {COMFY}")
    st = _get(f"{COMFY}/system_stats")
    if st is None:
        print("    ✗ 连不上")
        print(f"      → 启动：cd {COMFY_HOME} && .venv/bin/python main.py --listen 127.0.0.1 --port 8188")
        ok = False
    else:
        dev = st.get("devices") or []
        print(f"    ✓ 在线。设备：{[d.get('name') for d in dev]}")

    print("[2] H3 节点（Partner Node，需登录 + credits>0）")
    objs = _get(f"{COMFY}/object_info")
    if objs is None:
        print("    ✗ 取不到 /object_info")
        ok = False
    else:
        keys = list(objs.keys())
        h3 = [k for k in keys if any(t in k for t in ("Hailuo", "LipSync", "H3", "MiniMax"))]
        print(f"    节点总数 {len(keys)}，H3 相关 {len(h3)}：{h3[:6]}")
        if not h3:
            print("    ! 没有 H3 节点 —— ComfyUI 版本可能太旧，需 ≥0.34.3")
        else:
            print("    ✓ H3 节点在位")

    print("[3] 本地 H3 权重（必须为 False）")
    models = os.path.join(COMFY_HOME, "models")
    heavy = []
    for sub in ("diffusion_models", "unet", "checkpoints"):
        d = os.path.join(models, sub)
        if os.path.isdir(d):
            for f in os.listdir(d):
                fp = os.path.join(d, f)
                if os.path.isfile(fp) and os.path.getsize(fp) > 100 * 1024 * 1024:
                    heavy.append(f"{sub}/{f} ({os.path.getsize(fp)//1048576}MB)")
    if heavy:
        print(f"    ! 发现有本地大权重：{heavy}")
    else:
        print("    ✓ 没有本地 H3 权重（符合 Owner 决定）")

    print("[4] 工作流模板")
    tpls = []
    for d in (COMFY_TPL, os.path.join(COMFY_HOME, "user/default/workflows")):
        if os.path.isdir(d):
            tpls += [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".json")]
    print(f"    模板 {len(tpls)} 个")
    for t in tpls[:8]:
        print(f"      {os.path.basename(t)}")
    if not tpls:
        print("    ! 没有模板 —— 从 Comfy-Org/workflow_templates 取 api_minimax_h3_*.json")

    print("[5] 容器可达（转发端口 8189）")
    fwd = _get("http://127.0.0.1:8189/system_stats")
    if fwd is None:
        print("    ✗ 转发器没起 → 容器访问不到 ComfyUI")
        print(f"      → python3 ~/.hermes/cache/scratch/fwd.py 8189 8188")
        ok = False
    else:
        print("    ✓ 转发器在（Host 头已重写）")

    print(f"\n结论：{'可以提交' if ok else '前置条件未满足'}")
    return 0 if ok else 1


def list_templates():
    out = []
    for d in (COMFY_TPL, os.path.join(COMFY_HOME, "user/default/workflows")):
        if os.path.isdir(d):
            for f in sorted(os.listdir(d)):
                if f.endswith(".json"):
                    out.append(os.path.join(d, f))
    return out


def load_template(name):
    """按名字找模板（支持 api_minimax_h3_r2v / lipsync 等）。"""
    tpls = list_templates()
    for t in tpls:
        if name.lower() in os.path.basename(t).lower():
            return json.load(open(t, encoding="utf-8"))
    return None


def submit(graph, client_id="ai-team-platform"):
    """提交工作流。返回 (prompt_id, error)。"""
    payload = json.dumps({"prompt": graph, "client_id": client_id}).encode()
    req = urllib.request.Request(f"{COMFY}/prompt", data=payload,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.loads(r.read().decode(), strict=False)
            return d.get("prompt_id") or "", ""
    except urllib.error.HTTPError as e:
        return "", f"HTTP {e.code}: {e.read().decode()[:300]}"
    except Exception as e:
        return "", str(e)[:200]


def poll(pid, timeout=900):
    """轮询直到完成，返回 history 记录。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        h = _get(f"{COMFY}/history/{pid}")
        if h and pid in h:
            st = (h[pid].get("status") or {})
            if st.get("completed") or h[pid].get("outputs"):
                return h[pid]
        time.sleep(3)
    return None


def outputs(hist):
    """从 history 记录取产物。"""
    out = []
    for nid, node in (hist.get("outputs") or {}).items():
        for kind in ("images", "gifs", "videos", "audio"):
            for f in (node.get(kind) or []):
                if f.get("filename"):
                    out.append({
                        "node": nid, "kind": kind, "filename": f["filename"],
                        "subfolder": f.get("subfolder", ""),
                        "url": (f"{COMFY}/view?filename={f['filename']}"
                                f"&subfolder={f.get('subfolder','')}&type={kind[:-1]}"),
                    })
    return out


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    cmd = sys.argv[1]
    if cmd == "检查":
        return check()
    if cmd == "模板":
        for t in list_templates():
            print(" ", t)
        return 0
    if cmd == "提交":
        name = sys.argv[2] if len(sys.argv) > 2 else "r2v"
        tpl = load_template(name)
        if tpl is None:
            print(f"找不到模板：{name}")
            return 1
        graph = tpl.get("prompt") if isinstance(tpl, dict) and "prompt" in tpl else tpl
        pid, err = submit(graph)
        if not pid:
            print(f"提交失败：{err}")
            return 1
        print(f"prompt_id={pid}")
        h = poll(pid)
        if not h:
            print("超时")
            return 1
        for o in outputs(h):
            print(f"  {o['kind']}: {o['filename']}  {o['url']}")
        return 0
    print(f"未知命令：{cmd}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
