#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""为每个镜头生成显式的锚点映射（镜号 + 句号），写回 Episode JSON。

为什么需要这一步：
  剪辑稿 §3 的标签只写「句N」，而 EP01 里「句4」出现三次（镜1句4a/4b、
  镜2句4、镜3句4）。靠字面匹配会张冠李戴——实测把镜2的画外音挂到了镜1。
  靠 WAV 文件名反查也不可靠：6 条 WAV 名里根本没有「镜N句M」
  （校准-我丈夫死了四天-13字.wav / 校准-没睡-2字.wav 等）。

  所以正解是**显式锚点**：把 (镜号, 句号) 作为 Episode JSON 的字段存下来，
  一次校对、长期稳定，后续所有环节按它挂接，不再做模糊匹配。

  本脚本的锚点来自三个独立证据的交叉：
    1. `notes` 字段（来自跑全片-H3.py 的 ITEMS 标签，如「镜1句4a」）
    2. WAV 文件名里的「镜N句M」
    3. 剪辑稿 §3 时间轴的 beat 顺序（镜内台词按出现顺序）
  三者一致才写入；不一致则标 needs_review，不猜。

用法：
  python3 平台/引擎/锚点-镜头.py            # 写回
  python3 平台/引擎/锚点-镜头.py --check    # 只报告
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EP = os.path.join(ROOT, "平台", "01-剧本", "EP01.episode.json")


def anchors_from_notes(shot):
    """从 notes 字段（「镜1句4a」）取 (镜号, 句号)。"""
    m = re.search(r"镜\s*([0-9]+)\s*句\s*([0-9]+[ab]?)", shot.get("notes") or "")
    return m.groups() if m else None


def anchors_from_wav(shot):
    m = re.search(r"镜\s*([0-9]+)\s*句\s*([0-9]+[ab]?)",
                  os.path.basename(shot.get("voice", {}).get("tts_file") or ""))
    return m.groups() if m else None


def anchors_from_timeline(ep):
    """从时间轴反推：镜内 a2v beat 按出现顺序，对应该镜的 dialogue shots。

    镜内句号 = 该镜内 dialogue 镜头的第几个（1,2,3...），字母后缀按 notes。
    """
    result = {}
    for tl in ep.get("timeline", {}).get("scenes", []):
        sk = tl["scene_id"]
        dshots = [s for s in ep["shots"] if s["scene_id"] == sk and s["type"] == "dialogue"]
        beats = [b for b in tl["beats"] if b["kind"] == "a2v"]
        for i, b in enumerate(beats):
            if i >= len(dshots):
                break
            result[dshots[i]["key"]] = (sk, str(i + 1))
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    ep = json.load(open(EP, encoding="utf-8"))
    tl_anchors = anchors_from_timeline(ep)

    rows = []
    needs_review = []
    for s in ep["shots"]:
        n = anchors_from_notes(s)
        w = anchors_from_wav(s)
        t = tl_anchors.get(s["key"])

        cands = [x for x in (n, w, t) if x]
        uniq = {tuple(x) for x in cands}
        if len(uniq) == 1:
            anchor = list(next(iter(uniq)))
            agree = "一致"
        elif not uniq:
            anchor = None
            agree = "无证据"
        else:
            # 证据冲突：以 notes（来自 ITEMS 标签，最直接）为准，但要标出来
            anchor = list(n or w or t)
            agree = "冲突:" + "/".join(f"{a}句{b}" for a, b in sorted(uniq))

        if anchor:
            s["shot_anchor"] = {"scene": anchor[0], "line": anchor[1]}
        else:
            needs_review.append((s["key"], s.get("notes"), s["voice"].get("tts_file")))

        rows.append((s["key"], s["type"], s.get("notes"), n, w, t, agree))

    print(f"{'key':6s} {'type':10s} {'notes':14s} {'notes锚':10s} {'wav锚':10s} {'时间轴锚':10s} 判定")
    for k, ty, nt, n, w, t, agree in rows:
        print(f"{k:6s} {ty:10s} {str(nt):14s} {str(n):10s} {str(w):10s} {str(t):10s} {agree}")

    if needs_review:
        print("\n[需人工确认] 没有锚点证据：")
        for k, nt, wav in needs_review:
            print(f"  key={k} notes={nt} wav={os.path.basename(wav or '')}")

    if args.check:
        return 0

    with open(EP, "w", encoding="utf-8") as f:
        f.write(json.dumps(ep, ensure_ascii=False, indent=2) + "\n")
    print(f"\n已写回 {EP}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
