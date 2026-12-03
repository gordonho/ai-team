#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台 v2 · 大模型对接层。

真实对接，不 mock。默认用 Hermes 已配置的 DeepSeek（deepseek-flash），
配置从 ~/.hermes/config.yaml 读，**不硬编码 key**。

为什么用 Hermes 的配置：
  平台和 Hermes 跑在同一台机器、共用同一个 provider 池，
  平台就不再维护第二套 key 管理。容器里则用环境变量覆盖：
    LLM_BASE_URL / LLM_API_KEY / LLM_MODEL

模型在短剧流程里负责什么（以及不负责什么）：
  负责：
    · 大纲（logline / synopsis / 分集梗概）
    · 剧本台词（按镜头表生成 text）
    · 角色卡（名字、人设、音色情绪标签）
    · H3 prompt（把「镜头表」翻译成英文视觉描述）
    · 分镜拆解（把一段剧情拆成镜头）
  不负责：
    · 帧位计算（那是确定性计算，模型算不准）
    · 写 episode.json（必须由流水线写，且要回读校验）

关键约束：
  · 台词按 ≈5 字/秒 估算；H3 单段 ≤15s，所以单句 ≤70 字（红果标准流程）
  · prompt 里**不要堆动作细节**——实测会让 H3 的张口事件降为 0
  · 所有返回都带 usage（token 数），便于记账
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

TIMEOUT = 180


def _hermes_config():
    """从 Hermes 配置读 provider 配置（用正则，不引 pyyaml）。

    路径：HERMES_HOME 环境变量优先（容器里挂载点不同），否则 ~/.hermes。
    """
    home = os.environ.get("HERMES_HOME") or os.path.expanduser("~/.hermes")
    p = os.path.join(home, "config.yaml")
    if not os.path.exists(p):
        return {}
    try:
        s = open(p, encoding="utf-8").read()
    except Exception:
        return {}
    out = {}
    # providers.<name>: { base_url, api_key, model }
    for m in re.finditer(
            r"^\s{2}(\w[\w-]*):\s*\n(?:\s{4}.*\n)*?\s{4}base_url:\s*'?([^'\n]+)'?\s*\n"
            r"(?:\s{4}.*\n)*?\s{4}api_key:\s*'?([^'\n]+)'?\s*\n"
            r"(?:\s{4}.*\n)*?\s{4}model:\s*'?([^'\n]+)'?",
            s, re.M):
        out[m.group(1)] = {"base_url": m.group(2).strip(),
                           "api_key": m.group(3).strip(),
                           "model": m.group(4).strip()}
    return out


def config(provider="deepseek"):
    """解析 LLM 配置。优先级：环境变量 > Hermes 配置 > 默认。"""
    base = os.environ.get("LLM_BASE_URL")
    key = os.environ.get("LLM_API_KEY")
    model = os.environ.get("LLM_MODEL")
    prov = os.environ.get("LLM_PROVIDER", provider)

    if not (base and key):
        cfg = _hermes_config()
        p = cfg.get(prov) or cfg.get("deepseek") or {}
        base = base or p.get("base_url") or "https://api.deepseek.com/v1"
        key = key or p.get("api_key") or ""
        model = model or p.get("model") or "deepseek-flash"

    return {"base_url": (base or "").rstrip("/"), "api_key": key or "",
            "model": model or "deepseek-flash", "provider": prov}


def status():
    """LLM 可用性（不暴露 key）。"""
    c = config()
    if not c["api_key"]:
        return {"ok": False, "error": "没有 api_key",
                "provider": c["provider"], "model": c["model"]}
    body = json.dumps({"model": c["model"], "messages": [{"role": "user", "content": "ping"}],
                       "max_tokens": 4}).encode()
    req = urllib.request.Request(
        f"{c['base_url']}/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {c['api_key']}"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.loads(r.read().decode(), strict=False)
        return {"ok": True, "provider": c["provider"], "model": c["model"],
                "base_url": c["base_url"],
                "latency_ms": int((time.time() - t0) * 1000),
                "usage": d.get("usage")}
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"HTTP {e.code}: {e.read().decode()[:160]}",
                "provider": c["provider"], "model": c["model"]}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}",
                "provider": c["provider"], "model": c["model"]}


