#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""短剧制作平台 · 主服务（照 07-参考/软件截图 三张图实现）

界面结构参考（ican 提供）：
  ref3 剧本页：要素卡 v0.72 / 一级导航 剧本·分镜·出图·段落·角色·美术·发布
                二级导航 大纲·角色·美术·分集 / 写作模型 / 时长版本
                「生成这集台词」按钮 / 集-幕结构（S01 旁白·动作·台词）
  ref2 分镜页：进度 画面 V0.00 + 音频 V0.00 + 配音 V0.00 + 镜头 T0
                T1–T5 参数行 / 「生成流水线」按钮 / 镜头图网格
  ref1 ComfyUI 节点工作流（生成引擎侧）

后端连两个引擎（平台/引擎/引擎适配.py）：
  · Phosphene  → H3 渲染（音+视频），本机 MLX，自带 TTS
  · ComfyUI    → 平台层编排 + API 节点走云，不下本地 H3 权重

零依赖：只用标准库。
启动：
  python3 平台/服务端.py                 # http://127.0.0.1:8950
  python3 平台/服务端.py --port 8950
"""
import argparse
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# ---- 所有路径与端口统一从 配置.py 收口，代码里不再出现集名/路径字面量 ----
sys.path.insert(0, str(Path(__file__).resolve().parent))
import importlib.util
_spec = importlib.util.spec_from_file_location("platform_cfg", Path(__file__).resolve().parent / "配置.py")
CFG = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CFG)

ROOT = CFG.ROOT
PLATFORM = CFG.PLATFORM
EP_DIR = CFG.EP_DIR
ENGINE_DIR = CFG.ENGINE_DIR
WEB = CFG.WEB_DIR
PY = CFG.PY
EP_NAME = CFG.EP_NAME
FPS = CFG.FPS

# ---------------- 项目 / 剧集（两级） ----------------
# 项目 = 项目/<项目名>/ 目录；剧集 = 该项目 01-剧本/<集名>.episode.json
# 兼容旧的扁平布局：平台/01-剧本/EP01.episode.json → 视作项目 EP01 的唯一一集
PROJECTS_DIR = ROOT / "项目"
CURRENT = {"project": None, "episode": None}


def project_dir(name=None):
    return PROJECTS_DIR / (name or CURRENT["project"] or "")


# ---------------- 软删除 ----------------
# 删除只写一个标记文件，**不动剧集内容**（episode.json / 分镜 / 音频 / 成片
# 全部原地保留）。列表按标记过滤，恢复就是删掉标记 —— 这是唯一事实源在
# 文件系统时的做法：MySQL 挂了也不影响删除与恢复，且不会丢素材。
DEL_MARK = ".deleted.json"        # 剧集标记，与 episode.json 同目录
PROJ_DEL_MARK = ".project-deleted.json"   # 项目标记，放在项目目录下


def project_is_deleted(proj):
    return bool(proj) and (PROJECTS_DIR / proj / PROJ_DEL_MARK).exists()


def _ep_deleted(ep_json):
    """episode.json 路径 → 同目录下的删除标记是否存在。"""
    return ep_json.with_name(
        ep_json.name.replace(".episode.json", DEL_MARK)).exists()


def _write_mark(path, info):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _mark_ts(path):
    try:
        return (load_json(path, {}) or {}).get("deleted_at") or ""
    except Exception:
        return ""


def _ep_title(ep):
    return ((ep or {}).get("episode") or {}).get("title") or ""


def _ep_row(code, ep, layout):
    """一集的摘要行（列表/卡片用）。"""
    shots = (ep or {}).get("shots") or []
    frames = sum(int(s.get("duration_sec") or 0) * 24 for s in shots)
    rendered = sum(1 for s in shots
                   if ((s.get("video") or {}).get("clip_file")))
    ee = (ep or {}).get("episode") or {}
    return {"code": code, "title": _ep_title(ep),
            "series_title": ee.get("series_title") or "",
            "ep_no": ee.get("ep_no"), "layout": layout,
            "hook_3s": ee.get("hook_3s") or "",
            "cliffhanger": ee.get("cliffhanger") or "",
            "insert_after": ee.get("insert_after") or "",
            "synopsis": ee.get("synopsis")
                        or ((ep or {}).get("outline") or {}).get("synopsis") or "",
            "shots": len(shots), "seconds": round(frames / 24.0, 2),
            "rendered": rendered,
            "stage": ((ep or {}).get("pipeline") or {}).get("stages_done") or []}


def list_episodes(proj=None, include_deleted=False):
    """某项目下的所有剧集。默认过滤掉已软删除的集。

    两套布局都要认：
      新：项目/<项目>/<集号>/01-剧本/<集号>.episode.json
      旧：项目/<集号>/01-剧本/<集号>.episode.json
    """
    proj = proj or CURRENT["project"]
    eps = []
    base = project_dir(proj)
    if base.exists():
        for sd in sorted(base.iterdir()):
            if not sd.is_dir():
                continue
            f = sd / "01-剧本" / f"{sd.name}.episode.json"
            if not f.exists():
                continue
            dead = _ep_deleted(f)
            if dead and not include_deleted:
                continue
            row = _ep_row(sd.name, load_json(f, {}), "project")
            row["deleted"] = dead
            eps.append(row)
        if not eps:
            for f in sorted((base / "01-剧本").glob("*.episode.json")):
                dead = _ep_deleted(f)
                if dead and not include_deleted:
                    continue
                row = _ep_row(f.name.replace(".episode.json", ""),
                              load_json(f, {}), "project")
                row["deleted"] = dead
                eps.append(row)
    if not eps and EP_DIR.exists():
        for f in sorted(EP_DIR.glob("*.episode.json")):
            dead = _ep_deleted(f)
            if dead and not include_deleted:
                continue
            row = _ep_row(f.name.replace(".episode.json", ""), load_json(f, {}), "flat")
            row["deleted"] = dead
            eps.append(row)
    return eps


def _project_of(ep, fallback):
    """一集属于哪个项目。

    优先读 episode.json 的 episode.project（迁移后写入）；没有就退回
    旧布局的「目录名即集名」推断。
    """
    e = (ep or {}).get("episode") or {}
    return e.get("project") or fallback


def list_projects(include_deleted=False):
    """所有项目（含各自的剧集）。

    遍历两套布局：
      新：项目/<项目代号>/<集号>/01-剧本/<集号>.episode.json
      旧：项目/<集号>/01-剧本/<集号>.episode.json 与 平台/01-剧本/*.episode.json
    同一项目下的集按 episode.project 归组 —— **不能把目录名当项目名**，
    否则一部剧的 N 集会被显示成 N 个项目。

    软删除：项目目录里有 .project-deleted.json 的整组隐藏；
    集目录里有 <集号>.deleted.json 的那一集隐藏。
    include_deleted=True 时不隐藏，并给每项标 deleted=True（回收站用）。
    """
    groups = {}

    def add(proj, row, deleted=False):
        g = groups.setdefault(proj, {"project": proj, "title": proj,
                                     "episodes": [], "episode_count": 0,
                                     "deleted": False})
        row["deleted"] = bool(row.get("deleted"))
        g["deleted"] = g["deleted"] or deleted
        g["episodes"].append(row)

    if PROJECTS_DIR.exists():
        for d in sorted(PROJECTS_DIR.iterdir()):
            if not d.is_dir():
                continue
            proj_dead = (d / PROJ_DEL_MARK).exists()
            # 新布局：d 下面是集目录
            sub_eps = []
            for sd in sorted(d.iterdir()):
                if not sd.is_dir():
                    continue
                f = sd / "01-剧本" / f"{sd.name}.episode.json"
                if f.exists():
                    sub_eps.append((sd.name, load_json(f, {}), _ep_deleted(f)))
            if sub_eps:
                for code, ep, dead in sub_eps:
                    row = _ep_row(code, ep, "project")
                    row["deleted"] = dead
                    add(_project_of(ep, d.name), row, proj_dead)
                continue
            # 旧布局：d 本身是一集
            f = d / "01-剧本" / f"{d.name}.episode.json"
            if f.exists():
                ep = load_json(f, {})
                row = _ep_row(d.name, ep, "project")
                row["deleted"] = _ep_deleted(f)
                add(_project_of(ep, d.name), row, proj_dead)
    if EP_DIR.exists():
        for f in sorted(EP_DIR.glob("*.episode.json")):
            code = f.name.replace(".episode.json", "")
            ep = load_json(f, {})
            row = _ep_row(code, ep, "flat")
            row["deleted"] = _ep_deleted(f)
            add(_project_of(ep, code), row)

    # 项目名以 DB 的 projects.title 为准（那是剧名，不是某一集的标题）
    db_titles = {}
    try:
        for row in DB.list_projects():
            # 视图 v_project_overview 的列名是 project_name/project_title
            nm = row.get("project_name") or row.get("name")
            ti = row.get("project_title") or row.get("title")
            if nm:
                db_titles[nm] = ti
    except Exception:
        pass

    out = []
    for proj, g in groups.items():
        g["episodes"].sort(key=lambda r: _ep_sort_key(r["code"]))
        live = [e for e in g["episodes"] if not e.get("deleted")]
        if not include_deleted:
            # 整项目软删除或整组集都软删除 → 不显示（也不进左侧树）
            if g["deleted"] or not live:
                continue
            g["episodes"] = live
        g["episode_count"] = len(g["episodes"])
        # 剧名优先：集里的 series_title → 库里项目标题 → 第一集标题 → 代号。
        # 不能只用第一集标题——第一集叫「第一集」，显示出来像没起名。
        g["title"] = (g["episodes"][0].get("series_title")
                      or db_titles.get(proj)
                      or g["episodes"][0]["title"] or proj)
        out.append(g)
    out.sort(key=lambda g: g["project"])
    return out


def project_page(proj=None):
    """项目级概览：整部剧的设定 + 全剧角色/场景 + 分集清单。

    项目级字段（剧名/故事/总集数/题材/每集时长）**每集都有一份**，
    这里取第一份非空值展示；保存时写回该项目所有集（见 project_edit）。
    """
    proj = proj or CURRENT["project"]
    eps = list_episodes(proj)
    if not eps:
        raise ValueError(f"项目 {proj} 下还没有剧集")
    files = [load_json(ep_json_path(e["code"], proj), {}) or {} for e in eps]

    def pick(getter):
        for ep in files:
            v = getter(ep)
            if v not in (None, "", []):
                return v
        return None

    ee = lambda ep: (ep.get("episode") or {})
    sp = lambda ep: (ep.get("spec") or {})
    ol = lambda ep: (ep.get("outline") or {})

    chars, scenes = {}, {}
    for e, ep in zip(eps, files):
        for ch in ((ep.get("assets") or {}).get("characters") or []):
            if not isinstance(ch, dict):
                continue
            name = ch.get("name") or ch.get("id") or ""
            if not name:
                continue
            row = chars.setdefault(name, {
                "name": name, "appearance": ch.get("appearance") or "",
                "personality": ch.get("personality") or "",
                "voice_hint": ch.get("voice_hint") or "",
                "episodes": []})
            for k in ("appearance", "personality", "voice_hint"):
                if not row[k] and ch.get(k):
                    row[k] = ch[k]
            if e["code"] not in row["episodes"]:
                row["episodes"].append(e["code"])
        for nm in (ol(ep).get("characters") or []):
            name = nm.get("name") if isinstance(nm, dict) else nm
            if not name:
                continue
            row = chars.setdefault(str(name), {"name": str(name),
                                               "appearance": "", "personality": "",
                                               "voice_hint": "", "episodes": []})
            if e["code"] not in row["episodes"]:
                row["episodes"].append(e["code"])
        for sc in ((ep.get("assets") or {}).get("scenes") or []):
            if not isinstance(sc, dict):
                continue
            sid = sc.get("id") or sc.get("name") or ""
            if not sid:
                continue
            row = scenes.setdefault(str(sid), {
                "id": str(sid), "name": sc.get("name") or sc.get("title") or str(sid),
                "prompt": sc.get("prompt") or sc.get("description") or "",
                "episodes": []})
            if e["code"] not in row["episodes"]:
                row["episodes"].append(e["code"])

    shots = sum(int(e.get("shots") or 0) for e in eps)
    rendered = sum(int(e.get("rendered") or 0) for e in eps)
    for e, ep in zip(eps, files):
        ee_ = ee(ep)
        # 本集梗概的优先级：本集自己的 synopsis → 大纲里对应本集的那条。
        # 不能拿 outline.synopsis 兜底：那是「整部剧梗概」，会让 30 集
        # 每集的简介都变成同一段（2026-12-03 实测）。
        beat = ""
        for it in ((ep.get("outline") or {}).get("episodes") or []):
            try:
                if int(it.get("no") or 0) == int(e.get("ep_no") or 0):
                    beat = it.get("synopsis") or ""
                    break
            except Exception:
                continue
        e["synopsis"] = (ee_.get("synopsis") or beat
                         or ((ep.get("outline") or {}).get("synopsis") if len(eps) == 1 else "")
                         or "")
    return {
        "project": proj,
        "title": pick(lambda ep: ee(ep).get("series_title")) or proj,
        # 整部剧梗概：优先 project_edit 写入的 series_synopsis，
        # 老数据没有这个字段时才回退 outline.synopsis。
        "story": (pick(lambda ep: ol(ep).get("series_synopsis"))
                  or pick(lambda ep: ol(ep).get("synopsis")) or ""),
        "logline": pick(lambda ep: ol(ep).get("logline")) or "",
        "genre": pick(lambda ep: (ep.get("style") or {}).get("genre")) or "",
        "platform": pick(lambda ep: ee(ep).get("platform")) or "红果短剧",
        "total_episodes": pick(lambda ep: ee(ep).get("total_episodes")) or len(eps),
        "target_seconds": pick(lambda ep: sp(ep).get("duration_sec")) or "",
        "episodes": eps,
        "characters": sorted(chars.values(), key=lambda r: r["name"]),
        "scenes": sorted(scenes.values(), key=lambda r: r["id"]),
        "stats": {"episodes": len(eps), "shots": shots, "rendered": rendered,
                  "seconds": round(sum(float(e.get("seconds") or 0) for e in eps), 1),
                  "characters": len(chars), "scenes": len(scenes)},
    }


# 项目级字段 → episode.json 里的位置。保存时写回该项目的每一集。
PROJ_FIELD_PATHS = {
    "title": ("episode", "series_title"),
    "platform": ("episode", "platform"),
    "total_episodes": ("episode", "total_episodes"),
    "target_seconds": ("spec", "duration_sec"),
    "genre": ("style", "genre"),
    "logline": ("outline", "logline"),
    # 整部剧梗概单独放 series_synopsis：outline.synopsis 在部分老数据里
    # 存的是「本集剧情」，混用会让改项目设定时把每集剧情一起覆盖掉。
    "story": ("outline", "series_synopsis"),
}


def project_edit(proj, fields, by="human:local"):
    """改项目级设定：写入该项目**所有**集的 episode.json，并同步 DB 项目行。

    为什么写所有集：剧名/故事/总集数在每一集的 episode.json 里都有一份，
    只改第一集会造成「同一部剧，不同集显示不同剧名」。
    """
    proj = proj or CURRENT["project"]
    if not proj:
        raise ValueError("缺项目代号")
    eps = list_episodes(proj)
    if not eps:
        raise ValueError(f"项目 {proj} 下还没有剧集")
    changed = []
    for e in eps:
        p = ep_json_path(e["code"], proj)
        ep = load_json(p, {}) or {}
        for k, (sec, key) in PROJ_FIELD_PATHS.items():
            if k not in fields or fields[k] is None:
                continue
            v = fields[k]
            if key == "total_episodes":
                v = int(v or 0)
            elif key == "duration_sec":
                v = float(v or 0)
            ep.setdefault(sec, {})[key] = v
        write_json_atomic(p, ep)
        changed.append(e["code"])
    try:
        row = DB.get_project_by_root(os.path.relpath(project_dir(proj), ROOT))
        if row:
            DB.execute(
                "UPDATE projects SET title=%s, logline=%s, synopsis=%s,"
                " total_episodes=%s, target_seconds=%s WHERE id=%s",
                (fields.get("title", ""), fields.get("logline", ""),
                 fields.get("story", ""), int(fields.get("total_episodes") or 0),
                 float(fields.get("target_seconds") or 0), row["id"]))
            DB.log_activity(row["id"], None, by, "edit_project", target=proj,
                            detail={"fields": list(fields.keys())},
                            message=f"改项目设定：{', '.join(fields.keys())}")
    except Exception:
        pass          # DB 是账本，挂了不影响文件已写入
    return {"project": proj, "episodes": changed, "saved": list(fields.keys())}


def _ep_sort_key(code):
    """EP02 → (2, '')，EP02A → (2, 'A')，用于集号排序。"""
    import re as _re
    m = _re.match(r"([A-Za-z]*)(\d+)(.*)$", code or "")
    if not m:
        return (9999, code or "")
    return (int(m.group(2)), m.group(1) + m.group(3))


def _in_project_layout(proj, code):
    """该集是否真的落在 项目/<项目>/<集>/ 新布局下。

    只要房子在，这一集的剧本/分镜/音频/成片就**只认本项目目录**。
    以前这些路径函数会继续回落到 项目/<集>/ 或仓库根 03-分镜/，
    新建项目的 EP01 就会读到旧项目同名集的分镜和素材
    （2026-12-03 用户反馈：新项目分镜页全是上一部剧的内容）。
    """
    if not proj or not code:
        return False
    return (PROJECTS_DIR / proj / code / "01-剧本" / f"{code}.episode.json").exists()


def ep_json_path(code=None, proj=None):
    """某一集的 episode.json。

    候选顺序（存在性回退，新布局优先）：
      项目/<项目代号>/<集号>/01-剧本/<集号>.episode.json
      项目/<集号>/01-剧本/<集号>.episode.json      （旧布局）
      平台/01-剧本/<集号>.episode.json            （更旧）
    """
    code = code or CURRENT["episode"] or EP_NAME
    proj = proj or CURRENT["project"]
    if _in_project_layout(proj, code):
        return PROJECTS_DIR / proj / code / "01-剧本" / f"{code}.episode.json"
    cands = []
    if proj:
        cands.append(PROJECTS_DIR / proj / code / "01-剧本" / f"{code}.episode.json")
    cands.append(PROJECTS_DIR / code / "01-剧本" / f"{code}.episode.json")
    cands.append(EP_DIR / f"{code}.episode.json")
    for c in cands:
        if c.exists():
            return c
    return cands[0] if cands else EP_DIR / f"{code}.episode.json"


def shot_table_path(code=None, proj=None):
    code = code or CURRENT["episode"] or EP_NAME
    proj = proj or CURRENT["project"]
    # 新布局项目：没生成过分镜表就返回本项目里的空路径，绝不能拿
    # 项目/<集>/ 或仓库根同名的旧镜头表来充数。
    if _in_project_layout(proj, code):
        return PROJECTS_DIR / proj / code / "03-分镜" / f"{code}-镜头表.json"
    cands = []
    if proj:
        cands.append(PROJECTS_DIR / proj / code / "03-分镜" / f"{code}-镜头表.json")
    cands.append(PROJECTS_DIR / code / "03-分镜" / f"{code}-镜头表.json")
    cands.append(ROOT / "03-分镜" / f"{code}-镜头表.json")
    for c in cands:
        if c.exists():
            return c
    return CFG.shot_table_path(code)


def _proj_sub(code, sub, project=None):
    """集内的子目录。新布局 项目/<项目>/<集>/<sub>，旧布局 项目/<集>/<sub>。

    project 显式传入时必须用它，不能读全局 CURRENT —— 否则 select() 刚
    设置 CURRENT 前调用的路径会落到旧布局空目录上。
    """
    proj = project if project is not None else CURRENT["project"]
    if proj:
        d = PROJECTS_DIR / proj / code / sub
        if _in_project_layout(proj, code):
            return d
        if d.exists():
            return d
        d2 = PROJECTS_DIR / code / sub
        if d2.exists():
            return d2
        return d
    # 没选项目（CURRENT 为空）时按目录实测找：项目/<任一项目>/<集>/<sub>
    if PROJECTS_DIR.exists():
        for pd in PROJECTS_DIR.iterdir():
            if pd.is_dir():
                d = pd / code / sub
                if d.exists():
                    return d
    d = PROJECTS_DIR / code / sub
    if d.exists():
        return d
    return d


def _root_legacy(kind, code):
    """EP0x 的资产还在仓库根（03-分镜/、04-音频/EP0x/）时的兜底。

    只读兜底：资产当初就落在这里，搬走会破坏别的脚本按根路径引用的约定。
    """
    if kind == "03-分镜/stills/out":
        return ROOT / "03-分镜" / "stills" / "out"
    if kind == "04-音频":
        return ROOT / "04-音频" / code
    if kind == "05-成片":
        return CFG.OUT_DIR
    return None


def stills_dir(code=None, project=None):
    code = code or CURRENT["episode"] or EP_NAME
    proj = project if project is not None else CURRENT["project"]
    d = _proj_sub(code, "03-分镜/stills/out", proj)
    if _in_project_layout(proj, code):
        return d
    if d.exists():
        return d
    legacy = PROJECTS_DIR / code / "03-分镜" / "stills" / "out"
    if legacy.exists():
        return legacy
    r = _root_legacy("03-分镜/stills/out", code)
    return r if r and r.exists() else CFG.STILLS_DIR


def audio_dir(code=None, project=None):
    code = code or CURRENT["episode"] or EP_NAME
    proj = project if project is not None else CURRENT["project"]
    d = _proj_sub(code, f"04-音频/{code}", proj)
    if _in_project_layout(proj, code):
        return d
    if d.exists():
        return d
    legacy = PROJECTS_DIR / code / "04-音频" / code
    if legacy.exists():
        return legacy
    r = _root_legacy("04-音频", code)
    return r if r and r.exists() else CFG.audio_dir(code)


def out_dir(code=None, project=None):
    code = code or CURRENT["episode"] or EP_NAME
    proj = project if project is not None else CURRENT["project"]
    d = _proj_sub(code, "05-成片", proj)
    if _in_project_layout(proj, code):
        return d
    if d.exists():
        return d
    legacy = PROJECTS_DIR / code / "05-成片"
    return legacy if legacy.exists() else CFG.OUT_DIR


# 当前项目的路径全局（select 会改它们）
SHOT_TABLE = shot_table_path(EP_NAME, CURRENT.get("project"))
STILLS = stills_dir(EP_NAME, CURRENT.get("project"))
AUDIO_DIR = audio_dir(EP_NAME, CURRENT.get("project"))
OUT_DIR = out_dir(EP_NAME, CURRENT.get("project"))


def select(project, episode):
    """选项目 + 剧集，切当前上下文。"""
    global EP_NAME, SHOT_TABLE, STILLS, AUDIO_DIR, OUT_DIR
    pth = ep_json_path(episode, project)
    if not pth.exists():
        raise FileNotFoundError(f"没有 {project}/{episode}")
    CURRENT["project"] = project
    CURRENT["episode"] = episode
    EP_NAME = episode
    # 必须带上 project：不带就会按集号反查，旧布局 项目/EP01/ 一旦存在
    # 就会把镜头表和资产目录指到那边的空壳上（2026-12-02 实测踩到）。
    SHOT_TABLE = shot_table_path(episode, project)
    STILLS = stills_dir(episode, project)
    AUDIO_DIR = audio_dir(episode, project)
    OUT_DIR = out_dir(episode, project)
    return {"project": project, "episode": episode,
            "title": _ep_title(load_json(pth, {}))}


def switch_ep(code):
    """老调用点兼容：只给集名时，项目名按集名猜。"""
    return select(code, code)


# 数据层（MySQL）：项目/集的权威账本
_spec_db = importlib.util.spec_from_file_location(
    "platform_db", PLATFORM / "v2" / "数据层.py")
DB = importlib.util.module_from_spec(_spec_db)
_spec_db.loader.exec_module(DB)


_spec2 = importlib.util.spec_from_file_location("engine_adapter", ENGINE_DIR / "引擎适配.py")
EA = importlib.util.module_from_spec(_spec2)
_spec2.loader.exec_module(EA)

# 大模型层：界面上每个输入框旁边的「AI」按钮走这里
_spec3 = importlib.util.spec_from_file_location("platform_llm", PLATFORM / "v2" / "大模型.py")
LLM = importlib.util.module_from_spec(_spec3)
_spec3.loader.exec_module(LLM)

# 数据同步：episode.json → MySQL 归档（003 表）
_spec_sync = importlib.util.spec_from_file_location(
    "platform_sync", PLATFORM / "v2" / "数据同步.py")
SYNC = importlib.util.module_from_spec(_spec_sync)
_spec_sync.loader.exec_module(SYNC)
SCHEMA_003 = PLATFORM / "v2" / "schema" / "003_data.sql"


# ---------------- 数据层 ----------------

def load_json(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json_atomic(p, data):
    """写 JSON 先用同目录临时文件，再原子替换，避免半份文件被下游读到。"""
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".tmp-{os.getpid()}-{threading.get_ident()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _resolve_ep_asset(path):
    """把 episode 里的资产路径解析为磁盘路径；兼容绝对路径、仓库相对路径和文件名。"""
    if not path:
        return None
    p = Path(str(path))
    if p.is_absolute():
        return p if p.exists() else None
    for base in (ROOT, EP_DIR.parent, EP_DIR, STILLS, AUDIO_DIR, OUT_DIR):
        q = base / p
        if q.exists():
            return q
    return None


def md5(path, chunk=1 << 20):
    """文件 md5（资产台账用）。"""
    import hashlib
    h = hashlib.md5()
    try:
        with open(path, "rb") as f:
            while True:
                b = f.read(chunk)
                if not b:
                    break
                h.update(b)
    except Exception:
        return ""
    return h.hexdigest()


def episode():
    return load_json(ep_json_path(), {}) or {}


def shot_table():
    """镜头表。v1 的 EP01 有独立镜头表；v2 布局的项目只有 episode.json。

    没有镜头表时，从 episode.json 的 shots 派生**等价结构**，
    这样同一套前端/页面代码能同时看 EP01（镜头表）与 EP02+（episode.json）。
    """
    st = load_json(SHOT_TABLE, {}) or {}
    if st.get("segments"):
        return st
    ep = episode()
    shots = ep.get("shots") or []
    if not shots:
        return st
    segs = []
    cursor = 0
    for sh_ in shots:
        sf = sh_.get("start_frame")
        ef = sh_.get("end_frame")
        # 新项目拆完镜头只有 duration_sec，没有绝对帧位。
        # 这里按顺序补算（只读，不写回），分镜页/时间轴才能显示本集内容，
        # 而不是空表。真正写回由流水线拆镜头阶段负责。
        if sf is None or ef is None:
            frames = max(1, int(round(float(sh_.get("duration_sec") or 3) * FPS)))
            sf, ef = cursor, cursor + frames - 1
        cursor = int(ef) + 1
        frames = max(1, int(ef) - int(sf) + 1)
        typ = sh_.get("type") or ""
        src = {"dialogue": "a2v", "vo": "a2v", "i2v": "i2v"}.get(typ, "still")
        vid = sh_.get("video") or {}
        st_ = "rendered" if vid.get("clip_file") else ""
        segs.append({
            "id": f"s{sh_.get('key')}",
            "shot": sh_.get("scene_id"),
            "shot_name": f"镜{sh_.get('scene_id')}",
            "start_frame": int(sf), "frames": frames, "end_frame": int(ef),
            "src": src,
            "content": sh_.get("text") or "",
            "motion": "",
            "transition": {"type": "cut"},
            "first_frame": {"file": os.path.basename(vid.get("first_frame") or "")},
            "asset": {"status": st_},
        })
    return {"segments": segs, "fps": FPS,
            "total_frames": sum(x["frames"] for x in segs)}


def segments():
    """39 段执行视角（帧级）。来源：镜头表（权威）。"""
    st = shot_table()
    segs = st.get("segments") or []
    total = sum(s.get("frames", 0) for s in segs) or 1
    for s in segs:
        a = s.get("asset") or {}
        if a.get("status") in ("rendered", "composed"):
            s["_state"] = "done"
        elif s.get("src") in ("a2v", "i2v"):
            s["_state"] = "todo"
        else:
            s["_state"] = "static"
        s["_sec"] = round(s.get("frames", 0) / 24.0, 3)
        s["_pct"] = round(s.get("frames", 0) / total * 100, 4)
    return segs, total


# ---------------- 时间轴剪辑（人工编辑 → episode.json → 派生镜头表） ----------------
def _flat_segments(ep):
    """从 episode.json 展平所有段，按 start_frame 排序。"""
    segs = []
    for sh in ep.get("shots") or []:
        segs.extend(sh.get("segments") or [])
    segs.sort(key=lambda s: s.get("start_frame", 0))
    return segs


def _renumber_segments(segs):
    """从 0 起按 frames 重新编号 start_frame/end_frame，保证帧连续。"""
    pos = 0
    for s in segs:
        fr = int(s.get("frames", 0))
        if fr < 1:
            raise ValueError(f"段 {s.get('id')} 的帧数必须 ≥1（现为 {fr}）")
        s["start_frame"] = pos
        s["end_frame"] = pos + fr - 1
        s["frames"] = fr
        pos = s["end_frame"] + 1
    return pos


def _write_flat_back(ep, segs):
    """把展平的段按 shot 分回 episode.json 的各个 shot（挂到该镜第一个持有段的 shot）。"""
    by_shot = {}
    for s in segs:
        by_shot.setdefault(str(s.get("shot")), []).append(s)
    for sh in ep.get("shots") or []:
        sid = str(sh.get("scene_id") if sh.get("scene_id") is not None else sh.get("key"))
        # 每个 scene 只让第一句持有段，其余置空（与 merge_segments 的约定一致）
        if sid in by_shot:
            sh["segments"] = by_shot.pop(sid)
        else:
            sh["segments"] = []
    ep["timeline"] = {"scenes": ep.get("timeline", {}).get("scenes", []),
                      "total_frames": sum(int(s.get("frames", 0)) for s in segs),
                      "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
    ep.setdefault("segments_note", "由平台时间轴剪辑编辑；段 id 为执行视角绝对帧位")
    return ep


def _derive_shot_table(ep, segs, total):
    """episode.json → 镜头表（派生产物）。不硬编码集名，通用当前上下文。"""
    code = CURRENT["episode"] or EP_NAME
    old = shot_table()
    table = {
        "schema": old.get("schema", "ep01-shot-table/1"),
        "derived": True,
        "do_not_edit": "此文件由 episode.json 派生（平台时间轴剪辑/引擎派生），请勿手改。要改镜头改 episode.json。",
        "derived_from": str(ep_json_path().relative_to(ROOT)) if ep_json_path().is_relative_to(ROOT) else str(ep_json_path()),
        "generated_by": "平台服务端.py 时间轴剪辑",
        "episode": (ep.get("episode") or {}).get("id") or code,
        "fps": (ep.get("spec") or {}).get("render_fps", FPS),
        "total_frames": total,
        "total_seconds": round(total / float(FPS), 4),
        "authority": ep.get("authority", {}),
        "index_convention": ep.get("index_convention", {}),
        "accept_thresholds": ep.get("accept_thresholds", {}),
        "accept_profiles": ep.get("accept_profiles", {}),
        "gaps": ep.get("gaps", {}),
        "stills_registry": ep.get("stills_registry", {}),
        "wav_registry": ep.get("wav_registry", {}),
        "segments": segs,
    }
    pth = shot_table_path(code, CURRENT["project"])
    write_json_atomic(pth, table)
    # 刷新模块级全局，后续 segments()/voice_page() 立即读到新表
    global SHOT_TABLE
    SHOT_TABLE = pth
    return pth


def timeline_edit(op, seg_id, params):
    """人工剪辑：move/resize/split/delete/set-frames。
    返回 (segs, total)，任何一步校验失败都抛异常且不写文件。"""
    ep = episode()
    segs = _flat_segments(ep)
    if not segs:
        raise ValueError("当前剧集还没有执行段")
    idx = next((i for i, s in enumerate(segs) if str(s.get("id")) == str(seg_id)), None)
    if idx is None:
        raise ValueError(f"没有段 {seg_id}")

    if op == "resize" or op == "set-frames":
        fr = int(params.get("frames"))
        segs[idx]["frames"] = fr
    elif op == "move":
        to = str(params.get("to") or "")
        tgt = next((i for i, s in enumerate(segs) if str(s.get("id")) == to), None)
        if tgt is None:
            raise ValueError(f"目标段 {to} 不存在")
        node = segs.pop(idx)
        segs.insert(tgt, node)
    elif op == "delete":
        if len(segs) <= 1:
            raise ValueError("不能删掉最后一段")
        segs.pop(idx)
    elif op == "split":
        at = int(params.get("at_frame") or 0)  # 在该段内第 N 帧处切开（0<at<frames）
        fr = int(segs[idx].get("frames", 0))
        if at <= 0 or at >= fr:
            raise ValueError(f"切点须在 1..{fr - 1} 之间")
        import copy
        left = copy.deepcopy(segs[idx])
        right = copy.deepcopy(segs[idx])
        base = str(left.get("id") or "")
        # 已经切过一次的段（s07b）再切要能延续编号，不能生成 s07bb 后又被覆盖
        stem = base.rstrip("abcdefghijklmnopqrstuvwxyz") or base
        used = {str(s.get("id")) for s in segs}
        suffix = "abcdefghijklmnopqrstuvwxyz"
        new_id = None
        for ch in suffix:
            cand = f"{stem}{ch}"
            if cand not in used:
                new_id = cand
                break
        if new_id is None:
            n = 2
            while f"{stem}-{n}" in used:
                n += 1
            new_id = f"{stem}-{n}"
        right["id"] = new_id
        right["frames"] = fr - at
        left["frames"] = at
        # 剪辑后左段已有的音轨/静帧/成片只覆盖原有时长，右段必须重新渲染
        right.pop("audio", None)
        right.pop("asset", None)
        segs[idx] = left
        segs.insert(idx + 1, right)
    else:
        raise ValueError(f"未知剪辑操作 {op}")

    total = _renumber_segments(segs)
    _write_flat_back(ep, segs)
    write_json_atomic(ep_json_path(), ep)
    _derive_shot_table(ep, segs, total)
    return segs, total


def validation_page():
    """剧集一致性校验：只读，不修改 episode.json 或镜头表。

    这里故意不追求“再实现一套 JSON Schema 引擎”，而是把制作流程里真正会
    致命的后端约束写成可定位检查：整数帧、帧连续、音频/首帧/产物存在、md5。
    """
    ep = episode()
    st = shot_table()
    issues = []

    def issue(level, code, message, ref=""):
        issues.append({"level": level, "code": code, "message": message, "ref": ref})

    for key in ("episode", "spec", "shots"):
        if key not in ep:
            issue("error", "required", f"episode.json 缺字段 {key}", key)
    if not isinstance(ep.get("episode"), dict):
        issue("error", "episode_type", "episode 必须是对象", "episode")
    if not isinstance(ep.get("spec"), dict):
        issue("error", "spec_type", "spec 必须是对象", "spec")
    if not isinstance(ep.get("shots"), list):
        issue("error", "shots_type", "shots 必须是数组", "shots")

    spec = ep.get("spec") or {}
    for key in ("fps", "width", "height"):
        if not isinstance(spec.get(key), int) or isinstance(spec.get(key), bool):
            issue("error", "spec_field", f"spec.{key} 必须是整数", f"spec.{key}")

    shots = ep.get("shots") or []
    shot_keys = [str(sh.get("key")) for sh in shots if isinstance(sh, dict) and sh.get("key") is not None]
    if len(shot_keys) != len(set(shot_keys)):
        issue("error", "shot_key_duplicate", "shots[].key 有重复", "shots")
    scene_ids = {str(sh.get("scene_id")) for sh in shots if isinstance(sh, dict) and sh.get("scene_id") is not None}

    flat = [s for sh in shots if isinstance(sh, dict) for s in (sh.get("segments") or [])]
    if not flat:
        flat = list(st.get("segments") or [])
    flat = sorted([s for s in flat if isinstance(s, dict)], key=lambda s: s.get("start_frame", 0))

    if not flat:
        issue("error", "no_segments", "没有任何帧级执行段", "shots[].segments")

    expected_start = 0
    seen_ids = set()
    audio_checked = still_checked = output_checked = 0
    for idx, seg in enumerate(flat):
        sid = str(seg.get("id") or f"#{idx}")
        if sid in seen_ids:
            issue("error", "segment_id_duplicate", f"段 id 重复：{sid}", sid)
        seen_ids.add(sid)
        for key in ("start_frame", "frames", "end_frame"):
            if not isinstance(seg.get(key), int) or isinstance(seg.get(key), bool):
                issue("error", "frame_integer", f"{sid}.{key} 必须是整数", sid)
        if "duration" in seg:
            issue("error", "duration_forbidden", f"{sid} 禁止使用 duration 秒字段，必须用整数 frames", sid)
        sf, frames, ef = seg.get("start_frame"), seg.get("frames"), seg.get("end_frame")
        if all(isinstance(x, int) and not isinstance(x, bool) for x in (sf, frames, ef)):
            if frames <= 0:
                issue("error", "frame_positive", f"{sid}.frames 必须大于 0", sid)
            if ef != sf + frames - 1:
                issue("error", "frame_equation", f"{sid}.end_frame 应为 {sf + frames - 1}，实际 {ef}", sid)
            if sf != expected_start:
                issue("error", "frame_gap", f"{sid} 应从帧 {expected_start} 开始，实际 {sf}", sid)
            expected_start = max(expected_start, ef + 1)
        if str(seg.get("shot")) not in scene_ids and scene_ids:
            issue("error", "scene_mapping", f"{sid} 的镜号 {seg.get('shot')} 不在 shots[].scene_id 中", sid)
        if seg.get("accept_ref") and seg.get("accept_ref") not in (ep.get("accept_profiles") or {}):
            issue("error", "accept_ref", f"{sid} 引用了不存在的验收档位 {seg.get('accept_ref')}", sid)

        audio = seg.get("audio") or {}
        if audio.get("wav"):
            audio_checked += 1
            p = _resolve_ep_asset(audio["wav"])
            if not p:
                issue("error", "audio_missing", f"{sid} 音频不存在：{audio['wav']}", sid)
            elif audio.get("md5") and md5(p) != audio["md5"]:
                issue("error", "audio_md5", f"{sid} 音频 md5 不匹配：{audio['wav']}", sid)
        ff = seg.get("first_frame") or {}
        if ff.get("file"):
            still_checked += 1
            p = _resolve_ep_asset(ff["file"])
            if not p:
                issue("error", "still_missing", f"{sid} 首帧不存在：{ff['file']}", sid)
            elif ff.get("md5") and md5(p) != ff["md5"]:
                issue("error", "still_md5", f"{sid} 首帧 md5 不匹配：{ff['file']}", sid)
        out = (seg.get("asset") or {}).get("output")
        if out:
            output_checked += 1
            if not _resolve_ep_asset(out):
                issue("error", "output_missing", f"{sid} 渲染产物不存在：{out}", sid)

    total_frames = sum(s.get("frames", 0) for s in flat
                       if isinstance(s.get("frames"), int) and not isinstance(s.get("frames"), bool))
    am = ep.get("audio_master") or {}
    if am.get("frames") is not None and am.get("frames") != total_frames:
        issue("error", "audio_frames", f"音轨母版 {am.get('frames')}f 与画面总帧 {total_frames}f 不一致", "audio_master.frames")
    if am.get("file") and not _resolve_ep_asset(am["file"]):
        issue("error", "audio_master_missing", f"音轨母版不存在：{am['file']}", "audio_master.file")
    if st.get("total_frames") is not None and st.get("total_frames") != total_frames:
        issue("error", "table_frames", f"镜头表总帧 {st.get('total_frames')} 与执行段总帧 {total_frames} 不一致", "total_frames")

    errors = sum(1 for x in issues if x["level"] == "error")
    warnings = sum(1 for x in issues if x["level"] == "warning")
    return {
        "ok": errors == 0,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "counts": {
            "shots": len(shots), "segments": len(flat), "total_frames": total_frames,
            "last_end": total_frames - 1 if flat else None,
            "audio_checked": audio_checked, "stills_checked": still_checked,
            "outputs_checked": output_checked,
            "errors": errors, "warnings": warnings,
        },
        "issues": issues,
        "note": "只读校验；发现问题后请修正事实源并重新运行派生脚本，不要手改派生产物。",
    }


# ---------------- 剧本页数据（照 ref3） ----------------

def script_page():
    """剧本页：集-幕结构 + 写作模型 + 时长版本 + 要素卡。

    我们没有「幕」的概念（EP01 是单集三镜），
    所以把「幕」映射为**镜**，把「S01 旁白/动作/台词」映射为**镜号 + 台词 + 动作描述**。
    """
    ep = episode()
    st = shot_table()
    segs, total = segments()
    shots = ep.get("shots") or []

    # 按镜聚合段落
    by_scene = {}
    for s in segs:
        by_scene.setdefault(str(s.get("shot")), []).append(s)

    acts = []
    for sc in sorted(by_scene, key=lambda x: int(x) if x.isdigit() else 99):
        ss = by_scene[sc]
        lines = []
        # 该 scene 对应的第一个对话镜的 key（用于定向重配/重渲）
        skey = ""
        for sh in shots:
            if str(sh.get("scene_id")) == str(sc) and sh.get("type") == "dialogue":
                skey = str(sh.get("key"))
                break
        for s in ss:
            if s.get("src") == "a2v":
                # 台词权威在执行段的 audio.line；shot.text 常为空
                au = s.get("audio") or {}
                txt = (au.get("line") or "").strip()
                if not txt:
                    for sh in shots:
                        if sh.get("scene_id") == sc and (sh.get("start_frame") or 0) <= s.get("start_frame", 0) <= (sh.get("end_frame") or 0):
                            txt = sh.get("text") or ""
                            break
                lines.append({"kind": "台词", "seg": s.get("id"), "skey": skey,
                              "text": txt or s.get("content") or "",
                              "sec": s["_sec"], "frames": s.get("frames")})
            elif s.get("src") == "i2v":
                lines.append({"kind": "动作", "seg": s.get("id"),
                              "text": s.get("motion") or s.get("content") or "",
                              "sec": s["_sec"], "frames": s.get("frames")})
            elif s.get("src") == "vo":
                lines.append({"kind": "旁白", "seg": s.get("id"),
                              "text": s.get("content") or "",
                              "sec": s["_sec"], "frames": s.get("frames")})
            else:
                lines.append({"kind": "画面", "seg": s.get("id"),
                              "text": s.get("content") or "",
                              "sec": s["_sec"], "frames": s.get("frames")})
        acts.append({
            "id": sc,
            "title": (segs and ss[0].get("shot_name")) or f"镜{sc}",
            "duration_sec": round(sum(x["frames"] for x in ss) / 24.0, 2),
            "segments": len(ss),
            "lines": lines,
        })

    # 写作模型：读 Hermes 配置（平台跟 agent 同源）
    models = []
    cfg = load_json(Path.home() / ".hermes" / "config.yaml")
    if isinstance(cfg, dict):
        for name, prov in (cfg.get("providers") or {}).items():
            if not isinstance(prov, dict):
                continue
            m = prov.get("model")
            if m:
                models.append({"id": m, "provider": name})

    # 本集在整部剧里的位置：写剧本时要能看到前后集在讲什么，
    # 否则容易写出跟上一集重复、或把下一集的剧情提前用掉的内容。
    prev_ep = next_ep = None
    try:
        rows = sorted(list_episodes(CURRENT["project"]),
                      key=lambda e: _ep_sort_key(e["code"]))
        codes = [r["code"] for r in rows]
        my = (ep.get("episode") or {}).get("code") or CURRENT["episode"] or ""
        if my in codes:
            i = codes.index(my)
            b = lambda r: {"code": r["code"], "title": r.get("title") or "",
                           "synopsis": r.get("synopsis") or ""}
            if i > 0:
                prev_ep = b(rows[i - 1])
            if i + 1 < len(rows):
                next_ep = b(rows[i + 1])
    except Exception:
        pass

    return {
        "episode": ep.get("episode", {}),
        "spec": ep.get("spec", {}),
        "neighbors": {"prev": prev_ep, "next": next_ep},
        "elements_card": {"version": "v0.72",
                          "note": "规格卡：画幅/帧率/时长/音频基准",
                          "spec": ep.get("spec", {})},
        "acts": acts,
        "models": models or [{"id": "deepseek-flash", "provider": "deepseek"}],
        "duration_versions": [
            {"id": "standard", "label": "标准版（±15%）"},
            {"id": "compact", "label": "紧凑版（气口 0.25s）"},
        ],
        "authority": ep.get("authority", {}),
        "warnings": len((ep.get("gaps") or {}).get("needs_decision_static") or []),
    }


def resolve_ctx(q):
    """按请求参数解析项目/剧集上下文。

    之前 CURRENT 是模块级全局：容器重启就没了，多人同时开两个项目也会串。
    现在优先用 URL 参数，其次回落到 CURRENT。
    """
    proj = (q.get("project") or [None])[0] or CURRENT["project"]
    ep = (q.get("episode") or [None])[0] or CURRENT["episode"]
    if ep and ep != (CURRENT["episode"] or ""):
        try:
            select(proj, ep)
        except Exception:
            pass
    return proj, ep


def _match_shot(seg):
    """把执行段对应到 episode.json 里的镜。

    优先按台词原文匹配（最准），其次按镜号 + 顺序。
    返回 (key, shot_row)；找不到时 key 为 None。
    """
    eps = episode()
    shots = eps.get("shots") or []
    if not shots:
        return None, {}
    txt = (seg.get("content") or "").strip()
    if txt:
        for sh_ in shots:
            if (sh_.get("text") or "").strip() == txt:
                return str(sh_.get("key")), sh_
    # 台词对不上就按镜号顺序兜底（段 id 形如 s2 → 镜号 2）
    try:
        n = int(str(seg.get("id") or "").lstrip("sS"))
    except Exception:
        n = None
    if n is not None:
        for sh_ in shots:
            if str(sh_.get("key")) == str(n):
                return str(sh_.get("key")), sh_
    # 镜号是 4a/4b 这种（同一镜拆两段）：取该镜号下第一个未匹配的镜
    shot_no = seg.get("shot")
    if shot_no is not None:
        cands = [sh_ for sh_ in shots if str(sh_.get("key")).startswith(str(shot_no))
                 and not str(sh_.get("key")).endswith("b")]
        if cands:
            return str(cands[0].get("key")), cands[0]
    return None, {}


def storyboard_page():
    """分镜页：进度 + T1–T5 参数 + 镜头图网格（照 ref2）。"""
    ep = episode()
    st = shot_table()
    segs, total = segments()

    # 进度：画面 / 音频 / 配音 / 镜头
    rendered = sum(1 for s in segs if s["_state"] == "done")
    need = sum(1 for s in segs if s["_state"] in ("done", "todo"))
    audio_ok = bool((ep.get("audio_master") or {}).get("file"))

    # T1–T5 参数行（对应 ref2 的 T1 镜号 / T2 场景固定字 / T3 画面转文字 /
    # T4 运镜时长 / T5 画面转文字）
    params = [
        {"k": "T1", "label": "镜号", "value": f"{len(segs)} 段"},
        {"k": "T2", "label": "场景固定字", "value": "×0"},
        {"k": "T3", "label": "画面转文字", "value": "×0"},
        {"k": "T4", "label": "运镜时长", "value": f"×{len(segs)}"},
        {"k": "T5", "label": "画面转文字", "value": "×0"},
    ]

    # 镜头图网格：每段一格，a2v 用渲出的片做封面，still 用首帧图
    cards = []
    for s in segs:
        cover = None
        if s["_state"] == "done":
            out = (s.get("asset") or {}).get("output")
            if out and os.path.exists(out):
                cover = "/media/film/" + os.path.basename(out)
        if not cover:
            ff = s.get("first_frame") or {}
            fn = ff.get("file")
            if fn and (STILLS / fn).exists():
                cover = "/media/still/" + fn
        # 段 → episode.json 的镜：按镜号 + 台词匹配，找到就能逐镜编辑
        shot_key, shot_row = _match_shot(s)
        cards.append({
            "id": s.get("id"), "shot": s.get("shot"), "src": s.get("src"),
            "content": s.get("content") or "", "motion": s.get("motion") or "",
            "frames": s.get("frames"), "sec": s["_sec"], "pct": s["_pct"],
            "state": s["_state"], "cover": cover,
            "asset": (s.get("asset") or {}).get("status") or "",
            "transition": (s.get("transition") or {}).get("type", "cut"),
            "notes": s.get("notes") or "",
            # 逐镜编辑用：key 命中 episode.json 的 shots[]
            "shot_key": shot_key,
            "prompt": (shot_row.get("video") or {}).get("prompt") or "",
            "character_id": shot_row.get("character_id") or "",
            "emotion": (shot_row.get("voice") or {}).get("emotion") or "",
        })

    return {
        "progress": {
            "画面": f"{rendered}/{need}",
            "音频": "V1.00" if audio_ok else "V0.00",
            "配音": "V1.00" if audio_ok else "V0.00",
            "镜头": f"T{len(segs)}",
        },
        "params": params,
        "cards": cards,
        "total_frames": total,
        "seconds": round(total / 24.0, 3),
        "rendered": rendered,
        "pending": sum(1 for s in segs if s["_state"] == "todo"),
    }


def assets_page():
    """角色 / 美术 / 出图页：静帧与音频资产台账。"""
    ep = episode()
    st = shot_table()
    stills = st.get("stills_registry") or {}
    wavs = st.get("wav_registry") or {}

    still_rows = []
    for fn, _md5 in sorted(stills.items()):
        p = STILLS / fn
        still_rows.append({
            "file": fn, "md5": _md5, "exists": p.exists(),
            "size": p.stat().st_size if p.exists() else 0,
            "url": f"/media/still/{fn}" if p.exists() else None,
            "used_by": [s.get("id") for s in (st.get("segments") or [])
                        if (s.get("first_frame") or {}).get("file") == fn],
        })

    wav_rows = []
    for fn, _md5 in sorted(wavs.items()):
        p = AUDIO_DIR / fn
        wav_rows.append({
            "file": fn, "md5": _md5, "exists": p.exists(),
            "size": p.stat().st_size if p.exists() else 0,
            "url": f"/media/audio/{urllib.parse.quote(fn)}" if p.exists() else None,
            "used_by": [s.get("id") for s in (st.get("segments") or [])
                        if s.get("src") == "a2v"
                        and fn.replace(".wav", "") in str(s.get("content", ""))],
        })

    # v2 布局的项目没有镜头表台账（stills_registry/wav_registry），
    # 资产只落在磁盘目录 + episode.json 里 —— 直接扫目录补上。
    if not still_rows and STILLS.exists():
        for f in sorted(STILLS.glob("*")):
            if f.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                continue
            still_rows.append({
                "file": f.name, "md5": md5(f), "exists": True,
                "size": f.stat().st_size,
                "url": f"/media/still/{f.name}",
                "used_by": [c.get("name") for c in (ep.get("assets") or {}).get("characters") or []
                            if (c.get("reference_image") or "").endswith(f.name)],
            })
    if not wav_rows and AUDIO_DIR.exists():
        for f in sorted(AUDIO_DIR.glob("*.wav")):
            if f.name.endswith("_音轨.wav"):
                continue
            wav_rows.append({
                "file": f.name, "md5": md5(f), "exists": True,
                "size": f.stat().st_size,
                "url": f"/media/audio/{urllib.parse.quote(f.name)}",
                "used_by": [s.get("key") for s in (ep.get("shots") or [])
                            if str((s.get("voice") or {}).get("tts_file") or "").endswith(f.name)],
            })

    return {
        "characters": (ep.get("assets") or {}).get("characters") or [],
        "scenes": (ep.get("assets") or {}).get("scenes") or [],
        "stills": still_rows,
        "wavs": wav_rows,
        "counts": {"stills": len(still_rows), "wavs": len(wav_rows)},
    }


def line_edit(seg_id, text):
    """改单句台词：写 segment.audio.line + 对应镜 text，并标记该句待重配/重渲。"""
    ep = episode()
    text = str(text or "").strip()
    if not text:
        raise ValueError("台词不能为空")
    hit = None
    for sh in ep.get("shots") or []:
        for s in sh.get("segments") or []:
            if str(s.get("id")) == str(seg_id):
                hit = (sh, s)
                break
        if hit:
            break
    if not hit:
        raise ValueError(f"没有段 {seg_id}")
    sh, s = hit
    s.setdefault("audio", {})["line"] = text
    # 同步到同 scene 的对话镜 text（若该镜原本空或以本段为权威）
    sid = str(sh.get("scene_id") if sh.get("scene_id") is not None else sh.get("key"))
    skey = None
    for sh2 in ep.get("shots") or []:
        if str(sh2.get("scene_id") if sh2.get("scene_id") is not None else sh2.get("key")) == sid \
                and sh2.get("type") == "dialogue":
            sh2["text"] = text
            skey = sh2.get("key")
            break
    # 改动后该句配音/渲染作废，需重配
    s.setdefault("audio", {})["line_edited"] = time.strftime("%Y-%m-%d %H:%M:%S")
    for sh2 in ep.get("shots") or []:
        if str(sh2.get("key")) == str(skey):
            sh2.setdefault("voice", {})["tts_file"] = None
            break
    write_json_atomic(ep_json_path(), ep)
    return {"seg": seg_id, "text": text}


def shot_rerun(key, parts):
    """定向重做某一句：清掉该句关联的段/镜的完成状态，让「渲染/配音」阶段只补它。
    parts 可含 'render'（清 asset）、'voice'（清 tts_file）。不删已产出的文件。"""
    ep = episode()
    key = str(key)
    hit = next((sh for sh in (ep.get("shots") or []) if str(sh.get("key")) == key), None)
    if not hit:
        raise ValueError(f"没有镜 {key}")
    cleared = []
    if "render" in parts:
        # 该镜的 scene_id 对应的段（一个镜可能占多段）
        sid = str(hit.get("scene_id") if hit.get("scene_id") is not None else key)
        for sh in ep.get("shots") or []:
            if str(sh.get("scene_id") if sh.get("scene_id") is not None else sh.get("key")) != sid:
                continue
            for s in sh.get("segments") or []:
                a = s.get("asset")
                if isinstance(a, dict):
                    was = a.get("status")
                    a["status"] = "pending"
                    a.pop("job_id", None)
                    cleared.append(s.get("id"))
        hit.setdefault("video", {})["status"] = "pending"
        hit["video"].pop("clip_file", None)
    if "voice" in parts:
        hit.setdefault("voice", {})["tts_file"] = None
        cleared.append(f"{key}:voice")
    write_json_atomic(ep_json_path(), ep)
    return {"key": key, "cleared": cleared}


def asset_upload(kind, filename, data_b64, replace=False):
    """上传外部素材替换当前资产。旧文件备份到 <dir>/_旧版本/，保留可回退。
    kind: still / audio。返回 {path, backup, url}。"""
    import base64, hashlib
    name = os.path.basename(str(filename or ""))
    if not name:
        raise ValueError("文件名不能为空")
    allowed = {"still": (".png", ".jpg", ".jpeg", ".webp"),
               "audio": (".wav", ".mp3", ".m4a", ".aac")}
    if kind not in allowed:
        raise ValueError(f"未知素材类型 {kind}")
    ext = os.path.splitext(name)[1].lower()
    if ext not in allowed[kind]:
        raise ValueError(f"扩展名 {ext} 不允许（{kind} 仅 {allowed[kind]}）")
    target_dir = STILLS if kind == "still" else audio_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    try:
        raw = base64.b64decode(data_b64)
    except Exception:
        raise ValueError("base64 数据无效")
    if not raw:
        raise ValueError("文件内容为空")
    # 大小上限：base64 整个进内存，没上限就是一颗内存炸弹。
    if len(raw) > 64 * 1024 * 1024:
        raise ValueError("文件太大（超过 64MB），请压缩后再传")
    target = target_dir / name
    backup = None
    if target.exists():
        bdir = target_dir / "_旧版本"
        bdir.mkdir(exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        bk = bdir / f"{stamp}_{name}"
        import shutil as _sh
        _sh.copy2(target, bk)
        backup = bk.name
    write_bytes_atomic(target, raw)
    url = (f"/media/still/{urllib.parse.quote(name)}" if kind == "still"
           else f"/media/audio/{urllib.parse.quote(name)}")

    # 落进 assets 账本（之前只落盘不写库，账本页看不到用户替换的素材）。
    # Q3 约定：ref_id = 文件名带扩展名；成片 mp4 不进 assets。
    try:
        proj = CURRENT.get("project")
        epc = CURRENT.get("episode")
        prow = DB.get_project_by_root(os.path.relpath(project_dir(proj), ROOT)) if proj else None
        if prow:
            eid = None
            if epc:
                ep_row = DB.upsert_episode(
                    prow["id"], 1, os.path.relpath(ep_json_path(), ROOT),
                    code=epc, status="editing", stage="assets")
                eid = ep_row
            DB.upsert_asset(
                prow["id"], kind, name, episode_id=eid,
                display_name=name,
                file_path=os.path.relpath(target, ROOT),
                md5=hashlib.md5(raw).hexdigest(),
                bytes_=len(raw),
                meta={"source": "upload", "episode": epc, "backup": backup})
    except Exception as e:
        # 写账本失败不能挡住上传本身（文件已经落盘了）。
        _action_log(f"素材已上传但写账本失败：{type(e).__name__}: {e}", "warn")

    return {"path": str(target), "backup": backup, "url": url, "size": len(raw)}


def write_bytes_atomic(p, data):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".tmp-{os.getpid()}-{threading.get_ident()}")
    tmp.write_bytes(data)
    os.replace(tmp, p)


def project_clone(src_project, new_code, new_title=None):
    """复制项目结构（所有集 + 资产目录）到新项目代号。

    **必须改写集里的项目身份**：episode.json 的 episode.project 写着源项目代号，
    而 list_projects 正是按这个字段归组的 —— 不改的话克隆出来的集会
    归回源项目，看上去就是「内容加到原来的项目」（2026-12-02 实测）。

    同时写 MySQL：projects 一行 + episodes 每集一行，否则左侧树/账本里
    看不到克隆出来的项目。
    """
    src = project_dir(src_project)
    dst = PROJECTS_DIR / new_code
    if not src.exists():
        raise ValueError(f"源项目 {src_project} 不存在")
    if dst.exists():
        raise ValueError(f"目标项目 {new_code} 已存在")
    import shutil as _sh
    _sh.copytree(src, dst)

    # 1) 改写每集的 episode.project / series_title
    eps = []
    for sd in sorted(dst.iterdir()):
        if not sd.is_dir():
            continue
        f = sd / "01-剧本" / f"{sd.name}.episode.json"
        if not f.exists():
            continue
        ep = load_json(f, {}) or {}
        ee = ep.setdefault("episode", {})
        ee["project"] = new_code
        # 副本要有自己的剧名：源集的 series_title 留着会让两部剧同名。
        # 复制成一个可改的副本名（用户可在项目设置里改）。
        ee["series_title"] = new_title or f"{new_code} 副本"
        # episode_json_path 之类指向旧项目的引用也要换
        write_json_atomic(f, ep)
        eps.append((sd.name, ep))

    # 2) 写 MySQL（项目行 + 每集行）。规格必须沿用源项目，不能吃
    #    create_project 的 1080×1920 默认值 —— 本剧统一 720×1280。
    spec = (eps[0][1].get("spec") or {}) if eps else {}
    db_ok, db_err, pid = True, "", None
    try:
        pid, created = DB.create_project(
            new_code, os.path.relpath(dst, ROOT),
            title=new_title or f"{new_code} 副本", platform="红果短剧",
            total_episodes=len(eps) or 30,
            width=int(spec.get("width") or 720),
            height=int(spec.get("height") or 1280),
            fps=int(spec.get("fps") or 25),
            render_fps=int(spec.get("render_fps") or 24),
            created_by="human:local")
        for i, (code, ep) in enumerate(eps, start=1):
            ee = ep.get("episode") or {}
            DB.upsert_episode(
                pid, i, os.path.relpath(dst / code / "01-剧本" / f"{code}.episode.json", ROOT),
                code=code, title=ee.get("title") or code,
                status="scripting", stage="script")
    except Exception as e:
        # 文件已经复制成功；账本写失败不该把整个复制判成 500，如实回报即可
        db_ok, db_err = False, f"{type(e).__name__}: {e}"

    return {"from": src_project, "to": new_code, "project_id": pid,
            "episodes": len(eps), "db_ok": db_ok, "db_error": db_err,
            "files": sum(1 for _ in dst.rglob("*") if _.is_file())}


# ---------------- 软删除 / 恢复 ----------------

def soft_delete(kind, project=None, episode=None, by="human:local"):
    """把项目或剧集移入回收站：只写标记文件，不删任何素材。

    项目 → 项目/<项目>/.project-deleted.json
    剧集 → 与 episode.json 同目录的 <集号>.deleted.json
    恢复 = 删掉标记文件。
    """
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    if kind == "project":
        if not project:
            raise ValueError("缺项目代号")
        d = project_dir(project)
        if not d.exists():
            raise ValueError(f"项目 {project} 不存在")
        marker = d / PROJ_DEL_MARK
        rel = _write_mark(marker, {"kind": "project", "project": project,
                                   "deleted_at": ts, "by": by})
        return {"kind": "project", "project": project, "marker": rel,
                "deleted_at": ts}
    if kind != "episode":
        raise ValueError(f"未知删除类型 {kind}")
    if not project or not episode:
        raise ValueError("删剧集需要 project + episode")
    f = ep_json_path(episode, project)
    if not f.exists():
        raise ValueError(f"剧集 {project}/{episode} 不存在")
    marker = f.with_name(f"{episode}{DEL_MARK}")
    rel = _write_mark(marker, {"kind": "episode", "project": project,
                               "episode": episode, "deleted_at": ts, "by": by})
    return {"kind": "episode", "project": project, "episode": episode,
            "marker": rel, "deleted_at": ts}


def restore_deleted(kind, project=None, episode=None):
    """从回收站恢复：删掉标记文件即可，内容一直都在。"""
    if kind == "project":
        if not project:
            raise ValueError("缺项目代号")
        marker = project_dir(project) / PROJ_DEL_MARK
        what = f"项目 {project}"
    elif kind == "episode":
        if not project or not episode:
            raise ValueError("恢复剧集需要 project + episode")
        f = ep_json_path(episode, project)
        marker = f.with_name(f"{episode}{DEL_MARK}")
        what = f"剧集 {project}/{episode}"
    else:
        raise ValueError(f"未知恢复类型 {kind}")
    if not marker.exists():
        raise ValueError(f"{what} 不在回收站")
    marker.unlink()
    return {"kind": kind, "project": project, "episode": episode,
            "restored": what}


def list_trash():
    """回收站：项目 + 剧集（已软删除、内容仍完整）。"""
    projs, eps = [], []
    seen = set()

    def add_ep(project, marker):
        code = marker.name[:-len(DEL_MARK)]
        key = (project, code)
        if key in seen:
            return
        seen.add(key)
        eps.append({"project": project, "episode": code,
                    "deleted_at": _mark_ts(marker)})

    if PROJECTS_DIR.exists():
        for d in sorted(PROJECTS_DIR.iterdir()):
            if not d.is_dir():
                continue
            mk = d / PROJ_DEL_MARK
            dead = mk.exists()
            if dead:
                projs.append({"project": d.name, "deleted_at": _mark_ts(mk)})
                continue
            # 旧布局：d 本身是一集，标记在 d/01-剧本/
            for m in (d / "01-剧本").glob(f"*{DEL_MARK}"):
                add_ep(d.name, m)
            # 新布局：d 是项目，标记在 d/<集号>/01-剧本/
            for sd in sorted(d.iterdir()):
                if not sd.is_dir():
                    continue
                for m in (sd / "01-剧本").glob(f"*{DEL_MARK}"):
                    add_ep(d.name, m)
    if EP_DIR.exists():
        for m in sorted(EP_DIR.glob(f"*{DEL_MARK}")):
            add_ep("", m)
    return {"projects": projs, "episodes": eps,
            "total": len(projs) + len(eps)}


def _srt_ts(sec):
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def generate_delivery_extras():
    """生成字幕 SRT（从 shots 台词 + 帧位）+ 封面图（从最新成片截帧）。
    产物落该集的 05-成片/，并把文件名写回 episode.json.delivery。"""
    ep = episode()
    od = out_dir()
    od.mkdir(parents=True, exist_ok=True)
    fps = float((ep.get("spec") or {}).get("render_fps") or FPS)
    made = {}

    # --- SRT：权威台词在执行段的 audio.line（15 句），按绝对帧位算时间。
    #     shot.text 大多为空，不能用它。台词段 src=a2v，audio.wav 是唯一权威关联。 ---
    lines = []
    n = 0
    for s in _flat_segments(ep):
        a = s.get("audio") or {}
        text = (a.get("line") or "").strip()
        if not text:
            continue
        sf = s.get("start_frame")
        frames = s.get("frames")
        if sf is None or frames is None:
            continue
        n += 1
        start = float(sf) / fps
        end = float(sf) / fps + float(frames) / fps
        lines.append(f"{n}\n{_srt_ts(start)} --> {_srt_ts(end)}\n{text}\n")
    if lines:
        code = CURRENT["episode"] or EP_NAME
        srt = od / f"{code}_字幕.srt"
        srt.write_text("\n".join(lines), encoding="utf-8")
        made["subtitle_file"] = srt.name
        made["subtitle_lines"] = n
        ep.setdefault("delivery", {})["subtitle_file"] = srt.name

    # --- 封面：优先从成片截帧（有 ffmpeg 时）；否则用首帧静帧兜底（纯标准库） ---
    code = CURRENT["episode"] or EP_NAME
    cover = od / f"{code}_封面.png"
    films = sorted([f for f in od.glob("*.mp4")], key=lambda f: f.stat().st_mtime)
    ffmpeg_ok = False
    if films:
        for ff in (getattr(CFG, "FFMPEG", None), "ffmpeg"):
            if not ff:
                continue
            try:
                subprocess.run(
                    [ff, "-y", "-ss", "1", "-i", str(films[-1]),
                     "-frames:v", "1", str(cover)],
                    capture_output=True, timeout=60)
                if cover.exists() and cover.stat().st_size > 0:
                    ffmpeg_ok = True
                    break
            except Exception:
                pass
    if not ffmpeg_ok:
        import shutil as _sh
        cand = None
        for s in _flat_segments(ep):
            fn = (s.get("first_frame") or {}).get("file")
            if fn and (STILLS / fn).exists():
                cand = STILLS / fn
                break
        if cand is None and STILLS.exists():
            pics = sorted([x for x in STILLS.glob("*")
                           if x.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")])
            cand = pics[0] if pics else None
        if cand:
            _sh.copy2(cand, cover)
            made["cover_source"] = "首帧静帧（容器无 ffmpeg）"
        else:
            made["cover_error"] = "无 ffmpeg 且找不到首帧静帧"
    if cover.exists() and cover.stat().st_size > 0:
        made["cover_image"] = cover.name
        ep.setdefault("delivery", {})["cover_image"] = cover.name
    if made:
        write_json_atomic(ep_json_path(), ep)
    return made


def build_export_package():
    """打包一个可直接交付的 ZIP：成片 + 字幕 + 封面 + 制作报告。

    为什么要有这个：之前「发布」页只能单独下载 mp4、单独下载 srt，
    普通用户要自己拼这几个文件才能拿去投稿。
    """
    import zipfile
    ep = episode()
    od = out_dir()
    code = CURRENT["episode"] or EP_NAME
    proj = CURRENT["project"] or code
    films = sorted(od.glob("*.mp4"), key=lambda f: f.stat().st_mtime) if od.exists() else []
    if not films:
        raise RuntimeError("还没有成片，先跑「拼接」")

    dl = ep.get("delivery") or {}
    zip_path = od / f"{proj}_{code}_交付包.zip"
    items = []
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        film = films[-1]
        z.write(film, arcname=f"成片/{film.name}")
        items.append(film.name)

        srt = od / (dl.get("subtitle_file") or "")
        if dl.get("subtitle_file") and srt.exists():
            z.write(srt, arcname=f"字幕/{srt.name}")
            items.append(srt.name)

        cover = od / (dl.get("cover_image") or "")
        if dl.get("cover_image") and cover.exists():
            z.write(cover, arcname=f"封面/{cover.name}")
            items.append(cover.name)

        # 制作报告：让投稿方/自己知道这片的规格和内容
        segs, total = segments()
        spec = ep.get("spec") or {}
        shots = ep.get("shots") or []
        report = [
            f"剧集：{ep.get('episode', {}).get('title', code)}（{proj} / {code}）",
            f"题材：{(ep.get('style') or {}).get('genre', '未标注')}",
            f"一句话故事：{(ep.get('outline') or {}).get('logline', '')}",
            "",
            f"画幅：{spec.get('width')}×{spec.get('height')}  帧率：{spec.get('render_fps') or spec.get('fps')}",
            f"时长：{round(total / 24.0, 1)} 秒 / {total} 帧",
            f"镜头数：{len(shots)}  段落数：{len(segs)}",
            f"容器/编码：{dl.get('container', 'mp4')} / {dl.get('video_codec', 'h264')}",
            f"音频：{dl.get('audio_codec', 'aac')}  BGM 上限：{dl.get('bgm_lufs', '-24')} LUFS",
            "",
            "台词表：",
        ]
        for s in shots:
            t = (s.get("text") or "").strip()
            if not t:
                continue
            report.append(f"  [{s.get('key')}] {s.get('character_id') or '旁白'}：{t}")
        report.append("")
        report.append("AI 生成内容，需人工复核后发布。")
        z.writestr("制作报告.txt", "\n".join(report))

    return {"file": zip_path.name, "path": str(zip_path),
            "size": zip_path.stat().st_size, "items": items,
            "url": f"/media/film/{zip_path.name}"}


def delivery_page():
    """发布页：成片版本 + 交付规格 + 缺口。"""
    ep = episode()
    films = []
    if OUT_DIR.exists():
        for f in sorted(OUT_DIR.glob("*.mp4")):
            films.append({"name": f.name, "size": f.stat().st_size,
                          "mtime": time.strftime("%m-%d %H:%M", time.localtime(f.stat().st_mtime)),
                          "url": f"/media/film/{f.name}"})
    films.sort(key=lambda x: x["mtime"], reverse=True)
    return {
        "films": films,
        "delivery": ep.get("delivery", {}),
        "spec": ep.get("spec", {}),
        "gaps": ep.get("gaps", {}),
        "audio_master": ep.get("audio_master", {}),
        "accept_profiles": ep.get("accept_profiles", {}),
    }


def voice_page():
    """配音页：台词段的 TTS 资产台账 + Phosphene TTS 能力。

    配音是六模块里的一环，不能省。数据来自镜头表的 audio 段
    （WAV 文件名 + md5 是唯一权威关联，不靠镜号/句号反查）。
    """
    st = shot_table()
    segs = st.get("segments") or []
    reg = st.get("wav_registry") or {}

    rows = []
    for s in segs:
        a = s.get("audio")
        if not a:
            continue
        fn = a["wav"]
        p = AUDIO_DIR / fn
        on_disk = p.exists()
        md5_ok = None
        if on_disk and a.get("md5"):
            import hashlib
            h = hashlib.md5()
            with open(p, "rb") as f:
                for blk in iter(lambda: f.read(1 << 20), b""):
                    h.update(blk)
            md5_ok = (h.hexdigest() == a["md5"])
        rows.append({
            "seg": s.get("id"),
            "shot": s.get("shot"),
            "src": s.get("src"),
            "file": fn,
            "line": a.get("line") or "",
            "md5": a.get("md5"),
            "md5_ok": md5_ok,
            "exists": on_disk,
            "size": p.stat().st_size if on_disk else 0,
            "url": f"/media/audio/{urllib.parse.quote(fn)}" if on_disk else None,
            "wav_frames": a.get("wav_frames"),
            "slot_frames": a.get("slot_frames"),
            "tail_pad_frames": a.get("tail_pad_frames"),
            "sec": round(s.get("frames", 0) / float(FPS), 3),
        })

    ph = EA.phosphene_status()
    speech = EA.speech_capabilities()
    total_wav = len(reg)
    ok = sum(1 for r in rows if r["md5_ok"])
    return {
        "rows": rows,
        "counts": {
            "segments_with_audio": len(rows),
            "wav_registry": total_wav,
            "md5_verified": ok,
            "md5_failed": len(rows) - ok,
            "missing": sum(1 for r in rows if not r["exists"]),
        },
        "audio_master": episode().get("audio_master", {}),
        "tts_engine": {
            "name": "Phosphene speech（speech/base + customvoice）",
            "online": ph.get("online"),
            "api": ph.get("api"),
            "can_do": speech.get("can_do"),
            "limits": speech.get("limits"),
            "note": speech.get("note"),
        },
        "warnings": [
            "音频不出 Phosphene：出词在面板里做，平台只读回 WAV 与 md5",
        ] if rows else ["本集没有带台词的段"],
    }


def render_page():
    """渲染模块：引擎状态 + 队列 + 待渲段 + 并发守卫。

    渲染是小时级任务，不能同步等；所以这里只给状态与可提交清单，
    真正的提交走 POST /api/action（异步）。
    """
    ep = episode()
    st = shot_table()
    segs, total = segments()
    ov = EA.engine_overview()
    ph = ov.get("phosphene") or {}
    cf = ov.get("comfyui") or {}

    todo = [s for s in segs if s["_state"] == "todo"]
    done = [s for s in segs if s["_state"] == "done"]
    static = [s for s in segs if s["_state"] == "static"]

    # 缺口：needs_decision_static 是"要不要换动态素材"的待拍板项，
    # needs_new_asset 是必须新渲的（片尾黑场 → 悬念镜头）。
    gaps = ep.get("gaps") or {}

    return {
        "engines": ov,
        "capabilities": EA.capabilities(),
        "concurrency": {
            "guard": "POST /api/action 已有动作在跑时返回 409",
            "current": snapshot(),
        },
        "queue": {
            "running": ph.get("running"),
            "queue_len": ph.get("queue"),
            "current_job": ph.get("current"),
            "h3_history": ph.get("h3_history"),
            "h3_done": ph.get("h3_done"),
        },
        "counts": {
            "done": len(done),
            "todo": len(todo),
            "static": len(static),
            "total": len(segs),
        },
        "todo_segments": [{
            "id": s.get("id"), "shot": s.get("shot"), "src": s.get("src"),
            "content": s.get("content"), "frames": s.get("frames"),
            "first_frame": (s.get("first_frame") or {}).get("file"),
            "notes": s.get("notes"),
        } for s in todo],
        "gaps": gaps,
        "comfyui_note": cf.get("note") or "",
        "comfyui_online": cf.get("online"),
    }


def timeline_from_segments(segs):
    """从 39 段派生画面轨（按镜聚合）。

    为什么不用 episode.json 里的 timeline 字段：
      那个字段是早期从「剪辑稿.md §3」解析出来的，而 §3 的 beat 标签**已被证明不可信**
      ——同一个「句4」在 EP01 出现三次（镜1句4a/4b、镜2句4、镜3句4），
      按字面匹配会把镜2的画外音挂到镜1头上（实测发生过）。
      merge_segments.py 的铁律 5 明确写了「不解析剪辑稿 §3，画面时间轴一律由 39 段派生」。

      所以这里以镜头表（39 段，帧级）为唯一权威来源重新派生。
    """
    by_scene = {}
    for s in segs:
        by_scene.setdefault(str(s.get("shot")), []).append(s)

    scenes = []
    for sk in sorted(by_scene, key=lambda x: int(x) if x.isdigit() else 99):
        ss = by_scene[sk]
        beats = []
        for s in ss:
            a = s.get("asset") or {}
            beats.append({
                "id": s.get("id"),
                "start_frame": s.get("start_frame"),
                "end_frame": s.get("end_frame"),
                "frames": s.get("frames"),
                "duration_sec": s.get("_sec"),
                "kind": s.get("src"),
                "label": s.get("content") or "",
                "motion": s.get("motion") or "",
                "state": s.get("_state"),
                "asset_status": a.get("status") or "",
                "episode_shot_key": None,
            })
        scenes.append({
            "scene_id": sk,
            "title": ss[0].get("shot_name") or f"镜{sk}",
            "declared_total_sec": round(sum(x.get("frames", 0) for x in ss) / 24.0, 3),
            "parsed_total_sec": round(sum(x.get("frames", 0) for x in ss) / 24.0, 3),
            "beats": beats,
        })

    return {
        "source": "03-分镜/EP01-镜头表.json（39 段，帧级）",
        "note": "画面轨由 39 段派生。不用剪辑稿 §3 的 beat 标签——它已被证明不可信"
                "（同一「句4」在 EP01 出现三次，按字面匹配会张冠李戴）。",
        "scenes": scenes,
    }


def edit_page():
    """剪辑模块：时间轴 + 素材顺序 + 成片版本 + 合并状态。

    「合并」= 跑 merge_segments.py 出 episode.json 派生产物。
    任务书要求**两步分开、每步回读**，所以这里把
    「读镜头表」和「写 episode.json」列成两个独立步骤，各带回读说明。
    """
    ep = episode()
    st = shot_table()
    segs, total = segments()
    films = []
    if OUT_DIR.exists():
        for f in sorted(OUT_DIR.glob("*.mp4")):
            films.append({"name": f.name, "size": f.stat().st_size,
                          "mtime": time.strftime("%m-%d %H:%M", time.localtime(f.stat().st_mtime)),
                          "url": f"/media/film/{f.name}"})
    films.sort(key=lambda x: x["mtime"], reverse=True)

    shots = ep.get("shots") or []
    flat = [x for sh in shots for x in (sh.get("segments") or [])]
    merged = {
        "shots": len(shots),
        "segments_flat": len(flat),
        "total_frames": sum(x.get("frames", 0) for x in flat),
        "last_end": max((x.get("end_frame", -1) for x in flat), default=-1),
    }

    return {
        "timeline": timeline_from_segments(segs),
        "segments": [{
            "id": s.get("id"), "shot": s.get("shot"), "src": s.get("src"),
            "start_frame": s.get("start_frame"), "frames": s.get("frames"),
            "end_frame": s.get("end_frame"), "state": s["_state"],
            "transition": (s.get("transition") or {}).get("type", "cut"),
        } for s in segs],
        "total_frames": total,
        "films": films,
        "merge_state": merged,
        "merge_steps": [
            {"step": 1, "name": "读镜头表 → 合并",
             "cmd": "python3 平台/引擎/merge_segments.py",
             "readback": "断言：展平 39 段 / 总帧 1437 / 首帧 0 / 末帧 1436 / 有 asset 段 20",
             "note": "镜头表是派生产物；这一步把它并回 episode.json"},
            {"step": 2, "name": "episode.json → 派生镜头表",
             "cmd": "python3 平台/引擎/merge_segments.py --derive",
             "readback": "断言：段数 39 / 总帧 1437 / 帧连续 / 无 duration 字段",
             "note": "产出镜头表，文件头写明「请勿手改」"},
        ],
        "audio_master": ep.get("audio_master", {}),
        "delivery": ep.get("delivery", {}),
    }


def _review_fingerprint(ep):
    """审核结论绑定的内容指纹；内容一变，旧放行自动失效。"""
    import hashlib
    content = {k: v for k, v in ep.items() if k != "review"}
    raw = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _review_is_approved(ep):
    review = ep.get("review") or {}
    return review.get("status") == "approved" and review.get("content_hash") == _review_fingerprint(ep)



# ---------------- 审核页预览：每镜首帧 / 渲染片 / 配音 ----------------
_PROD_ROOTS = [
    "/Users/gordon/Library/Application Support/Phosphene/outputs",
    "/Volumes/SSD-HFS/Phosphene Models",
]


def _media_url(p):
    """把一个磁盘路径映射成页面能直接用的 /media/... URL；映射不了返回 None。"""
    if not p:
        return None
    p = str(p)
    real = os.path.realpath(p)
    for cand in (p, real):
        if not cand or not os.path.isfile(cand):
            continue
        base = os.path.basename(cand)
        for root in _PROD_ROOTS:
            if os.path.dirname(cand) == root or cand.startswith(root + os.sep):
                return "/media/prod/" + urllib.parse.quote(base)
        if cand.startswith(str(ROOT) + os.sep) or cand.startswith(os.path.join(str(ROOT), "")):
            rel = os.path.relpath(cand, str(ROOT))
            ext = os.path.splitext(base)[1].lower()
            if ext in (".png", ".jpg", ".jpeg", ".webp"):
                kind = "still"
            elif ext in (".wav", ".mp3", ".m4a", ".flac"):
                kind = "audio"
            else:
                kind = "film"
            return f"/media/{kind}/" + urllib.parse.quote(base)
    return None


def _shot_preview(sh):
    """单镜预览：首帧（图）+ 渲染片（video）+ 台词音（audio）。字段都来自 episode.json。"""
    v = sh.get("video") or {}
    vo = sh.get("voice") or {}
    ff = v.get("first_frame") or ""
    ff_abs = ff if os.path.isabs(ff) else os.path.join(str(ROOT), ff)
    clip = v.get("clip_file") or ""
    clip_abs = clip if os.path.isabs(clip) else os.path.join(str(ROOT), clip) if clip else ""
    au = vo.get("tts_file") or ""
    au_abs = au if os.path.isabs(au) else os.path.join(str(ROOT), au) if au else ""
    return {
        "still": _media_url(ff_abs),
        "clip": _media_url(clip_abs) if clip_abs else None,
        "audio": _media_url(au_abs) if au_abs else None,
        "text": sh.get("text") or "",
        "dur": sh.get("duration_sec"),
        "clip_seconds": v.get("clip_seconds"),
    }


def acceptance_page():
    """验收页：交付硬校验。静止帧占比 / 音画偏差 / 编码规格。

    判据不在这里重新定义 —— 唯一来源是 accept_profiles / accept_thresholds，
    这里只负责把当前素材量出来，与阈值比对，给出通过与否。
    """
    st = shot_table()
    ep = episode()
    prof = ep.get("accept_profiles") or {}
    default = prof.get("default") or {}
    thr = ep.get("accept_thresholds") or {}

    segs, total = segments()
    films = []
    if OUT_DIR.exists():
        for f in sorted(OUT_DIR.glob("*.mp4")):
            films.append({"name": f.name, "size": f.stat().st_size,
                          "mtime": time.strftime("%m-%d %H:%M", time.localtime(f.stat().st_mtime)),
                          "url": f"/media/film/{f.name}"})

    checks = []
    for k in ("blk_max_min", "scale_max", "static_frame_ratio_max"):
        info = thr.get(k) or {}
        checks.append({
            "key": k,
            "label": k,
            "threshold": default.get(k, info.get("value")),
            "method": info.get("method"),
            "basis": info.get("basis"),
            "measured": None,      # 需逐段实测，见 /api/acceptance/measure
            "state": "pending",
        })

    lip = thr.get("lipsync") or {}
    ls = ep.get("lipsync") or {}
    lsum = ls.get("summary") or {}
    lhuman = ls.get("human") or {}
    checks.append({
        "key": "lipsync", "label": "口型",
        "threshold": "人眼判定为准（数值脚本只作参考，不作放行闸门）",
        "method": lip.get("method"), "basis": lip.get("status"),
        "measured": (f"人眼：通过 {lsum.get('pass', 0)} / 不通过 {lsum.get('fail', 0)} / 待判 {lsum.get('pending', 0)}"
                     if lsum else None),
        "state": ("known" if lsum and not lsum.get("pending") else
                  ("manual" if not lsum else "pending")),
        "note": ("脚本口径已判定不可靠（同一批片两套脚本结论相反），"
                 "放行只取人眼判定；判不通过才重渲。") if not lsum else None,
    })

    cw = thr.get("clean_window_sec") or {}
    checks.append({
        "key": "clean_window_sec", "label": "干净窗口（拖影）", "threshold": "无量化闸门，需目视",
        "method": cw.get("method"), "basis": cw.get("note"),
        "measured": None, "state": "manual",
    })

    spec = ep.get("spec") or {}
    # 交付规格以**实测成片**为准，不照抄 spec —— spec 里还留着早期的 1080×1920，
    # 而实际交付版是 720×1280。照抄会把错的规格显示成"要求"。
    measured_spec = None
    if films:
        latest = films[0]
        try:
            import subprocess
            pr = subprocess.run(
                ["/opt/homebrew/bin/ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height,nb_frames",
                 "-show_entries", "format=duration",
                 "-of", "json", str(OUT_DIR / latest["name"])],
                capture_output=True, text=True, timeout=30)
            j = json.loads(pr.stdout or "{}")
            v = (j.get("streams") or [{}])[0]
            measured_spec = {
                "width": v.get("width"), "height": v.get("height"),
                "frames": v.get("nb_frames"),
                "duration_sec": round(float((j.get("format") or {}).get("duration", 0)), 3),
                "file": latest["name"],
            }
        except Exception as e:
            measured_spec = {"error": f"{type(e).__name__}: {e}"}

    checks.append({
        "key": "spec", "label": "编码规格",
        "threshold": f"{spec.get('width')}×{spec.get('height')}@{spec.get('render_fps')} h264/aac（spec 声明）",
        "method": "ffprobe 实测成片", "basis": "交付版规格",
        "measured": (f"{measured_spec.get('width')}×{measured_spec.get('height')} @ {measured_spec.get('frames')}f / {measured_spec.get('duration_sec')}s"
                     if measured_spec and "width" in measured_spec else None),
        "state": "known" if measured_spec and "width" in measured_spec else "pending",
        "note": ("实测取自 %s。spec 字段仍是早期值 %s×%s，与实测不一致，需拍板后统一。"
                 % (measured_spec.get("file"), spec.get("width"), spec.get("height"))
                 if measured_spec and "width" in measured_spec else None),
    })

    am = ep.get("audio_master") or {}
    checks.append({
        "key": "av_offset", "label": "音画偏差",
        "threshold": "max_offset_ms ≤ 0",
        "method": "成片实测解码音视频时长差",
        "basis": "音轨母版对齐", "measured": am.get("max_offset_ms"),
        "state": "known" if am.get("max_offset_ms") is not None else "pending",
    })

    return {
        "checks": checks,
        "films": films,
        "delivery": ep.get("delivery", {}),
        "spec": spec,
        "audio_master": am,
        "gaps": ep.get("gaps", {}),
        "profiles": prof,
        "review": dict(ep.get("review") or {"status": "pending", "history": []},
                       stale=bool((ep.get("review") or {}).get("status") == "approved" and not _review_is_approved(ep))),
        "shots_review": [{
            "key": str(sh.get("key")),
            "type": sh.get("type"),
            "text": (sh.get("text") or ""),
            "speaker": ((sh.get("voice") or {}).get("character_id") or sh.get("character_id") or ""),
            "review": ((ep.get("review") or {}).get("shots") or {}).get(str(sh.get("key")),
                       {"status": "pending"}),
            "lipsync": (lhuman.get(str(sh.get("key"))) or
                        ({"status": "pending"} if sh.get("type") == "dialogue" else None)),
            "lip_script": ((ls.get("script") or {}).get(str(sh.get("key"))) or {}),
            "preview": _shot_preview(sh),
            "scene": sh.get("scene_id"),
            "frames": (int(sh.get("end_frame") or 0) - int(sh.get("start_frame") or 0) + 1),
        } for sh in (ep.get("shots") or [])],
        "lipsync": {"summary": lsum, "script_note": "数值读数仅供参考，不作放行依据"},
        "fix_pages": {
            "blk_max_min": "segments", "scale_max": "segments",
            "static_frame_ratio_max": "segments", "lipsync": "voice",
            "clean_window_sec": "segments", "spec": "delivery", "av_offset": "voice",
        },
        "segments_total": len(segs),
        "total_frames": total,
        "note": "「实测」列为空表示尚未对本集素材逐段复算；阈值与计算方式只有一份来源（accept_thresholds）。",
    }


def per_shot_review(key, status, comment):
    """逐镜审核：结论写进 review.shots（review 指纹已排除整块，不影响整集放行）。
    status: approved / rejected / pending。"""
    allowed = {"approved", "rejected", "pending"}
    if status not in allowed:
        raise ValueError(f"未知审核状态 {status}")
    key = str(key)
    ep = episode()
    if not any(str(sh.get("key")) == key for sh in (ep.get("shots") or [])):
        raise ValueError(f"没有镜 {key}")
    if status == "rejected" and not str(comment or "").strip():
        raise ValueError("驳回必须填写原因")
    review = ep.setdefault("review", {})
    shots = review.setdefault("shots", {})
    shots[key] = {"status": status, "comment": str(comment or "").strip(),
                  "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    write_json_atomic(ep_json_path(), ep)
    return shots[key]


def lipsync_review(key, status, comment, reviewer="human:local"):
    """口型人眼判定：写 episode.json.lipsync.human。

    规则（ican 2026-12-02 拍板）：最终结果以人眼判定为准，数值脚本只作参考。
    所以这里只接受人给的结论，不采信任何自动读数；脚本读数单独存在
    lipsync.script.readings 里，永远不影响放行。
    status: pass / fail / pending。
    """
    allowed = {"pass", "fail", "pending"}
    if status not in allowed:
        raise ValueError(f"未知判定 {status}（只允许 pass/fail/pending）")
    key = str(key)
    ep = episode()
    shots = ep.get("shots") or []
    sh = next((x for x in shots if str(x.get("key")) == key), None)
    if sh is None:
        raise ValueError(f"没有镜 {key}")
    if sh.get("type") != "dialogue":
        raise ValueError(f"镜 {key} 不是对白镜，无需判口型")
    if status == "fail" and not str(comment or "").strip():
        raise ValueError("判不通过必须写原因（重渲还是改音频）")
    ls = ep.setdefault("lipsync", {"script": {}, "human": {}})
    ls.setdefault("script", {})
    ls.setdefault("human", {})
    ls["human"][key] = {"status": status, "by": str(reviewer),
                        "note": str(comment or "").strip(),
                        "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    dial = [str(x.get("key")) for x in shots if x.get("type") == "dialogue"]
    ls["summary"] = {
        "dialogue": len(dial),
        "pass": sum(1 for k in dial if (ls["human"].get(k) or {}).get("status") == "pass"),
        "fail": sum(1 for k in dial if (ls["human"].get(k) or {}).get("status") == "fail"),
        "pending": sum(1 for k in dial
                       if (ls["human"].get(k) or {}).get("status") not in ("pass", "fail")),
        "rule": "人眼判定为准，数值脚本只作参考",
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    write_json_atomic(ep_json_path(), ep)
    return {"key": key, "human": ls["human"][key], "summary": ls["summary"]}


def apply_review(payload):
    """写入人工审核结论，返回回读后的 review；失败抛 ValueError。"""
    status = str(payload.get("status") or "").strip()
    allowed = {"pending", "approved", "rejected", "changes_requested"}
    if status not in allowed:
        raise ValueError(f"未知审核状态 {status}")
    comment = str(payload.get("comment") or "").strip()
    if status in ("rejected", "changes_requested") and not comment:
        raise ValueError("驳回或待修改时必须填写原因")
    ep = episode()
    old = ep.get("review") or {}
    history = list(old.get("history") or [])
    reviewer = str(payload.get("reviewer") or "human:local")
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    history.append({"status": status, "comment": comment, "reviewer": reviewer, "at": now})
    ep["review"] = {"status": status, "comment": comment, "reviewer": reviewer,
                    "updated_at": now, "history": history[-50:],
                    "content_hash": _review_fingerprint(ep)}
    pth = ep_json_path()
    write_json_atomic(pth, ep)
    back = load_json(pth, {}) or {}
    if (back.get("review") or {}).get("status") != status:
        raise RuntimeError("审核状态回读校验失败")
    return back.get("review")


# ---------------- DB 账本接线（四张表）----------------

def _db_ctx(proj=None, ep_code=None):
    """把「项目代号 + 集号」解析成库里的 project_id / episode_id。

    四张表（render_jobs / assets / deliveries / acceptance_results）都用
    数字 id 外键，而平台上下文是代号 —— 这里做一次映射。

    **无上下文时返回 (None, None)，不猜。**
    之前兜底取 `projects[0]`，而 list_projects() 按 created_at DESC 排序，
    projects[0] 是**最新建的项目**（实测是 WK-002 而非 NOIR），
    于是默认上下文指向别人/别的项目 —— 页面显示的是别的集的数据，
    而用户以为看的是当前集（2026-12-02 实测）。
    没选项目就说没选，别猜。

    列名坑：list_projects() 走视图 v_project_overview，项目名列是
    **project_name**（不是 projects 表的 name）；视图把 name 改名了，
    取错列会永远匹配不上（2026-12-02 实测）。
    """
    proj = proj or CURRENT["project"] or ""
    ep_code = ep_code or CURRENT["episode"] or ""
    if not proj or not ep_code:
        return None, None
    projects = DB.list_projects() or []
    pid = eid = None
    for row in projects:
        nm = row.get("project_name") or row.get("name")
        if str(nm or "") == str(proj):
            pid = row.get("project_id") or row.get("id")
            break
    if pid is None:
        return None, None
    for row in (DB.list_episodes(pid) or []):
        if str(row.get("code") or "") == str(ep_code):
            eid = row.get("id")
            break
    return pid, eid


def render_jobs_page():
    """渲染明细页：render_jobs 表（单条渲染 ↔ 引擎 job id）。

    分工（§六 v3 Q2）：jobs = 流程级批次，render_jobs = 单条渲染明细。
    一对一的情况下只写 render_jobs，jobs.external_* 保持 none/NULL ——
    不许两边记同一个 Phosphene job id。
    """
    pid, eid = _db_ctx()
    rows = DB.list_render_jobs(episode_id=eid) if eid else []
    out = []
    for r in rows:
        out.append({
            "id": r.get("id"), "engine": r.get("engine"), "task_type": r.get("task_type"),
            "shot_ref": r.get("shot_ref"), "segment_ref": r.get("segment_ref"),
            "tier": r.get("tier"), "external_job_id": r.get("external_job_id"),
            "duration_sec": r.get("duration_sec"), "cost_credits": r.get("cost_credits"),
            "status": r.get("status"), "error": r.get("error"),
            "started_at": r.get("started_at"), "finished_at": r.get("finished_at"),
            "job_row_id": r.get("job_row_id"),
            "params": r.get("params"),
        })
    counts = {}
    for r in out:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"rows": out, "counts": counts, "total": len(out),
            "episode_id": eid, "project_id": pid,
            "note": "render_jobs = 单条渲染明细；jobs = 流程级批次（external_* 保持 none，不双写）"}


def assets_ledger_page():
    """资产台账页：assets 表（静帧/音频/角色/场景）。

    分工（§六 v3 Q3）：ref_id = 文件名带扩展名；角色/场景用逻辑名；
    成片 mp4 不进 assets，走 deliveries。
    """
    pid, eid = _db_ctx()
    rows = DB.list_assets(project_id=pid) if pid else []
    out = []
    for r in rows:
        out.append({
            "id": r.get("id"), "kind": r.get("kind"), "ref_id": r.get("ref_id"),
            "display_name": r.get("display_name"), "file_path": r.get("file_path"),
            "md5": r.get("md5"), "bytes": r.get("bytes"),
            "episode_id": r.get("episode_id"), "meta": r.get("meta"),
            "created_at": r.get("created_at"),
        })
    counts = {}
    for r in out:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    return {"rows": out, "counts": counts, "total": len(out),
            "project_id": pid, "episode_id": eid,
            "note": "成片不在本表，走 deliveries；ref_id=文件名带扩展名，角色/场景用逻辑名"}


def deliveries_page():
    """交付页：deliveries 表（成片版本 + 最终版标记）。"""
    pid, eid = _db_ctx()
    rows = DB.list_deliveries(eid) if eid else []
    out = []
    for r in rows:
        out.append({
            "id": r.get("id"), "file_path": r.get("file_path"), "md5": r.get("md5"),
            "bytes": r.get("bytes"), "width": r.get("width"), "height": r.get("height"),
            "frames": r.get("frames"), "duration_sec": r.get("duration_sec"),
            "is_final": r.get("is_final"), "created_at": r.get("created_at"),
        })
    return {"rows": out, "total": len(out), "episode_id": eid, "project_id": pid,
            "final_count": sum(1 for r in out if r["is_final"]),
            "note": "成片索引表；二进制在磁盘，这里只存路径 + md5 + 规格"}


def acceptance_ledger_page():
    """验收快照页：acceptance_results 表（**测量快照**，不是权威）。

    分工（§六 v3 Q1）：episode.json 是唯一事实源；
    本表只存实测快照，status 用机器词表 pass/fail/pending/manual；
    人工结论 approved/rejected 不进本表。冲突一律以 json 为准。
    """
    pid, eid = _db_ctx()
    rows = DB.list_acceptance(eid) if eid else []
    out = []
    for r in rows:
        out.append({
            "id": r.get("id"), "check_key": r.get("check_key"), "label": r.get("label"),
            "threshold": r.get("threshold"), "measured": r.get("measured"),
            "status": r.get("status"), "method": r.get("method"), "note": r.get("note"),
            "delivery_id": r.get("delivery_id"), "checked_at": r.get("checked_at"),
        })
    # 人工结论（从 episode.json 读，只读展示，不进库）
    ep = episode()
    human = {}
    for k, v in ((ep.get("review") or {}).get("shots") or {}).items():
        human[str(k)] = {"status": v.get("status"), "comment": v.get("comment"),
                         "at": v.get("at"), "kind": "review"}
    for k, v in ((ep.get("lipsync") or {}).get("human") or {}).items():
        human[str(k)] = {"status": v.get("status"), "comment": v.get("note"),
                         "at": v.get("at"), "kind": "lipsync"}
    counts = {}
    for r in out:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"rows": out, "counts": counts, "total": len(out),
            "episode_id": eid, "project_id": pid,
            "human_review": human,
            "note": "本表=测量快照；人工结论以 episode.json 为准（approved/rejected 不入本表）"}


# ---------------- 动作 ----------------

ACTION_LOCK = threading.Lock()
ACTION_STATE = {"running": False, "action": "", "started": "", "log": [], "rc": None,
                "job_id": None}


def _ensure_db_episode(project, ep_code):
    """确保当前集在 MySQL 有索引行，返回 episode_id；DB 不可用时返回 None。"""
    try:
        root_rel = os.path.relpath(project_dir(project), ROOT)
        prow = DB.get_project_by_root(root_rel)
        ep = episode()
        ee = ep.get("episode") or {}
        if not prow:
            DB.create_project(project, root_rel, title=ee.get("series_title") or project,
                              platform=ee.get("platform") or "红果短剧",
                              total_episodes=int(ee.get("total_episodes") or 30),
                              width=int((ep.get("spec") or {}).get("width") or 1080),
                              height=int((ep.get("spec") or {}).get("height") or 1920),
                              fps=int((ep.get("spec") or {}).get("fps") or 25),
                              render_fps=int((ep.get("spec") or {}).get("render_fps") or 24),
                              created_by="human:local")
            prow = DB.get_project_by_root(root_rel)
        if not prow:
            return None
        try:
            ep_no = int(ee.get("ep_no"))
        except Exception:
            import re
            m = re.search(r"(\d+)", ep_code)
            ep_no = int(m.group(1)) if m else 1
        segs, total = segments()
        return DB.upsert_episode(
            prow["id"], ep_no, os.path.relpath(ep_json_path(), ROOT),
            code=ep_code, title=ee.get("title") or ep_code,
            status="rendering" if any(s["_state"] == "todo" for s in segs) else "editing",
            stage="workbench", shot_table=os.path.relpath(SHOT_TABLE, ROOT),
            frames_total=total, segments_total=len(segs),
            audio_master=(ep.get("audio_master") or {}).get("file"),
            duration_sec=round(total / 24.0, 3))
    except Exception:
        return None


def _action_log(message, level="info"):
    with ACTION_LOCK:
        ACTION_STATE["log"].append(message)
        job_id = ACTION_STATE.get("job_id")
    if job_id:
        try:
            DB.add_job_event(job_id, message, level)
        except Exception:
            pass


def start_stage(project, ep_code, stage, params):
    """后台跑一个阶段：内存状态给实时抽屉，MySQL jobs 给持久任务中心。"""
    with ACTION_LOCK:
        if ACTION_STATE["running"]:
            return False, f"已有动作在跑：{ACTION_STATE['action']}"
        ACTION_STATE.update({"running": True,
                             "action": f"{project}/{ep_code} · {stage}",
                             "started": time.strftime("%H:%M:%S"),
                             "log": [], "rc": None, "job_id": None})

    job_id = None
    try:
        eid = _ensure_db_episode(project, ep_code)
        if eid:
            job_id = DB.create_job(eid, stage, {"_entry": "stage", "project": project,
                                                "episode": ep_code, "stage": stage,
                                                "params": params or {}})
            with ACTION_LOCK:
                ACTION_STATE["job_id"] = job_id
            DB.update_job(job_id, status="running")
            DB.add_job_event(job_id, f"开始 {project}/{ep_code} · {stage}")
    except Exception:
        job_id = None

    def worker():
        rc = 0
        # 流水线在子进程里跑，靠这个环境变量把任务 id 带进去，
        # 让 generation_calls 能挂到任务中心的那一条任务上。
        old_job_env = os.environ.get("PLATFORM_JOB_ID")
        if job_id:
            os.environ["PLATFORM_JOB_ID"] = str(job_id)
        try:
            _action_log(f"→ {stage}  {project}/{ep_code}")
            if params:
                _action_log(f"  参数 {json.dumps(params, ensure_ascii=False)}")
            r = run_stage(project, ep_code, stage, params)
            _action_log("✓ 完成：" + json.dumps(r, ensure_ascii=False)[:1500])
        except Exception as e:
            rc = 1
            # 带上出错位置，别只留一行类型名，否则只能靠猜
            import traceback
            tb = traceback.extract_tb(e.__traceback__)
            where = ""
            for fr in reversed(tb):
                if fr.filename.endswith("服务端.py") or "/v2/" in fr.filename:
                    where = f"（{os.path.basename(fr.filename)}:{fr.lineno} {fr.name}）"
                    break
            _action_log(f"✗ {type(e).__name__}: {e}{where}", "error")
        finally:
            if job_id:
                if old_job_env is None:
                    os.environ.pop("PLATFORM_JOB_ID", None)
                else:
                    os.environ["PLATFORM_JOB_ID"] = old_job_env
            with ACTION_LOCK:
                ACTION_STATE["running"] = False
                ACTION_STATE["rc"] = rc
                done_job_id = ACTION_STATE.get("job_id")
            if done_job_id:
                try:
                    DB.update_job(done_job_id, status="succeeded" if rc == 0 else "failed", rc=rc)
                except Exception:
                    pass

    threading.Thread(target=worker, daemon=True).start()
    return True, f"已启动 {stage}"


def snapshot():
    with ACTION_LOCK:
        return {k: (list(v) if isinstance(v, list) else v) for k, v in ACTION_STATE.items()}


def start_action(name, payload=None):
    payload = payload or {}
    with ACTION_LOCK:
        if ACTION_STATE["running"]:
            return False, "已有动作在跑"
        ACTION_STATE.update({"running": True, "action": name,
                             "started": time.strftime("%H:%M:%S"), "log": [], "rc": None})

    def worker():
        try:
            if name == "sync":
                for script in ("台账-回填.py", "merge_segments.py"):
                    p = ENGINE_DIR / script
                    if not p.exists():
                        ACTION_STATE["log"].append(f"跳过 {script}（不存在）")
                        continue
                    ACTION_STATE["log"].append(f"$ {script}")
                    pr = subprocess.run([PY, str(p)], cwd=str(ROOT), capture_output=True,
                                        text=True, timeout=300)
                    ACTION_STATE["log"].append((pr.stdout or "")[-3000:] +
                                              (("\n[stderr]\n" + pr.stderr[-1500:]) if pr.stderr else ""))
                    if pr.returncode != 0:
                        ACTION_STATE["rc"] = pr.returncode
                        break

            elif name == "render":
                # 按段渲染：只渲 todo 段，落到 Phosphene
                segs, _ = segments()
                todo = [s for s in segs if s["_state"] == "todo"]
                only = payload.get("segments") or []
                if only:
                    todo = [s for s in todo if s.get("id") in only]
                if not todo:
                    ACTION_STATE["log"].append("没有待渲段")
                    ACTION_STATE["rc"] = 0
                else:
                    st = shot_table()
                    prompts = {}
                    ep = episode()
                    for sh in ep.get("shots") or []:
                        prompts[str(sh.get("scene_id"))] = (sh.get("video") or {}).get("prompt") or ""
                    ACTION_STATE["log"].append(f"待渲 {len(todo)} 段：{[s['id'] for s in todo]}")
                    for s in todo:
                        ff = (s.get("first_frame") or {}).get("file")
                        img = str(STILLS / ff) if ff else ""
                        wav = ""
                        for w in (st.get("wav_registry") or {}):
                            pass
                        # 从镜头的 voice.tts_file 找音频
                        for sh in ep.get("shots") or []:
                            tf = (sh.get("voice") or {}).get("tts_file")
                            if tf and sh.get("scene_id") == str(s.get("shot")):
                                cand = ROOT / tf
                                if cand.exists():
                                    wav = str(cand)
                                    break
                        if not img or not wav or not os.path.exists(img):
                            ACTION_STATE["log"].append(f"{s['id']} 缺首帧或音频，跳过")
                            continue
                        prompt = prompts.get(str(s.get("shot")), "")
                        ACTION_STATE["log"].append(f"提交 {s['id']} → Phosphene …")
                        jid, err = EA.phosphene_submit(img, wav, prompt)
                        if err:
                            ACTION_STATE["log"].append(f"  {s['id']} 失败：{err}")
                            ACTION_STATE["rc"] = 1
                            break
                        ACTION_STATE["log"].append(f"  {s['id']} job={jid}")
                        time.sleep(1)

            elif name == "concat":
                pr = subprocess.run([PY, str(ROOT / "03-分镜" / "拼成片-H3.py")],
                                    cwd=str(ROOT), capture_output=True, text=True, timeout=3600)
                ACTION_STATE["log"].append((pr.stdout or "")[-4000:] +
                                          (("\n[stderr]\n" + pr.stderr[-2000:]) if pr.stderr else ""))
                ACTION_STATE["rc"] = pr.returncode

            elif name == "tts":
                # 用 Phosphene 的语音模型出配音（音频不出 Phosphene）
                ACTION_STATE["log"].append("TTS 走 Phosphene speech 引擎（speech/base + customvoice）")
                ACTION_STATE["log"].append("提示：Phosphene 未暴露 HTTP TTS 路由，"
                                           "当前用已有 WAV；出词需在面板里做。")
                ACTION_STATE["rc"] = 3

            else:
                ACTION_STATE["rc"] = 2
                ACTION_STATE["log"].append(f"未知动作 {name}")
        except Exception as e:
            ACTION_STATE["rc"] = 1
            ACTION_STATE["log"].append(f"异常：{type(e).__name__}: {e}")
        finally:
            ACTION_STATE["running"] = False

    threading.Thread(target=worker, daemon=True).start()
    return True, f"{name} 已启动"


# ---------------- HTTP ----------------

# ================= 真实动作：直接调 v2 流水线 =================
# 控制台与 v2 服务共用同一份 平台/ 代码与同一个 MySQL，所以这里就地 import
# 流水线，不必绕 HTTP。懒加载：启动时不付这笔开销。
_PL = [None]


def pipeline():
    if _PL[0] is None:
        spec = importlib.util.spec_from_file_location(
            "wf_pipeline", PLATFORM / "v2" / "流水线.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        _PL[0] = m
    return _PL[0]


STAGES = ["大纲", "拆镜头", "角色", "资产", "首帧", "配音",
          "音轨母版", "渲染", "拼接", "验收", "交付"]
STAGES_ORDER = list(STAGES)

# 阶段中文名 → 用户能看懂的解释。
# 普通用户看到「音轨母版」根本不知道是什么，界面上给一句话说明。
STAGE_HELP = {
    "大纲": "AI 写出整部剧的故事大纲和每集梗概",
    "拆镜头": "把这一集拆成一个个镜头（画面 + 台词 + 时长）",
    "角色": "给每个角色生成外形、性格和声音设定",
    "资产": "生成角色的定妆照（标准形象）",
    "首帧": "生成每个镜头的第一帧画面",
    "配音": "用角色的声音把台词念成音频",
    "音轨母版": "把所有台词拼成一条完整的音轨",
    "渲染": "把画面变成会动的视频（最耗时，要用显卡）",
    "拼接": "把镜头和音轨合成一条成片",
    "验收": "自动检查画幅、帧率、编码等硬指标",
    "交付": "登记成片，生成字幕和封面",
    "快速开始": "先生成大纲、分镜、角色卡（不费显卡，几分钟）",
    "制作成片": "从定妆照一路做到成片，不重写剧本（不会覆盖你改的内容）",
    "全流程": "从头到尾把所有步骤跑一遍",
}


def stages_status():
    """按真实产物推断每阶段是否完成（不读 pipeline.stages_done 这类自报字段）。
    返回 [{stage, done, evidence}]，供全流程步骤条显示。"""
    ep = episode()
    segs = _flat_segments(ep)
    assets = ep.get("assets") or {}
    out = []
    done_n = lambda: sum(1 for s in segs
                         if (s.get("asset") or {}).get("status") in ("rendered", "composed"))
    checklist = [
        ("大纲", bool((ep.get("episode") or {}).get("synopsis")
                   or (ep.get("episode") or {}).get("outline")
                   or ep.get("outline")), "梗概/大纲已写"),
        ("拆镜头", len(segs) > 0, f"执行段 {len(segs)} 条"),
        ("角色", len(assets.get("characters") or []) > 0,
         f"角色 {len(assets.get('characters') or [])} 个"),
        ("资产", len(assets.get("stills") or []) > 0 or bool(ep.get("stills_registry")),
         "定妆照/静帧台账存在"),
        ("首帧", bool(segs) and all((s.get("first_frame") or {}).get("file") for s in segs
                                  if s.get("src") in ("a2v", "i2v", "still")),
         "各段首帧齐备"),
        ("配音", sum(1 for s in segs if (s.get("audio") or {}).get("wav")) > 0,
         "存在台词 WAV 段"),
        ("音轨母版", bool((ep.get("audio_master") or {}).get("file")),
         "音轨母版已挂"),
        ("渲染", done_n() > 0 and done_n() >= sum(1 for s in segs
                                                if s.get("src") in ("a2v", "i2v")),
         f"已渲 {done_n()} 段"),
        ("拼接", len(list(out_dir().glob("*.mp4"))) > 0 if out_dir().exists() else False,
         "05-成片 有 mp4"),
        ("验收", (ep.get("review") or {}).get("status") == "approved", "人工已放行"),
        ("交付", bool((ep.get("delivery") or {}).get("file")
                  or (ep.get("delivery") or {}).get("final_file")), "交付已登记"),
    ]
    for stage, ok, ev in checklist:
        out.append({"stage": stage, "done": bool(ok), "evidence": ev})
    return out

# 每个阶段「真能收」的参数（只列底层函数真支持的，不做假表单）
STAGE_PARAMS = {
    "大纲": [{"key": "episodes", "label": "集数", "type": "number", "value": 10}],
    "首帧": [{"key": "tier", "label": "档位", "type": "select",
              "options": ["draft_3s", "draft_10s"], "value": "draft_3s"}],
    "渲染": [{"key": "tier", "label": "档位", "type": "select",
              "options": ["draft_10s", "draft_3s"], "value": "draft_10s"}],
    "拼接": [{"key": "out_name", "label": "输出文件名", "type": "text",
              "value": ""}],
}


def typo_safe(v):
    return v if v in ("output", "input", "temp") else "output"


def run_stage(project, ep_code, stage, params=None):
    """按阶段名调流水线。params 只传该阶段真支持的参数，不塞假的。

    阶段清单只有这一份（STAGES），流水线那边也有一份 ALL_STAGES ——
    之前这里是手写的 11 个 if 分支，加一个阶段要改三处，
    漏一处就出现「界面有按钮、后端没路由」的哑巴按钮。
    现在改成表驱动：新增阶段在 STAGES 加一行即可。
    """
    pl = pipeline()
    prm = params or {}
    code = ep_code
    # 把项目代号交给流水线：仓库里可能有结构相同的 项目/EP01/ 与
    # 项目/NOIR/EP01/，不固定上下文就会读错目录、报「项目不存在」。
    if project:
        try:
            pl.set_project(project)
        except Exception:
            pass

    def ti(k, d=None):
        try:
            return int(prm[k])
        except Exception:
            return d

    # 表驱动：阶段名 → (流水线函数名, 参数抽取器)
    TABLE = {
        "大纲":   ("stage_outline",     lambda: {"episodes": ti("episodes")}),
        "拆镜头": ("stage_shots",       lambda: {}),
        "角色":   ("stage_characters",  lambda: {}),
        "资产":   ("stage_assets",      lambda: {}),
        "首帧":   ("stage_stills",      lambda: {"tier": prm.get("tier") or "draft_3s"}),
        "配音":   ("stage_voice",       lambda: {}),
        "音轨母版": ("stage_audio_master", lambda: {}),
        "渲染":   ("stage_render",      lambda: {"tier": prm.get("tier") or "draft_10s"}),
        "拼接":   ("stage_concat",      lambda: {"out_name": prm.get("out_name") or None}),
        "口型人眼判定": ("stage_lipsync", lambda: {}),
        "验收":   ("stage_acceptance",  lambda: {}),
    }

    if stage in TABLE:
        fn_name, argf = TABLE[stage]
        fn = getattr(pl, fn_name, None)
        if fn is None:
            raise RuntimeError(f"流水线缺少阶段 {stage}")
        return fn(code, **argf())

    if stage == "交付":
        if not _review_is_approved(episode()):
            raise RuntimeError("交付未放行或审核后内容已变化：请先在验收页完成人工审核并选择「通过」")
        return pl.stage_deliver(code)
    if stage == "快速开始":
        # 只跑不烧 GPU 的三步（大纲/分镜/角色卡），几分钟出结果。
        return pl.stage_quickstart(code, episodes=ti("episodes"),
                                   target_seconds=ti("target_seconds"))
    if stage == "制作成片":
        # 从素材做到成片，**不重跑大纲/分镜**，因此不会覆盖用户改过的内容。
        return pl.stage_produce(code, upto=prm.get("upto") or "验收")
    if stage == "全流程":
        # 「全流程」默认只跑到「验收」，**不会**自动交付。
        # 原因：交付要求人工审核通过，普通用户第一集还没看过片，
        # 默认跑到交付必然被门槛拦住并报错，用户会以为整个流程坏了。
        # 停下来让人审片，才是正确的一步。
        upto = prm.get("upto") or "验收"
        if upto == "交付" and not _review_is_approved(episode()):
            raise RuntimeError("交付未放行：请先在验收页完成人工审核并选择「通过」")
        return pl.stage_all(code, upto=upto)
    raise ValueError(f"未知阶段 {stage}")


def new_project(name, title, story, episodes=30, project=None, genre=None,
                target_seconds=None, mode="append", after=None, use_ai=False,
                hook_3s=None, cliffhanger=None):
    """新建项目（或往已有项目里加一集）。

    新建项目时，第一集一律叫 **EP01**，项目代号才是目录名。
    之前把集名与项目名混为一谈（项目 X 的第一集也叫 X），
    导致向导建完项目后找不到 EP01，用户一点就报错。
    """
    pl = pipeline()
    code = (name or "").strip()
    if project and project != code:
        # 在已有项目下新建一集：复用 spec，只写本集的 episode.json
        return _new_episode(pl, project, code, title, story,
                            mode=mode, after=after, use_ai=use_ai,
                            hook_3s=hook_3s, cliffhanger=cliffhanger)
    if not code:
        raise ValueError("项目名不能为空")
    # 新建项目 → 建它的 EP01
    r = pl.stage_create("EP01", title or code, story or "",
                        actor="human:local",
                        total_episodes=int(episodes or 30),
                        project=code, genre=genre)
    if target_seconds:
        # 记住用户填的每集时长，拆镜头时按这个长度切
        try:
            ep = pl.read_json(pl.ep_path("EP01", code))
            if ep:
                ep.setdefault("spec", {})["duration_sec"] = int(target_seconds)
                pl.write_json(pl.ep_path("EP01", code), ep)
        except Exception:
            pass
    return r


# ---------------- 新增剧集：追加 / 插入 ----------------
# 序号只决定「这一集在剧里的位置」，目录名一旦定了就不再改 ——
# 重命名已有目录会让 episode.json、镜头表、素材路径全部失效。
# 插入用 EP02A / EP02B 这样的后缀，排序天然落在 EP02 与 EP03 之间。

def _next_ep_no(proj, eps=None):
    nos = []
    for e in (eps if eps is not None else list_episodes(proj)):
        try:
            nos.append(int(e.get("ep_no") or 0))
        except Exception:
            pass
    return max(nos + [0]) + 1


def _new_ep_code(proj, mode="append", after=None):
    """算下一个可用集号：追加取最大数字 +1，插入用「锚点集 + 字母后缀」。"""
    eps = list_episodes(proj)
    codes = {e["code"] for e in eps}
    if mode == "insert" and after:
        if after not in codes:
            raise ValueError(f"插入位置 {after} 不存在")
        i = 0
        while True:
            cand = f"{after}{chr(65 + i)}" if i < 26 else f"{after}-{i}"
            if cand not in codes:
                return cand
            i += 1
    nums = []
    for c in codes:
        m = re.search(r"(\d+)", c)
        if m:
            nums.append(int(m.group(1)))
    n = (max(nums) if nums else 0) + 1
    while f"EP{n:02d}" in codes:
        n += 1
    return f"EP{n:02d}"


def _ep_brief(proj, code):
    """给 AI 看的单集摘要：代号 / 标题 / 本集剧情。"""
    if not code:
        return ""
    ep = load_json(ep_json_path(code, proj), {}) or {}
    ee = ep.get("episode") or {}
    ol = ep.get("outline") or {}
    syn = ee.get("synopsis") or ol.get("synopsis") or ""
    if not syn:
        for it in (ol.get("episodes") or []):
            try:
                if int(it.get("no") or 0) == int(ee.get("ep_no") or 0):
                    syn = it.get("synopsis") or ""
                    break
            except Exception:
                continue
    return f"{code}《{ee.get('title') or ''}》：{syn[:160]}"


def ai_preview_episode(proj, mode="append", after=None, instruction=""):
    """按前后剧情生成一集新剧情的标题/梗概/钩子（只返回文本，不建集）。

    插入时必须同时看「前一集」和「后一集」：只顺着前文写，新集会把
    原定的下一集挤掉，两集都在讲同一件事（2026-12-03 用户反馈）。
    """
    pl = pipeline()
    page = project_page(proj)
    eps = sorted(list_episodes(proj), key=lambda e: _ep_sort_key(e["code"]))
    codes = [e["code"] for e in eps]
    if mode == "insert":
        if not after or after not in codes:
            raise ValueError("插入新剧集需要指定插在哪一集之后")
        i = codes.index(after)
        prev_code = after
        next_code = codes[i + 1] if i + 1 < len(codes) else None
    else:
        prev_code = codes[-1] if codes else None
        next_code = None

    prev_txt = _ep_brief(proj, prev_code) or "（无，本集是开头）"
    next_txt = _ep_brief(proj, next_code) or "（无，本集是结尾）"
    position = ("插在上一集与下一集之间" if mode == "insert" else "接在最后一集之后")
    story = page.get("story") or "（未填写整部剧梗概，请从已有剧集推断）"
    prompt = f"""剧名：{page.get('title') or proj}
题材：{page.get('genre') or '都市悬疑'}
整部剧梗概：{story}

上一集：{prev_txt}
下一集：{next_txt}

请写一集新的短剧，位置：{position}。
要求：
- 必须和上一集结尾、下一集开头都对得上，不能与已有剧情矛盾或重复
- 有本集自己的小冲突和一个小反转，结尾留钩子
- 梗概 80–150 字，讲故事口吻，不要分镜术语

{("用户本次要求（优先级最高）：" + instruction.strip()[:400]) if instruction.strip() else ""}

只输出 JSON：
{{"title": "本集标题（8–14 个汉字）",
  "synopsis": "本集梗概",
  "hook_3s": "开头 3 秒钩子（25 字内）",
  "cliffhanger": "结尾悬念（30 字内）"}}"""
    r = pl.LLM.chat_json(prompt, system=pl.LLM.SYS_SCRIPT,
                         temperature=0.8, max_tokens=1200)
    if not r.get("ok"):
        raise RuntimeError("AI 生成新剧集失败：" + str(r.get("error")))
    p = r.get("parsed") or {}
    if not (p.get("synopsis") or "").strip():
        raise RuntimeError("AI 没有返回本集梗概，请重试")
    return {"title": (p.get("title") or "").strip(),
            "synopsis": (p.get("synopsis") or "").strip(),
            "hook_3s": (p.get("hook_3s") or "").strip(),
            "cliffhanger": (p.get("cliffhanger") or "").strip(),
            "prev": prev_code, "next": next_code}


def _create_episode_files(pl, project, code, title, story, base_code, ep_no,
                          insert_after=None, extra=None, plan=None, total=None):
    """落一集新目录 + episode.json（继承模板的规格，重置内容字段）。"""
    base = pl.read_json(ep_json_path(base_code, project)) or {}
    d = json.loads(json.dumps(base, ensure_ascii=False))
    ee = d.setdefault("episode", {})
    extra = extra or {}
    ee.update({"id": code, "code": code, "project": project,
               "title": title or code, "synopsis": story or "",
               "ep_no": int(ep_no),
               "hook_3s": extra.get("hook_3s") or "",
               "cliffhanger": extra.get("cliffhanger") or ""})
    if total:
        ee["total_episodes"] = int(total)
    if insert_after:
        ee["insert_after"] = insert_after
    else:
        ee.pop("insert_after", None)
    if extra.get("series_title"):
        ee["series_title"] = extra["series_title"]
    ol = d.setdefault("outline", {})
    # 整部剧梗概归 outline.synopsis；本集剧情归 episode.synopsis。
    # 模板里那份是上一集的剧情，必须清空，否则新集会沿用旧剧情。
    ol["synopsis"] = ""
    if plan is not None:
        ol["episodes"] = plan
    if extra.get("logline"):
        ol["logline"] = extra["logline"]
    if extra.get("characters"):
        ol["characters"] = extra["characters"]
    d["shots"] = []
    d.setdefault("assets", {})["scenes"] = []
    d["audio_master"] = {}
    d["pipeline"] = {"stages_done": ["create"],
                     "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
    ep_dir = project_dir(project) / code
    out = ep_dir / "01-剧本" / f"{code}.episode.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    for sub in ("03-分镜/stills/out", f"04-音频/{code}", "05-成片"):
        (ep_dir / sub).mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    back = load_json(out, {}) or {}
    be = back.get("episode") or {}
    if not back or be.get("project") != project or be.get("code") != code:
        raise RuntimeError(f"回读校验失败：{out}（project={be.get('project')} "
                           f"code={be.get('code')}）")
    return {"ok": True, "project": project, "episode": code,
            "file": str(out.relative_to(ROOT))}


def _sync_total_episodes(proj, total):
    for e in list_episodes(proj):
        p = ep_json_path(e["code"], proj)
        ep = load_json(p, {}) or {}
        ep.setdefault("episode", {})["total_episodes"] = int(total)
        write_json_atomic(p, ep)


def _new_episode(pl, project, code, title, story, mode="append", after=None,
                 use_ai=False, hook_3s=None, cliffhanger=None):
    """在已有项目下加一集：继承项目的 spec，写自己的 episode.json。

    mode=insert 时按「after 集 + 字母后缀」生成代号（EP02A），
    目录名不重命名，已有剧集与素材路径全部不受影响。
    """
    src = sorted(list_episodes(project), key=lambda e: _ep_sort_key(e["code"]))
    if not src:
        raise ValueError(f"项目 {project} 没有可参照的剧集")
    if mode not in ("append", "insert"):
        mode = "append"
    if mode == "insert":
        if not after:
            raise ValueError("插入新剧集需要指定插在哪一集之后")
        if after not in [e["code"] for e in src]:
            raise ValueError(f"插入位置 {after} 不存在")
    gen = None
    if use_ai:
        gen = ai_preview_episode(project, mode=mode, after=after)
        title = title or gen.get("title") or ""
        story = story or gen.get("synopsis") or ""
    code = (code or "").strip() or _new_ep_code(project, mode, after)
    if any(e["code"] == code for e in src):
        raise ValueError(f"剧集代号 {code} 已存在")
    base_code = after if mode == "insert" else src[-1]["code"]
    ep_no = _next_ep_no(project, src)
    extra = {"hook_3s": (gen or {}).get("hook_3s") or hook_3s or "",
             "cliffhanger": (gen or {}).get("cliffhanger") or cliffhanger or ""}
    r = _create_episode_files(pl, project, code, title or code, story or "",
                              base_code, ep_no,
                              insert_after=(after if mode == "insert" else None),
                              extra=extra, total=len(src) + 1)
    _sync_total_episodes(project, len(src) + 1)
    r.update({"mode": mode, "after": after, "ep_no": ep_no,
              "title": title or code, "synopsis": story or "",
              "hook_3s": extra["hook_3s"] or "",
              "cliffhanger": extra["cliffhanger"] or "",
              "ai": gen})
    return r


def ai_generate_project(proj, params=None, log=None):
    """选中项目后一次性生成整部剧：分集规划 → 缺失集建目录 → 逐集拆镜头 → 角色卡。

    保护用户已改内容：
      · 已有集只补空字段，不覆盖标题/梗概；
      · 已有镜头的集默认跳过拆镜头（overwrite=True 才重写）。
    """
    params = params or {}
    log = log or (lambda m, level="info": None)
    pl = pipeline()
    pl.set_project(proj)
    page = project_page(proj)
    eps = sorted(list_episodes(proj), key=lambda e: _ep_sort_key(e["code"]))
    story = str(params.get("story") or page.get("story") or "").strip()
    if not story:
        first = load_json(ep_json_path(eps[0]["code"], proj), {}) or {}
        story = ((first.get("outline") or {}).get("synopsis")
                 or (first.get("episode") or {}).get("synopsis") or "").strip()
    if not story:
        raise ValueError("项目还没有故事梗概：请先在项目设定里填写「故事梗概」")
    genre = str(params.get("genre") or page.get("genre") or "都市悬疑")
    total = int(params.get("episodes") or page.get("total_episodes") or len(eps) or 10)
    total = max(1, min(total, 60))
    with_shots = bool(params.get("with_shots", True))
    with_characters = bool(params.get("with_characters", True))
    overwrite = bool(params.get("overwrite", False))
    log(f"启动：{total} 集 · 题材 {genre}")
    log("① 生成整部剧分集规划（AI，可能需要 1–3 分钟）…")
    r = pl.LLM.gen_outline(story, style=genre, total_episodes=total,
                           paywall=max(1, total // 2))
    if not r.get("ok"):
        raise RuntimeError("生成分集规划失败：" + str(r.get("error")))
    p = r.get("parsed") or {}
    plan = [x for x in (p.get("episodes") or []) if isinstance(x, dict)][:total]
    if not plan:
        raise RuntimeError("AI 没有返回分集规划，请重试")
    series_title = p.get("title") or page.get("title") or proj
    logline = p.get("logline") or page.get("logline") or ""
    chars = [str(x).strip() for x in (p.get("characters") or []) if str(x).strip()]
    # 新集沿用项目现有剧名，不拿 AI 新起的名字覆盖用户已定的剧名
    project_title = page.get("title") or series_title
    extra = {"series_title": project_title, "logline": logline,
             "characters": chars}
    base_code = eps[0]["code"]
    ep_no = _next_ep_no(proj, eps)
    created, filled = [], []
    log(f"② 分集规划完成：{len(plan)} 集，开始建缺失的集…")
    for i, item in enumerate(plan):
        if i < len(eps):
            code = eps[i]["code"]
            f = ep_json_path(code, proj)
            ep = load_json(f, {}) or {}
            ee = ep.setdefault("episode", {})
            ol = ep.setdefault("outline", {})
            changed = False
            if not (ee.get("synopsis") or ol.get("synopsis")):
                ee["synopsis"] = item.get("synopsis") or ""
                changed = True
            if not ee.get("title"):
                ee["title"] = item.get("title") or code
                changed = True
            if not ee.get("hook_3s") and item.get("hook_3s"):
                ee["hook_3s"] = item.get("hook_3s")
                changed = True
            if not ee.get("cliffhanger") and item.get("cliffhanger"):
                ee["cliffhanger"] = item.get("cliffhanger")
                changed = True
            if extra["series_title"]:
                ee["series_title"] = extra["series_title"]
                changed = True
            if extra["logline"]:
                ol["logline"] = extra["logline"]
                changed = True
            if chars and not ol.get("characters"):
                ol["characters"] = chars
                changed = True
            if i == 0:
                ol["episodes"] = plan
                ol["series_synopsis"] = story
                changed = True
            if changed:
                write_json_atomic(f, ep)
                filled.append(code)
            continue
        code = _new_ep_code(proj, "append")
        log(f"   新建 {code}《{item.get('title') or ''}》")
        _create_episode_files(
            pl, proj, code, item.get("title") or code,
            item.get("synopsis") or "", base_code, ep_no,
            extra=dict(extra, hook_3s=item.get("hook_3s") or "",
                       cliffhanger=item.get("cliffhanger") or ""),
            plan=plan, total=total)
        created.append(code)
        ep_no += 1
    _sync_total_episodes(proj, total)

    shot_done, failed = [], []
    if with_shots:
        targets = sorted(list_episodes(proj),
                         key=lambda e: _ep_sort_key(e["code"]))[:total]
        for idx, e in enumerate(targets, 1):
            code = e["code"]
            if not overwrite and int(e.get("shots") or 0) > 0:
                log(f"③ [{idx}/{len(targets)}] {code} 已有 {e['shots']} 个镜头，"
                    f"跳过（保护你改过的内容）")
                continue
            log(f"③ [{idx}/{len(targets)}] {code} 拆镜头…")
            try:
                pl.stage_shots(code)
                shot_done.append(code)
            except Exception as ex:
                failed.append(code)
                log(f"   {code} 拆镜头失败：{type(ex).__name__}: {ex}", "error")

    if with_characters:
        cand = next((e["code"] for e in sorted(
            list_episodes(proj), key=lambda x: _ep_sort_key(x["code"]))
            if int(e.get("shots") or 0) > 0), None)
        if cand:
            log(f"④ {cand} 生成角色卡…")
            try:
                pl.stage_characters(cand)
            except Exception as ex:
                log(f"   角色卡失败：{type(ex).__name__}: {ex}", "error")

    log(f"完成：新建 {len(created)} 集，补齐 {len(filled)} 集，"
        f"拆镜头 {len(shot_done)} 集，失败 {len(failed)} 集")
    return {"project": proj, "total": total, "title": series_title,
            "created": created, "filled": filled,
            "shots": shot_done, "failed": failed}


def start_project_generate(proj, params=None):
    """后台跑「整部剧生成」：实时日志走动作抽屉，不阻塞页面。"""
    with ACTION_LOCK:
        if ACTION_STATE["running"]:
            return False, f"已有动作在跑：{ACTION_STATE['action']}"
        ACTION_STATE.update({"running": True,
                             "action": f"{proj} · 生成整部剧",
                             "started": time.strftime("%H:%M:%S"),
                             "log": [], "rc": None, "job_id": None})

    def worker():
        rc = 0
        try:
            r = ai_generate_project(proj, params or {}, log=_action_log)
            _action_log("✓ 整部剧生成完成：" +
                        json.dumps(r, ensure_ascii=False)[:1500])
        except Exception as e:
            rc = 1
            import traceback
            tb = traceback.extract_tb(e.__traceback__)
            where = ""
            for fr in reversed(tb):
                if fr.filename.endswith("服务端.py") or "/v2/" in fr.filename:
                    where = f"（{os.path.basename(fr.filename)}:{fr.lineno} {fr.name}）"
                    break
            _action_log(f"✗ {type(e).__name__}: {e}{where}", "error")
        finally:
            with ACTION_LOCK:
                ACTION_STATE["running"] = False
                ACTION_STATE["rc"] = rc

    threading.Thread(target=worker, daemon=True).start()
    return True, "已启动整部剧生成"


# ================= 大模型：输入框旁边的「AI」按钮 =================
# 每个字段的写作要求。前端只传 kind，规则放在后端 —— 调参时改一处即可，
# 不用重建整个前端（前端在镜像里，重建一次要很久）。
AI_FIELD_RULES = {
    "title": ("本集标题",
              "8–14 个汉字，点出本集的核心冲突或反转，不剧透结局，不加书名号"),
    "episode_title": ("剧集标题", "6–14 个汉字，有画面感，能让人想点开"),
    "episode_code": ("剧集代号", "形如 EP02 的代号，EP + 两位数字"),
    "series_title": ("剧名", "6–14 个汉字，有钩子，符合题材，不加书名号"),
    "synopsis": ("本集梗概",
                 "80–150 字：谁遇到什么事、冲突如何升级、结尾留什么钩子；"
                 "用讲故事的口吻，不要分镜术语"),
    "story": ("整部剧的故事梗概",
              "150–250 字：主角是谁、想要什么、遇到什么阻力、最大的反转是什么；"
              "口语化，不要文学腔，不要分点"),
    "logline": ("一句话卖点",
                "一句话、不超过 30 字，说清最大的悬念或反差，能让人立刻想点开"),
    "hook": ("3 秒钩子", "一句话、不超过 25 字，第一句就要抓人，可直接当开场台词或旁白"),
    "cliffhanger": ("结尾悬念", "一句话、不超过 30 字，留下强烈疑问，让人想看下一集"),
    "line": ("台词",
             "一句口语化的中文台词，不超过 70 字（约 14 秒），符合角色当下的处境；"
             "不要引号、不要旁白说明"),
    "prompt": ("画面提示词（给视频生成模型）",
               "英文，40–80 词；只写场景、光线、服装、景别、机位；"
               "**不要写身体动作细节**（会让口型同步失效）；"
               "结尾固定加一句 Static camera, no camera movement."),
    "character": ("角色名", "2–4 个汉字的人名，符合题材；只输出名字本身"),
    "emotion": ("情绪标签", "2–4 个汉字，如 隐忍 / 慌乱 / 讥讽；只输出标签"),
    "note": ("审核意见", "30–80 字，具体指出问题与修改建议，语气克制"),
    "extra": ("补充设定",
              "一到两句具体、可执行的补充要求，例如场景限制、人物外形、不能出现的元素"),
    "generic": ("这段内容", "简洁、可直接使用的中文，20–60 字，贴合字段名称与上下文"),
}


def _ai_clean(text):
    """模型常带「好的」「以下是」或引号/代码块，这里只留正文。"""
    t = (text or "").strip()
    t = t.replace("```", "").strip()
    t = t.lstrip("「『\"'").rstrip("」』\"'")
    for pre in ("好的，", "好的:", "好的：", "当然，", "以下是", "这是"):
        if t.startswith(pre):
            t = t[len(pre):].lstrip("：:，, ")
    return t.strip()


def _ep_own_synopsis(ep):
    """本集自己的梗概：episode.synopsis → 大纲里对应本集那条 → 老数据兜底。"""
    ee = (ep or {}).get("episode") or {}
    syn = (ee.get("synopsis") or "").strip()
    if syn:
        return syn
    ol = (ep or {}).get("outline") or {}
    for it in (ol.get("episodes") or []):
        try:
            if int(it.get("no") or 0) == int(ee.get("ep_no") or 0):
                return (it.get("synopsis") or "").strip()
        except Exception:
            continue
    return (ol.get("synopsis") or "").strip()


def _ai_context_lines(ep, kind, extra, project=None, episode_code=None):
    """给「AI 填表」拼项目背景：剧名/题材/整部剧梗概/分集走向/前后集。

    之前只把前端传上来的几个字段塞进提示词，页面上没填梗概时
    AI 就等于在真空里写，生成内容跟项目无关（2026-12-03 用户反馈）。
    现在一律从 episode.json 读取项目事实源。
    """
    ep = ep or {}
    ee = ep.get("episode") or {}
    extra = extra or {}
    # project=None 表示「明确不要项目背景」（新建项目向导）。
    # 只有完全没传（undefined）时才回落到 CURRENT —— 这层兜底以前写在
    # or 链里，导致显式传空仍会拿旧项目当背景。
    proj = (project if project is not None
            else (ee.get("project") or CURRENT["project"] or ""))
    page = {}
    if proj:
        try:
            page = project_page(proj)
        except Exception:
            page = {}
    lines = []
    series = (page.get("title") or ee.get("series_title") or "").strip()
    genre = (page.get("genre") or (ep.get("style") or {}).get("genre") or "").strip()
    story = (page.get("story") or "").strip()
    if series:
        lines.append(f"剧名：{series}")
    if genre:
        lines.append(f"题材：{genre}")
    if page.get("platform"):
        lines.append(f"投放平台：{page['platform']}")
    if page.get("total_episodes"):
        lines.append(f"总集数：{page['total_episodes']}")
    if story:
        lines.append("整部剧梗概：" + story[:700])

    plan = [e for e in (page.get("episodes") or []) if isinstance(e, dict)]
    if plan:
        lines.append("分集走向（后续内容必须与此一致，不得改写别的集）：")
        for e in plan[:24]:
            no = e.get("no")
            label = f"第{no}集" if no else (e.get("code") or "")
            lines.append(f"- {label}《{e.get('title') or ''}》"
                         + (e.get("synopsis") or "")[:130])

    # 项目级字段（剧名/整剧梗概）不需要「当前集」这一层
    show_cur = bool(episode_code) or kind not in ("series_title", "story", "logline")
    if show_cur:
        code = ee.get("code") or episode_code or ""
        title = ee.get("title") or ""
        own = _ep_own_synopsis(ep)
        lines.append(f"当前集：{code}《{title}》".strip())
        if own:
            lines.append("本集梗概：" + own[:450])
        if ee.get("hook_3s"):
            lines.append("本集开场钩子：" + str(ee["hook_3s"])[:80])
        if ee.get("cliffhanger"):
            lines.append("本集结尾悬念：" + str(ee["cliffhanger"])[:100])
        # 前后集：只取分集走向里的相邻两条，保证新写的内容能接上
        try:
            idx = next(i for i, e in enumerate(plan)
                       if (e.get("code") == code) or
                       (str(e.get("no") or "") == str(ee.get("ep_no") or "")))
            if idx > 0:
                p = plan[idx - 1]
                lines.append(f"上一集：第{p.get('no') or p.get('code')}集《{p.get('title') or ''}》"
                             + (p.get("synopsis") or "")[:130])
            if idx + 1 < len(plan):
                n = plan[idx + 1]
                lines.append(f"下一集：第{n.get('no') or n.get('code')}集《{n.get('title') or ''}》"
                             + (n.get("synopsis") or "")[:130])
        except Exception:
            pass

    if kind == "episode_code" and proj:
        try:
            n = len(list_episodes(proj))
            lines.append(f"项目已有 {n} 集；追加到末尾建议代号 "
                         f"{_new_ep_code(proj, 'append')}；插入到某集之后用「锚点集+A」")
        except Exception:
            pass

    for key, lab in (("story", "补充设定"), ("shot", "所在镜头"),
                     ("shot_prompt", "镜头画面"), ("character", "角色"),
                     ("emotion", "情绪"), ("series", "剧名"),
                     ("title", "本集标题")):
        v = str(extra.get(key) or "").strip()
        if not v or v in (series, ee.get("title")):
            continue
        lines.append(f"{lab}：{v[:300]}")
    return lines


def _ai_request_ctx(payload):
    """解析 AI 请求的项目/集上下文。

    显式传空字符串 = 明确「不要上下文」（新建项目弹窗），此时绝不能
    回落到 CURRENT，否则在旧项目上点「新建」，新项目标题会拿旧项目
    的剧情当背景（2026-12-03 用户反馈：extra 里混进 WK-002 的梗概）。
    """
    if "project" in payload:
        proj = str(payload.get("project") or "").strip()
    else:
        proj = (CURRENT["project"] or "").strip()
    if "episode" in payload:
        code = str(payload.get("episode") or "").strip()
    else:
        code = ""
    ctx = {}
    if proj and code:
        ctx = load_json(ep_json_path(code, proj), {}) or {}
    elif proj:
        # 项目页没有具体集：拿第一集当背景，但绝不沿用上次打开的别的项目
        eps = list_episodes(proj)
        if eps:
            ctx = load_json(ep_json_path(eps[0]["code"], proj), {}) or {}
    return proj, (code or None), ctx


def ai_field(kind, field_label="", current="", extra=None, ep=None,
             project=None, episode_code=None, instruction="", context_text=None):
    """给某个输入框生成一段可直接填入的文本（不写文件，纯建议）。

    instruction 是用户在「AI」弹窗里写的本次要求，优先级最高。
    context_text 是用户在弹窗里确认/改过的背景（可为空）：给了就用它，
    不再自动拼项目背景 —— 新建项目时不能拿旧项目当背景。
    其余背景一律从 episode.json / 项目分集走向读取，保证写出来的
    内容和当前项目一致，而不是随机一段通用短剧。
    """
    extra = extra or {}
    rule_label, rule = AI_FIELD_RULES.get(kind) or AI_FIELD_RULES["generic"]
    ep = ep if ep is not None else (episode() or {})
    if context_text is not None:
        bg = [ln for ln in str(context_text).splitlines() if ln.strip()]
    else:
        bg = _ai_context_lines(ep, kind, extra, project=project,
                               episode_code=episode_code)
    user_req = (instruction or "").strip()
    if user_req:
        bg.append("用户本次要求（优先级最高）：" + user_req[:500])

    prompt = f"""请为「{field_label or rule_label}」写内容。

【写作要求】
{rule}

【项目背景】
{chr(10).join(bg) if bg else "（暂无更多背景，按短剧常规写）"}

【当前内容】（可改写，也可完全重写）
{current.strip()[:600] if current.strip() else "（空）"}

如果【当前内容】非空，请给出一个与它不同、但同样贴合项目背景的新版本，不要原样照抄。
只输出要填进去的内容本身：不要解释、不要加引号、不要 markdown、不要说「好的」。
必须与上面的项目背景一致；背景里没有的人物、地点、关键物件不要凭空添加。"""

    max_tokens = 900 if kind in ("synopsis", "story", "prompt") else 400
    r = LLM.chat(prompt, system=(
        "你是中文短剧编剧与分镜师，熟悉红果短剧：竖屏 9:16、单集 60–90 秒、"
        "台词约 5 字/秒、单句不超过 70 字。你的所有输出都必须基于给定的项目背景，"
        "严禁另起炉灶。只输出结果本身，不解释。"),
        temperature=0.7 if not user_req else 0.75, max_tokens=max_tokens)
    if not r.get("ok"):
        raise RuntimeError(r.get("error") or "大模型调用失败")
    text = _ai_clean(r.get("content"))
    if not text:
        raise RuntimeError("模型返回了空内容，再点一次试试")
    return {"text": text, "kind": kind, "model": r.get("model"),
            "usage": r.get("usage")}


# ================= ComfyUI =================
WORKFLOW_DIR = PLATFORM / "工作流"
COMFY = CFG.COMFY_API.rstrip("/")


def _http_json(url, data=None, timeout=30, raw=False):
    try:
        body = None if data is None else json.dumps(data).encode()
        req = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            b = r.read()
            return b if raw else json.loads(b.decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return {"__error__": f"HTTP{e.code}: {e.read().decode()[:300]}"}
        except Exception:
            return {"__error__": f"HTTP{e.code}"}
    except Exception as e:
        return {"__error__": f"{type(e).__name__}: {e}"}


def _comfy_history_rows(h, limit=12):
    rows = []
    if not isinstance(h, dict):
        return rows
    for pid, rec in list(h.items())[-limit:]:
        st = rec.get("status") or {}
        outs = []
        for nid, o in (rec.get("outputs") or {}).items():
            for im in (o.get("images") or []):
                outs.append({"node": nid, "filename": im.get("filename"),
                             "subfolder": im.get("subfolder") or "",
                             "type": im.get("type") or "output"})
            for g in (o.get("gifs") or []) + (o.get("videos") or []):
                outs.append({"node": nid, "filename": g.get("filename"),
                             "subfolder": g.get("subfolder") or "",
                             "type": g.get("type") or "output"})
        rows.append({"prompt_id": pid,
                     "status": st.get("status_str") or "",
                     "completed": bool(st.get("completed")),
                     "outputs": outs})
    return rows


def api_to_graph(api_wf):
    """API 格式 → ComfyUI 的图格式（nodes/links 数组）。

    ComfyUI 的工作流文件存的是**图格式**，而我们平台存的是 API 格式
    （class_type + inputs）。要让人在 ComfyUI 里打开我们的工作流，
    必须转成图格式。

    节点字段按 ComfyUI 惯例填：
      id / type / pos / size / flags / order / mode / inputs / outputs
      / properties{"Node name for S&R": type} / widgets_values / title
    链接输入 = inputs 里 [src_id, src_slot] 的项。
    """
    import urllib.parse as _up
    ids = [k for k in (api_wf or {}) if not k.startswith("_")]
    types = {}
    for nid in ids:
        types[nid] = (api_wf.get(nid) or {}).get("class_type") or ""

    # 收集链接
    links = []
    node_inputs = {nid: [] for nid in ids}
    node_outputs = {nid: [] for nid in ids}
    widget_vals = {nid: [] for nid in ids}
    link_id = 0
    for nid in ids:
        spec = api_wf.get(nid) or {}
        ins = spec.get("inputs") or {}
        for k, v in ins.items():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) \
                    and v[0] in types:
                link_id += 1
                src, src_slot = v[0], int(v[1])
                links.append({"id": link_id, "origin_id": src,
                              "origin_slot": src_slot, "target_id": nid,
                              "target_slot": len(node_inputs[nid]), "type": "IMAGE"})
                node_inputs[nid].append({"name": k, "type": "IMAGE", "link": link_id})
                node_outputs.setdefault(src, []).append(
                    {"name": k, "type": "IMAGE", "links": [link_id], "slot_index": 0})
            else:
                widget_vals[nid].append(v)

    nodes = []
    for i, nid in enumerate(ids):
        spec = api_wf.get(nid) or {}
        meta = spec.get("_meta") or {}
        ct = types[nid]
        nodes.append({
            "id": int(nid) if str(nid).isdigit() else i + 1,
            "type": ct,
            "pos": [80 + i * 340, 80],
            "size": [300, 140],
            "flags": {},
            "order": i,
            "mode": 0,
            "inputs": node_inputs[nid],
            "outputs": node_outputs.get(nid, []),
            "properties": {"Node name for S&R": ct},
            "widgets_values": widget_vals[nid],
            "title": meta.get("title") or ct,
        })
    return {"last_node_id": len(nodes), "last_link_id": link_id,
            "nodes": nodes, "links": links, "groups": [], "config": {},
            "extra": {}, "version": 0.4}


def comfy_push_workflow(name, api_wf):
    """把平台的工作流写进 ComfyUI 的 userdata/workflows/。

    写进去之后，ComfyUI 前端的「工作流」列表里就能看到并打开编辑 ——
    那才是真正的 ComfyUI 流程编辑界面。

    注意路径里的斜杠要 URL 编码：直接 POST /api/userdata/workflows/x.json
    会 405，编码成 workflows%2Fx.json 才通（实测）。
    """
    import urllib.parse as _up
    graph = api_to_graph(api_wf)
    fname = name if name.endswith(".json") else name + ".json"
    path = "/api/userdata/workflows%2F" + _up.quote(fname)
    body = json.dumps(graph, ensure_ascii=False).encode()
    req = urllib.request.Request(COMFY + path, data=body,
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return {"ok": True, "file": fname, "path": path,
                    "resp": r.read().decode()[:120]}
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"HTTP{e.code}: {e.read().decode()[:200]}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def comfy_browser_url():
    """浏览器能直接打开的 ComfyUI 地址（给 iframe 用）。

    容器里的 host.docker.internal 浏览器访问不了 —— 那是容器内的名字。
    要给的是**宿主机的局域网地址**：转发口 8189 监听在 *:8189，
    ComfyUI 本身只听 127.0.0.1（校验 Host 头必须是 loopback）。
    所以浏览器走 http://<本机IP>:8189/。
    """
    # 容器里 socket 探测拿到的是 **docker 网桥 IP**（172.x），浏览器访问不了。
    # 宿主 IP 用 host.docker.internal 反查（Docker 内置 DNS）。
    # 环境变量 COMFY_BROWSER_URL 可直接覆盖（比如内网穿透地址）。
    env_url = os.environ.get("COMFY_BROWSER_URL")
    if env_url:
        return env_url if env_url.endswith("/") else env_url + "/"
    ip = "127.0.0.1"
    try:
        ip = socket.gethostbyname("host.docker.internal")
    except Exception:
        try:
            s_ = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s_.connect(("192.0.2.1", 80))   # 不发包，只为拿出口网卡 IP
            ip = s_.getsockname()[0]
            s_.close()
        except Exception:
            pass
    port = os.environ.get("COMFY_BROWSER_PORT") or "8189"
    return f"http://{ip}:{port}/"


def comfy_status():
    st = _http_json(f"{COMFY}/system_stats", timeout=8)
    if "__error__" in st:
        return {"online": False, "api": COMFY, "error": st["__error__"],
                "browser_url": comfy_browser_url(),
                "queue": {"running": 0, "pending": 0}, "history": [],
                "devices": [], "version": None}
    sysd = st.get("system") or {}
    q = _http_json(f"{COMFY}/queue", timeout=8)
    h = _http_json(f"{COMFY}/history?max_items=12", timeout=12)
    return {
        "online": True, "api": COMFY, "browser_url": comfy_browser_url(),
        "version": sysd.get("comfyui_version"),
        "python": sysd.get("python_version"),
        "devices": [{"name": d.get("name"), "type": d.get("type"),
                     "vram_total_mb": round((d.get("vram_total") or 0) / 1048576),
                     "vram_free_mb": round((d.get("vram_free") or 0) / 1048576)}
                    for d in (st.get("devices") or [])],
        "queue": {"running": len(q.get("queue_running") or []),
                  "pending": len(q.get("queue_pending") or [])},
        "history": _comfy_history_rows(h),
    }


def list_workflows():
    out = []
    if WORKFLOW_DIR.exists():
        for f in sorted(WORKFLOW_DIR.glob("*.json")):
            wf = load_json(f, {}) or {}
            meta = wf.get("_meta") or {}
            nodes = [k for k in wf if not k.startswith("_")]
            out.append({"name": f.stem, "title": meta.get("title") or f.stem,
                        "note": meta.get("note") or "", "nodes": len(nodes),
                        "enabled": meta.get("enabled", True),
                        "stage": meta.get("stage") or ""})
    return out


def read_workflow(name):
    f = WORKFLOW_DIR / f"{name}.json"
    if not f.exists():
        raise FileNotFoundError(f"没有工作流 {name}")
    return load_json(f, {}) or {}


def workflow_params(wf):
    """抽出可调参数：API 格式里 inputs 为标量的项（链接是 list，跳过）。"""
    rows = []
    for nid, node in wf.items():
        if nid.startswith("_") or not isinstance(node, dict):
            continue
        ct = node.get("class_type") or ""
        ntitle = (node.get("_meta") or {}).get("title") or ct
        for k, v in (node.get("inputs") or {}).items():
            if isinstance(v, (dict, list)) or v is None:
                continue
            rows.append({"key": f"{nid}.{k}", "node": nid, "node_title": ntitle,
                         "class_type": ct, "field": k,
                         "value": v, "type": type(v).__name__})
    return rows


def comfy_submit(name, overrides):
    wf = read_workflow(name)
    prompt = {k: v for k, v in wf.items() if not k.startswith("_")}
    for key, val in (overrides or {}).items():
        if "." not in key:
            continue
        nid, field = key.split(".", 1)
        node = prompt.get(nid)
        if isinstance(node, dict) and isinstance(node.get("inputs"), dict):
            node["inputs"][field] = val
    # 生成调用审计：工作流名 + 覆盖参数 + 完整提交体 + prompt_id 全部留痕
    pid, eid = _db_ctx()
    ctx = SYNC.DB
    t0 = time.time()
    call_id = ctx.start_generation_call(
        "image", "comfyui", name or "workflow",
        project_id=pid, episode_id=eid,
        job_id=None, stage="comfy",
        params=overrides or {},
        prompt=json.dumps({"workflow": name, "overrides": overrides or {}},
                          ensure_ascii=False)[:4000],
        request={"workflow": name, "overrides": overrides or {}})
    r = _http_json(f"{COMFY}/prompt",
                   {"prompt": prompt, "client_id": "ai-team-console"}, timeout=90)
    if "__error__" in r:
        ctx.finish_generation_call(call_id, "failed", error=r["__error__"],
                                   response=r,
                                   duration_ms=(time.time() - t0) * 1000)
        return {"ok": False, "error": r["__error__"]}
    if r.get("error"):
        ctx.finish_generation_call(call_id, "failed",
                                   error=str(r.get("error"))[:500],
                                   response=r,
                                   duration_ms=(time.time() - t0) * 1000)
        return {"ok": False, "error": str(r.get("error"))[:500],
                "node_errors": r.get("node_errors")}
    ctx.finish_generation_call(call_id, "submitted",
                               external_job_id=str(r.get("prompt_id") or "") or None,
                               response=r, duration_ms=(time.time() - t0) * 1000)
    return {"ok": True, "prompt_id": r.get("prompt_id"), "number": r.get("number")}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, indent=1, default=str).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _file(self, path, ctype, download=False):
        """发文件。支持 HTTP Range（音/视频拖动），可选 Content-Disposition 下载。"""
        try:
            f = open(path, "rb")
        except Exception:
            return self._send(404, {"error": "没有这个文件"})
        with f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            rng = self.headers.get("Range") or ""
            start, end = 0, size - 1
            status = 200
            if rng.startswith("bytes="):
                try:
                    spec = rng[6:].split(",")[0].strip()
                    if "-" in spec:
                        a, b = spec.split("-", 1)
                        if a:
                            start = int(a)
                        if b:
                            end = int(b)
                        elif a:
                            end = size - 1
                        if start < 0 or end >= size or start > end:
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{size}")
                            self.end_headers()
                            return
                        status = 206
                except Exception:
                    start, end, status = 0, size - 1, 200
            length = end - start + 1
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            if download:
                fn = urllib.parse.quote(os.path.basename(str(path)))
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{fn}")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                f.seek(start)
                remain = length
                while remain > 0:
                    blk = f.read(min(1 << 20, remain))
                    if not blk:
                        break
                    self.wfile.write(blk)
                    remain -= len(blk)
            except Exception:
                pass

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        # 按请求参数切换项目/剧集上下文（不再只靠模块级 CURRENT）
        resolve_ctx(q)
        # **必须先 unquote**：浏览器发来的中文文件名是 %E7%AC%AC... 形式，
        # 不解码的话 os.path.basename 拿到的是编码串，去磁盘上必然找不到 → 404。
        # （这与软链无关：软链路径能正常 open，读不到是文件名没解码。）
        path = urllib.parse.unquote(path)

        if path in ("/", "/index.html"):
            return self._send(200, (WEB / "index.html").read_text(encoding="utf-8"),
                               "text/html; charset=utf-8")
        if path == "/app.js":
            return self._send(200, (WEB / "app.js").read_text(encoding="utf-8"),
                               "application/javascript; charset=utf-8")
        if path == "/ui.js":
            return self._send(200, (WEB / "ui.js").read_text(encoding="utf-8"),
                               "application/javascript; charset=utf-8")
        if path == "/style.css":
            return self._send(200, (WEB / "style.css").read_text(encoding="utf-8"),
                               "text/css; charset=utf-8")
        if path.startswith("/media/still/"):
            fn = os.path.basename(urllib.parse.unquote(path))
            return self._file(STILLS / fn, "image/png")
        if path.startswith("/media/audio/"):
            fn = os.path.basename(urllib.parse.unquote(path))
            # 音轨母版和逐句 WAV 都在音频目录里；只认真实存在的文件，防目录穿越
            return self._file(audio_dir() / fn, "audio/wav")
        if path.startswith("/media/film/"):
            fn = os.path.basename(urllib.parse.unquote(path))
            dl = bool(q.get("download"))
            ctype = "application/zip" if fn.lower().endswith(".zip") else "video/mp4"
            return self._file(OUT_DIR / fn, ctype, download=dl)
        if path.startswith("/media/prod/"):
            # 渲染产物（Phosphene outputs / SSD 模型盘）：只允许按裸文件名取，防穿越
            fn = os.path.basename(urllib.parse.unquote(path))
            for root in _PROD_ROOTS:
                f = os.path.join(root, fn)
                if os.path.isfile(f):
                    ext = os.path.splitext(fn)[1].lower()
                    ctype = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                             ".webp": "image/webp", ".mp4": "video/mp4",
                             ".wav": "audio/wav", ".mp3": "audio/mpeg"}.get(ext, "application/octet-stream")
                    return self._file(f, ctype)
            return self._send(404, '{"error": "not found"}', "application/json")

        if path == "/api/overview" or path == "/api/state":
            # /api/state 是任务书与 Docker HEALTHCHECK 用的名字；
            # /api/overview 是历史别名。两个都返回同一份，避免两边对不上。
            # /api/state 是**六模块聚合**：script / assets / voice / render / edit / delivery
            ep = episode()
            segs, total = segments()
            ov = EA.engine_overview()
            state = {
                "episode": ep.get("episode", {}),
                "spec": ep.get("spec", {}),
                "stats": {"segments": len(segs), "total_frames": total,
                          "seconds": round(total / 24.0, 3),
                          "rendered": sum(1 for s in segs if s["_state"] == "done"),
                          "pending": sum(1 for s in segs if s["_state"] == "todo")},
                "engines": ov,
                "gaps": ep.get("gaps", {}),
                "authority": ep.get("authority", {}),
                "config": CFG.describe(),
                "modules": {
                    "script": {"ok": bool(ep.get("shots")),
                               "shots": len(ep.get("shots") or []),
                               "segments": len(segs)},
                    "assets": {"ok": True,
                               "stills": len((shot_table().get("stills_registry") or {})),
                               "wavs": len((shot_table().get("wav_registry") or {}))},
                    "voice": {"ok": bool((ov.get("phosphene") or {}).get("online")),
                              "dialogue_segments": sum(1 for s in segs if s.get("audio"))},
                    "render": {"ok": bool((ov.get("phosphene") or {}).get("online")),
                               "pending": sum(1 for s in segs if s["_state"] == "todo"),
                               "comfyui_online": bool((ov.get("comfyui") or {}).get("online"))},
                    "edit": {"ok": True, "total_frames": total,
                             "films": len(list(OUT_DIR.glob("*.mp4"))) if OUT_DIR.exists() else 0},
                    "delivery": {"ok": True,
                                 "container": (ep.get("delivery") or {}).get("container"),
                                 "video_codec": (ep.get("delivery") or {}).get("video_codec")},
                },
            }
            state["modules_ok"] = sum(1 for m in state["modules"].values() if m.get("ok"))
            state["modules_total"] = len(state["modules"])
            # 数据库健康：之前 DB 挂了页面显示"0 条数据"，
            # 用户以为是自己没数据。加一条明确状态，界面顶部亮红灯。
            try:
                state["db"] = DB.health()
            except Exception as e:
                state["db"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            return self._send(200, state)
        if path == "/api/projects":
            return self._send(200, {"projects": list_projects(
                                        include_deleted=bool(q.get("include_deleted"))),
                                    "current": dict(CURRENT)})

        if path == "/api/trash":
            return self._send(200, list_trash())

        if path == "/api/genres":
            # 题材库：给新建项目向导用。普通用户只需要选一个题材，
            # 系统负责把它翻译成大纲风格 + 画面风格 + 场景词库。
            try:
                st = pipeline().STYLE
                g = (q.get("genre") or [None])[0]
                return self._send(200, {"genres": st.describe(),
                                        "detail": st.describe(g) if g else None,
                                        "default": st.DEFAULT_GENRE})
            except Exception as e:
                return self._send(500, {"error": f"{type(e).__name__}: {e}"})

        if path == "/api/estimate":
            # 成本与时长预估：普通用户点「渲染」前必须先知道要等多久。
            ep = episode()
            shots = ep.get("shots") or []
            dialogue = [s for s in shots
                        if (s.get("type") or "dialogue") == "dialogue"]
            done = sum(1 for s in dialogue
                       if ((s.get("video") or {}).get("clip_file")))
            pending = len(dialogue) - done
            # 实测：Phosphene H3 draft 档单条 3 秒片约 15 分钟（README 已知限制 1）。
            per_shot_min = 15
            est_min = pending * per_shot_min
            stills = len({str(s.get("scene_id")) for s in shots}) - \
                len({str(s.get("scene_id")) for s in shots
                     if (s.get("video") or {}).get("first_frame")})
            return self._send(200, {
                "shots": len(shots),
                "dialogue": len(dialogue),
                "rendered": done,
                "pending": pending,
                "stills_pending": max(0, stills),
                "render_minutes": est_min,
                "render_hours": round(est_min / 60, 1),
                "per_shot_minutes": per_shot_min,
                "seconds": round(sum(float(s.get("duration_sec") or 0)
                                     for s in shots), 1),
                "note": f"渲染 {pending} 条对白，按每条约 {per_shot_min} 分钟估算；"
                        f"静帧还要 {max(0, stills)} 张。引擎排队时不另外计时。",
            })

        if path == "/api/project":
            proj = (q.get("project") or [CURRENT["project"] or ""])[0]
            try:
                return self._send(200, project_page(proj))
            except ValueError as e:
                return self._send(404, {"error": str(e)})

        if path == "/api/episodes":
            proj = (q.get("project") or [CURRENT["project"] or ""])[0]
            try:
                eps = list_episodes(proj) if proj else []
            except Exception as e:
                return self._send(500, {"error": str(e)})
            return self._send(200, {"project": proj, "episodes": eps})

        if path == "/api/switch":
            code = (q.get("code") or [""])[0]
            proj = (q.get("project") or [code])[0]
            try:
                r = select(proj, code)
            except FileNotFoundError as e:
                return self._send(404, {"error": str(e)})
            return self._send(200, {"ok": True, **r})

        if path == "/api/stages":
            try:
                status = stages_status()
            except Exception:
                status = [{"stage": s, "done": False, "evidence": ""} for s in STAGES]
            # 带上每一步的「人话解释」和「是否耗显卡」，
            # 界面上直接显示，用户就知道点下去会发生什么、要等多久。
            for s in status:
                s["help"] = STAGE_HELP.get(s["stage"], "")
                s["heavy"] = s["stage"] in ("渲染", "首帧", "资产")
            return self._send(200, {"stages": STAGES,
                                    "params": STAGE_PARAMS, "status": status})

        if path == "/api/comfy/status":
            return self._send(200, comfy_status())

        if path == "/api/comfy/workflows":
            return self._send(200, {"workflows": list_workflows(),
                                    "dir": str(WORKFLOW_DIR)})

        if path == "/api/comfy/workflow":
            name = (q.get("name") or [""])[0]
            try:
                wf = read_workflow(name)
            except FileNotFoundError as e:
                return self._send(404, {"error": str(e)})
            return self._send(200, {"name": name, "workflow": wf,
                                    "params": workflow_params(wf),
                                    "meta": wf.get("_meta") or {}})

        if path == "/api/comfy/graph":
            name = (q.get("name") or [""])[0]
            try:
                wf = read_workflow(name)
            except FileNotFoundError as e:
                return self._send(404, {"error": str(e)})
            return self._send(200, {"name": name, "graph": api_to_graph(wf),
                                    "browser_url": comfy_browser_url()})

        if path == "/api/comfy/view":
            fn = (q.get("filename") or [""])[0]
            sub = (q.get("subfolder") or [""])[0]
            typ = (q.get("type") or ["output"])[0]
            u = (f"{COMFY}/view?filename={urllib.parse.quote(fn)}"
                 f"&subfolder={urllib.parse.quote(sub)}&type={typo_safe(typ)}")
            b = _http_json(u, timeout=30, raw=True)
            if isinstance(b, dict) and "__error__" in b:
                return self._send(404, {"error": b["__error__"]})
            ctype = "image/png" if fn.lower().endswith(".png") else "image/jpeg"
            return self._send(200, b, ctype)

        if path == "/api/script":
            return self._send(200, script_page())
        if path == "/api/storyboard":
            return self._send(200, storyboard_page())
        if path in ("/api/characters", "/api/art"):
            a = assets_page()
            if path == "/api/characters":
                return self._send(200, {"characters": a.get("characters") or [],
                                        "stills": a.get("stills") or []})
            return self._send(200, {"scenes": a.get("scenes") or [],
                                    "stills": a.get("stills") or []})

        if path == "/api/assets":
            return self._send(200, assets_page())
        if path == "/api/voice":
            return self._send(200, voice_page())
        if path == "/api/render":
            return self._send(200, render_page())
        if path == "/api/edit":
            return self._send(200, edit_page())
        if path == "/api/acceptance":
            return self._send(200, acceptance_page())
        if path == "/api/db/status":
            h = DB.health()
            st = SYNC.counts()
            return self._send(200, {"ok": h.get("ok"), "health": h,
                                    "tables": DB.tables(),
                                    "counts": st.get("counts") or {},
                                    "last_sync": st.get("last_sync") or {}})
        if path == "/api/calls":
            try:
                limit = max(1, min(500, int((q.get("limit") or ["200"])[0])))
            except Exception:
                limit = 200
            scope = (q.get("scope") or ["all"])[0]
            kind = (q.get("kind") or [""])[0] or None
            pid, eid = _db_ctx()
            if scope == "episode":
                rows = DB.list_generation_calls(episode_id=eid, kind=kind,
                                                limit=limit) if eid else []
            elif scope == "project":
                rows = DB.list_generation_calls(project_id=pid, kind=kind,
                                                limit=limit) if pid else []
            else:
                rows = DB.list_generation_calls(kind=kind, limit=limit)
            kinds = {}
            for r in rows:
                k = r.get("kind") or "?"
                kinds[k] = kinds.get(k, 0) + 1
            return self._send(200, {"calls": rows, "counts": kinds, "scope": scope,
                                    "project_id": pid, "episode_id": eid,
                                    "db_ok": DB.health().get("ok")})
        if path.startswith("/api/calls/"):
            try:
                call_id = int(path.rsplit("/", 1)[-1])
            except Exception:
                return self._send(400, {"error": "call id 必须是整数"})
            row = DB.get_generation_call(call_id)
            if not row:
                return self._send(404, {"error": "调用记录不存在"})
            return self._send(200, {"call": row})
        # ---- DB 账本四表（§六 v3 接线）----
        if path == "/api/render_jobs":
            return self._send(200, render_jobs_page())
        if path == "/api/assets_ledger":
            return self._send(200, assets_ledger_page())
        if path == "/api/deliveries":
            return self._send(200, deliveries_page())
        if path == "/api/acceptance_ledger":
            return self._send(200, acceptance_ledger_page())
        if path == "/api/validation":
            return self._send(200, validation_page())
        if path == "/api/delivery":
            return self._send(200, delivery_page())
        if path == "/api/config":
            return self._send(200, CFG.describe())
        if path == "/api/segments":
            segs, total = segments()
            return self._send(200, {"segments": segs, "total_frames": total,
                                    "gaps": episode().get("gaps", {})})
        if path == "/api/engine":
            return self._send(200, {"overview": EA.engine_overview(),
                                    "capabilities": EA.capabilities()})
        if path == "/api/action":
            return self._send(200, snapshot())
        if path == "/api/jobs":
            try:
                limit = max(1, min(200, int((q.get("limit") or ["50"])[0])))
            except Exception:
                limit = 50
            # 任务页是全局的：默认全部，可按「当前剧集 / 当前项目」收窄。
            scope = (q.get("scope") or ["all"])[0]
            pid, eid = _db_ctx()
            if scope == "episode":
                rows = DB.list_jobs(episode_id=eid, limit=limit) if eid else []
            elif scope == "project":
                rows = DB.list_jobs(project_id=pid, limit=limit) if pid else []
            else:
                rows = DB.list_jobs(limit=limit)
            return self._send(200, {"jobs": rows, "scope": scope,
                                    "project_id": pid, "episode_id": eid,
                                    "db_ok": DB.health().get("ok")})
        if path.startswith("/api/jobs/"):
            try:
                job_id = int(path.rsplit("/", 1)[-1])
            except Exception:
                return self._send(400, {"error": "job id 必须是整数"})
            job = DB.get_job(job_id)
            if not job:
                return self._send(404, {"error": "任务不存在"})
            return self._send(200, {"job": job, "events": DB.job_events(job_id)})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        path = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
        payload = {}
        try:
            n = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            payload = {}
        if payload.get("project") and payload.get("episode"):
            try:
                select(payload["project"], payload["episode"])
            except Exception:
                pass

        if path == "/api/episode/edit":
            # 修剧本事实：梗概/标题/钩子/时长。写回 episode.json。
            ep = episode()
            for k in ("title", "synopsis", "hook_3s", "cliffhanger", "platform"):
                if k in payload and payload[k] is not None:
                    ep.setdefault("episode", {})[k] = payload[k]
            # 梗概改了，大纲里本集那条也要跟着改：拆镜头读的是
            # outline.episodes，只改 episode.synopsis 会出现「改了没生效」。
            if payload.get("synopsis") is not None:
                ee = ep.setdefault("episode", {})
                for it in ((ep.get("outline") or {}).get("episodes") or []):
                    try:
                        if int(it.get("no") or 0) == int(ee.get("ep_no") or 0):
                            it["synopsis"] = payload["synopsis"]
                            break
                    except Exception:
                        continue
            if payload.get("target_seconds") is not None:
                ep.setdefault("spec", {})["duration_sec"] = float(payload["target_seconds"])
            if payload.get("total_episodes") is not None:
                ep.setdefault("episode", {})["total_episodes"] = int(payload["total_episodes"])
            pth = ep_json_path()
            write_json_atomic(pth, ep)
            return self._send(200, {"ok": True, "saved": str(pth.relative_to(ROOT))})

        if path == "/api/shot/edit":
            # 修单个镜头：台词 / 画面提示词 / 时长。写回 episode.json。
            key = str(payload.get("key") or "")
            if not key:
                return self._send(400, {"ok": False, "error": "缺 key"})
            ep = episode()
            hit = None
            for sh_ in (ep.get("shots") or []):
                if str(sh_.get("key")) == key:
                    hit = sh_
                    break
            if hit is None:
                return self._send(404, {"ok": False, "error": f"没有镜 {key}"})
            if payload.get("text") is not None:
                hit["text"] = payload["text"]
            if payload.get("duration_sec") is not None:
                hit["duration_sec"] = float(payload["duration_sec"])
            if payload.get("prompt") is not None:
                hit.setdefault("video", {})["prompt"] = payload["prompt"]
            if payload.get("emotion") is not None:
                hit.setdefault("voice", {})["emotion"] = payload["emotion"]
            if payload.get("character_id") is not None:
                hit["character_id"] = payload["character_id"]
            if payload.get("type") is not None:
                hit["type"] = payload["type"]
            pth = ep_json_path()
            write_json_atomic(pth, ep)
            return self._send(200, {"ok": True, "key": key})

        if path == "/api/asset/upload":
            try:
                r = asset_upload(
                    str(payload.get("kind") or ""), payload.get("filename"),
                    payload.get("data") or "", bool(payload.get("replace")))
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, **r})

        if path == "/api/project/clone":
            try:
                r = project_clone(
                    str(payload.get("source") or S.cur.project or ""),
                    str(payload.get("new_code") or ""), payload.get("title"))
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, **r})

        if path == "/api/lipsync/review":
            try:
                r = lipsync_review(
                    str(payload.get("key") or ""), str(payload.get("status") or ""),
                    payload.get("comment") or "",
                    str(payload.get("reviewer") or "human:local"))
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, **r})

        if path == "/api/review/shot":
            try:
                r = per_shot_review(
                    payload.get("key"), str(payload.get("status") or ""),
                    payload.get("comment") or "")
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, "shot": r})

        if path == "/api/line/edit":
            try:
                r = line_edit(str(payload.get("seg") or ""), payload.get("text") or "")
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, **r})

        if path == "/api/shot/rerun":
            # 定向重做：清完成状态，随后跑「配音/渲染」阶段只会补这几句
            try:
                prts = payload.get("parts") or ["render"]
                if isinstance(prts, str):
                    prts = [prts]
                r = shot_rerun(str(payload.get("key") or ""), prts)
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, **r})

        if path == "/api/delivery/extras":
            # 生成字幕 SRT + 封面图（从台词与成片派生，写 episode.json.delivery）
            try:
                made = generate_delivery_extras()
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, "made": made})

        if path == "/api/delivery/export":
            # 一键打包：成片 + 字幕 + 封面 + 制作报告 → 一个 zip。
            try:
                pkg = build_export_package()
            except Exception as e:
                return self._send(400, {"ok": False,
                                        "error": f"{type(e).__name__}: {e}"})
            return self._send(200, {"ok": True, **pkg})

        if path == "/api/timeline/edit":
            # 人工时间轴剪辑。写 episode.json + 重新派生镜头表，失败不改文件。
            try:
                segs, total = timeline_edit(
                    str(payload.get("op") or ""), str(payload.get("id") or ""),
                    payload.get("params") or {})
            except (ValueError, TypeError) as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, "segments": len(segs), "total_frames": total})

        if path == "/api/review":
            try:
                review = apply_review(payload)
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            except Exception as e:
                return self._send(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})
            return self._send(200, {"ok": True, "review": review})

        if path == "/api/select":
            try:
                r = select(payload.get("project") or payload.get("code") or "",
                           payload.get("episode") or payload.get("code") or "")
            except FileNotFoundError as e:
                return self._send(404, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, **r})

        if path == "/api/project/delete":
            try:
                r = soft_delete("project", project=payload.get("name") or payload.get("project"),
                                by="human:local")
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, **r,
                                    "projects": list_projects()})

        if path == "/api/episode/delete":
            try:
                r = soft_delete("episode",
                                project=payload.get("project") or CURRENT["project"],
                                episode=payload.get("episode") or payload.get("code"),
                                by="human:local")
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, **r,
                                    "episodes": list_episodes(payload.get("project")
                                                              or CURRENT["project"])})

        if path == "/api/restore":
            try:
                r = restore_deleted(str(payload.get("kind") or ""),
                                    payload.get("project"), payload.get("episode"))
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, **r, "projects": list_projects()})

        if path == "/api/project/restore":
            try:
                r = restore_deleted("project", project=payload.get("name") or payload.get("project"))
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, **r, "projects": list_projects()})

        if path == "/api/episode/restore":
            try:
                r = restore_deleted("episode",
                                    project=payload.get("project") or CURRENT["project"],
                                    episode=payload.get("episode") or payload.get("code"))
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, **r,
                                    "episodes": list_episodes(payload.get("project")
                                                              or CURRENT["project"])})

        if path == "/api/ai/context":
            # 点「AI」时先取一份默认背景，弹窗里展示并允许用户改。
            # 新建项目弹窗显式传 project="" → 不带任何旧项目上下文。
            try:
                proj, code, ctx = _ai_request_ctx(payload)
                lines = _ai_context_lines(
                    ctx, str(payload.get("kind") or "generic"),
                    payload.get("extra") or {},
                    project=proj, episode_code=code)
            except Exception as e:
                return self._send(400, {"ok": False,
                                        "error": f"{type(e).__name__}: {e}"})
            return self._send(200, {"ok": True, "lines": lines,
                                    "text": "\n".join(lines)})

        if path == "/api/ai/fill":
            # 输入框旁的「AI」按钮：只返回建议文本，不写任何文件。
            # 用户确认填入后再走各自的保存流程 —— AI 不拥有事实源。
            try:
                proj, code, ctx = _ai_request_ctx(payload)
                kind = str(payload.get("kind") or "generic")
                r = ai_field(kind, str(payload.get("label") or ""),
                             str(payload.get("current") or ""),
                             payload.get("extra") or {}, ep=ctx,
                             project=proj,
                             episode_code=code,
                             instruction=str(payload.get("instruction") or ""),
                             context_text=(payload.get("context")
                                           if "context" in payload else None))
            except Exception as e:
                return self._send(400, {"ok": False,
                                        "error": f"{type(e).__name__}: {e}"})
            return self._send(200, {"ok": True, **r})

        if path == "/api/project/edit":
            proj = payload.get("project") or CURRENT["project"]
            fields = {}
            for k in PROJ_FIELD_PATHS:
                if k in payload and payload[k] is not None:
                    fields[k] = payload[k]
            if not fields:
                return self._send(400, {"ok": False, "error": "没有要保存的字段"})
            try:
                r = project_edit(proj, fields)
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)})
            return self._send(200, {"ok": True, **r, "data": project_page(proj)})

        if path == "/api/project/generate":
            proj = payload.get("project") or CURRENT["project"]
            if not proj:
                return self._send(400, {"ok": False, "error": "没选项目"})
            ok, msg = start_project_generate(proj, {
                "episodes": payload.get("episodes"),
                "with_shots": payload.get("with_shots", True),
                "with_characters": payload.get("with_characters", True),
                "overwrite": bool(payload.get("overwrite")),
                "story": payload.get("story"),
                "genre": payload.get("genre"),
            })
            return self._send(200 if ok else 409,
                              {"ok": ok, "msg": msg, "state": snapshot()})

        if path == "/api/episode/plan/edit":
            proj = payload.get("project") or CURRENT["project"]
            code = payload.get("code") or payload.get("episode")
            if not proj or not code:
                return self._send(400, {"ok": False, "error": "缺项目或集号"})
            p = ep_json_path(code, proj)
            ep = load_json(p, {}) or {}
            if not ep:
                return self._send(404, {"ok": False, "error": f"没有剧集 {code}"})
            ee = ep.setdefault("episode", {})
            ol = ep.setdefault("outline", {})
            for k in ("title", "hook_3s", "cliffhanger"):
                if payload.get(k) is not None:
                    ee[k] = payload[k]
            if payload.get("synopsis") is not None:
                ee["synopsis"] = payload["synopsis"]
            # 同步大纲里对应的那条，项目页与逐集页才不会显示两个版本
            for it in (ol.get("episodes") or []):
                try:
                    if int(it.get("no") or 0) == int(ee.get("ep_no") or 0):
                        if payload.get("title") is not None:
                            it["title"] = payload["title"]
                        if payload.get("synopsis") is not None:
                            it["synopsis"] = payload["synopsis"]
                        break
                except Exception:
                    continue
            write_json_atomic(p, ep)
            return self._send(200, {"ok": True, "code": code,
                                    "data": project_page(proj)})

        if path == "/api/assets/edit":
            kind = str(payload.get("kind") or "")
            if kind not in ("character", "scene"):
                return self._send(400, {"ok": False, "error": "kind 只能是 character / scene"})
            key = str(payload.get("id") or payload.get("name") or "")
            ep = episode()
            arr = ((ep.get("assets") or {})
                   .get("characters" if kind == "character" else "scenes") or [])
            hit = None
            for row in arr:
                if not isinstance(row, dict):
                    continue
                if key and str(row.get("id") or row.get("name") or
                               row.get("title") or "") == key:
                    hit = row
                    break
            if hit is None:
                return self._send(404, {"ok": False, "error": f"没有 {kind} {key}"})
            allowed = (("name", "appearance", "personality", "voice_hint", "voice_id")
                       if kind == "character" else ("title", "name", "prompt"))
            fields = payload.get("fields") or {}
            for k in allowed:
                if k in fields and fields[k] is not None:
                    hit[k] = fields[k]
            write_json_atomic(ep_json_path(), ep)
            return self._send(200, {"ok": True, "kind": kind, "id": key})

        if path == "/api/episode/preview":
            # 新建剧集弹窗里的「AI」：按前/后集生成，而不是拿第一集当背景
            proj = payload.get("project") or CURRENT["project"]
            if not proj:
                return self._send(400, {"ok": False, "error": "没选项目"})
            try:
                r = ai_preview_episode(
                    proj, mode=str(payload.get("mode") or "append"),
                    after=payload.get("after") or None,
                    instruction=str(payload.get("instruction") or ""))
            except Exception as e:
                return self._send(400, {"ok": False,
                                        "error": f"{type(e).__name__}: {e}"})
            return self._send(200, {"ok": True, **r})

        if path == "/api/project/new":
            try:
                # post() 会给所有请求补当前 project（全局有意设计，别动它）。
                # 新建「项目」时这个补进来的 project 必须在这里丢掉，否则
                # new_project 会走「在已有项目下加一集」分支 —— 表现就是
                # 「新建项目把内容加到了原项目」（2026-12-02 实测）。
                kind = str(payload.get("kind") or "")
                proj = None if kind == "project" else (payload.get("project") or None)
                r = new_project(payload.get("name"), payload.get("title"),
                                payload.get("story"),
                                payload.get("episodes") or 30,
                                proj,
                                genre=payload.get("genre") or None,
                                target_seconds=payload.get("target_seconds"),
                                mode=str(payload.get("mode") or "append"),
                                after=payload.get("after") or None,
                                use_ai=bool(payload.get("ai")),
                                hook_3s=payload.get("hook_3s") or "",
                                cliffhanger=payload.get("cliffhanger") or "")
            except Exception as e:
                return self._send(400, {"ok": False,
                                        "error": f"{type(e).__name__}: {e}"})
            return self._send(200, {"ok": True, "result": r,
                                    "projects": list_projects()})

        if path == "/api/db/sync":
            r = SYNC.sync_all(force=bool(payload.get("force")))
            return self._send(200 if not r.get("errors") else 207,
                              {"ok": not r.get("errors"), "result": r,
                               "counts": DB.count_rows()})

        if path == "/api/stage":
            stage = payload.get("stage") or ""
            if stage not in STAGES and stage not in ("全流程", "快速开始", "制作成片", "口型人眼判定"):
                return self._send(400, {"ok": False, "error": f"未知阶段 {stage}"})
            proj = payload.get("project") or CURRENT["project"]
            ep = payload.get("episode") or CURRENT["episode"]
            if not ep:
                return self._send(400, {"ok": False, "error": "没选剧集"})
            ok, msg = start_stage(proj, ep, stage, payload.get("params") or {})
            return self._send(200 if ok else 409,
                              {"ok": ok, "msg": msg,
                               "state": snapshot()})

        if path == "/api/comfy/push":
            name = payload.get("name") or ""
            try:
                wf = read_workflow(name)
            except FileNotFoundError as e:
                return self._send(404, {"ok": False, "error": str(e)})
            r = comfy_push_workflow(name, wf)
            return self._send(200 if r.get("ok") else 400,
                              {**r, "browser_url": comfy_browser_url()})

        if path == "/api/comfy/run":
            try:
                r = comfy_submit(payload.get("name") or "",
                                 payload.get("params") or {})
            except FileNotFoundError as e:
                return self._send(404, {"ok": False, "error": str(e)})
            return self._send(200 if r.get("ok") else 400, r)

        if path.startswith("/api/jobs/") and path.endswith("/retry"):
            try:
                job_id = int(path.split("/")[-2])
            except Exception:
                return self._send(400, {"ok": False, "error": "job id 必须是整数"})
            job = DB.get_job(job_id)
            if not job:
                return self._send(404, {"ok": False, "error": "任务不存在"})
            if job.get("status") not in ("failed", "cancelled", "succeeded"):
                return self._send(409, {"ok": False, "error": "只有结束的任务可以重试"})
            try:
                prm = json.loads(job.get("params_json") or "{}")
            except Exception:
                prm = {}
            if prm.get("_entry") != "stage":
                return self._send(400, {"ok": False, "error": "该旧动作没有可重试的阶段参数"})
            try:
                select(prm["project"], prm["episode"])
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)})
            ok, msg = start_stage(prm["project"], prm["episode"], prm["stage"], prm.get("params") or {})
            return self._send(200 if ok else 409, {"ok": ok, "msg": msg, "state": snapshot()})

        if path.startswith("/api/jobs/") and path.endswith("/cancel"):
            try:
                job_id = int(path.split("/")[-2])
            except Exception:
                return self._send(400, {"ok": False, "error": "job id 必须是整数"})
            job = DB.get_job(job_id)
            if not job:
                return self._send(404, {"ok": False, "error": "任务不存在"})
            if job.get("status") == "running":
                return self._send(409, {"ok": False, "error": "当前阶段正在执行，暂不支持中途强制中断"})
            if job.get("status") != "queued":
                return self._send(409, {"ok": False, "error": "只有排队中的任务可以取消"})
            DB.update_job(job_id, status="cancelled", rc=1)
            DB.add_job_event(job_id, "用户取消", "warn")
            return self._send(200, {"ok": True})

        if path == "/api/action":
            # 老入口：动作名只从 body 取，别用 URL 尾段当兜底
            # （那个值是字面量 "action"，并发时会覆盖真动作名）
            name = payload.get("name") or ""
            if not name:
                return self._send(400, {"ok": False, "msg": "缺少 name 字段"})
            ok, msg = start_action(name, payload)
            return self._send(200 if ok else 409,
                              json.dumps({"ok": ok, "msg": msg,
                                          "state": snapshot()}, ensure_ascii=False))

        return self._send(404, {"error": "not found"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8950)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    for f in ("index.html", "app.js", "style.css"):
        if not (WEB / f).exists():
            print(f"缺前端文件 {WEB/f}")
            return 1
    # 003：正文归档表 + 生成调用审计表。已存在的库不会重新跑 init 脚本，
    # 所以每次启动都幂等 apply 一遍；失败只告警，不挡文件流程。
    try:
        ok, msg = DB.apply_schema_files([str(SCHEMA_003)])
        if not ok:
            print(f"[warn] 003 schema 应用失败：{msg}", flush=True)
    except Exception as e:
        print(f"[warn] 003 schema 应用异常：{e}", flush=True)

    def _sync_loop():
        # 首轮稍等一会儿，让服务先起来；之后每 5 秒增量同步一次。
        time.sleep(3)
        while True:
            try:
                SYNC.sync_all()
            except Exception:
                pass
            time.sleep(5)

    threading.Thread(target=_sync_loop, daemon=True).start()

    try:
        stale = DB.fail_stale_jobs()
        if stale:
            print(f"已将 {stale} 个重启前残留任务标记为失败，可在任务中心重试", flush=True)
    except Exception:
        pass
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"短剧制作平台 → http://{a.host}:{a.port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n停了")
    return 0


if __name__ == "__main__":
    sys.exit(main())
