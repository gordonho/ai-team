#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台统一入口：一条命令跑一集的各环节。

设计原则：
  1. **单一事实源**：所有参数从 平台/01-剧本/<EP>.episode.json 读，
     不在这里硬编码镜头清单、prompt、WAV 路径。
  2. **环节可单独跑**：每个环节是一个 stage，可单独执行、可断点续跑。
  3. **幂等**：渲染环节查台账，已完成的跳过；不重复烧 GPU。
  4. **可审计**：每步打印实际执行的命令与产出路径。

用法：
  python3 平台/run.py 状态                    # 只看现状，不执行
  python3 平台/run.py 计划                    # 打印将要做的事（dry-run）
  python3 平台/run.py 渲染 go                 # 渲染 a2v 段（Phosphene 本机）
  python3 平台/run.py 渲染 go 1 4a            # 只渲指定镜头
  python3 平台/run.py 拼接                    # 拼接成片
  python3 平台/run.py 验收                    # 自动检查
  python3 平台/run.py 全流程                   # 渲染 → 拼接 → 验收

  --ep EP02      指定集（默认 EP01）
  --engine comfy 渲染引擎切 ComfyUI（未实现时会明确报缺口，不静默回落）
"""
import argparse
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT_DIR = os.path.join(ROOT, "03-分镜")
EP_DIR = os.path.join(ROOT, "平台", "01-剧本")
PY = "/opt/homebrew/bin/python3"


def ep_path(ep):
    return os.path.join(EP_DIR, f"{ep}.episode.json")


def load(ep):
    p = ep_path(ep)
    if not os.path.exists(p):
        raise SystemExit(f"找不到 Episode JSON: {p}\n"
                         f"先跑： python3 平台/引擎/抽取-EP01-Episode.py")
    return json.load(open(p, encoding="utf-8"))


def run(cmd, dry=False, cwd=ROOT):
    printable = " ".join(cmd)
    if dry:
        print(f"    [dry] {printable}")
        return 0, ""
    print(f"    $ {printable}", flush=True)
    pr = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if pr.stdout:
        print(pr.stdout.rstrip())
    if pr.returncode != 0:
        print(f"    [失败 rc={pr.returncode}] {pr.stderr.rstrip()[:800]}", file=sys.stderr)
    return pr.returncode, pr.stdout


# ---------- 环节 ----------

def stage_status(data, ep, args):
    """只读现状报告。"""
    print(f"=== {ep} 现状 ===")
    shots = data["shots"]
    a2v = [s for s in shots if s["type"] == "dialogue"]
    vo = [s for s in shots if s["type"] == "vo"]

    print(f"镜头 {len(shots)} 条：对口型 {len(a2v)} / 画外音 {len(vo)}")
    am = data.get("audio_master") or {}
    if am.get("file"):
        print(f"完整音轨：{os.path.basename(am['file'])} "
              f"{am.get('frames')}f / {am.get('seconds')}s / 偏移 {am.get('max_offset_ms')}ms")
    else:
        print("完整音轨：未就绪")

    tl = data.get("timeline", {}).get("scenes", [])
    if tl:
        vt = sum(t["parsed_total_sec"] for t in tl)
        print(f"画面轨：{len(tl)} 镜 / 合计 {vt}s "
              f"（{sum(1 for t in tl for b in t['beats'] if b['kind']=='a2v')} 段 a2v）")

    # 渲染产物
    out = os.path.join(ROOT, "04-渲染", ep)
    have = 0
    for s in a2v:
        cf = s["video"].get("clip_file")
        if cf and os.path.exists(os.path.join(ROOT, cf)):
            have += 1
    print(f"渲染产物：{have}/{len(a2v)} 条在库（目录 {out}）")

    # 引擎状态
    try:
        import urllib.request
        # 端口不写死：面板在 8930-8999 之间漂，先问适配层找到可用地址。
        base = "http://127.0.0.1:8931"
        try:
            sys.path.insert(0, os.path.join(ROOT, "平台"))
            from 引擎.引擎适配 import phosphene_base as _pb
            base = _pb()[0]
        except Exception:
            pass
        with urllib.request.urlopen(f"{base}/status", timeout=10) as r:
            d = json.loads(r.read().decode(), strict=False)
        print(f"Phosphene 引擎：{base} running={d.get('running')} queue={len(d.get('queue') or [])}")
    except Exception:
        print("Phosphene 引擎：未响应（8930-8999 都没找到面板）")

    return 0


def stage_plan(data, ep, args):
    """打印将要做的事。"""
    a2v = [s for s in data["shots"] if s["type"] == "dialogue"]
    print(f"=== {ep} 计划 ===")
    print(f"渲染 {len(a2v)} 条 a2v（画外音 {len([s for s in data['shots'] if s['type']=='vo'])} 条用静帧，不渲）")
    total = sum(s["duration_sec"] or 0 for s in a2v)
    print(f"台词总长 {total:.2f}s，按实测 ≈×350s/条 → 约 {total*350/3600:.1f} 小时")
    print("\n将执行：")
    run([PY, os.path.join(SCRIPT_DIR, "跑全片-H3.py"), "go"], dry=True)
    run([PY, os.path.join(SCRIPT_DIR, "拼成片-H3.py")], dry=True)
    return 0


def stage_render(data, ep, args):
    """渲染环节。engine=phosphene 时调现有脚本。"""
    if args.engine != "phosphene":
        print(f"引擎 {args.engine} 尚未接线。", file=sys.stderr)
        print("  ComfyUI 路线（Owner 决定：不下 H3 权重，走 API 节点）见", file=sys.stderr)
        print("  平台/参考/ComfyUI-H3-落地清单.md —— 需要先装 ComfyUI 并充值 credits。",
              file=sys.stderr)
        print("  当前可用引擎：phosphene（本机 MLX，13/13 已渲完）", file=sys.stderr)
        return 2
    cmd = [PY, os.path.join(SCRIPT_DIR, "跑全片-H3.py"), "go"] + (args.keys or [])
    rc, _ = run(cmd)
    return rc


def stage_concat(data, ep, args):
    out = args.out or os.path.join(ROOT, "05-成片", f"{ep}_成片.mp4")
    cmd = [PY, os.path.join(SCRIPT_DIR, "拼成片-H3.py"), "--out", out]
    rc, _ = run(cmd)
    if rc == 0 and os.path.exists(out):
        print(f"成片：{out}")
    return rc


def stage_verify(data, ep, args):
    """验收环节：跑已有的口型/成片检查脚本。"""
    for script in ["验口型-H3b.py", "成片检查.py"]:
        p = os.path.join(SCRIPT_DIR, script)
        if os.path.exists(p):
            print(f"--- {script} ---")
            run([PY, p])
    return 0


def stage_all(data, ep, args):
    for fn in (stage_render, stage_concat, stage_verify):
        rc = fn(data, ep, args)
        if rc != 0:
            print(f"环节 {fn.__name__} 返回 {rc}，停止。", file=sys.stderr)
            return rc
    return 0


STAGES = {
    "状态": stage_status,
    "计划": stage_plan,
    "渲染": stage_render,
    "拼接": stage_concat,
    "验收": stage_verify,
    "全流程": stage_all,
}


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("stage", choices=list(STAGES.keys()))
    ap.add_argument("keys", nargs="*", help="只处理指定镜头 key")
    ap.add_argument("--ep", default="EP01")
    ap.add_argument("--engine", default="phosphene", choices=["phosphene", "comfy"])
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    data = load(args.ep)
    return STAGES[args.stage](data, args.ep, args)


if __name__ == "__main__":
    sys.exit(main())
