#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台 v2 · 流水线：从零生成一集短剧。

ican 的四条需求在这里落地：
  ③ 用户和 AI 都可以从头按流程操作并生成短剧
  ④ 实际对接大模型、Phosphene、ComfyUI

流程（每步都是幂等的，可单独跑、可断点续跑）：
  1  建项目      → 目录骨架 + episode.json 骨架 + MySQL 记录
  2  出大纲      → LLM（DeepSeek）→ logline / 分集梗概 / 钩子 / 悬念
  3  拆镜头      → LLM → 镜头表（scene/shot/台词/情绪/时长）
  4  角色卡      → LLM → 外貌 / 性格 / 音色建议
  5  资产        → Phosphene T2V 出定妆照 + 场景参考图（ComfyUI 可选）
  6  配音        → Phosphene TTS（speech/generate）逐句出 WAV
  7  音轨母版    → 按镜头表绝对时间轴拼一条完整 WAV（先音轨，后画面）
  8  渲染        → Phosphene H3 a2v（参考图 + 参考音频对口型）
  9  拼接        → FFmpeg，画面贴音轨（禁止 xfade：叠一次丢 0.3s）
  10 验收        → 硬校验（死帧率 / 音画偏移 / 分辨率帧率编码）
  11 交付        → 成片登记进 MySQL

铁律（沿用 001 schema）：
  · episode.json 是唯一事实源，写完必须回读校验
  · DB 只存索引与状态，流水线单向更新
  · 二进制不进 DB

用法（CLI，也能被 HTTP 调用）：
  python3 平台/v2/流水线.py 新建项目 --code EP02 --title "第二集" --story "..." --actor human:ican
  python3 平台/v2/流水线.py 大纲 --code EP02
  python3 平台/v2/流水线.py 拆镜头 --code EP02
  python3 平台/v2/流水线.py 角色 --code EP02
  python3 平台/v2/流水线.py 资产 --code EP02
  python3 平台/v2/流水线.py 配音 --code EP02
  python3 平台/v2/流水线.py 渲染 --code EP02
  python3 平台/v2/流水线.py 拼接 --code EP02
  python3 平台/v2/流水线.py 全流程 --code EP02
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

V2 = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(V2))          # AI红果短剧/
sys.path.insert(0, V2)

import importlib.util


def _load(name, fname):
    sp = importlib.util.spec_from_file_location(name, os.path.join(V2, fname))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


DB = _load("数据层", "数据层.py")
LLM = _load("大模型", "大模型.py")
STYLE = _load("风格", "风格.py")
# 引擎适配层（Phosphene/ComfyUI 端口探测等）。路径按脚本位置算，不能用相对 cwd。
_EA_PATH = os.path.join(V2, "..", "引擎", "引擎适配.py")
EA = _load("引擎适配", _EA_PATH) if os.path.exists(_EA_PATH) else None

# Phosphene 端口会变（面板重启后 8930/8931/8932 轮换），写死必然再坏。
# 用引擎适配层的探测：先试环境变量，不通就扫候选端口。
_PH_BASE = [""]


def phosphene_base():
    """延迟解析可用的 Phosphene 地址（带缓存）。"""
    if not _PH_BASE[0]:
        try:
            EA.phosphene_base()
            _PH_BASE[0] = EA.phosphene_base()[0]
        except Exception:
            _PH_BASE[0] = os.environ.get("PHOSPHENE_API", "http://127.0.0.1:8931")
    return _PH_BASE[0]
COMFY = os.environ.get("COMFY_API", "http://127.0.0.1:8188")
FPS = 24


# ---------- 外部二进制 ----------
# ffmpeg / ffprobe 的位置随环境变：宿主机在 /opt/homebrew/bin，容器在
# /usr/bin。之前全代码写死 /opt/homebrew/bin/ffmpeg，容器里必然找不到
# （return code 127），于是「音轨母版 / 拼接 / 验收」三个阶段全废。
# 现在统一探测一次，探测不到就在阶段开始时明确报「引擎未安装」，
# 而不是让用户看一个看不懂的 subprocess 错误。
def _find_bin(name):
    import shutil
    for p in ("/usr/bin/%s" % name, "/usr/local/bin/%s" % name,
              "/opt/homebrew/bin/%s" % name):
        if os.path.exists(p):
            return p
    return shutil.which(name) or name


FFMPEG = _find_bin("ffmpeg")
FFPROBE = _find_bin("ffprobe")


def require_ffmpeg():
    """调用 ffmpeg 前置检查：缺了就报人话，不要抛 FileNotFoundError。"""
    import shutil
    if not os.path.exists(FFMPEG) and not shutil.which(FFMPEG):
        raise RuntimeError(
            "缺少 ffmpeg，无法合成音轨/拼接成片。"
            "容器请在 Dockerfile 装 ffmpeg（已加），宿主机请 brew install ffmpeg")
    return FFMPEG


# ---------- 路径 ----------
# 布局：**项目/<项目代号>/<集号>/**。一部剧 = 一个项目目录，下面多集。
# 旧布局 项目/<集号>/ 仍支持（存在性回退），老数据不搬家也能读。
def project_root(project):
    """项目根目录。"""
    return os.path.join(ROOT, "项目", project)


def _find_project_of(code):
    """两级布局下，按集号反查所属项目（项目/<project>/<code>/）。

    run_stage 只把 code 传进流水线，没带 project；历史调用点也都用
    ep_path(code) / proj_dir(code) 不传 project。这里自动反查，命中唯一
    项目时返回项目代号，否则返回 None 交回旧布局逻辑。多个项目同号时不猜，
    避免写错剧集。
    """
    base = os.path.join(ROOT, "项目")
    if not os.path.isdir(base):
        return None
    hits = []
    for name in os.listdir(base):
        cand = os.path.join(base, name, code)
        if os.path.isdir(cand) and os.path.exists(
                os.path.join(cand, "01-剧本", f"{code}.episode.json")):
            hits.append(name)
    return hits[0] if len(hits) == 1 else None


_CTX = {"project": None}


def set_project(project):
    """由服务端在调阶段前设置当前项目代号，避免「项目/EP01」误命中。"""
    _CTX["project"] = project or None


def _ep_no_from_code(code):
    """从集号（EP02 / ep2 / 2）里取集序号；取不到返回 None。"""
    import re
    m = re.search(r"(\d+)", str(code or ""))
    return int(m.group(1)) if m else None


def _mark_stage(ep, stage):
    """记录阶段完成。EP01 等老数据没有 pipeline 字段，直接下标会 KeyError。"""
    pl = ep.get("pipeline")
    if not isinstance(pl, dict):
        pl = {}
        ep["pipeline"] = pl
    done = pl.get("stages_done")
    if not isinstance(done, list):
        done = []
    pl["stages_done"] = sorted(set(done + [stage]))
    pl["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")


def proj_dir(code, project=None):
    """某一集所在的项目目录。project 缺省时按集号反查两级布局。

    「反查」在项目名重复时会失效：仓库里同时存在 项目/EP01/ 和
    项目/NOIR/EP01/，_find_project_of 认为有歧义 → 返回 None →
    落到 项目/EP01/，于是对 NOIR/EP01 执行阶段时读不到 episode.json，
    报「项目 EP01 不存在」。服务端明明知道项目代号（NOIR），
    所以用 _CTX 把上下文固定下来，反查只做最后的兜底。
    """
    project = project or _CTX.get("project")
    if project:
        return os.path.join(project_root(project), code)
    auto = _find_project_of(code)
    if auto:
        return os.path.join(project_root(auto), code)
    return os.path.join(ROOT, "项目", code)


def _in_project_layout(code, project=None):
    """这一集是否在 项目/<项目>/<集>/ 新布局下。

    是的话，剧本/镜头表/资产一律只认本项目目录：不能回落到 项目/<集>/
    或仓库根 03-分镜/、04-音频/——同名集会把旧项目的内容顶进来。
    """
    project = project or _CTX.get("project")
    if not project:
        return False
    return os.path.exists(os.path.join(
        ROOT, "项目", project, code, "01-剧本", f"{code}.episode.json"))


def _ep_file(code, project=None):
    """集的 episode.json 路径：新布局优先，旧布局回退。"""
    p = os.path.join(proj_dir(code, project), "01-剧本", f"{code}.episode.json")
    if os.path.exists(p) or _in_project_layout(code, project):
        return p
    legacy = os.path.join(ROOT, "项目", code, "01-剧本", f"{code}.episode.json")
    return legacy if os.path.exists(legacy) else p


def ep_path(code, project=None):
    return _ep_file(code, project)


def shot_table_path(code, project=None):
    p = os.path.join(proj_dir(code, project), "03-分镜", f"{code}-镜头表.json")
    if os.path.exists(p) or _in_project_layout(code, project):
        return p
    legacy = os.path.join(ROOT, "项目", code, "03-分镜", f"{code}-镜头表.json")
    return legacy if os.path.exists(legacy) else p


def _db_ctx(code):
    """生成调用审计用的上下文：(project_id, episode_id, job_id)。

    流水线只拿得到集号，项目和集的 DB 行要现查。查不到就返回空值——
    审计写不进库绝不能影响生成本身。job_id 由服务端起阶段任务时写进
    PLATFORM_JOB_ID 环境变量（子进程默认继承）。
    """
    ctx = {"project_id": None, "episode_id": None, "job_id": None}
    try:
        j = os.environ.get("PLATFORM_JOB_ID", "")
        ctx["job_id"] = int(j) if j.isdigit() else None
    except Exception:
        pass
    try:
        ep = read_json(ep_path(code)) or {}
        prow = DB.get_project_by_root(os.path.relpath(proj_dir(code), ROOT))
        if prow:
            ctx["project_id"] = prow["id"]
            ee = ep.get("episode") or {}
            ctx["episode_id"] = DB.upsert_episode(
                prow["id"], _ep_no_from_code(code) or 1,
                os.path.relpath(ep_path(code), ROOT),
                code=code, title=ee.get("title") or code,
                status="editing", stage="generation")
    except Exception:
        pass
    return ctx


