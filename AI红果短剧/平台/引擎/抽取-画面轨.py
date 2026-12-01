#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""【已废弃 · 只读诊断】从剪辑稿 §3 抽取「画面轨」时间轴。

⚠️ 为什么不写 episode.json（2026-12-01 修正）：
  这个脚本的思路是「解析剪辑稿 §3 的表格 → 得到画面轨」。但 §3 的 beat 标签
  **已被证明不可信**——同一个「句4」在 EP01 里出现三次（镜1句4a/4b、镜2句4、镜3句4），
  按标签字面匹配会把镜2 的画外音挂到镜1 头上（实测发生）。
  「平台/引擎/合并-镜头表.py」的铁律 5 明确写了：
    「不解析 剪辑稿.md §3。§3 的 beat 标签已被证明不可信。
      画面时间轴一律由 39 段派生。」

  所以**帧级时间轴的唯一权威来源是 03-分镜/EP01-镜头表.json（39 段，帧格）**，
  由合并-镜头表.py 写进 episode.json 的 segments。

  本脚本保留下来只作为**诊断工具**：用来对比「剪辑稿说的」和「镜头表实际排的」
  是否一致，不一致时人工介入。**不要用它写 episode.json。**

用法：
  python3 平台/引擎/抽取-画面轨.py            # 只打印对比，不写文件
  python3 平台/引擎/抽取-画面轨.py --check    # 同上（保留兼容）
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLIP = os.path.join(ROOT, "03-分镜", "剪辑稿.md")
EP = os.path.join(ROOT, "平台", "01-剧本", "EP01.episode.json")

# §3.2 镜1 / §3.3 镜2 / §3.4 镜3 的标题行 → 镜头号
SCENE_HEAD = re.compile(r"^###\s*3\.\d+\s*镜\s*(\d)\s*·\s*([\d.]+)s\s*·\s*(.+)$")
# 时间轴行： | 0.00–1.60 | 整理领口（无台词） | ... |
ROW = re.compile(r"^\|\s*([\d.]+)\s*[–\-—]\s*([\d.]+)\s*\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|")


def parse_timeline():
    """解析剪辑稿 §3 的三张时间轴表。

    返回 {scene_key: {"total_sec": float, "beats": [ {...} ]}}
    每 beat：start/end/label/source/notes
    """
    lines = open(CLIP, encoding="utf-8").read().split("\n")
    scenes = {}
    cur = None
    in_sec3 = False

    for ln in lines:
        if ln.startswith("## 3") or ln.startswith("## 3."):
            in_sec3 = True
        elif ln.startswith("## 4") or ln.startswith("## 5"):
            in_sec3 = False

        m = SCENE_HEAD.match(ln.strip())
        if m:
            cur = m.group(1)
            scenes[cur] = {"total_sec": float(m.group(2)), "title": m.group(3).strip(), "beats": []}
            continue

        if not in_sec3 or cur is None:
            continue
        if not ln.strip().startswith("|"):
            continue

        m = ROW.match(ln.strip())
        if not m:
            continue
        start, end, label, rest = m.group(1), m.group(2), m.group(3), m.group(4)
        try:
            s, e = float(start), float(end)
        except ValueError:
            continue
        if e <= s:
            continue

        # rest 形如「**i2v 短段**：clip A f0–f38…」或「a2v ← STILL-01 | 推 …」
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        source = cells[2] if len(cells) > 2 else ""
        notes = cells[3] if len(cells) > 3 else ""
        for i, c in enumerate(cells):
            if "备注" in c or c in ("说明", "备注/裁定"):
                notes = cells[i + 1] if i + 1 < len(cells) else notes

        # 判定素材类型
        kind = "still"
        if "a2v" in source:
            kind = "a2v"
        elif "i2v" in source:
            kind = "i2v"
        elif "切黑" in label or "黑场" in label:
            kind = "black"

        # 关联台词镜头 key。
        # 坑：剪辑稿标签写「句4」，但 EP01 里「句4」有两个（镜1句4a/4b 和
        # 镜2句4、镜3句4），字面匹配会张冠李戴（曾把镜2的 vo 挂到镜1）。
        # 唯一权威标识是**音频文件名**里的「镜N句M」——但 §3 表格里没有文件名，
        # 所以这里不猜：只认标签里能唯一确定 key 的写法，其余留 None，
        # 由「挂接」环节用 WAV 名 + 镜号二次匹配（见 attach_shots）。
        shot_key = ""
        mk = re.search(r"句\s*([0-9]+)\s*([ab])?\b", label)
        if mk:
            shot_key = mk.group(1) + (mk.group(2) or "")

        scenes[cur]["beats"].append({
            "start_sec": s,
            "end_sec": e,
            "duration_sec": round(e - s, 3),
            "label": label,
            "kind": kind,
            "shot_key": shot_key,
            "source": source,
            "notes": notes,
        })

    return scenes