def chat(prompt, system=None, model=None, temperature=0.7, max_tokens=2048,
         json_mode=False, retries=2):
    """调一次 chat。返回 dict：{ok, content, usage, error}。"""
    c = config()
    if not c["api_key"]:
        return {"ok": False, "error": "没有 api_key", "content": ""}
    msgs = []
    if system:
        msgs.append({"role": "system", "content": system})
    msgs.append({"role": "user", "content": prompt})

    payload = {"model": model or c["model"], "messages": msgs,
               "temperature": temperature, "max_tokens": max_tokens,
               "stream": False}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    last_err = ""
    for attempt in range(retries + 1):
        body = json.dumps(payload).encode()
        req = urllib.request.Request(
            f"{c['base_url']}/chat/completions", data=body,
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {c['api_key']}"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                d = json.loads(r.read().decode(), strict=False)
            content = (d["choices"][0]["message"].get("content") or "")
            return {"ok": True, "content": content, "usage": d.get("usage"),
                    "model": d.get("model"), "raw": d}
        except urllib.error.HTTPError as e:
            body_txt = e.read().decode()[:300]
            last_err = f"HTTP {e.code}: {body_txt}"
            # JSON 模式不被支持时，退回普通模式再试
            if json_mode and e.code == 400 and "response_format" in body_txt:
                payload.pop("response_format", None)
                json_mode = False
                continue
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
        if attempt < retries:
            time.sleep(1.5 * (attempt + 1))
    return {"ok": False, "error": last_err, "content": ""}


def chat_json(prompt, system=None, model=None, temperature=0.4, max_tokens=2048):
    """要 JSON 的调用。自动从回复里抠出 JSON（模型常带 ```json 包裹）。"""
    r = chat(prompt, system=system, model=model, temperature=temperature,
             max_tokens=max_tokens, json_mode=True)
    if not r["ok"]:
        return r
    txt = (r.get("content") or "").strip()
    obj = _extract_json(txt)
    if obj is None:
        # 退回普通模式再试一次（有些 provider 不支持 response_format）
        r2 = chat(prompt, system=system, model=model, temperature=temperature,
                  max_tokens=max_tokens)
        if not r2["ok"]:
            return r2
        obj = _extract_json((r2.get("content") or "").strip())
        r2["parsed"] = obj
        return r2
    r["parsed"] = obj
    return r


def _extract_json(txt):
    """从模型输出里提取 JSON 对象/数组。"""
    if not txt:
        return None
    s = txt.strip()
    # 去 markdown 包裹
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    for cand in (s,):
        try:
            return json.loads(cand)
        except Exception:
            pass
    # 找第一个 { 或 [ 到最后一个 } 或 ]
    for op, cl in (("{", "}"), ("[", "]")):
        i, j = s.find(op), s.rfind(cl)
        if i != -1 and j > i:
            frag = s[i:j + 1]
            try:
                return json.loads(frag)
            except Exception:
                # 去掉尾随逗号再试
                try:
                    return json.loads(re.sub(r",\s*([}\]])", r"\1", frag))
                except Exception:
                    pass
    return None


# ================= 短剧领域的具体能力 =================

SYS_SCRIPT = (
    "你是中文短剧编剧。输出必须严格符合用户要求的 JSON 结构，不要任何解释文字。\n"
    "红果短剧规范：竖屏 9:16，单集 60–90 秒；台词按 ≈5 字/秒；"
    "单句台词不超过 70 字（因为 H3 单段最长 15 秒）；"
    "场景控制在 3–4 人以内；避开擦边、暴力私刑、封建迷信、灵异算命等红线题材。"
)


def gen_outline(synopsis, style="都市悬疑", total_episodes=10, paywall=5,
                batch=5, max_tokens=3500):
    """生成大纲：logline + 每集梗概。

    **分批生成**：一次要 30 集会超出 max_tokens 被截断，
    JSON 解析直接失败（实测：大纲阶段返回「None — 0 集」就是这个原因）。
    所以按 batch 集一批地生成，再拼起来。
    """
    # 第一批要带 logline 和 title
    all_eps = []
    chars = []
    logline = title = ""
    done = 0
    while done < total_episodes:
        n = min(batch, total_episodes - done)
        start_no = done + 1
        # 第一批同时定下角色名：后面拆镜头、生成角色卡都用真名，
        # 而不是「女主 / 对手」这种泛称。泛称会让角色卡和配音全部失真。
        chars_hint = ("""
同时请定下主要角色的**真实姓名**（3 个以内，要能看出性别和身份）：
{"characters": ["角色名1", "角色名2"]}""" if not all_eps else
                            "\n（角色已在第一批确定，不要再输出 characters 字段）")
        prompt = f"""题材风格：{style}
总集数：{total_episodes}，付费卡点设在第 {paywall} 集
故事梗概：{synopsis}
本次请生成第 {start_no} 到第 {start_no + n - 1} 集（{n} 集）。{chars_hint}

请输出 JSON：
{{"logline": "一句话故事（40字内）",
  "title": "剧名",{"  \"characters\": [\"角色名1\", \"角色名2\"]," if not all_eps else ""}
  "episodes": [{{"no": {start_no}, "title": "本集标题", "synopsis": "本集梗概（80字内）",
                 "hook_3s": "开篇3秒钩子", "cliffhanger": "末尾悬念"}}]}}

episodes 数量必须正好是 {n}，no 从 {start_no} 开始。"""
        r = chat_json(prompt, system=SYS_SCRIPT, max_tokens=max_tokens)
        if not r.get("ok"):
            if not all_eps:
                return r
            break
        p = r.get("parsed") or {}
        logline = logline or p.get("logline") or ""
        title = title or p.get("title") or ""
        if not chars:
            got = p.get("characters")
            if isinstance(got, list):
                chars = [str(x).strip() for x in got if str(x).strip()][:4]
        eps = p.get("episodes") or []
        if not eps:
            break
        all_eps.extend(eps)
        done = len(all_eps)
        if len(eps) < n:
            break

    return {"ok": True, "parsed": {"logline": logline, "title": title,
                                   "characters": chars, "episodes": all_eps},
            "usage": r.get("usage")}


def gen_shots(ep_synopsis, target_seconds=60, characters=None):
    """把一集梗概拆成镜头表（不填帧位——帧位是确定性计算）。"""
    chars = "、".join(characters or []) or "主角、对手"
    first = (characters or ["主角"])[0]
    prompt = f"""本集剧情：{ep_synopsis}
目标时长：{target_seconds} 秒
主要角色：{chars}

请拆成镜头表，输出 JSON：
{{"scenes": [{{"scene_id": "1", "title": "场景名", "duration_sec": 18,
    "prompt_hint": "这个场景的英文视觉描述（供 H3 用）"}}],
  "shots": [{{"key": "1", "scene_id": "1", "character": "{first}",
    "type": "dialogue", "text": "台词（dialogue/vo 必填，empty/atmosphere 留空）",
    "emotion": "情绪标签", "duration_sec": 3}}]}}

规则：
- type 只能是 dialogue / vo / empty / atmosphere
- dialogue = 人物出镜说话；vo = 画外音（人物不出镜）；empty = 空镜；atmosphere = 氛围镜头
- **character 必须严格使用上面「主要角色」里的名字（如 {first}），
  绝对不要写「女主」「男主」「对手」「男人」「女人」这类泛称** ——
  泛称会让角色卡、配音和画面全部对不上人
- 台词按 ≈5 字/秒，单句不超过 70 字
- 至少留 2 个非台词镜头（停顿/空镜），全片不能只有说话
- 第一个镜头是 3 秒钩子，最后一个镜头留悬念"""
    r = chat_json(prompt, system=SYS_SCRIPT, max_tokens=4000)
    # 大模型返回合法 JSON 但结构不对时，把 None 传下去会在流水线里炸成
    # AttributeError: 'NoneType' object has no attribute 'get'，查不到真因。
    # 在源头断言，错误信息直接指向模型输出问题。
    if r.get("ok"):
        p = r.get("parsed")
        if not isinstance(p, dict):
            return {"ok": False, "error": f"模型未返回 JSON 对象（得到 {type(p).__name__}）",
                    "content": r.get("content"), "usage": r.get("usage")}
        if not isinstance(p.get("shots"), list) or not p.get("shots"):
            return {"ok": False, "error": "模型返回的 JSON 缺 shots 数组或为空",
                    "content": r.get("content"), "usage": r.get("usage"), "parsed": p}
        if not isinstance(p.get("scenes") or [], list):
            return {"ok": False, "error": "模型返回的 scenes 不是数组",
                    "content": r.get("content"), "usage": r.get("usage"), "parsed": p}
    return r


def gen_dialogue(shot_context, shot_type="dialogue", max_seconds=15,
                 character="", emotion=""):
    """给一个镜头生成台词。"""
    if shot_type in ("empty", "atmosphere"):
        return {"ok": True, "content": "", "usage": None,
                "note": "无台词镜头"}
    limit = int(max_seconds * 5)
    prompt = f"""镜头类型：{shot_type}
角色：{character}  情绪：{emotion}
上下文：{shot_context}

写一句台词。规则：
- 按 ≈5 字/秒，上限 {limit} 字
- 口语化，适合短剧
- 不要引号，不要解释

只输出台词本身。"""
    r = chat(prompt, system=SYS_SCRIPT, temperature=0.9, max_tokens=120)
    if r.get("ok"):
        r["content"] = (r.get("content") or "").strip().strip("「」\"'")
    return r


def gen_prompt(shot_row, style_detail="", character_desc=""):
    """把镜头表翻译成 H3 的英文视觉描述。

    关键坑（实测）：**不要堆动作细节**。加「肩膀微动、头发飘动、眼睛动」
    会让 H3 的张口事件降为 0、音节命中率 0%。只保留场景与人物，
    镜头运动最多一句。
    """
    prompt = f"""为 MiniMax H3 写一句英文视觉描述（用于图+参考音频对口型生成）。

场景：{shot_row.get('scene') or shot_row.get('scene_id')}
人物：{character_desc or shot_row.get('character') or 'a young Chinese woman'}
画面内容：{shot_row.get('content') or shot_row.get('text') or ''}
风格：{style_detail or 'Live-action, vertical 9:16, cinematic'}

要求（很重要，违反会导致口型不动）：
1. 只写场景、光线、服装、景别、静态机位
2. **不要写身体动作细节**（不要「肩膀微动」「头发飘动」「眼睛动」这类）
3. 结尾固定一句：Static camera, no camera movement.
4. 一段话，200 词以内

只输出描述本身。"""
    r = chat(prompt, system=(
        "你是 H3 视频生成的 prompt 工程师。输出英文描述，不要解释。"
        "特别注意：不要添加身体动作细节，会导致口型同步失效。"),
        temperature=0.5, max_tokens=400)
    if r.get("ok"):
        r["content"] = (r.get("content") or "").strip()
    return r


def gen_character_card(name, role_desc, style="都市悬疑"):
    """生成角色卡。"""
    prompt = f"""角色名：{name}
角色定位：{role_desc}
题材：{style}

输出 JSON：
{{"name": "{name}", "appearance": "外貌与服装（中文，60字内）",
  "personality": "性格（30字内）", "voice_hint": "音色与语气建议（30字内）",
  "emotions": ["可用情绪标签，最多4个"]}}"""
    return chat_json(prompt, system=SYS_SCRIPT, max_tokens=600)
