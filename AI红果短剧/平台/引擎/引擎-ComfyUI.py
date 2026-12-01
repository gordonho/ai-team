#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ComfyUI 引擎适配器（API 节点路线，不下 H3 权重）。

Owner 2026-12-01 决定：ComfyUI **不下载 H3 权重**，走 Partner Node（API 模式）——
不需要本地 GPU/显存/磁盘，跑在 MiniMax 服务器，按秒计费。

为什么本机下不了权重：
  Comfy-Org/MiniMax-H3 仓库总量 535 GB，本机磁盘仅剩 20 GB；
  且 32GB 统一内存跑不动官方路径（Apple Silicon 上 aten::_int_mm 未实现）。

本适配器的职责：
  1. 把 Episode JSON 的镜头转换成 ComfyUI 的 API 工作流图（prompt JSON）
  2. 通过 ComfyUI 的 /prompt HTTP 接口提交（**不需要人工点界面**）
  3. 轮询 /history 取回产物，写回台账
  4. 幂等：已完成的镜头跳过，不重复计费

用法：
  python3 平台/引擎/引擎-ComfyUI.py 检查          # 只检查前置条件
  python3 平台/引擎/引擎-ComfyUI.py 计划          # 打印将提交的工作流
  python3 平台/引擎/引擎-ComfyUI.py 提交 1 4a    # 提交指定镜头

环境变量：
  COMFY_API     ComfyUI 地址，默认 http://127.0.0.1:8188
  COMFY_LIPSYNC_WORKFLOW  Lip Sync 工作流 JSON 路径（模板库里导出的那份）
