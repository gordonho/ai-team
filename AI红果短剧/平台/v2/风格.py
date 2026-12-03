#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材风格库：把「普通人看得懂的题材」翻译成「模型听得懂的视觉语言」。

为什么需要这个文件
------------------
普通用户能回答「我要拍一个都市悬疑」，但不知道什么叫「冷调侧逆光、
低饱和、浅景深」。之前静帧 prompt 是写死的
（"dim office interior at night, filing cabinets and stacked document boxes"），
于是不管什么题材、什么场景，所有剧的第一帧都是同一个深夜办公室。

这里把每个题材拆成三组可组合的描述：
  · 画面基调（base）   —— 色调、光质、影调、画幅
  · 场景词库（places） —— 这个题材常见的场景，抽签式取用
  · 空气词库（moods）  —— 情绪氛围

写剧本（大纲/角色卡）和出图（静帧/a2v prompt）都用同一套词，
所以文字和画面是同一口气，不会出现「文案说古装、图是现代办公室」。

题材不够用时，fallback 到「都市悬疑」，并在界面上提示可以补充自定义描述。
"""

# ---------- 题材预设 ----------
# base   : 画面基调，直接进 prompt
# places : 场景词库，抽一个做背景
# moods  : 氛围词库，抽一个做情绪
# light  : 典型光线
# palette: 色彩倾向
# camera : 镜头语言

GENRES = {
    "都市悬疑": {
        "label": "都市悬疑",
        "hint": "冷调、压抑、反转多。适合职场、婚姻、身份秘密。",
        "base": ("Live-action, vertical 9:16, cinematic still frame, Chinese urban drama, "
                 "cold desaturated color grading, high contrast shadows, "
                 "shallow depth of field, subtle film grain, static camera, no camera movement"),
        "light": "cold overhead fluorescent light mixed with a warm practical lamp",
        "palette": "muted blue-grey palette with a single warm accent",
        "camera": "medium close-up, eye-level, slight low angle",
        "places": ["a dim office interior at night", "a rain-streaked apartment stairwell",
                   "an underground parking garage", "a late-night noodle shop",
                   "a hospital corridor at dawn", "a corporate lobby after hours",
                   "a cramped police-station interview room", "a rooftop with city lights"],
        "moods": ["an empty tense atmosphere", "a quiet sense of dread",
                  "cold distance between two people", "a secret about to surface"],
    },
    "情感虐恋": {
        "label": "情感虐恋",
        "hint": "暖调、柔光、哭戏多。适合青梅竹马、离婚、错过的恋人。",
        "base": ("Live-action, vertical 9:16, cinematic still frame, Chinese romantic drama, "
                 "warm soft color grading, gentle highlights, creamy bokeh, "
                 "subtle film grain, static camera, no camera movement"),
        "light": "warm window light through sheer curtains",
        "palette": "warm amber and soft rose palette",
        "camera": "close-up, eye-level, intimate framing",
        "places": ["a sunlit apartment living room", "a riverside promenade at golden hour",
                   "a quiet wedding venue before guests arrive", "a rain-soaked street at night",
                   "a hospital waiting area", "a high-school classroom in the afternoon",
                   "a laundromat late at night", "an empty airport terminal"],
        "moods": ["a tender but painful look", "unspoken longing",
                  "the calm after a goodbye", "a fragile rekindled hope"],
    },
    "复仇爽剧": {
        "label": "复仇爽剧",
        "hint": "高对比、强造型、打脸节奏快。适合逆袭、豪门、职场反杀。",
        "base": ("Live-action, vertical 9:16, cinematic still frame, Chinese revenge drama, "
                 "high-contrast dramatic color grading, crisp saturated accents, "
                 "sharp subject separation, fine film grain, static camera, no camera movement"),
        "light": "hard directional key light with deep falloff",
        "palette": "deep charcoal palette with sharp red and gold accents",
        "camera": "low-angle medium close-up, subject commanding the frame",
        "places": ["a marble corporate boardroom", "a penthouse with floor-to-ceiling windows",
                   "a courtroom interior", "a high-end restaurant private room",
                   "an elevator with mirrored walls", "a rain-lit mansion gate",
                   "a press conference backdrop", "a luxury hotel lobby"],
        "moods": ["cold determination", "a satisfied silent comeback",
                  "the moment of defeat turning to triumph", "unimpressed authority"],
    },
    "古装宅斗": {
        "label": "古装宅斗",
        "hint": "暖黄烛光、锦缎质感、礼制构图。适合嫡女、争宠、家族秘辛。",
        "base": ("Live-action, vertical 9:16, cinematic still frame, Chinese historical drama, "
                 "warm candlelit color grading, rich silk and lacquer textures, "
                 "deep wooden interiors, shallow depth of field, fine film grain, "
                 "static camera, no camera movement"),
        "light": "warm candlelight through latticed windows",
        "palette": "crimson, gold and warm brown palette",
        "camera": "medium shot, symmetrical composition, subject slightly off-center",
        "places": ["an ornate silk-draped bridal chamber", "a candlelit ancestral hall",
                   "a moonlit courtyard with red lanterns", "a scholar's study with scrolls",
                   "a jade-screen boudoir", "a long dining hall with carved screens",
                   "a rain-soaked garden corridor", "a sedan-chair courtyard at dawn"],
        "moods": ["a polite smile hiding a knife", "restrained courtly tension",
                  "the weight of family duty", "a calculated graciousness"],
    },
    "家庭伦理": {
        "label": "家庭伦理",
        "hint": "自然光、烟火气、生活感。适合婆媳、兄弟姐妹、婚姻危机。",
        "base": ("Live-action, vertical 9:16, cinematic still frame, Chinese family drama, "
                 "naturalistic color grading, soft daylight, lived-in interiors, "
                 "shallow depth of field, fine film grain, static camera, no camera movement"),
        "light": "soft daylight through half-open curtains",
        "palette": "warm neutral palette with dusty wood and faded teal",
        "camera": "medium shot, eye-level, ordinary domestic framing",
        "places": ["a small family dining room", "a cramped kitchen with steam",
                   "a community stairwell with laundry", "an old neighbourhood courtyard",
                   "a hospital ward with visitors", "a living room with a covered sofa",
                   "a children's room with drawings", "a grocery aisle at dusk"],
        "moods": ["a heavy unspoken word at dinner", "ordinary care without words",
                  "the exhaustion of a long marriage", "sudden awkward silence"],
    },
    "甜宠日常": {
        "label": "甜宠日常",
        "hint": "高明亮、暖粉、轻松。适合先婚后爱、暗恋、日常糖分。",
        "base": ("Live-action, vertical 9:16, cinematic still frame, Chinese sweet romance, "
                 "bright airy color grading, clean pastel accents, soft natural light, "
                 "gentle bokeh, fine film grain, static camera, no camera movement"),
        "light": "bright even daylight with soft highlights",
        "palette": "cream, blush and sky-blue pastel palette",
        "camera": "close-up, eye-level, bright open framing",
        "places": ["a sunlit modern apartment kitchen", "a campus path under cherry trees",
                   "a cozy cafe table by the window", "a grocery store aisle",
                   "a park bench in early spring", "an office with big windows",
                   "a rooftop garden", "a quiet bookshop corner"],
        "moods": ["a shy smile just before eye contact", "unbothered everyday closeness",
                  "warm uncomplicated happiness", "playful teasing"],
    },
}

DEFAULT_GENRE = "都市悬疑"


def get(name):
    """取题材预设；未知题材回落到默认，绝不抛异常。"""
    return GENRES.get(name) or GENRES[DEFAULT_GENRE]


def names():
    return list(GENRES.keys())


def _pick(words, seed):
    """确定性抽词：同一个 seed 出同一个结果，避免重跑 prompt 变脸。"""
    if not words:
        return ""
    return words[abs(int(seed)) % len(words)]


def scene_words(genre, scene_id, custom=None):
    """为一个场景算出「场景 + 氛围 + 光线 + 色调」四段词。"""
    g = get(genre)
    seed = 0
    for ch in str(scene_id):
        seed = (seed * 31 + ord(ch)) & 0x7FFFFFFF
    place = _pick(g["places"], seed)
    mood = _pick(g["moods"], seed // 7)
    if custom:
        place = custom.strip()
    return {
        "place": place,
        "mood": mood,
        "light": g["light"],
        "palette": g["palette"],
        "camera": g["camera"],
    }


def still_prompt(genre, scene_id, character_look="", speaking=True, custom=None):
    """出静帧用的完整英文 prompt。

    这是「普通人做出来的片子像不像样」的关键一环：
    场景词必须来自题材词库，不能再是写死的深夜办公室。
    """
    g = get(genre)
    w = scene_words(genre, scene_id, custom)
    who = (character_look or "").strip()
    # 角色外形描述是中文或很短，直接塞进英文 prompt 会很怪；
    # 只在够长（>=12 字符）时带上，且提示模型按参考形象渲染。
    who_part = f"{who}, " if len(who) >= 12 else ""
    action = "a character speaking" if speaking else "an empty scene without people"
    return (f"{g['base']}, {who_part}{w['camera']}, {action}, "
            f"{w['light']}, {w['palette']}, {w['place']} in the background, "
            f"{w['mood']}")


def motion_prompt(genre, scene_id, action_text=""):
    """出 a2v 视频用的运动描述（英文，Phosphene H3 吃英文）。"""
    g = get(genre)
    w = scene_words(genre, scene_id)
    act = (action_text or "").strip()
    # 中文动作描述直接给 H3 效果差，这里给一个中性的默认运镜，
    # 有英文描述就用英文的。
    if act and all(ord(c) < 128 for c in act):
        motion = act
    else:
        motion = ("subtle natural movement, continuous motion, "
                  "stable camera, no camera shake")
    return (f"{g['base']}, {w['camera']}, {w['light']}, {w['palette']}, "
            f"{w['place']}, {motion}")


def describe(genre=None):
    """给前端「我该选哪个题材」用的说明。

    带 genre 参数时返回该题材的详细设定（供界面显示"你的片子会长什么样"）。
    """
    if genre:
        g = get(genre)
        return {"key": genre, "label": g["label"], "hint": g["hint"],
                "places": g["places"], "palette": g["palette"],
                "light": g["light"], "camera": g["camera"]}
    out = []
    for k, v in GENRES.items():
        out.append({"key": k, "label": v["label"], "hint": v["hint"]})
    return out