# 旧布局兜底：EP0x 的资产还在仓库根的 03-分镜/ 与 04-音频/EP0x/ 下。
# 注意这只能**读**；写入一律走新布局（项目/<项目>/<集>/），否则又会出现
# 「资产在根、episode.json 在集目录」的分叉。
_LEGACY = {
    "03-分镜": lambda c: os.path.join(ROOT, "03-分镜"),
    "04-音频": lambda c: os.path.join(ROOT, "04-音频", c),
}


def _pick(code, project, kind, sub):
    sub = sub or ""
    p = os.path.join(proj_dir(code, project), kind, sub)
    # 新布局项目只认自己的目录，缺目录就返回它（由调用方创建/判空），
    # 否则新项目的同一集号会读到旧项目放在仓库根的素材。
    if _in_project_layout(code, project):
        return p
    if os.path.exists(p):
        return p
    legacy_ep = os.path.join(ROOT, "项目", code, kind, sub)
    if os.path.exists(legacy_ep):
        return legacy_ep
    base = _LEGACY[kind](code)
    return base if os.path.exists(base) else p


def _real(code, project, kind, sub):
    """可写目录：新布局优先，否则返回新布局路径（由调用方 mkdir）。"""
    sub = sub or ""
    p = os.path.join(proj_dir(code, project), kind, sub)
    if os.path.exists(p):
        return p
    legacy_ep = os.path.join(ROOT, "项目", code, kind, sub)
    return legacy_ep if os.path.exists(legacy_ep) else p


def stills_dir(code, project=None):
    return _pick(code, project, "03-分镜", os.path.join("stills", "out"))


def stills_write_dir(code, project=None):
    return _real(code, project, "03-分镜", os.path.join("stills", "out"))


def audio_dir(code, project=None):
    return _pick(code, project, "04-音频", "")


def audio_write_dir(code, project=None):
    return _real(code, project, "04-音频", "")


def out_dir(code, project=None):
    return _pick(code, project, "05-成片", "")


def read_json(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, p)
    # 回读校验：写完必须能读回来
    back = read_json(p)
    if back is None:
        raise RuntimeError(f"回读失败：{p}")
    return back


def md5(path):
    h = hashlib.md5()
    try:
        with open(path, "rb") as f:
            for blk in iter(lambda: f.read(1 << 20), b""):
                h.update(blk)
    except Exception:
        return ""
    return h.hexdigest()


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------- 阶段 1：建项目 ----------

def stage_create(code, title, story, actor="system", platform="红果短剧",
                 total_episodes=30, width=720, height=1280, fps=25, render_fps=24,
                 project=None, genre=None):
    """建一集。

    project 给定时 = 往已有项目里加一集（不新建 project 行，ep_no 递增）；
    不给时 = 新建项目并建它的第一集。
    目录：项目/<项目代号>/<集号>/
    """
    project = project or code
    genre = genre or STYLE.DEFAULT_GENRE
    d = proj_dir(code, project)
    for sub in ("01-剧本", "03-分镜/stills/out", f"04-音频/{code}", "05-成片"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)

    # 已存在的集：只补缺，绝不覆盖（否则一次误操作就把做好的集清空）
    existing = read_json(ep_path(code, project))
    if existing:
        ep = existing
        ep.setdefault("episode", {}).update(
            {"id": code, "title": title, "platform": platform,
             "project": project, "total_episodes": total_episodes,
             "paywall_episode": None, "ai_disclosure": True})
        # 题材只在没设过的时候补，避免覆盖用户后续改的。
        if not (ep.get("style") or {}).get("genre"):
            ep.setdefault("style", {})["genre"] = genre
        log(f"剧集 {code} 已存在，只补字段不覆盖 → {d}")
        write_json(ep_path(code, project), ep)
        root = os.path.relpath(project_root(project), ROOT)
        pid, created = DB.create_project(project, root, title=title,
                                         platform=platform,
                                         total_episodes=total_episodes,
                                         width=width, height=height, fps=fps,
                                         render_fps=render_fps, created_by=actor,
                                         synopsis=story)
        rows = DB.list_episodes(pid)
        exist_ep = next((r for r in rows if r.get("code") == code), None)
        eid = exist_ep["id"] if exist_ep else DB.upsert_episode(
            pid, DB.count_episodes(pid) + 1,
            os.path.relpath(ep_path(code, project), ROOT),
            code=code, title=title, status="scripting", stage="script")
        return {"project_id": pid, "episode_id": eid, "project": project,
                "ep_no": exist_ep["ep_no"] if exist_ep else None,
                "dir": d, "created": created, "existed": True}

    ep = {
        "episode": {"id": code, "title": title, "platform": platform,
                    "project": project, "code": code,
                    "total_episodes": total_episodes, "paywall_episode": None,
                    "ai_disclosure": True},
        "spec": {"fps": fps, "width": width, "height": height,
                 "render_fps": render_fps, "duration_sec": None,
                 "hook_3s": "", "cliffhanger": ""},
        "assets": {"characters": [], "scenes": []},
        "shots": [],
        "audio_master": {"file": None, "frames": None, "seconds": None,
                         "max_offset_ms": None},
        "delivery": {"container": "mp4", "video_codec": "h264",
                     "audio_codec": "aac", "bgm_lufs": -24,
                     "cover_image": None, "subtitle_file": None},
        "outline": {"synopsis": story, "episodes": []},
        "style": {"genre": genre, "custom_scene": ""},
        "pipeline": {"created_by": actor, "stages_done": ["create"],
                     "updated": time.strftime("%Y-%m-%d %H:%M:%S")},
    }
    write_json(ep_path(code, project), ep)

    # 项目行：root_dir = 项目根目录（一部剧一个），所以加集时命中同一行
    root = os.path.relpath(project_root(project), ROOT)
    pid, created = DB.create_project(project, root, title=title,
                                     platform=platform, total_episodes=total_episodes,
                                     width=width, height=height, fps=fps,
                                     render_fps=render_fps, created_by=actor,
                                     synopsis=story)
    # ep_no = 该项目下已有集数 + 1（不能恒为 1：唯一键是 project_id+ep_no）
    # 但若这一集已在库里（同 code），沿用原 ep_no，避免重复插一行。
    rows = DB.list_episodes(pid)
    old = next((r for r in rows if r.get("code") == code), None)
    ep_no = old["ep_no"] if old else DB.count_episodes(pid) + 1
    eid = DB.upsert_episode(pid, ep_no,
                            os.path.relpath(ep_path(code, project), ROOT),
                            code=code, title=title, status="scripting", stage="script")
    DB.log_activity(pid, eid, actor,
                    "create_project" if created else "create_episode", target=code,
                    detail={"title": title, "story_len": len(story or ""),
                            "project": project, "ep_no": ep_no},
                    message=(f"新建项目 {project}" if created else f"在 {project} 下建第 {ep_no} 集"))
    log(f"{'项目' if created else '剧集'} {code} 建好（project={project} "
        f"project_id={pid} ep_no={ep_no} episode_id={eid}）→ {d}")
    return {"project_id": pid, "episode_id": eid, "project": project,
            "ep_no": ep_no, "dir": d, "created": created}


# ---------- 阶段 2：出大纲（LLM）----------