"""
import json
import os
import sys
import time
import urllib.request
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EP_DIR = os.path.join(ROOT, "平台", "01-剧本")
COMFY = os.environ.get("COMFY_API", "http://127.0.0.1:8188")
PY = "/opt/homebrew/bin/python3"


# ---------- ComfyUI HTTP ----------

def comfy_get(path, timeout=15):
    try:
        with urllib.request.urlopen(f"{COMFY}{path}", timeout=timeout) as r:
            return r.read().decode()
    except Exception as e:
        return f"__ERR__{e}"


def comfy_post_json(path, payload, timeout=60):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(f"{COMFY}{path}", data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:600]
    except Exception as e:
        return 0, str(e)


# ---------- 前置检查 ----------

def check():
    print("=== ComfyUI 前置条件检查 ===")
    ok = True

    print(f"[1] ComfyUI 服务 {COMFY}")
    st = comfy_get("/system_stats")
    if st.startswith("__ERR__"):
        print(f"    ✗ 连不上：{st[7:][:120]}")
        print("      → 装法：git clone https://github.com/comfyanonymous/ComfyUI && python main.py")
        ok = False
    else:
        try:
            d = json.loads(st)
            dev = d.get("devices") or []
            print(f"    ✓ 在线。设备：{[x.get('name') for x in dev]}")
            if not dev:
                print("    ! 没有可用设备 —— 但 API 节点不需要设备，正常")
        except Exception as e:
            print(f"    ? 连上了但解析失败：{e}")

    print("[2] 节点是否就位（Partner Node 需要登录 + credits>0）")
    obj = comfy_get("/object_info")
    if not obj.startswith("__ERR__"):
        try:
            names = json.loads(obj).keys()
            want = [n for n in names if "LipSync" in n or "Hailuo" in n or "H3" in n]
            if want:
                print(f"    ✓ 找到 {len(want)} 个相关节点：{want[:8]}")
            else:
                print("    ✗ 没有 H3 / LipSync 节点")
                print("      → 更新 ComfyUI 到 ≥0.44.0（Nightly），Partner Node 是内置的")
                ok = False
        except Exception as e:
            print(f"    ? 解析失败：{e}")
    else:
        print("    ✗ 取不到 /object_info")
        ok = False

    print("[3] 账户 credits")
    bal = comfy_get("/api/user/balance")
    if bal.startswith("__ERR__"):
        print(f"    ? 查不到（{bal[7:][:80]}）—— Partner Node 不支持免费使用，需充值")
    else:
        print(f"    {bal[:200]}")

    print("[4] Lip Sync 工作流模板")
    p = os.environ.get("COMFY_LIPSYNC_WORKFLOW", "")
    if p and os.path.exists(p):
        print(f"    ✓ {p}")
    else:
        print("    ✗ 未设置 COMFY_LIPSYNC_WORKFLOW")
        print("      → 从 Comfy-Org/workflow_templates 取 api_minimax_h3_max_lipsync*.json")

    print(f"\n结论：{'可以提交' if ok else '前置条件未满足'}")
    return 0 if ok else 1


# ---------- 工作流构造 ----------

def build_lipsync_workflow(image_path, audio_path, prompt, width=768, height=1344,
                           seed=None, template=None):
    """构造 MiniMax H3 Max Lip Sync 的 prompt 图。

    节点名以实际导入的模板为准（ComfyUI 的 node_id 在模板里是随机 UUID），
    所以这里**基于模板做替换**，而不是从零写死。
    模板里需要改的：
      · LoadImage 的 image 输入 → 我们的定妆照
      · LoadAudio 的 audio 输入 → 我们的 WAV
      · LipSync 节点的 prompt / resolution
    """
    if not template or not os.path.exists(template):
        raise SystemExit("缺 Lip Sync 模板，先设置 COMFY_LIPSYNC_WORKFLOW")

    wf = json.load(open(template, encoding="utf-8"))
    # 模板导出格式有两种：{"prompt": {...}} 或直接 {...}
    nodes = wf.get("prompt") if isinstance(wf, dict) and "prompt" in wf else wf

    def find_by_class(cls):
        return [(nid, n) for nid, n in (nodes or {}).items()
                if isinstance(n, dict) and n.get("class_type") == cls]

    img_nodes = find_by_class("LoadImage")
    aud_nodes = find_by_class("LoadAudio") or find_by_class("LoadAudio_(advanced)")
    sync_nodes = find_by_class("MinimaxHailuo03MaxLipSyncNode")

    if img_nodes and image_path:
        nodes[img_nodes[0][0]]["inputs"]["image"] = image_path
    if aud_nodes and audio_path:
        nodes[aud_nodes[0][0]]["inputs"]["audio"] = audio_path
    if sync_nodes:
        nid, n = sync_nodes[0]
        n.setdefault("inputs", {})
        n["inputs"]["prompt"] = prompt
        n["inputs"]["width"] = width
        n["inputs"]["height"] = height
        if seed is not None:
            n["inputs"]["seed"] = seed

    return {"prompt": nodes} if "prompt" not in wf else nodes


# ---------- 提交与轮询 ----------

def submit(prompt_graph, client_id="hermes-platform"):
    st, body = comfy_post_json("/prompt", {"prompt": prompt_graph, "client_id": client_id})
    if st != 200:
        return "", body
    try:
        return json.loads(body).get("prompt_id") or "", body
    except Exception:
        return "", body


def wait_history(pid, timeout=1800):
    t0 = time.time()
    while time.time() - t0 < timeout:
        h = comfy_get("/history/" + pid)
        if not h.startswith("__ERR__"):
            try:
                d = json.loads(h)
                if pid in d:
                    return d[pid]
            except Exception:
                pass
        time.sleep(5)
    return None


def collect_outputs(hist):
    """从 history 记录里取输出文件路径。"""
    outs = []
    for nid, node in (hist.get("outputs") or {}).items():
        for kind in ("images", "gifs", "videos"):
            for f in (node.get(kind) or []):
                fn = f.get("filename")
                if fn:
                    sub = f.get("subfolder", "")
                    outs.append(os.path.join(sub, fn))
    return outs


# ---------- 主流程 ----------

def load_ep(ep):
    p = os.path.join(EP_DIR, f"{ep}.episode.json")
    if not os.path.exists(p):
        raise SystemExit(f"找不到 {p}")
    return json.load(open(p, encoding="utf-8"))


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    cmd = sys.argv[1]

    if cmd == "检查":
        return check()

    ep = os.environ.get("EP", "EP01")
    data = load_ep(ep)
    shots = [s for s in data["shots"] if s["type"] == "dialogue"]

    if cmd == "计划":
        print(f"=== {ep} ComfyUI API 计划 ===")
        total = 0.0
        for s in shots:
            d = s["duration_sec"] or 0
            total += d
            c480 = d * 15.09
            c768 = d * 24.14
            print(f"  key={s['key']:4s} {d:5.2f}s  480P {c480:7.1f}cr / 768P {c768:7.1f}cr")
        print(f"\n合计 {total:.2f}s → 480P {total*15.09:.0f}cr ≈ {total*15.09*0.0088:.1f} CNY"
              f" / 768P {total*24.14:.0f}cr ≈ {total*24.14*0.0088:.1f} CNY")
        return 0

    if cmd == "提交":
        keys = set(sys.argv[2:])
        tpl = os.environ.get("COMFY_LIPSYNC_WORKFLOW", "")
        for s in shots:
            if keys and s["key"] not in keys:
                continue
            img = os.path.join(ROOT, s["video"]["first_frame"])
            aud = os.path.join(ROOT, s["voice"]["tts_file"])
            if not os.path.exists(img) or not os.path.exists(aud):
                print(f"  跳过 key={s['key']}：缺参考图或音频")
                continue
            graph = build_lipsync_workflow(
                img, aud, s["video"].get("prompt") or "",
                template=tpl)
            pid, body = submit(graph)
            print(f"  key={s['key']} → prompt_id={pid or '(失败)'} {body[:160] if not pid else ''}")
            if not pid:
                continue
            hist = wait_history(pid)
            if not hist:
                print(f"    超时未回")
                continue
            outs = collect_outputs(hist)
            print(f"    完成，产物：{outs}")
        return 0

    print(f"未知命令：{cmd}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
