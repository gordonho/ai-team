#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台 v2 · 数据同步：episode.json → MySQL 全量归档。

分工：
  · episode.json 是**流水线工作副本**，各个 stage 继续读写它；
  · MySQL 是**权威归档**：projects / episodes 索引 + 正文快照
    （episode_documents / project_documents）+ 结构化拆表
    （shots / characters / scenes）。
  · 图片/音频/视频不进库，只存路径与 md5（assets 表已有），
    生成参数走 generation_calls（见 数据层.start_generation_call）。

幂等：
  · 每集的 episode_documents.doc_md5 与文件 md5 相同就跳过正文与镜头重写；
  · 其余都是 INSERT ... ON DUPLICATE KEY UPDATE / 先删后插，可重复跑。

降级：
  · DB 不可用、表还没建（003 没应用）时全部吞掉异常，返回统计，
    绝不阻塞文件流程。
"""
import hashlib
import json
import os
import sys
import threading
import time

V2 = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(V2))
sys.path.insert(0, V2)

import importlib.util


def _load(name, fname):
    sp = importlib.util.spec_from_file_location(name, os.path.join(V2, fname))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


DB = _load("数据层", "数据层.py")

PROJECTS = os.path.join(ROOT, "项目")
DEL_MARK = ".deleted.json"
PROJ_DEL_MARK = ".project-deleted.json"

# 最近一次同步结果，给 /api/db/status 展示
LAST = {"at": "", "ok": False, "episodes": 0, "skipped": 0, "errors": []}
_LOCK = threading.Lock()


def _md5_file(path):
    h = hashlib.md5()
    try:
        with open(path, "rb") as f:
            for blk in iter(lambda: f.read(1 << 20), b""):
                h.update(blk)
        return h.hexdigest()
    except Exception:
        return ""


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _dumps(obj):
    return json.dumps(obj, ensure_ascii=False, default=str)


def _ep_no(code, ep):
    ee = ep.get("episode") or {}
    try:
        return int(ee.get("ep_no"))
    except Exception:
        import re
        m = re.search(r"(\d+)", str(code or ""))
        return int(m.group(1)) if m else 1


def iter_episode_files():
    """遍历所有集文件，产出 (项目代号, 集号, 文件路径, 项目目录)。

    与 服务端.list_projects 的目录规则一致：
      新布局 项目/<项目>/<集号>/01-剧本/<集号>.episode.json
      旧布局 项目/<集号>/01-剧本/<集号>.episode.json（项目名看 episode.project）
    """
    if not os.path.isdir(PROJECTS):
        return
    for name in sorted(os.listdir(PROJECTS)):
        d = os.path.join(PROJECTS, name)
        if not os.path.isdir(d):
            continue
        new_eps = []
        for sub in sorted(os.listdir(d)):
            sd = os.path.join(d, sub)
            if not os.path.isdir(sd):
                continue
            f = os.path.join(sd, "01-剧本", f"{sub}.episode.json")
            if os.path.exists(f):
                new_eps.append((sub, f))
        if new_eps:
            for code, f in new_eps:
                yield name, code, f, d
            continue
        f = os.path.join(d, "01-剧本", f"{name}.episode.json")
        if os.path.exists(f):
            proj = (_load(f).get("episode") or {}).get("project") or name
            yield proj, name, f, d


def _shot_rows(ep):
    rows = []
    for i, s in enumerate(ep.get("shots") or []):
        if not isinstance(s, dict):
            continue
        d = s.get("duration_sec")
        try:
            d = float(d) if d is not None else None
        except Exception:
            d = None
        rows.append({
            "shot_key": str(s.get("key") or ""),
            "seq": i,
            "scene_id": str(s.get("scene_id") or "") or None,
            "shot_type": s.get("type") or None,
            "duration_sec": d,
            "text": s.get("text") or None,
            "prompt": (s.get("video") or {}).get("prompt") or None,
            "character_id": s.get("character_id") or None,
            "emotion": ((s.get("voice") or {}).get("emotion")
                        or s.get("emotion") or None),
            "video": s.get("video") or {},
            "voice": s.get("voice") or {},
            "still": s.get("still") or {},
            "meta": {k: v for k, v in s.items()
                     if k not in ("video", "voice", "still")},
        })
    return rows


def _ensure_project(proj, proj_dir_path, ep):
    ee = ep.get("episode") or {}
    sp = ep.get("spec") or {}
    root_rel = os.path.relpath(proj_dir_path, ROOT)
    prow = DB.get_project_by_root(root_rel)
    if not prow:
        pid, _ = DB.create_project(
            proj, root_rel,
            title=ee.get("series_title") or proj,
            platform=ee.get("platform") or "红果短剧",
            total_episodes=int(ee.get("total_episodes") or 30),
            width=int(sp.get("width") or 1080),
            height=int(sp.get("height") or 720),
            fps=int(sp.get("fps") or 25),
            render_fps=int(sp.get("render_fps") or 24),
            created_by="sync")
        prow = DB.get_project_by_root(root_rel) if not pid else DB.get_project(pid)
        if not prow:
            prow = DB.get_project_by_root(root_rel)
    return prow


def sync_episode(proj, code, file_path=None, proj_dir_path=None, force=False):
    """把一集写进 MySQL。返回 dict(episode_id, synced, skipped, error)。"""
    res = {"project": proj, "code": code, "episode_id": None,
           "synced": False, "skipped": False, "error": ""}
    try:
        f = file_path or os.path.join(ROOT, "项目", proj, code, "01-剧本",
                                      f"{code}.episode.json")
        if not os.path.exists(f):
            res["error"] = "episode.json 不存在"
            return res
        ep = _load(f)
        if not isinstance(ep, dict) or not ep:
            res["error"] = "episode.json 读不出内容"
            return res
        d = proj_dir_path or os.path.dirname(os.path.dirname(f))
        prow = _ensure_project(proj, d, ep)
        if not prow:
            res["error"] = ("项目索引写不进 DB："
                            + (DB._HEALTH.get("error") or "未知原因"))
            return res
        pid = prow["id"]

        ee = ep.get("episode") or {}
        done = ((ep.get("pipeline") or {}).get("stages_done") or [])
        deleted = os.path.exists(
            os.path.join(os.path.dirname(f), f"{code}.deleted.json"))
        # 注意：episodes.status 是 ENUM，没有 deleted 值（001 定版不能改），
        # 软删除的集只能记为 draft；删除标记仍以文件为准。
        status = "draft" if deleted else (
            "delivered" if (ep.get("delivery") or {}).get("file") else "editing")
        res["episode_id"] = DB.upsert_episode_file(
            pid, _ep_no(code, ep), os.path.relpath(f, ROOT),
            code=code, title=ee.get("title") or code,
            status=status, stage=(done[-1] if done else "script"),
            shot_table=os.path.relpath(os.path.join(
                os.path.dirname(os.path.dirname(f)), "03-分镜",
                f"{code}-镜头表.json"), ROOT),
            frames_total=sum(int((s.get("duration_sec") or 0) * 24)
                             for s in (ep.get("shots") or [])
                             if isinstance(s, dict)),
            segments_total=len(ep.get("shots") or []),
            audio_master=(ep.get("audio_master") or {}).get("file"),
            duration_sec=(ep.get("audio_master") or {}).get("seconds"))
        eid = res["episode_id"]
        if not eid:
            res["error"] = "集索引写不进 DB：" + (DB._HEALTH.get("error") or "未知原因")
            return res

        doc_md5 = _md5_file(f)
        prev = DB.get_episode_document(eid)
        if not force and prev and prev.get("doc_md5") == doc_md5:
            res["skipped"] = True
            return res
        DB.upsert_episode_document(eid, pid, code, doc_md5, _dumps(ep))
        DB.replace_shots(eid, _shot_rows(ep))

        for c in ((ep.get("assets") or {}).get("characters") or []):
            if not isinstance(c, dict):
                continue
            name = c.get("name") or c.get("id")
            if not name:
                continue
            DB.upsert_character(
                pid, name, episode_id=eid, role=c.get("role"),
                appearance=c.get("appearance"), personality=c.get("personality"),
                voice_id=c.get("voice_id"),
                meta={k: v for k, v in c.items()
                      if k not in ("appearance", "personality", "voice_id", "name")})
        for sc in ((ep.get("assets") or {}).get("scenes") or []):
            if not isinstance(sc, dict):
                continue
            name = sc.get("title") or sc.get("name") or sc.get("id")
            if not name:
                continue
            DB.upsert_scene(pid, str(name),
                            description=sc.get("prompt") or sc.get("description"),
                            meta=sc)
        res["synced"] = True
        return res
    except Exception as e:
        res["error"] = f"{type(e).__name__}: {e}"
        return res


def sync_project(proj, force=False):
    rows = [x for x in iter_episode_files() if x[0] == proj]
    out = {"project": proj, "episodes": 0, "skipped": 0, "errors": []}
    docs = []
    for p, code, f, d in rows:
        r = sync_episode(p, code, file_path=f, proj_dir_path=d, force=force)
        if r.get("synced"):
            out["episodes"] += 1
        elif r.get("skipped"):
            out["skipped"] += 1
        if r.get("error"):
            out["errors"].append(f"{code}: {r['error']}")
        docs.append({"proj": p, "code": code, "file": f})
    # 项目文档：把该项目的集目录聚成一份快照，方便整剧恢复
    if docs:
        _sync_project_document(proj, docs)
    return out


def _sync_project_document(proj, docs):
    try:
        prow = DB.get_project_by_root(os.path.relpath(
            os.path.join(PROJECTS, proj), ROOT))
        if not prow:
            # 旧布局：项目根是某一集目录，按第一份 episode.json 反推
            if docs:
                prow = DB.get_project_by_root(os.path.relpath(
                    os.path.dirname(os.path.dirname(docs[0]["file"])), ROOT))
        if not prow:
            return
        eps = []
        for item in docs:
            ep = _load(item["file"])
            ee = ep.get("episode") or {}
            eps.append({"code": item["code"], "title": ee.get("title") or "",
                        "ep_no": _ep_no(item["code"], ep),
                        "series_title": ee.get("series_title") or "",
                        "synopsis": ee.get("synopsis") or "",
                        "shots": len(ep.get("shots") or []),
                        "stages_done": (ep.get("pipeline") or {}).get("stages_done") or []})
        eps.sort(key=lambda x: (x.get("ep_no") or 0, x.get("code") or ""))
        doc = {"project": proj, "title": (eps[0].get("series_title")
                                          if eps else proj) or proj,
               "episode_count": len(eps), "episodes": eps}
        text = _dumps(doc)
        DB.upsert_project_document(prow["id"], hashlib.md5(
            text.encode("utf-8")).hexdigest(), text)
    except Exception:
        pass


def sync_all(force=False):
    """全量同步所有项目。返回统计；异常不抛。

    后台线程与手动 /api/db/sync 可能同时进来，用锁串行化，
    否则同一条集会被两路一起插入，出现重复索引行。
    """
    with _LOCK:
        return _sync_all_locked(force=force)


def _sync_all_locked(force=False):
    t0 = time.time()
    out = {"projects": 0, "episodes": 0, "skipped": 0, "errors": []}
    try:
        projs = []
        for p, code, f, d in iter_episode_files():
            if p not in projs:
                projs.append(p)
        for p in projs:
            r = sync_project(p, force=force)
            out["projects"] += 1
            out["episodes"] += r.get("episodes", 0)
            out["skipped"] += r.get("skipped", 0)
            out["errors"].extend(r.get("errors") or [])
    except Exception as e:
        out["errors"].append(f"{type(e).__name__}: {e}")
    out["seconds"] = round(time.time() - t0, 3)
    out["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    LAST.update({"at": out["at"], "ok": not out["errors"],
                 "episodes": out["episodes"], "skipped": out["skipped"],
                 "errors": out["errors"][:5]})
    return out


def counts():
    """各表行数 + 最近一次同步状态，给 /api/db/status。"""
    return {"counts": DB.count_rows(), "last_sync": dict(LAST)}


if __name__ == "__main__":
    print(json.dumps(sync_all(force="--force" in sys.argv),
                     ensure_ascii=False, indent=1))