def attach_shots(scenes, ep):
    """把 a2v beat 挂到 Episode 的 shots 上。

    规则（按可靠性排序）：
      1. beat 的 shot_key 唯一匹配某个 episode shot → 直接挂
      2. 否则按 shot_anchor（镜号+句号，notes/wav 双证据校对过）→ 挂
      3. 都不行 → 留 None 并报出来，不猜

    注：时间轴的 beat 顺序**不能**用来推句号 —— 它只数 a2v 段，
    漏掉 vo 段（画外音也是一段台词）和 4a/4b 拆号，
    实测会把镜1句4a 推成「句4」、镜2句2 推成「句1」。句号只认 shot_anchor。
    """
    shots = ep["shots"]
    by_key = {s["key"]: s for s in shots}

    # (镜号, 句号) → key，来自校对过的 shot_anchor
    by_anchor = {}
    for s in shots:
        a = s.get("shot_anchor") or {}
        if a.get("scene") and a.get("line"):
            by_anchor[(str(a["scene"]), str(a["line"]))] = s["key"]

    unresolved = []
    for sk, sc in scenes.items():
        for b in sc["beats"]:
            ek = None
            # 规则 1：标签里的句号**必须在本镜内**存在对应 shot。
            # 坑：不限定镜号时，镜3 的「句1」会命中 key=1（镜1句1），
            # 「句5/句6」同理 → 张冠李戴。镜内限定是必须的。
            cand = b.get("shot_key") or ""
            mnum = re.search(r"句\s*([0-9]+)\s*([ab])?\b", b.get("label") or "")
            if cand and cand in by_key:
                in_scene = [s for s in shots
                            if s["key"] == cand
                            and str((s.get("shot_anchor") or {}).get("scene")) == str(sk)]
                if in_scene:
                    ek = cand

            # 规则 2：shot_anchor（镜号+句号，notes/wav 双证据校对过）
            if not ek and mnum:
                num = mnum.group(1) + (mnum.group(2) or "")
                ek = by_anchor.get((sk, num))
                if ek is None:
                    # 该镜号下若只有一个候选句号，也算命中
                    cands = [k for (msc, mline), k in by_anchor.items()
                             if msc == str(sk) and mline.rstrip("ab") == mnum.group(1)]
                    if len(cands) == 1:
                        ek = cands[0]
            b["episode_shot_key"] = ek
            if b["kind"] == "a2v" and not ek:
                unresolved.append((sk, b["label"][:40], b["shot_key"]))

    return unresolved


def build():
    ep = json.load(open(EP, encoding="utf-8"))
    scenes = parse_timeline()
    if not scenes:
        raise SystemExit("没解析出画面轨：剪辑稿 §3 结构可能变了")

    unresolved = attach_shots(scenes, ep)
    if unresolved:
        print("[warn] 未能挂接的 a2v 段：")
        for sk, label, cand in unresolved:
            print(f"   镜{sk} | {label} | 猜到key={cand!r}")
        print("       这些段的 episode_shot_key 留空，需人工确认。", file=sys.stderr)

    timeline = []
    for sk in sorted(scenes, key=int):
        sc = scenes[sk]
        timeline.append({
            "scene_id": sk,
            "title": sc["title"],
            "declared_total_sec": sc["total_sec"],
            "parsed_total_sec": round(sum(b["duration_sec"] for b in sc["beats"]), 3),
            "beats": sc["beats"],
        })

    ep["timeline"] = {
        "source": "03-分镜/剪辑稿.md §3",
        "note": "画面轨 = 静帧段 + a2v 段 + i2v 段。拼接顺序以此为准，不用 shots 数组顺序。",
        "scenes": timeline,
    }

    # 回填 shots 的绝对起止帧（render_fps）。绝对起点 = 前面各镜声明时长之和。
    rfps = ep["spec"].get("render_fps", 24)
    abs_base = 0.0
    for tl in timeline:
        for b in tl["beats"]:
            ek = b.get("episode_shot_key")
            if not ek:
                continue
            for s in ep["shots"]:
                if s["key"] != ek:
                    continue
                abs_start = abs_base + b["start_sec"]
                s["start_frame"] = int(round(abs_start * rfps))
                s["end_frame"] = int(round((abs_start + b["duration_sec"]) * rfps))
                break
        abs_base += tl["declared_total_sec"]

    return ep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    ep = build()
    tl = ep["timeline"]["scenes"]

    # 对比：剪辑稿 §3 说的 vs 镜头表实际排的
    segs = ep.get("segments") or []
    print("=== 诊断：剪辑稿 §3 vs 镜头表 39 段 ===")
    for t in tl:
        print(f"  镜{t['scene_id']}: 剪辑稿声明 {t['declared_total_sec']}s / "
              f"解析 {t['parsed_total_sec']}s / "
              f"a2v {sum(1 for b in t['beats'] if b['kind']=='a2v')} 段 / "
              f"静帧 {sum(1 for b in t['beats'] if b['kind']=='still')} 段")

    if segs:
        print(f"\n镜头表：{len(segs)} 段，总 {sum(s.get('frames',0) for s in segs)} 帧 "
              f"= {sum(s.get('frames',0) for s in segs)/24:.3f}s")
        print("  src 分布:", end=" ")
        from collections import Counter
        print(dict(Counter(s.get("src") for s in segs)))
        # 逐段对照：剪辑稿的 a2v 段 vs 镜头表的 a2v 段
        a2v_tl = [(t["scene_id"], b["label"], b["start_sec"]) for t in tl
                  for b in t["beats"] if b["kind"] == "a2v"]
        a2v_seg = [(s.get("shot"), s.get("content"), s.get("start_frame")) for s in segs
                   if s.get("src") == "a2v"]
        print(f"\n  a2v 段数：剪辑稿 {len(a2v_tl)} / 镜头表 {len(a2v_seg)}")
        for i in range(max(len(a2v_tl), len(a2v_seg))):
            a = f"镜{a2v_tl[i][0]} {a2v_tl[i][1][:22]}" if i < len(a2v_tl) else "-"
            b = f"镜{a2v_seg[i][0]} {str(a2v_seg[i][1])[:22]}" if i < len(a2v_seg) else "-"
            mark = "  " if (i < len(a2v_tl) and i < len(a2v_seg)) else "≠ "
            print(f"   {mark}{a:28s} | {b}")
    else:
        print("\n（镜头表 segments 还没并进来，先跑 平台/引擎/合并-镜头表.py）")

    print("\n本脚本不再写 episode.json（帧级时间轴以镜头表为准）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