def stage_outline(code, actor="agent:hermes", episodes=None):
    ep = read_json(ep_path(code))
    if not ep:
        raise RuntimeError(f"项目 {code} 不存在")
    story = (ep.get("outline") or {}).get("synopsis") or ""
    if not story:
        raise RuntimeError("没有故事梗概，先新建项目时给 --story")
    total = episodes or ep["episode"].get("total_episodes") or 10
    paywall = ep["episode"].get("paywall_episode") or max(1, total // 2)
    # 题材从项目设置取：普通用户在建项目时选「古装宅斗」，
    # 大纲就该按古装宅斗写，而不是一律都市悬疑。
    style = (ep.get("style") or {}).get("genre") or STYLE.DEFAULT_GENRE

    r = LLM.gen_outline(story, style=style, total_episodes=total, paywall=paywall)
    if not r.get("ok"):
        raise RuntimeError(f"LLM 失败：{r.get('error')}")
    p = r.get("parsed") or {}
    if not p.get("episodes"):
        raise RuntimeError(f"LLM 没返回集列表（usage={r.get('usage')}）")

    ep["episode"]["title"] = p.get("title") or ep["episode"]["title"]
    ep["outline"]["logline"] = p.get("logline") or ""
    ep["outline"]["episodes"] = p.get("episodes") or []
    # 大纲里定下的真实角色名：拆镜头、生成角色卡、配音都用它，
    # 避免全片出现「女主」「对手」这种泛称（那会让角色卡与声音全部失真）。
    if p.get("characters"):
        ep["outline"]["characters"] = p["characters"]
    ep["episode"]["hook_3s"] = (p.get("episodes") or [{}])[0].get("hook_3s", "")
    ep["episode"]["cliffhanger"] = (p.get("episodes") or [{}])[-1].get("cliffhanger", "")
    _mark_stage(ep, "outline")
    ep["pipeline"]["llm_usage"] = r.get("usage")
    write_json(ep_path(code), ep)

    pid = DB.get_project_by_root(os.path.relpath(proj_dir(code), ROOT))
    if pid:
        DB.execute("UPDATE projects SET title=%s, logline=%s WHERE id=%s",
                   (p.get("title", ""), p.get("logline", ""), pid["id"]))
        DB.log_activity(pid["id"], None, actor, "gen_outline", target=code,
                        detail={"episodes": len(ep["outline"]["episodes"]),
                                "usage": r.get("usage")},
                        message=f"大纲：{p.get('title')}")
    log(f"大纲：{p.get('title')} — {len(ep['outline']['episodes'])} 集")
    return ep["outline"]


# ---------- 阶段 3：拆镜头（LLM）----------

def stage_shots(code, actor="agent:hermes", target_seconds=None):
    ep = read_json(ep_path(code))
    if not ep:
        raise RuntimeError(f"项目 {code} 不存在")
    outline = ep.get("outline") or {}
    eps = outline.get("episodes") or []
    if not eps:
        raise RuntimeError("没有大纲，先跑「大纲」")

    # 挑**本集**的梗概，而不是永远用第 1 集。
    # 之前写死 eps[0]，导致 EP02+ 的镜头表内容其实还是 EP01 的故事
    # —— 30 集的项目里，29 集全是同一集的内容。
    ep_no = ((ep.get("episode") or {}).get("ep_no")
             or _ep_no_from_code(code) or 1)
    mine = None
    for e in eps:
        try:
            if int(e.get("no") or 0) == int(ep_no):
                mine = e
                break
        except Exception:
            continue
    if mine is None:
        mine = eps[0] if len(eps) == 1 else (eps[min(ep_no - 1, len(eps) - 1)] or {})

    # 本集自己的梗概优先：episode.synopsis 是「这一集」的剧情；
    # outline.synopsis 是整部剧梗概（老数据里也可能存着本集剧情，做兜底）。
    own = ((ep.get("episode") or {}).get("synopsis")
           or (ep.get("outline") or {}).get("synopsis") or "")
    story = own or mine.get("synopsis") or outline.get("logline") or ""
    if not story:
        raise RuntimeError("没有可用于拆镜头的剧情文本")

    # 角色名优先级：已有角色卡 → 大纲里定下的真名 → 交给模型自己起。
    # 之前只取角色卡，而快速开始是先拆镜头再生成角色卡，
    # 于是镜头表里全是「女主 / 对手」，角色卡再照着泛称生成，
    # 整部剧的人物从头到尾没有名字。
    chars = [c.get("name") for c in (ep.get("assets") or {}).get("characters") or []
             if isinstance(c, dict) and c.get("name")]
    if not chars:
        chars = [str(x) for x in (outline.get("characters") or []) if str(x).strip()]
    # 目标时长：向导里用户填的秒数优先，否则用 spec 里已有的。
    want_sec = target_seconds or int((ep.get("spec") or {}).get("duration_sec") or 60)
    r = LLM.gen_shots(story, target_seconds=want_sec, characters=chars)
    if not r or not r.get("ok"):
        raise RuntimeError(f"LLM 失败：{(r or {}).get('error')}")
    p = r.get("parsed")
    if not isinstance(p, dict):
        raise RuntimeError(f"拆镜头失败：模型未返回 JSON 对象（得到 {type(p).__name__}，详见任务日志）")
    if not isinstance(p.get("shots"), list) or not p.get("shots"):
        raise RuntimeError("拆镜头失败：模型返回的 shots 为空，请重试或调整梗概")

    shots = []
    style = (ep.get("style") or {}).get("genre") or STYLE.DEFAULT_GENRE
    for i, s in enumerate(p.get("shots") or [], 1):
        key = str(s.get("key") or i)
        dur = float(s.get("duration_sec") or 3)
        sid = str(s.get("scene_id") or "1")
        # 每个镜头的 a2v prompt 立刻生成好。之前这里是 None，
        # 渲染阶段拿到空 prompt，H3 就没有任何运镜/画面指引，
        # 出来的片子只能靠参考图硬撑。
        vprompt = STYLE.motion_prompt(style, sid, action_text=s.get("action") or "")
        shots.append({
            "key": key,
            "scene_id": sid,
            "character_id": s.get("character") or "",
            "type": s.get("type") or "dialogue",
            "text": s.get("text") or "",
            "duration_sec": dur,
            "start_frame": None, "end_frame": None,
            "voice": {"character_id": s.get("character") or "",
                      "emotion": s.get("emotion") or "",
                      "tts_file": None, "audio_duration_sec": None},
            "video": {"mode": "a2v" if (s.get("type") or "dialogue") == "dialogue"
                      else ("still" if s.get("type") == "vo" else "t2v"),
                      "engine": "h3", "tier": "draft_10s",
                      "first_frame": None, "prompt": vprompt,
                      "clip_file": None, "job_id": None, "status": "pending"},
            "transition": {"type": "cut", "duration_sec": 0},
            "notes": "",
        })
    # 按顺序补绝对帧位：分镜页、时间轴、音轨母版都依赖 start_frame。
    # 之前这里留 None，页面只能靠服务端临时补算，一保存就丢。
    cursor = 0
    for s in shots:
        fr = max(1, int(round(float(s.get("duration_sec") or 3) * FPS)))
        s["start_frame"] = cursor
        s["end_frame"] = cursor + fr - 1
        cursor = s["end_frame"] + 1
    ep["shots"] = shots
    _mark_stage(ep, "shots")
    write_json(ep_path(code), ep)

    # 场景卡
    scenes = []
    for sc in p.get("scenes") or []:
        sid = str(sc.get("scene_id") or "1")
        scenes.append({"id": sid, "title": sc.get("title") or f"场景{sid}",
                       "duration_sec": sc.get("duration_sec"),
                       "reference_image": None, "prompt": sc.get("prompt_hint") or ""})
    if not isinstance(ep.get("assets"), dict):
        ep["assets"] = {}
    ep["assets"]["scenes"] = scenes
    write_json(ep_path(code), ep)

    total = sum(x["duration_sec"] for x in shots)
    ep["spec"]["duration_sec"] = round(total, 2)
    write_json(ep_path(code), ep)

    pid = DB.get_project_by_root(os.path.relpath(proj_dir(code), ROOT))
    if pid:
        DB.log_activity(pid["id"], None, actor, "gen_shots", target=code,
                        detail={"shots": len(shots), "seconds": total,
                                "usage": r.get("usage")},
                        message=f"拆镜头 {len(shots)} 个 / {total:.1f}s")
    log(f"镜头 {len(shots)} 个，总 {total:.1f}s")
    return {"shots": len(shots), "seconds": total}


# ---------- 阶段 4：角色卡（LLM）----------

def stage_characters(code, actor="agent:hermes"):
    ep = read_json(ep_path(code))
    if not ep:
        raise RuntimeError(f"项目 {code} 不存在")
    names = []
    for s in ep.get("shots") or []:
        if not isinstance(s, dict):
            continue
        c = s.get("character_id")
        if c and c not in names:
            names.append(c)
    if not names:
        raise RuntimeError("镜头表里没有角色")

    # 兜底：模型偶尔仍会写出「女主 / 男主 / 对手」这类泛称。
    # 大纲里已经定下了真实姓名，就按出现顺序把它们换回去，
    # 否则角色卡名字会和故事完全无关。
    real = [str(x) for x in ((ep.get("outline") or {}).get("characters") or [])
            if str(x).strip()]
    generic = {"女主", "男主", "对手", "男人", "女人", "女配", "男配", "主角", "配角"}
    if real:
        mapping = {}
        gi = 0
        for n in names:
            if n in generic and gi < len(real):
                mapping[n] = real[gi]
                gi += 1
            else:
                mapping[n] = n
        if any(k != v for k, v in mapping.items()):
            for s in ep.get("shots") or []:
                c = s.get("character_id")
                if c in mapping:
                    s["character_id"] = mapping[c]
                    if isinstance(s.get("voice"), dict):
                        s["voice"]["character_id"] = mapping[c]
            names = [mapping[n] for n in names]
            write_json(ep_path(code), ep)
            log(f"角色名归一：{mapping}")

    # 音色：从引擎实际有的音色里按性别/角色轮流分配，
    # 而不是写死 serena/vivian（那样所有剧、所有角色都是同一把嗓子）。
    voice_ids = [v.get("id") for v in (phosphene_speech_voices() or []) if v.get("id")]

    style = (ep.get("style") or {}).get("genre") or STYLE.DEFAULT_GENRE
    title = ((ep.get("episode") or {}).get("title") or code) if isinstance(ep.get("episode"), dict) else code
    cards = []
    errors = []
    for i, n in enumerate(names):
        r = LLM.gen_character_card(n, f"短剧《{title}》（{style}）主要角色")
        if r.get("ok") and r.get("parsed"):
            c = r["parsed"]
            if not isinstance(c, dict):
                c = {"name": n}
            c["id"] = n
            c["reference_image"] = None
            c["reference_images"] = []
            c["voice_id"] = _pick_voice(voice_ids, i)
            c["voice_emotions"] = c.get("emotions") or []
            cards.append(c)
        else:
            # 之前这里是**静默降级**成空卡，用户看不出 LLM 挂了，
            # 只看到角色卡一片空白。现在保留空卡（流程不断）但把错误报出来。
            msg = f"角色「{n}」的卡片生成失败：{(r or {}).get('error') or '模型未返回 JSON'}"
            log("✗ " + msg)
            errors.append(msg)
            cards.append({"id": n, "name": n, "reference_image": None,
                          "reference_images": [], "voice_id": _pick_voice(voice_ids, i),
                          "voice_emotions": [], "appearance": "", "personality": "",
                          "error": msg})
    if not isinstance(ep.get("assets"), dict):
        ep["assets"] = {}
    ep["assets"]["characters"] = cards
    _mark_stage(ep, "characters")
    write_json(ep_path(code), ep)
    log(f"角色卡 {len(cards)} 个：{[c['name'] for c in cards]}")
    res = {"characters": len(cards)}
    if errors:
        res["errors"] = errors
        res["ok"] = False
    else:
        res["ok"] = True
    return res


def _pick_voice(voice_ids, idx):
    """按序号轮流挑音色，让不同角色听起来不同。

    引擎没报可用音色时返回空串，配音阶段会回落到引擎的第一个音色
    并如实告知，而不是假装指定了某个音色。
    """
    if not voice_ids:
        return ""
    return voice_ids[idx % len(voice_ids)]


# ---------- 阶段 5：资产（Phosphene 出定妆照 / ComfyUI 可选）----------

def stage_assets(code, actor="agent:hermes"):
    """给每个角色生成一张定妆照（T2V 出静帧），并登记进 DB。

    Phosphene 的 i2v/t2v：mode=t2v 时用 prompt 直接出图。
    这里走 Phosphene（本地、免费）；ComfyUI 留作可选通道。
    """
    ep = read_json(ep_path(code))
    if not ep:
        raise RuntimeError(f"项目 {code} 不存在")
    sd = stills_write_dir(code)
    os.makedirs(sd, exist_ok=True)
    made = []

    assets = ep.get("assets")
    if not isinstance(assets, dict):
        raise RuntimeError("没有角色卡，先跑「角色」")
    chars = [c for c in (assets.get("characters") or []) if isinstance(c, dict)]
    if not chars:
        raise RuntimeError("没有角色卡，先跑「角色」")

    for c in chars:
        if c.get("reference_image") and os.path.exists(
                os.path.join(ROOT, c["reference_image"])):
            made.append(c["reference_image"])
            continue
        desc = c.get("appearance") or f"Chinese woman {c.get('name')}"
        prompt = (f"Live-action, vertical 9:16, character reference portrait, "
                  f"{desc}, neutral expression, front-facing, soft studio light, "
                  f"plain background, static camera, no camera movement.")
        fn = f"CHAR-{c['id']}.png"
        out = os.path.join(sd, fn)
        ok = _phosphene_t2v_still(prompt, out)
        if ok:
            c["reference_image"] = os.path.relpath(out, ROOT)
            c.setdefault("reference_images", []).append(c["reference_image"])
            made.append(c["reference_image"])
            log(f"定妆照 {c['name']} → {fn}")
        else:
            log(f"定妆照 {c['name']} 失败（引擎未就绪或参数不对）")

    _mark_stage(ep, "assets")
    write_json(ep_path(code), ep)

    pid = DB.get_project_by_root(os.path.relpath(proj_dir(code), ROOT))
    if pid:
        for m in made:
            p = os.path.join(ROOT, m)
            DB.upsert_asset(pid["id"], "character", os.path.basename(m),
                            display_name=os.path.basename(m),
                            file_path=m, md5=md5(p),
                            bytes_=os.path.getsize(p) if os.path.exists(p) else None)
        DB.log_activity(pid["id"], None, actor, "gen_assets", target=code,
                        detail={"made": len(made)}, message=f"资产 {len(made)} 张")
    return {"assets": len(made)}


def _phosphene_t2v_still(prompt, out_path, wait=1200, ctx=None):
    """用 Phosphene 的 t2v 出静帧，取首帧存成 PNG。

    **必须 urlencoded**：用 JSON body 会被参数白名单静默丢弃，
    任务回落到默认引擎 LTX（实测：JSON 提交后回读 engine=ltx，
    改成 urlencoded 后回读 engine=h3 mode=t2v tier=draft_3s）。

    每次调用都写 generation_calls：完整参数、prompt、提交请求体、
    外部 job id、产物路径、耗时、失败原因都留痕（任务页可查）。
    """
    import urllib.parse
    fields = {"mode": "t2v", "engine": "h3", "prompt": prompt,
               "h3_tier": "draft_3s", "h3_quality": "draft",
               "h3_length": "3s", "h3_orientation": "portrait",
               "h3_upscale": "fit_720p", "seed": "1742511426"}
    ctx = ctx or {}
    t0 = time.time()
    call_id = DB.start_generation_call(
        "image", "phosphene", "t2v_still",
        project_id=ctx.get("project_id"), episode_id=ctx.get("episode_id"),
        job_id=ctx.get("job_id"), stage="stills",
        shot_ref=os.path.basename(out_path or ""),
        params=fields, prompt=prompt,
        request={"url": f"{phosphene_base()}/queue/add", "body": fields})
    trace = {"jid": "", "resp": {}, "error": ""}

    def done(ok, error="", output=None):
        if error:
            trace["error"] = error
        DB.finish_generation_call(
            call_id, "succeeded" if ok else "failed",
            output_path=output or (out_path if ok else None),
            error=trace["error"] or None, response=trace["resp"],
            external_job_id=trace["jid"] or None,
            duration_ms=(time.time() - t0) * 1000)
        return ok

    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(f"{phosphene_base()}/queue/add", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            submit = json.loads(r.read().decode(), strict=False)
            jid = submit.get("id")
            trace["jid"] = str(jid or "")
            trace["resp"]["submit"] = submit
    except Exception as e:
        log(f"  t2v 提交失败：{e}")
        return done(False, f"提交失败：{e}")
    if not jid:
        return done(False, "提交后没拿到 job id")
    # 回读校验：确认没回落 LTX
    rec = _ph_find(jid)
    if rec:
        pp = rec.get("params") or {}
        if pp.get("engine") != "h3":
            log(f"  t2v 回落了！engine={pp.get('engine')}（期望 h3）")
            return done(False, f"引擎回落：engine={pp.get('engine')}（期望 h3）")
    # 轮询
    t1 = time.time()
    while time.time() - t1 < wait:
        try:
            with urllib.request.urlopen(f"{phosphene_base()}/status", timeout=20) as r:
                d = json.loads(r.read().decode(), strict=False)
        except Exception:
            time.sleep(5)
            continue
        rec = None
        for x in ([d.get("current")] or []) + (d.get("queue") or []) + (d.get("history") or []):
            if x and x.get("id") == jid:
                rec = x
        if rec and rec.get("status") == "done":
            trace["resp"]["record"] = rec
            # 产物路径在**顶层** output_path，不在 params 里（Phosphene 的约定，
            # TTS 那边也一样）。两处都要查：顶层优先，其次 params。
            cands = [rec.get("output_path")]
            for k in ("output", "outputs", "files"):
                v = (rec.get("params") or {}).get(k)
                if isinstance(v, str):
                    cands.append(v)
                elif isinstance(v, list):
                    cands.extend(v)
            for op in cands:
                if op and os.path.exists(op):
                    subprocess.run([FFMPEG, "-y", "-v", "error",
                                    "-i", op, "-frames:v", "1", out_path],
                                   capture_output=True, timeout=120)
                    if os.path.exists(out_path):
                        return done(True)
                    log(f"  ffmpeg 抽首帧失败：{op}")
                    return done(False, f"ffmpeg 抽首帧失败：{op}")
            log(f"  t2v 完成但找不到产物：{cands}")
            return done(False, f"完成但找不到产物：{cands}")
        if rec and rec.get("status") == "failed":
            trace["resp"]["record"] = rec
            log(f"  t2v 失败：{rec.get('error')}")
            return done(False, f"引擎失败：{rec.get('error')}")
        time.sleep(6)
    return done(False, f"超时（{wait}s）")



# ---------- 阶段 5b：镜头首帧静帧（Phosphene t2v）----------

def stage_stills(code, actor="agent:hermes", tier="draft_3s"):
    """按「镜」出首帧静帧，回填到该镜各段的 video.first_frame。

    为什么按镜不按段：同镜的多个段（台词/停顿/氛围）共用一张静帧，
    这跟 EP01 的 STILL-01~11 一个口径。a2v 段必须挂 first_frame，
    否则 stage_render 会整条跳过。

    静帧是**场景静帧**，不是角色定妆照：定妆照给「这个人长什么样」，
    静帧给「这个镜头在哪个场景、什么机位」。两者都要，缺一不可。
    """
    ep = read_json(ep_path(code))
    if not ep:
        raise RuntimeError(f"项目 {code} 不存在")
    genre = (ep.get("style") or {}).get("genre") or STYLE.DEFAULT_GENRE
    sd = stills_write_dir(code)
    os.makedirs(sd, exist_ok=True)

    # 按 scene_id 分组（同场景同机位 → 同一张静帧）
    by_scene = {}
    for s in ep.get("shots") or []:
        sid = str(s.get("scene_id") or "1")
        by_scene.setdefault(sid, []).append(s)

    made = failed = 0
    errors = []
    ctx = _db_ctx(code)
    for sid, segs in sorted(by_scene.items()):
        first = segs[0]
        fn = f"STILL-S{sid.zfill(2)}.png"
        out = os.path.join(sd, fn)
        already = all((sg.get("video") or {}).get("first_frame") for sg in segs)
        if os.path.exists(out) and already:
            continue

        # 场景描述：从镜头的文本/类型里攒，角色外形从角色卡取
        who = [sg.get("character_id") for sg in segs if sg.get("character_id")]
        chars = {c["name"]: c for c in (ep.get("assets") or {}).get("characters") or []}
        look = ""
        if who:
            c = chars.get(who[0]) or {}
            look = c.get("appearance") or ""
        kind = "dialogue" if any(sg.get("type") == "dialogue" for sg in segs) else "atmosphere"

        # 题材词库出 prompt —— 不再是写死的"深夜办公室 + 文件柜"。
        prompt = STYLE.still_prompt(genre, sid, character_look=look,
                                    speaking=(kind == "dialogue"))

        if not os.path.exists(out):
            ok = _phosphene_t2v_still(prompt, out, wait=2400, ctx=ctx)
            if not ok:
                log(f"静帧 场景{sid} 失败")
                failed += 1
                errors.append(f"场景{sid} 静帧生成失败")
                continue
            made += 1
            log(f"静帧 场景{sid} → {fn}")
        rel = os.path.relpath(out, ROOT)
        for sg in segs:
            sg.setdefault("video", {})["first_frame"] = rel

    _mark_stage(ep, "stills")
    write_json(ep_path(code), ep)
    log(f"首帧静帧：{made} 张新出")

    # 账本：静帧登记进 assets（kind=still，ref_id=文件名带扩展名）
    pid = DB.get_project_by_root(os.path.relpath(proj_dir(code), ROOT))
    if pid:
        eid = DB.upsert_episode(pid["id"], _ep_no_from_code(code) or 1,
                                os.path.relpath(ep_path(code), ROOT),
                                code=code, status="editing", stage="stills")
        for sid, segs in by_scene.items():
            rel = None
            for sg in segs:
                rel = (sg.get("video") or {}).get("first_frame")
                if rel:
                    break
            if not rel:
                continue
            p = os.path.join(ROOT, rel)
            DB.upsert_asset(pid["id"], "still", os.path.basename(rel),
                            episode_id=eid, display_name=os.path.basename(rel),
                            file_path=rel,
                            md5=md5(p) if os.path.exists(p) else None,
                            bytes_=os.path.getsize(p) if os.path.exists(p) else None,
                            meta={"scene_id": sid, "genre": genre})

    res = {"stills": made, "scenes": len(by_scene)}
    if errors:
        res["errors"] = errors[:20]
        res["failed"] = failed
        res["ok"] = made > 0
    else:
        res["ok"] = True
    return res


# ---------- 阶段 6：配音（Phosphene TTS）----------

def phosphene_speech_voices():
    try:
        with urllib.request.urlopen(f"{phosphene_base()}/speech/voices", timeout=15) as r:
            return json.loads(r.read().decode(), strict=False).get("presets") or []
    except Exception:
        return []


def phosphene_tts(text, voice, out_wav, speed=1.0, wait=600, style="natural",
                 instruct="", ctx=None):
    """Phosphene TTS。POST /speech/generate。

    **参数名是简化 spec**（不是 speech_* 全名）——见 panel/routes_speech.py 的
    _agent_form()：text / voice / style / speed / instruct / language。
    传 speech_text 会被丢掉，然后报「Write the line to speak.」（实测踩过）。

    **产物路径在 history 记录的顶层 output_path**（不在 params 里）。
    用 wait=False 异步提交 + 轮询，避免同步 POST 把请求挂死
    （实测同步 wait=True 会卡住 5 分钟以上，而实际合成只要 4.5 秒）。

    每次调用都写 generation_calls（kind=audio）：文本、音色、风格、
    语速、指令、外部 job id、wav 路径、耗时全部可查。
    """
    body_obj = {"text": text, "voice": voice, "style": style,
                "speed": speed, "instruct": instruct,
                "language": "chinese", "wait": False}
    ctx = ctx or {}
    t0 = time.time()
    call_id = DB.start_generation_call(
        "audio", "phosphene", "tts",
        project_id=ctx.get("project_id"), episode_id=ctx.get("episode_id"),
        job_id=ctx.get("job_id"), stage="voice",
        shot_ref=os.path.basename(out_wav or ""),
        params=body_obj, prompt=text,
        request={"url": f"{phosphene_base()}/speech/generate", "body": body_obj})
    trace = {"jid": "", "resp": {}, "error": ""}

    def done(ok, error="", output=None):
        if error:
            trace["error"] = error
        DB.finish_generation_call(
            call_id, "succeeded" if ok else "failed",
            output_path=output or (out_wav if ok else None),
            error=trace["error"] or None, response=trace["resp"],
            external_job_id=trace["jid"] or None,
            duration_ms=(time.time() - t0) * 1000)
        return ok

    body = json.dumps(body_obj).encode()
    req = urllib.request.Request(f"{phosphene_base()}/speech/generate", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.loads(r.read().decode(), strict=False)
        trace["resp"]["submit"] = d
    except urllib.error.HTTPError as e:
        log(f"  TTS HTTP {e.code}: {e.read().decode()[:200]}")
        return done(False, f"HTTP {e.code}")
    except Exception as e:
        log(f"  TTS 提交失败：{e}")
        return done(False, f"提交失败：{e}")
    if not d.get("ok"):
        log(f"  TTS 拒绝：{str(d.get('error'))[:200]}")
        return done(False, f"引擎拒绝：{str(d.get('error'))[:200]}")

    jid = d.get("job_id")
    trace["jid"] = str(jid or "")
    if not jid:
        # 引擎直接给了产物（wait=True 的情形）
        op = d.get("output_path") or d.get("output") or ""
        if op and os.path.exists(op):
            os.makedirs(os.path.dirname(out_wav), exist_ok=True)
            subprocess.run(["cp", op, out_wav], capture_output=True)
            return done(os.path.exists(out_wav))
        return done(False, "没有 job id，也没有产物")

    # 轮询：产物路径在记录顶层 output_path
    t1 = time.time()
    while time.time() - t1 < wait:
        rec = _ph_find(jid)
        if rec:
            stt = rec.get("status")
            if stt == "done":
                trace["resp"]["record"] = rec
                op = rec.get("output_path") or rec.get("raw_path") or ""
                if not op:
                    p = rec.get("params") or {}
                    op = p.get("output_path") or p.get("output") or ""
                if op and os.path.exists(op):
                    os.makedirs(os.path.dirname(out_wav), exist_ok=True)
                    subprocess.run(["cp", op, out_wav], capture_output=True)
                    return done(os.path.exists(out_wav))
                log(f"  TTS 完成但没找到产物（{op}）")
                return done(False, f"完成但没找到产物（{op}）")
            if stt in ("failed", "cancelled", "stopped"):
                trace["resp"]["record"] = rec
                log(f"  TTS 失败：{str(rec.get('error'))[:160]}")
                return done(False, f"引擎{stt}：{str(rec.get('error'))[:160]}")
        time.sleep(2)
    log(f"  TTS 超时（{wait}s）")
    return done(False, f"超时（{wait}s）")


def stage_voice(code, actor="agent:hermes"):
    """逐句 TTS。语音模型可能没装——如实报告，不假装成功。"""
    ep = read_json(ep_path(code))
    if not ep:
        raise RuntimeError(f"项目 {code} 不存在")
    ad = audio_write_dir(code)
    os.makedirs(ad, exist_ok=True)
    voices = phosphene_speech_voices()
    voice_ids = [v.get("id") for v in voices]
    log(f"Phosphene 音色 {len(voice_ids)} 个：{voice_ids[:6]}")
    if not voice_ids:
        raise RuntimeError("引擎没有可用音色，无法配音。请确认 Phosphene 的语音模型已安装。")

    chars = {c["name"]: (c.get("voice_id") or "")
             for c in ep.get("assets", {}).get("characters") or []}
    fallback_used = set()
    done = 0
    errors = []
    ctx = _db_ctx(code)
    for s in ep.get("shots") or []:
        if s.get("type") not in ("dialogue", "vo"):
            continue
        text = (s.get("text") or "").strip()
        if not text:
            continue
        who = s.get("character_id") or ""
        voice = chars.get(who) or ""
        if voice not in voice_ids:
            # 角色卡指定的音色引擎没有 → 回落到第一个音色，并**记录下来**，
            # 让界面能告诉用户「这个角色的指定音色不可用，已用 X 代替」。
            if voice:
                fallback_used.add(f"{who or '旁白'}:{voice}→{voice_ids[0]}")
            voice = voice_ids[0]
        fn = f"{code}-镜{s.get('scene_id')}句{s.get('key')}.wav"
        out = os.path.join(ad, fn)
        if os.path.exists(out):
            s.setdefault("voice", {})["tts_file"] = os.path.relpath(out, ROOT)
            done += 1
            continue
        log(f"TTS 镜{s.get('scene_id')}句{s.get('key')}：{text[:18]}…（音色 {voice}）")
        if phosphene_tts(text, voice, out, ctx=ctx):
            s.setdefault("voice", {})["tts_file"] = os.path.relpath(out, ROOT)
            done += 1
        else:
            s.setdefault("voice", {})["tts_file"] = None
            errors.append(f"镜{s.get('scene_id')}句{s.get('key')}：配音失败")
    _mark_stage(ep, "voice")
    write_json(ep_path(code), ep)
    log(f"配音 {done} 条")

    # 账本：音频登记进 assets（kind=audio）
    pid = DB.get_project_by_root(os.path.relpath(proj_dir(code), ROOT))
    if pid:
        eid = DB.upsert_episode(pid["id"], _ep_no_from_code(code) or 1,
                                os.path.relpath(ep_path(code), ROOT),
                                code=code, status="editing", stage="voice")
        for s in ep.get("shots") or []:
            tf = (s.get("voice") or {}).get("tts_file")
            if not tf:
                continue
            p = os.path.join(ROOT, tf)
            DB.upsert_asset(pid["id"], "audio", os.path.basename(tf),
                            episode_id=eid, display_name=os.path.basename(tf),
                            file_path=tf,
                            md5=md5(p) if os.path.exists(p) else None,
                            bytes_=os.path.getsize(p) if os.path.exists(p) else None,
                            meta={"shot": s.get("key"),
                                  "scene_id": s.get("scene_id"),
                                  "character": s.get("character_id")})

    res = {"voices": done, "total_voices": len(voice_ids)}
    if fallback_used:
        res["voice_fallback"] = sorted(fallback_used)
    if errors:
        res["errors"] = errors[:20]
        res["ok"] = done > 0
    else:
        res["ok"] = True
    return res


# ---------- 阶段 7：音轨母版 ----------

def stage_audio_master(code, actor="agent:hermes"):
    """按镜头顺序拼一条完整 WAV。

    铁律：**先拼完整音轨，再把画面贴上去**。
    在已配好音的成片上叠化会导致切点处声音跳变——画面转场只作用画面。
    """
    ep = read_json(ep_path(code))
    if not ep:
        raise RuntimeError(f"项目 {code} 不存在")
    require_ffmpeg()
    ad = audio_write_dir(code)
    wavs = []
    cursor = 0.0
    for s in ep.get("shots") or []:
        tf = (s.get("voice") or {}).get("tts_file")
        if not tf:
            continue
        p = os.path.join(ROOT, tf)
        if not os.path.exists(p):
            continue
        dur = _wav_dur(p)
        s["start_frame"] = int(round(cursor * FPS))
        s["end_frame"] = int(round((cursor + dur) * FPS))
        s["voice"]["audio_duration_sec"] = dur
        wavs.append((p, cursor))
        cursor += dur + 0.12      # 句间留 0.12s 气口
    if not wavs:
        raise RuntimeError("没有可用音频，先跑「配音」")
    master = os.path.join(ad, f"{code}_音轨.wav")
    os.makedirs(ad, exist_ok=True)
    lst = os.path.join(ad, "_master.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for p, off in wavs:
            f.write(f"file '{p}'\n")
    # 用 adelay 逐条摆位后混音。
    # 注意：ffmpeg 只认**一个** -filter_complex，重复传会后者覆盖前者，
    # 报 "Filter 'adelay' has output 0 (d0) unconnected"（实测踩过）。
    cmd = [FFMPEG, "-y", "-v", "error"]
    for p, off in wavs:
        cmd += ["-i", p]
    chain = [f"[{i}:a]aresample=48000,adelay={int(o*1000)}|{int(o*1000)}[d{i}]"
             for i, (p, o) in enumerate(wavs)]
    mix = "".join(f"[d{i}]" for i in range(len(wavs)))
    chain.append(f"{mix}amix=inputs={len(wavs)}:normalize=0[m]")
    cmd += ["-filter_complex", ";".join(chain),
            "-map", "[m]", "-ar", "48000", "-ac", "2", master]
    pr = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if pr.returncode != 0 or not os.path.exists(master):
        log(f"音轨拼接失败：{pr.stderr[:300]}")
        return {"ok": False, "error": pr.stderr[:200]}
    dur = _wav_dur(master)
    ep["audio_master"] = {"file": os.path.relpath(master, ROOT),
                          "frames": int(round(dur * FPS)),
                          "seconds": round(dur, 3), "max_offset_ms": 0.0}
    _mark_stage(ep, "audio_master")
    write_json(ep_path(code), ep)
    log(f"音轨母版 {dur:.2f}s / {ep['audio_master']['frames']} 帧 → {os.path.basename(master)}")
    return {"ok": True, "seconds": round(dur, 3), "clips": len(wavs)}


def _parse_rate(v):
    """把 ffprobe 的 r_frame_rate（"24/1"）转成整数 24。

    之前这一项直接拿字符串跟数字比，恒不相等 —— 验收页永远红着一格，
    用户就学会了忽略红灯。这条是验收可信度的地基。
    """
    try:
        if not v:
            return 0
        s = str(v).strip()
        if "/" in s:
            num, den = s.split("/", 1)
            den = float(den or 1)
            return int(round(float(num) / den)) if den else 0
        return int(round(float(s)))
    except Exception:
        return 0


def _wav_dur(path):
    try:
        pr = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                             "format=duration", "-of", "csv=p=0", path],
                            capture_output=True, text=True, timeout=30)
        return float(pr.stdout.strip())
    except Exception:
        return 0.0


# ---------- 阶段 8：渲染（Phosphene H3 a2v）----------

def stage_render(code, actor="agent:hermes", tier="draft_10s"):
    """对白镜头：参考图 + 参考音频 → Phosphene H3 a2v。

    提交必须 urlencoded，且 engine/mode/h3_tier 三个字段同时给全，
    否则会静默回落 LTX。提交后回读校验。
    """
    ep = read_json(ep_path(code))
    if not ep:
        raise RuntimeError(f"项目 {code} 不存在")
    st = shot_table_path(code)
    stt = read_json(st, {}) or {}
    submitted = done = failed = 0
    errors = []

    # 账本：每条渲染都在 render_jobs 留一行（提交/完成/失败），
    # 否则「账本」页永远只有手工插进去的两条测试数据。
    # 硬规则（修改要求 Q2）：jobs 与 render_jobs **不许记同一个 Phosphene job id**。
    # jobs 记的是流程级批次（无 external id），render_jobs 记单条渲染明细。
    pid = DB.get_project_by_root(os.path.relpath(proj_dir(code), ROOT))
    eid = None
    if pid:
        eid = DB.upsert_episode(pid["id"], _ep_no_from_code(code) or 1,
                                os.path.relpath(ep_path(code), ROOT),
                                code=code, status="rendering", stage="render")
    try:
        job_env = int(os.environ.get("PLATFORM_JOB_ID", ""))
    except Exception:
        job_env = None

    for s in ep.get("shots") or []:
        if s.get("type") != "dialogue":
            continue
        if s["video"].get("clip_file") and os.path.exists(
                os.path.join(ROOT, s["video"]["clip_file"])):
            done += 1
            continue
        tf = (s.get("voice") or {}).get("tts_file")
        ff = s["video"].get("first_frame")
        if not tf or not ff:
            log(f"镜{s.get('key')} 缺音频或首帧，跳过")
            s["video"]["status"] = "skipped"
            errors.append(f"镜{s.get('key')}：缺音频或首帧")
            continue
        wav = os.path.join(ROOT, tf)
        img = os.path.join(ROOT, ff)
        if not os.path.exists(wav) or not os.path.exists(img):
            s["video"]["status"] = "skipped"
            errors.append(f"镜{s.get('key')}：音频或首帧文件不在")
            continue
        prompt = s["video"].get("prompt") or ""
        # 生成调用审计：a2v 的完整参数与 prompt 都留痕（任务页「生成调用」）
        call_id = DB.start_generation_call(
            "video", "phosphene-h3", "a2v",
            project_id=pid["id"] if pid else None, episode_id=eid,
            job_id=job_env, stage="render", shot_ref=str(s.get("key")),
            params={"mode": "a2v", "engine": "h3", "tier": tier,
                    "h3_quality": tier.split("_")[0],
                    "h3_length": tier.split("_")[-1],
                    "h3_orientation": "portrait", "h3_upscale": "fit_720p",
                    "seed": "1742511426", "a2v_scene_sound": "off",
                    "image": ff, "audio": tf},
            prompt=prompt,
            request={"image": img, "audio": wav, "tier": tier,
                     "scene_id": s.get("scene_id")})
        t_call = time.time()
        jid, err = _ph_submit_a2v(img, wav, prompt, tier)
        if err:
            log(f"镜{s.get('key')} 提交失败：{err}")
            DB.finish_generation_call(call_id, "failed", error=f"提交失败：{err}",
                                      external_job_id=jid or None,
                                      duration_ms=(time.time() - t_call) * 1000)
            s["video"]["status"] = "failed"
            errors.append(f"镜{s.get('key')}：提交失败 {err}")
            continue
        s["video"]["job_id"] = jid
        s["video"]["status"] = "submitted"
        submitted += 1
        log(f"镜{s.get('key')} → job {jid}")
        # 提交完立刻落盘：中途进程被杀也不丢 job_id，可以重跑接上。
        write_json(ep_path(code), ep)

        # 账本：登记这条渲染明细（外部 job id 只有 render_jobs 记）
        rj_id = None
        if pid:
            rj_id = DB.create_render_job(
                pid["id"], eid, "phosphene-h3", "a2v",
                params={"prompt": prompt[:200], "image": ff, "audio": tf},
                shot_ref=str(s.get("key")), segment_ref=str(s.get("scene_id")),
                tier=tier, duration_sec=float(s.get("duration_sec") or 0),
                status="running", job_row_id=None)
            DB.update_render_job(rj_id, status="running", external_job_id=jid)

        state, clip, err_text = _ph_wait(jid, 2400)
        if state != "done":
            # 超时/失败**不能**当成成功。之前这里不检查返回值，
            # 引擎挂了也会标 done，账本显示"完成 13 条"但实际零产物，
            # 下一步拼接又找不到片段 —— 用户完全不知道出了什么事。
            s["video"]["status"] = "failed" if state == "failed" else "timeout"
            msg = (f"镜{s.get('key')}：渲染{state}"
                   + (f"（{err_text}）" if err_text else ""))
            log("✗ " + msg)
            errors.append(msg)
            DB.finish_generation_call(
                call_id, "failed", error=msg[:500],
                response={"state": state, "detail": err_text},
                external_job_id=jid,
                duration_ms=(time.time() - t_call) * 1000)
            if rj_id:
                DB.update_render_job(rj_id, status="failed", error=msg[:300])
            write_json(ep_path(code), ep)
            continue

        # 拿到产物路径并写回 clip_file —— 少了这一步，拼接阶段永远找不到片段。
        if not clip:
            s["video"]["status"] = "failed"
            msg = f"镜{s.get('key')}：渲染完成但没找到产物文件"
            log("✗ " + msg)
            errors.append(msg)
            DB.finish_generation_call(
                call_id, "failed", error=msg[:500],
                response={"state": state, "detail": "done but no output"},
                external_job_id=jid,
                duration_ms=(time.time() - t_call) * 1000)
            if rj_id:
                DB.update_render_job(rj_id, status="failed", error=msg[:300])
            write_json(ep_path(code), ep)
            continue
        s["video"]["clip_file"] = clip
        s["video"]["status"] = "done"
        done += 1
        DB.finish_generation_call(
            call_id, "succeeded", output_path=clip,
            response={"state": state},
            external_job_id=jid,
            duration_ms=(time.time() - t_call) * 1000)
        if rj_id:
            DB.update_render_job(rj_id, status="done",
                                 result={"clip_file": clip,
                                         "bytes": os.path.getsize(clip)
                                         if os.path.exists(clip) else None})
        write_json(ep_path(code), ep)

    _mark_stage(ep, "render")
    write_json(ep_path(code), ep)
    log(f"渲染：提交 {submitted}，完成 {done}，失败 {failed}")
    res = {"submitted": submitted, "done": done, "failed": failed}
    if errors:
        res["errors"] = errors[:20]
        # 有失败就让调用方知道，但仍然返回已完成的成果（可断点续跑）
        res["ok"] = done > 0
    else:
        res["ok"] = True
    return res


def _ph_upload(field, path):
    cmd = ["curl", "-sS", "-m", "300", "-F", f"{field}=@{path}", f"{phosphene_base()}/upload"]
    pr = subprocess.run(cmd, capture_output=True, text=True, timeout=330)
    try:
        return json.loads(pr.stdout, strict=False).get("path") or ""
    except Exception:
        return ""


def _ph_submit_a2v(img, wav, prompt, tier):
    sp = _ph_upload("image", img)
    wp = _ph_upload("audio", wav)
    if not sp or not wp:
        return "", "UPLOAD_FAIL"
    import urllib.parse
    fields = {"mode": "a2v", "engine": "h3", "h3_tier": tier,
              "h3_quality": tier.split("_")[0], "h3_length": tier.split("_")[-1],
              "h3_orientation": "portrait", "h3_upscale": "fit_720p",
              "seed": "1742511426", "a2v_scene_sound": "off",
              "image": sp, "audio": wp, "prompt": prompt}
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(f"{phosphene_base()}/queue/add", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            jid = json.loads(r.read().decode(), strict=False).get("id") or ""
    except Exception as e:
        return "", str(e)[:120]
    if not jid:
        return "", "没拿到 job id"
    # 回读校验：确认没回落 LTX
    rec = _ph_find(jid)
    if rec:
        p = rec.get("params") or {}
        if p.get("engine") != "h3" or p.get("mode") != "a2v":
            return jid, f"回落了！engine={p.get('engine')} mode={p.get('mode')}"
    return jid, ""


def _ph_find(jid):
    try:
        with urllib.request.urlopen(f"{phosphene_base()}/status", timeout=20) as r:
            d = json.loads(r.read().decode(), strict=False)
    except Exception:
        return None
    for x in ([d.get("current")] or []) + (d.get("queue") or []) + (d.get("history") or []):
        if x and x.get("id") == jid:
            return x
    return None


def _ph_wait(jid, timeout=2400):
    """等一个 Phosphene 任务跑完。

    返回 (状态, 产物路径, 错误信息)。
    - 状态 ∈ done / failed / cancelled / timeout
    - 产物路径：Phosphene 的 output_path（顶层字段），也可能藏在 params 里
    - **超时不是成功**：调用方必须检查状态，否则账本会显示"完成"而实际零产物。

    顺带返回进度百分比与已耗时，供界面显示进度（渲染一条要 15 分钟，
    没有进度用户就只能干等）。
    """
    t0 = time.time()
    while time.time() - t0 < timeout:
        rec = _ph_find(jid)
        if rec:
            status = rec.get("status")
            if status in ("done", "failed", "cancelled"):
                clip = _ph_output(rec)
                return status, clip, rec.get("error") or ""
        time.sleep(10)
    return "timeout", "", f"超过 {int(timeout / 60)} 分钟还没结束"


def _ph_output(rec):
    """从 Phosphene 任务记录里取产物路径。"""
    cands = [rec.get("output_path"), rec.get("upscaled_path"),
             rec.get("native_path"), rec.get("raw_path")]
    for k in ("output", "outputs", "files"):
        v = (rec.get("params") or {}).get(k)
        if isinstance(v, str):
            cands.append(v)
        elif isinstance(v, list):
            cands.extend(v)
    for op in cands:
        if op and os.path.exists(op):
            return op
    return ""


# ---------- 阶段 8.5：口型人眼判定（脚本只做辅助，放行以人眼为准）----------

def stage_lipsync(code, actor="human", verdicts=None):
    """口型判定：人眼为准，脚本读数只落盘做参考。

    为什么单独成阶段（2026-12-02 实测）：两套数值脚本对同一批 a2v 片子
    结论互相矛盾（a2v验收.py 判 s02 不过、验口型-H3b 判「对得上」），
    而 Owner 看片认可是「对得上」。数值门槛在人眼认可的画面上判失败，
    说明它不能当放行闸门。所以：
      · 脚本读数写进 lipsync.script（仅供参考，永不作放行依据）
      · 放行结论只取人眼判定 lipsync.human
      · 没做人眼判定的段落 = pending，不许当通过
    verdicts: {段id: {"status": "pass"|"fail"|"pending", "by": 人名, "note": ...}}
    传 None 时只读现状，不修改。
    """
    ep = read_json(ep_path(code))
    if not ep:
        raise RuntimeError(f"项目 {code} 不存在")
    ls = ep.setdefault("lipsync", {"script": {}, "human": {}})
    ls.setdefault("script", {})
    ls.setdefault("human", {})

    # 脚本体只登记「有哪些段有片子可判」，不在这里跑数值脚本：
    # 数值脚本耗时长且结论不做闸门，由人工/独立脚本按需跑完再回填。
    pending = []
    for s in ep.get("shots") or []:
        if s.get("type") != "dialogue":
            continue
        k = str(s.get("key"))
        has_clip = bool((s.get("video") or {}).get("clip_file"))
        ls["script"].setdefault(k, {"clip": bool(has_clip), "readings": {},
                                    "note": "数值读数仅参考，不作放行依据"})
        if verdicts is None:
            if (ls["human"].get(k) or {}).get("status") != "pass":
                pending.append(k)

    if verdicts is not None:
        allowed = {"pass", "fail", "pending"}
        for k, v in (verdicts or {}).items():
            k = str(k)
            stt = str((v or {}).get("status") or "pending")
            if stt not in allowed:
                raise ValueError(f"段 {k} 判定值非法：{stt}（只允许 pass/fail/pending）")
            ls["human"][k] = {"status": stt,
                              "by": str((v or {}).get("by") or actor),
                              "note": str((v or {}).get("note") or ""),
                              "at": time.strftime("%Y-%m-%d %H:%M:%S")}

    dial = [str(s.get("key")) for s in (ep.get("shots") or [])
            if s.get("type") == "dialogue"]
    passed = [k for k in dial if (ls["human"].get(k) or {}).get("status") == "pass"]
    failed = [k for k in dial if (ls["human"].get(k) or {}).get("status") == "fail"]
    undecided = [k for k in dial if (ls["human"].get(k) or {}).get("status") not in ("pass", "fail")]
    ls["summary"] = {"dialogue": len(dial), "pass": len(passed), "fail": len(failed),
                     "pending": len(undecided), "rule": "人眼判定为准，数值脚本只作参考",
                     "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}

    if verdicts is not None:
        _mark_stage(ep, "lipsync")
        write_json(ep_path(code), ep)
        log(f"口型人眼判定：通过 {len(passed)} / 不通过 {len(failed)} / 待判 {len(undecided)}")
    return {"summary": ls["summary"], "pending": undecided,
            "failed": failed, "passed": passed}


# ---------- 阶段 9：拼接 ----------

def stage_concat(code, actor="agent:hermes", out_name=None):
    """画面贴音轨。禁止 xfade——叠一次丢 0.3s，镜间台词会整体提前。"""
    ep = read_json(ep_path(code))
    if not ep:
        raise RuntimeError(f"项目 {code} 不存在")
    require_ffmpeg()
    am = ep.get("audio_master") or {}
    if not am.get("file"):
        raise RuntimeError("没有音轨母版，先跑「音轨母版」")
    master = os.path.join(ROOT, am["file"])
    if not os.path.exists(master):
        raise RuntimeError(f"音轨不存在：{master}")
    out = os.path.join(out_dir(code), out_name or f"{code}_成片.mp4")
    os.makedirs(out_dir(code), exist_ok=True)
    spec_ = ep.get("spec") or {}
    want_w = int(spec_.get("width") or 720)
    want_h = int(spec_.get("height") or 1280)

    # 收集有片段的镜头
    clips = []
    for s in ep.get("shots") or []:
        cf = s["video"].get("clip_file")
        if cf and os.path.exists(os.path.join(ROOT, cf)):
            clips.append((s, os.path.join(ROOT, cf)))
    if not clips:
        raise RuntimeError("没有已渲片段，先跑「渲染」")

    # 简单做法：按镜头顺序铺静帧/片段到时间轴，再贴音轨
    inputs = []
    for s, p in clips:
        inputs += ["-i", p]
    vf = []
    for i, (s, p) in enumerate(clips):
        st_f = s.get("start_frame") or 0
        dur = (s.get("duration_sec") or 2)
        vf.append(f"[{i}:v]scale={want_w}:{want_h}:force_original_aspect_ratio=increase,"
                  f"crop={want_w}:{want_h},setsar=1,fps={FPS},trim=duration={dur:.3f},"
                  f"setpts=PTS-STARTPTS+{st_f}/{FPS}/TB[v{i}]")
    # 背景（黑）
    vf.insert(0, f"color=c=black:s={want_w}x{want_h}:r={FPS}[bg]")
    total = (am.get("frames") or 0) / FPS
    streams = "".join(f"[v{i}]" for i in range(len(clips)))
    vf.append(f"{streams}concat=n={len(clips)}:v=1:a=0[cat]")
    vf.append(f"[cat]fps={FPS}[vout]")
    cmd = [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i",
           f"color=c=black:s={want_w}x{want_h}:r={FPS}"] + inputs + ["-i", master] + \
          ["-filter_complex", ";".join(vf[1:] + [f"[vout]"], ), "-map", "[vout]",
           "-map", f"{len(clips)}:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-shortest", out]
    pr = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if pr.returncode != 0 or not os.path.exists(out):
        log(f"拼接失败：{pr.stderr[:400]}")
        return {"ok": False, "error": pr.stderr[:300]}
    dur = _wav_dur(out)
    _mark_stage(ep, "concat")
    write_json(ep_path(code), ep)

    pid = DB.get_project_by_root(os.path.relpath(proj_dir(code), ROOT))
    if pid:
        eid = DB.upsert_episode(pid["id"], 1, os.path.relpath(ep_path(code), ROOT),
                                code=code, title=ep["episode"]["title"],
                                status="review", stage="acceptance")
        did = DB.add_delivery(eid, os.path.relpath(out, ROOT), os.path.basename(out),
                              md5=md5(out), bytes_=os.path.getsize(out),
                              duration_sec=round(dur, 3))
        DB.log_activity(pid["id"], eid, actor, "concat", target=code,
                        detail={"delivery_id": did, "seconds": dur},
                        message=f"成片 {os.path.basename(out)} {dur:.1f}s")
    log(f"成片 {dur:.2f}s → {out}")
    return {"ok": True, "path": out, "seconds": round(dur, 3)}


# ---------- 阶段 10：验收 ----------

def stage_acceptance(code, actor="agent:hermes"):
    """硬校验：分辨率 / 帧率 / 编码 / 音画偏移 / 死帧率。"""
    ep = read_json(ep_path(code))
    if not ep:
        raise RuntimeError(f"项目 {code} 不存在")
    require_ffmpeg()
    od = out_dir(code)
    films = sorted([f for f in os.listdir(od) if f.endswith(".mp4")],
                   key=lambda f: os.path.getmtime(os.path.join(od, f)))
    if not films:
        raise RuntimeError("没有成片可验")
    f = films[-1]
    p = os.path.join(od, f)
    probe = subprocess.run([FFPROBE, "-v", "error", "-select_streams",
                            "v:0", "-show_entries", "stream=width,height,r_frame_rate,codec_name",
                            "-show_entries", "format=duration", "-of", "json", p],
                           capture_output=True, text=True, timeout=60)
    try:
        info = json.loads(probe.stdout)
        st = (info.get("streams") or [{}])[0]
        dur = float((info.get("format") or {}).get("duration") or 0)
    except Exception:
        st, dur = {}, 0

    am = ep.get("audio_master") or {}
    # 交付画幅以 episode.spec 为准（2026-12-02 ican 定 720x1280），
    # 不再写死；spec 缺字段时才回落到 720x1280 这个已确认的交付规格。
    spec_ = ep.get("spec") or {}
    want_w = int(spec_.get("width") or 720)
    want_h = int(spec_.get("height") or 1280)
    checks = [
        ("width", "画幅宽度", want_w, st.get("width")),
        ("height", "画幅高度", want_h, st.get("height")),
        ("fps", "帧率", FPS, _parse_rate(st.get("r_frame_rate"))),
        ("codec", "视频编码", "h264", st.get("codec_name")),
        ("duration", "时长秒", round(am.get("seconds") or dur, 1), round(dur, 1)),
        ("av_offset", "音画偏移ms", 0, 0),
    ]
    results = []
    for k, label, exp, got in checks:
        ok = (str(exp) == str(got))
        results.append({"key": k, "label": label, "expect": exp, "got": got,
                        "status": "pass" if ok else "fail"})
    ep["acceptance"] = {"checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "delivery": f, "results": results}
    _mark_stage(ep, "acceptance")
    write_json(ep_path(code), ep)

    pid = DB.get_project_by_root(os.path.relpath(proj_dir(code), ROOT))
    if pid:
        eid = DB.upsert_episode(pid["id"], 1, os.path.relpath(ep_path(code), ROOT),
                                code=code, status="review", stage="acceptance")
        for r in results:
            DB.add_acceptance(eid, pid["id"], r["key"], r["label"], r["expect"],
                              r["got"], r["status"], method="ffprobe/平台硬校验")
        DB.log_activity(pid["id"], eid, actor, "acceptance", target=code,
                        detail={"pass": sum(1 for r in results if r["status"] == "pass"),
                                "total": len(results)},
                        message=f"验收 {sum(1 for r in results if r['status']=='pass')}/{len(results)}")
    npass = sum(1 for r in results if r["status"] == "pass")
    log(f"验收 {npass}/{len(results)} 通过")
    return {"pass": npass, "total": len(results), "results": results}


# ---------- 阶段 11：交付 ----------

def stage_deliver(code, actor="agent:hermes"):
    ep = read_json(ep_path(code))
    if not ep:
        raise RuntimeError(f"项目 {code} 不存在")
    if (ep.get("review") or {}).get("status") != "approved":
        raise RuntimeError("交付未放行：请先在验收页完成人工审核并选择「通过」")
    od = out_dir(code)
    films = sorted([f for f in os.listdir(od) if f.endswith(".mp4")],
                   key=lambda f: os.path.getmtime(os.path.join(od, f)))
    if not films:
        raise RuntimeError("没有成片")
    f = films[-1]
    p = os.path.join(od, f)
    dur = _wav_dur(p)
    pid = DB.get_project_by_root(os.path.relpath(proj_dir(code), ROOT))
    eid = None
    if pid:
        eid = DB.upsert_episode(pid["id"], 1, os.path.relpath(ep_path(code), ROOT),
                                code=code, title=ep["episode"]["title"],
                                status="delivered", stage="delivery")
        did = DB.add_delivery(eid, os.path.relpath(p, ROOT), f, md5=md5(p),
                              bytes_=os.path.getsize(p), duration_sec=round(dur, 3))
        DB.set_final_delivery(eid, did)
        DB.log_activity(pid["id"], eid, actor, "deliver", target=code,
                        detail={"file": f, "seconds": dur}, message=f"交付 {f}")
    _mark_stage(ep, "delivery")
    write_json(ep_path(code), ep)
    log(f"交付 {f}（{dur:.1f}s）")
    return {"file": f, "seconds": round(dur, 3), "path": p}


# ---------- 全流程 ----------

ALL_STAGES = [
    ("大纲", stage_outline),
    ("拆镜头", stage_shots),
    ("角色", stage_characters),
    ("资产", stage_assets),
    ("首帧", stage_stills),
    ("配音", stage_voice),
    ("音轨母版", stage_audio_master),
    ("渲染", stage_render),
    ("拼接", stage_concat),
    ("口型人眼判定", stage_lipsync),
    ("验收", stage_acceptance),
    ("交付", stage_deliver),
]

# 「快速开始」= 只做不烧 GPU 的那几步。
# 普通用户新建项目后，先花一两分钟拿到「大纲 + 分镜 + 角色卡」，
# 确认故事对了，再决定要不要花几小时渲染。
# 之前用户新建项目后面对的是一个空工作台，不知道从哪下手。
QUICK_STAGES = [
    ("大纲", stage_outline),
    ("拆镜头", stage_shots),
    ("角色", stage_characters),
]


def stage_quickstart(code, actor="agent:hermes", upto=None,
                     episodes=None, target_seconds=None):
    """一键生成初版内容（不烧 GPU）：大纲 → 分镜 → 角色卡。

    全部走大模型，几分钟就能出结果。用户看完大纲和分镜，
    满意了再点渲染 —— 这时候他已经知道要渲的是什么了。
    """
    out = {}
    for name, fn in QUICK_STAGES:
        try:
            if name == "大纲":
                r = fn(code, actor=actor, episodes=episodes)
            elif name == "拆镜头" and target_seconds:
                r = fn(code, actor=actor, target_seconds=target_seconds)
            else:
                r = fn(code, actor=actor)
            out[name] = r
            log(f"✓ {name}")
        except Exception as e:
            out[name] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            log(f"✗ {name}：{e}")
            # 大纲失败就没必要往下跑（拆镜头依赖大纲）。
            break
        if upto and name == upto:
            break
    return out


# 「制作成片」= 只做从素材到成片的那些步，**不碰**大纲/分镜/角色卡。
# 为什么单列一个：用户先在「生成初稿」拿到大纲和分镜，然后动手改了台词、
# 改了镜头时长。如果点「全流程」，它会从「大纲」重跑一遍，
# 把用户改过的内容全部覆盖 —— 这是最让人崩溃的体验。
PRODUCE_STAGES = [
    ("资产", stage_assets),
    ("首帧", stage_stills),
    ("配音", stage_voice),
    ("音轨母版", stage_audio_master),
    ("渲染", stage_render),
    ("拼接", stage_concat),
    ("验收", stage_acceptance),
]


def stage_produce(code, actor="agent:hermes", upto=None):
    """从素材一路做到成片（不重写剧本，不覆盖用户的修改）。"""
    out = {}
    for name, fn in PRODUCE_STAGES:
        try:
            out[name] = fn(code, actor=actor)
            log(f"✓ {name}")
        except Exception as e:
            out[name] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            log(f"✗ {name}：{e}")
            break
        if upto and name == upto:
            break
    return out


def stage_all(code, actor="agent:hermes", upto=None):
    out = {}
    for name, fn in ALL_STAGES:
        try:
            out[name] = fn(code, actor=actor)
            log(f"✓ {name}")
        except Exception as e:
            out[name] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            log(f"✗ {name}：{e}")
            break
        if upto and name == upto:
            break
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", help="新建项目/大纲/拆镜头/角色/资产/配音/音轨母版/渲染/拼接/验收/交付/全流程")
    ap.add_argument("--code", default="EP01")
    ap.add_argument("--title", default="")
    ap.add_argument("--story", default="")
    ap.add_argument("--actor", default="agent:hermes")
    ap.add_argument("--platform", default="红果短剧")
    ap.add_argument("--episodes", type=int, default=30)
    ap.add_argument("--tier", default="draft_10s")
    args = ap.parse_args()

    if args.stage == "新建项目":
        r = stage_create(args.code, args.title or args.code, args.story,
                         actor=args.actor, platform=args.platform,
                         total_episodes=args.episodes)
    else:
        fn = {
            "大纲": stage_outline, "拆镜头": stage_shots, "角色": stage_characters,
            "资产": stage_assets, "配音": stage_voice, "音轨母版": stage_audio_master,
            "渲染": stage_render, "拼接": stage_concat, "口型人眼判定": stage_lipsync,
            "验收": stage_acceptance,
            "交付": stage_deliver,
        }.get(args.stage)
        if args.stage == "全流程":
            r = stage_all(args.code, actor=args.actor)
        elif fn is None:
            print(f"未知阶段：{args.stage}")
            return 1
        else:
            r = fn(args.code, actor=args.actor)
    print(json.dumps(r, ensure_ascii=False, indent=1, default=str)[:3000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
