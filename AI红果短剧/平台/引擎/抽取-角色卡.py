#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从既有素材抽取角色卡 / 场景卡，写进 episode.json 的 assets。

为什么需要：
  episode.schema.json（已归档到 平台/misc/schema/）预留了 assets.characters / assets.scenes，
  但一直是空的——界面上的「角色」「美术」两页因此没有内容。
  角色信息其实散在三个地方：
    1. 剪辑稿 §4 的台词表：角色列（林晚 / 镜中人 / 同事）
    2. 音频文件名：音色标识（serena / vivian）+ 定制指令
    3. 镜头表 39 段：每段的首帧引用 → 哪个角色用哪张定妆照
  本脚本把这三处交叉，写成结构化角色卡。

不猜：任何一项证据缺失就留空并标注，不编造。

用法：
  python3 平台/引擎/抽取-角色卡.py            # 回填 episode.json
  python3 平台/引擎/抽取-角色卡.py --check    # 只报告
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EP = os.path.join(ROOT, "平台", "01-剧本", "EP01.episode.json")
CLIP = os.path.join(ROOT, "03-分镜", "剪辑稿.md")
SHOT_TABLE = os.path.join(ROOT, "03-分镜", "EP01-镜头表.json")
STILLS = os.path.join(ROOT, "03-分镜", "stills", "out")
AUDIO = os.path.join(ROOT, "04-音频", "EP01")


def read_json(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def characters_from_clip():
    """剪辑稿 §2 声音轨台词表：| key | 镜 | 角色 | 台词 | 秒 | 音频标签 |

    只解析 §2 那一段（表格在行 59–73）。文档里还有好几张表
    （§3 画面轨、§4 素材需求单…），列数一样但内容完全不同——
    不限定章节就会把「2.96」「STILL-05」当成角色名（实测踩过）。

    额外校验：角色名必须不含数字/英文文件名特征，且镜号列必须是 1/2/3。
    """
    if not os.path.exists(CLIP):
        return {}
    lines = open(CLIP, encoding="utf-8").read().split("\n")

    # 定位 §2 区间
    start = end = None
    for i, ln in enumerate(lines):
        if ln.startswith("## 2.") and start is None:
            start = i
        elif start is not None and ln.startswith("## 3."):
            end = i
            break
    if start is None:
        return {}
    if end is None:
        end = len(lines)

    out = {}
    for ln in lines[start:end]:
        ln = ln.strip()
        if not ln.startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if len(cells) != 6:
            continue
        key, shot, who, text, secs, tag = cells
        if not re.fullmatch(r"[0-9]+[ab]?", key):
            continue
        if shot not in ("1", "2", "3"):
            continue
        who = who.replace("（画外）", "").strip()
        # 角色名合法性：不含数字、不像文件名、长度合理
        if not who or len(who) > 6:
            continue
        if re.search(r"[0-9]|\.(png|wav|mp4)|STILL", who):
            continue
        out.setdefault(who, []).append({"key": key, "text": text,
                                       "seconds": secs, "audio_tag": tag})
    return out


def voices_for(who, lines):
    """从音频标签/文件名里找音色标识。

    白名单式识别：只认已知的 TTS 音色名，其余一律不认。
    （之前用 [a-z]{4,12} 兜底，把「定制指令」里的中文旁注、
      甚至描述性词当成音色，抓出过 'dramatic' 这种垃圾值。）
    """
    KNOWN = {"serena", "vivian", "tina", "anna", "lily", "mary"}
    voices = set()
    for l in lines:
        for src in (l.get("audio_tag") or "",):
            for m in re.finditer(r"\b([a-z]{3,10})\b", src, re.I):
                v = m.group(1).lower()
                if v in KNOWN:
                    voices.add(v)
    if os.path.isdir(AUDIO):
        for f in os.listdir(AUDIO):
            if not f.endswith(".wav"):
                continue
            if who in f:
                for m in re.finditer(r"-(serena|vivian|tina|anna|lily|mary)-", f, re.I):
                    voices.add(m.group(1).lower())
    return sorted(voices)


def stills_for(who, ep, st):
    """该角色的定妆照：她台词所在段的首帧。

    匹配用「段的 start_frame 落在哪个 shot 的区间」+ shot.character_id == who，
    不用标签反查（标签已被证明会张冠李戴）。
    """
    used = []
    for seg in st.get("segments", []):
        if seg.get("src") not in ("a2v", "vo"):
            continue
        sf = seg.get("start_frame", 0)
        for sh in ep.get("shots", []):
            a, b = sh.get("start_frame"), sh.get("end_frame")
            if a is None or b is None:
                continue
            if not (a <= sf <= b):
                continue
            if str(sh.get("character_id")) != who:
                continue
            ff = (seg.get("first_frame") or {}).get("file")
            if ff and ff not in used:
                used.append(ff)
            break
    return used


def scenes_from_clip():
    """剪辑稿 §3 标题行：### 3.2 镜 1 · 18.00s · 卧室镜前（林晚）"""
    if not os.path.exists(CLIP):
        return {}
    out = {}
    for ln in open(CLIP, encoding="utf-8"):
        m = re.match(r"^###\s*3\.\d+\s*镜\s*(\d)\s*·\s*([\d.]+)s\s*·\s*(.+?)\s*$", ln.strip())
        if m:
            out[m.group(1)] = {"seconds": float(m.group(2)), "title": m.group(3).strip()}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    ep = read_json(EP)
    st = read_json(SHOT_TABLE, {}) or {}
    if ep is None:
        raise SystemExit(f"读不到 {EP}")

    chars = characters_from_clip()
    scenes = scenes_from_clip()

    # 角色卡
    characters = []
    for who, lines in chars.items():
        stis = stills_for(who, ep, st)
        characters.append({
            "id": re.sub(r"\s+", "", who),
            "name": who,
            "reference_image": (f"03-分镜/stills/out/{stis[0]}" if stis else ""),
            "reference_images": [f"03-分镜/stills/out/{x}" for x in stis],
            "voice_id": "/".join(voices_for(who, lines)) or "",
            "voice_emotions": [],
            "lines": len(lines),
            "shots": sorted({l["key"] for l in lines}),
        })

    # 场景卡
    scene_list = []
    for sid, s in scenes.items():
        segs = [x for x in st.get("segments", []) if str(x.get("shot")) == sid]
        stis = []
        for x in segs:
            ff = (x.get("first_frame") or {}).get("file")
            if ff and ff not in stis:
                stis.append(ff)
        scene_list.append({
            "id": sid,
            "title": s["title"],
            "duration_sec": s["seconds"],
            "reference_image": f"03-分镜/stills/out/{stis[0]}" if stis else "",
            "reference_images": [f"03-分镜/stills/out/{x}" for x in stis],
            "prompt": "",
            "segments": len(segs),
        })

    print(f"角色卡 {len(characters)} 个：")
    for c in characters:
        print(f"  {c['name']:8s} 参考图 {len(c['reference_images'])} 张 "
              f"音色 {c['voice_id'] or '—'} 台词 {c['lines']} 条 镜 {','.join(c['shots'])}")
    print(f"\n场景卡 {len(scene_list)} 个：")
    for s in scene_list:
        print(f"  镜{s['id']} {s['title']:16s} {s['duration_sec']}s "
              f"{s['segments']} 段  参考图 {len(s['reference_images'])} 张")

    if args.check:
        return 0

    ep["assets"] = {"characters": characters, "scenes": scene_list}
    with open(EP, "w", encoding="utf-8") as f:
        f.write(json.dumps(ep, ensure_ascii=False, indent=2) + "\n")
    print(f"\n已回填 {EP}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
