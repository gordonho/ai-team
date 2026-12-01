#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台配置：所有路径与端口的唯一收口处。

为什么要这个文件
----------------
平台是**通用平台**，不是 EP01 的一次性脚本。此前路径和 EP 名散在
服务端.py / 引擎适配.py 的模块级常量里，改一集就要改代码 —— 这是硬编码，
不是风格问题。

规矩
----
1. **代码里不许出现集名字面量。** 集名从环境变量 `EP_NAME` 读，默认值也只在本文件出现一次。
2. **代码里不许出现绝对路径字面量。** 路径一律从这里取；目录结构变了只改本文件。
3. 端口一律可被环境变量覆盖，默认值只在本文件出现一次。
4. 本文件不读任何引擎接口，纯静态配置，便于审计与容器化。

环境变量
--------
  EP_NAME            集名，默认 EP01
  PLATFORM_HOST      平台监听地址，默认 127.0.0.1
  PLATFORM_PORT      平台监听端口，默认 8950
  PHOSPHENE_API      Phosphene 面板，默认 http://127.0.0.1:8931
  COMFY_API          ComfyUI，默认 http://127.0.0.1:8188
  PLATFORM_ROOT      项目根（AI红果短剧/），默认由本文件位置推导
"""
import os
from pathlib import Path

# ---- 项目根：本文件在 平台/ 下，parents[2] 才是 AI红果短剧/ ----
_ROOT = Path(__file__).resolve().parents[1]
ROOT = Path(os.environ.get("PLATFORM_ROOT") or _ROOT)

PLATFORM = ROOT / "平台"

# ---- 集名：唯一来源，代码里不再出现字面量 ----
EP_NAME = os.environ.get("EP_NAME") or "EP01"

# ---- 平台自身的目录布局 ----
EP_DIR = PLATFORM / "01-剧本"
ENGINE_DIR = PLATFORM / "引擎"
EXT_DIR = PLATFORM / "扩展"
WEB_DIR = PLATFORM / "web"
REFERENCE_DIR = PLATFORM / "参考"
SCHEMA_DIR = PLATFORM / "schema"

# ---- 剧集素材目录（按集分目录：04-音频/<集名>/） ----
SHOT_TABLE_DIR = ROOT / "03-分镜"
STILLS_DIR = SHOT_TABLE_DIR / "stills" / "out"
AUDIO_ROOT = ROOT / "04-音频"
AUDIO_DIR = AUDIO_ROOT / EP_NAME
OUT_DIR = ROOT / "05-成片"

# ---- 端口 ----
PLATFORM_HOST = os.environ.get("PLATFORM_HOST") or "127.0.0.1"
PLATFORM_PORT = int(os.environ.get("PLATFORM_PORT") or 8950)
PHOSPHENE_API = os.environ.get("PHOSPHENE_API") or "http://127.0.0.1:8931"
COMFY_API = os.environ.get("COMFY_API") or "http://127.0.0.1:8188"

# 解释器路径：容器里是 /usr/local/bin/python3（python:3.12-slim 官方镜像），
# 宿主机上是 /opt/homebrew/bin/python3。用绝对路径写死会在容器里直接
# FileNotFoundError，动作 0.1 秒就结束 —— 并发守卫因此看起来失效。
# 所以这里先探测，探测不到就用 PATH 里的 python3。
def _find_python():
    for p in ("/usr/local/bin/python3", "/opt/homebrew/bin/python3",
              "/usr/bin/python3"):
        if os.path.exists(p):
            return p
    return "python3"          # 交给 PATH 解析


PY = _find_python()

# ---- 交付规格默认值（可被环境变量覆盖） ----
FPS = int(os.environ.get("PLATFORM_FPS") or 24)


def episode_path(ep=None):
    """某一集的 episode.json 路径。"""
    return EP_DIR / f"{ep or EP_NAME}.episode.json"


def shot_table_path(ep=None):
    """某一集的镜头表路径。"""
    return SHOT_TABLE_DIR / f"{ep or EP_NAME}-镜头表.json"


def audio_dir(ep=None):
    """某一集的音频目录。"""
    return AUDIO_ROOT / (ep or EP_NAME)


def describe():
    """给 /api/config 用的自述，便于确认实际生效的是哪一套配置。"""
    return {
        "root": str(ROOT),
        "platform": str(PLATFORM),
        "ep_name": EP_NAME,
        "episode_json": str(episode_path()),
        "shot_table": str(shot_table_path()),
        "stills_dir": str(STILLS_DIR),
        "audio_dir": str(audio_dir()),
        "out_dir": str(OUT_DIR),
        "host": PLATFORM_HOST,
        "port": PLATFORM_PORT,
        "phosphene_api": PHOSPHENE_API,
        "comfy_api": COMFY_API,
        "fps": FPS,
        "env_overrides": {
            k: os.environ.get(k)
            for k in ("EP_NAME", "PLATFORM_HOST", "PLATFORM_PORT",
                      "PHOSPHENE_API", "COMFY_API", "PLATFORM_ROOT", "PLATFORM_FPS")
            if os.environ.get(k)
        },
    }
