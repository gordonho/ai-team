#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从现有脚本抽取 EP01 的镜头清单，生成平台 Episode JSON。

为什么需要这个：
  现状是「跑全片-H3.py」把 14 个镜头硬编码在 Python 的 ITEMS 数组里，
  prompt 硬编码在 PROMPT_1/2/3，VO_KEYS 硬编码成 {"5","7"}。
  三处分散 → 改一个镜头要动三个地方 → 平台无法编排。

  本脚本做一次「抽取」，把现有事实转成平台 schema 的 Episode JSON。
  之后 Episode JSON 成为唯一事实源，脚本改为读它。

  幂等：重复运行覆盖输出，不产生副作用。

用法：
  python3 平台/引擎/抽取-EP01-Episode.py            # 生成
  python3 平台/引擎/抽取-EP01-Episode.py --check    # 只比对不写
"""
import argparse
import ast
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
H3 = os.path.join(ROOT, "03-分镜", "跑全片-H3.py")
OUT = os.path.join(ROOT, "平台", "01-剧本", "EP01.episode.json")
MANIFEST = os.path.join(ROOT, "04-音频", "EP01", "音轨输出", "manifest.json")

# 镜号 → 场景/角色/台词类型。来源：剪辑稿 §2/§3 画面轨 + §13 结论定稿。
# 镜 2 的同事两句（key 5、7）是画外音 → type=vo → 不做 a2v，嘴必须闭合。
META = {
    "1":  {"scene": "1", "char": "林晚", "type": "dialogue"},
    "2":  {"scene": "1", "char": "林晚", "type": "dialogue"},
    "3":  {"scene": "1", "char": "林晚", "type": "dialogue"},
    "4a": {"scene": "1", "char": "林晚", "type": "dialogue"},
    "4b": {"scene": "1", "char": "林晚", "type": "dialogue"},
    "5":  {"scene": "2", "char": "同事", "type": "vo"},
    "6":  {"scene": "2", "char": "林晚", "type": "dialogue"},
    "7":  {"scene": "2", "char": "同事", "type": "vo"},
    "8":  {"scene": "2", "char": "林晚", "type": "dialogue"},
    "9":  {"scene": "3", "char": "林晚", "type": "dialogue"},
    "10": {"scene": "3", "char": "林晚", "type": "dialogue"},
    "11": {"scene": "3", "char": "林晚", "type": "dialogue"},
    "12": {"scene": "3", "char": "林晚", "type": "dialogue"},
    "13": {"scene": "3", "char": "林晚", "type": "dialogue"},
    "14": {"scene": "3", "char": "林晚", "type": "dialogue"},
}


def parse_h3(path):
    """用 AST 解析跑全片-H3.py，取出 ITEMS / PROMPTS / VO_KEYS。

    刻意不 exec 整个脚本：它顶层会建目录、import urllib 等。
    只取顶层赋值语句，在受限命名空间里求值：
      · 命名空间只有 S / A 两个路径变量（脚本自己定义的常量）
      · 禁用 __import__，没有 open/exec 进入作用域
      · 不执行函数定义、不执行 main
    """
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)

    env = {
        "S": os.path.join(ROOT, "03-分镜", "stills", "out"),
        "A": os.path.join(ROOT, "04-音频", "EP01"),
        "__builtins__": {},
    }
    got = {"ITEMS": None, "PROMPTS": None, "VO_KEYS": None, "PROMPT_N": {}}

    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        # 只接受纯赋值；拒绝 AnnAssign/AugAssign 之类
        names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if not names:
            continue
        try:
            val = eval(compile(ast.Expression(node.value), "<h3>", "eval"), env)  # noqa: S307
        except Exception:
            continue
        for n in names:
            if n == "ITEMS":
                got["ITEMS"] = val
            elif n == "PROMPTS":
                got["PROMPTS"] = val
            elif n == "VO_KEYS":
                got["VO_KEYS"] = val
            elif n.startswith("PROMPT_") and isinstance(val, str):
                got["PROMPT_N"][n] = val
            env[n] = val   # 供后续语句引用（如 PROMPTS 引用 PROMPT_1）

    prompts = {}
    for k, v in (got["PROMPT_N"] or {}).items():
        prompts[k.replace("PROMPT_", "")] = v
    if got["PROMPTS"]:
        prompts.update(got["PROMPTS"])
    return got["ITEMS"], prompts, set(got["VO_KEYS"] or [])


def wav_duration(path):
    """读 wav 时长（秒），不依赖第三方库。"""
    import wave
    try:
        with wave.open(path, "rb") as w:
            return round(w.getnframes() / float(w.getframerate()), 3)
    except Exception:
        return None


def build():
    items, prompts, vo_keys = parse_h3(H3)
    if not items:
        raise SystemExit("解析失败：没拿到 ITEMS")

    shots = []
    for key, label, still, wav, pgroup in items:
        m = META.get(key, {})
        stype = m.get("type", "dialogue")
        if key in vo_keys:
            stype = "vo"
        dur = wav_duration(wav)
        shots.append({
            "key": key,
            "scene_id": m.get("scene", pgroup),
            "character_id": m.get("char"),
            "type": stype,
            "text": "",                       # 台词全文需人工填（现脚本未存原文）
            "duration_sec": dur,
            "start_frame": None,
            "end_frame": None,
            "voice": {
                "character_id": m.get("char"),
                "emotion": "",
                "tts_file": os.path.relpath(wav, ROOT),
                "audio_duration_sec": dur,
            },
            "video": {
                "mode": "still" if stype == "vo" else "a2v",
                "engine": "h3",
                "tier": "draft_10s",
                "first_frame": os.path.relpath(still, ROOT),
                "prompt": prompts.get(pgroup, ""),
                "clip_file": None,
                "job_id": None,
                "status": "pending",
            },
            "transition": {"type": "cut", "duration_sec": 0},
            "notes": label,
        })

    ep = {
        "episode": {
            "id": "EP01",
            "title": "第一集",
            "platform": "红果短剧",
            "total_episodes": 30,
            "paywall_episode": None,
            "ai_disclosure": True,
        },
        "spec": {
            "fps": 25,
            "width": 1080,
            "height": 1920,
            "render_fps": 24,
            "duration_sec": None,
            "hook_3s": "",
            "cliffhanger": "",
        },
        "assets": {"characters": [], "scenes": []},
        "shots": shots,
        "audio_master": {"file": None, "frames": None, "seconds": None, "max_offset_ms": None},
        "delivery": {
            "container": "mp4", "video_codec": "h264", "audio_codec": "aac",
            "bgm_lufs": -24, "cover_image": None, "subtitle_file": None,
        },
    }

    # 完整音轨（已产出）
    if os.path.exists(MANIFEST):
        try:
            m = json.load(open(MANIFEST, encoding="utf-8"))
            a = m.get("A_剪辑稿位") or {}
            ep["audio_master"] = {
                "file": os.path.relpath(a["file"], ROOT) if a.get("file") else None,
                "frames": a.get("frames"),
                "seconds": a.get("seconds"),
                "max_offset_ms": a.get("max_offset_ms"),
            }
        except Exception as e:
            print(f"[warn] 读 manifest 失败：{e}", file=sys.stderr)

    # 按 start_frame 排序回填绝对时间轴（有音轨位置才有意义）
    return ep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只比对不写")
    args = ap.parse_args()

    ep = build()
    txt = json.dumps(ep, ensure_ascii=False, indent=2)

    if args.check:
        if os.path.exists(OUT):
            cur = open(OUT, encoding="utf-8").read()
            print("一致" if cur == txt else "不一致（当前文件与抽取结果有差异）")
            return 0 if cur == txt else 1
        print("目标文件不存在")
        return 1

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(txt + "\n")
    print(f"已写入 {OUT}")
    print(f"镜头数 {len(ep['shots'])}，其中 vo {sum(1 for s in ep['shots'] if s['type']=='vo')} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
