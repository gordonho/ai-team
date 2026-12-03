#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台 v2 · MySQL 数据访问层。

依赖：pymysql（纯 Python，容器里 pip 装，46KB wheel）。
降级：DB 不可用时**不崩**——所有函数返回空/None，平台照常读写
      episode.json。这是刻意的：MySQL 是账本，不是成片的依赖。

连接参数从环境变量读（容器里由 compose 注入）：
  DB_HOST / DB_PORT / DB_NAME / DB_USER / DB_PASSWORD

原则（与 schema/001_init.sql 头部一致，别改）：
  · DB 只存索引与状态，正文留在 episode.json
  · 二进制不进 DB，只存路径 + md5
  · 单向写入：DB 里的状态只能由流水线更新，UI 不能直接改
"""
import contextlib
import json
import os
import threading
import time

try:
    import pymysql
    from pymysql.cursors import DictCursor
    HAVE_PYMYSQL = True
except Exception:
    pymysql = None
    DictCursor = None
    HAVE_PYMYSQL = False

DB_HOST = os.environ.get("DB_HOST", "127.0.0.1")
DB_PORT = int(os.environ.get("DB_PORT", "3307"))
DB_NAME = os.environ.get("DB_NAME", "ai_platform")
DB_USER = os.environ.get("DB_USER", "aiteam")
DB_PASSWORD = os.environ.get("DB_PASSWORD", "aiteampw")

_local = threading.local()
_HEALTH = {"ok": False, "error": "", "checked": 0.0, "latency_ms": 0}


def _connect():
    if not HAVE_PYMYSQL:
        raise RuntimeError("没有 pymysql")
    return pymysql.connect(
        host=DB_HOST, port=DB_PORT, user=DB_USER, password=DB_PASSWORD,
        database=DB_NAME, charset="utf8mb4", cursorclass=DictCursor,
        connect_timeout=5, read_timeout=20, write_timeout=20,
        autocommit=True,
    )


@contextlib.contextmanager
def cursor(commit=False):
    """拿一个游标。commit=True 时提交事务。"""
    if not HAVE_PYMYSQL:
        yield None
        return
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = _connect()
        _local.conn = conn
    try:
        with conn.cursor() as cur:
            yield cur
            if commit:
                conn.commit()
    except Exception:
        # 连接坏了就丢弃，下次重建
        try:
            conn.close()
        except Exception:
            pass
        _local.conn = None
        raise


def query(sql, args=None):
    """查列表。DB 不可用 → 返回空列表，不抛。"""
    try:
        with cursor() as cur:
            if cur is None:
                return []
            cur.execute(sql, args or ())
            return list(cur.fetchall())
    except Exception as e:
        _HEALTH["ok"] = False
        _HEALTH["error"] = f"{type(e).__name__}: {e}"
        return []


def query_one(sql, args=None):
    rows = query(sql, args)
    return rows[0] if rows else None


def execute(sql, args=None):
    """写一行。返回受影响行数，DB 不可用 → 0。"""
    try:
        with cursor(commit=True) as cur:
            if cur is None:
                return 0
            cur.execute(sql, args or ())
            return cur.rowcount
    except Exception as e:
        _HEALTH["ok"] = False
        _HEALTH["error"] = f"{type(e).__name__}: {e}"
        return 0


def execute_many(sql, seq):
    try:
        with cursor(commit=True) as cur:
            if cur is None:
                return 0
            n = 0
            for a in seq:
                cur.execute(sql, a)
                n += cur.rowcount
            return n
    except Exception as e:
        _HEALTH["ok"] = False
        _HEALTH["error"] = f"{type(e).__name__}: {e}"
        return 0


def health():
    """健康检查：真连一次库。"""
    if not HAVE_PYMYSQL:
        return {"ok": False, "error": "缺 pymysql", "driver": False}
    t0 = time.time()
    try:
        with cursor() as cur:
            if cur is None:
                raise RuntimeError("无游标")
            cur.execute("SELECT 1 AS x")
            cur.fetchone()
        dt = (time.time() - t0) * 1000
        _HEALTH.update(ok=True, error="", latency_ms=round(dt, 1), checked=time.time())
        return {"ok": True, "error": "", "latency_ms": round(dt, 1),
                "host": DB_HOST, "port": DB_PORT, "db": DB_NAME, "driver": True}
    except Exception as e:
        _HEALTH.update(ok=False, error=f"{type(e).__name__}: {e}", checked=time.time())
        return {"ok": False, "error": _HEALTH["error"], "driver": True,
                "host": DB_HOST, "port": DB_PORT, "db": DB_NAME}


def tables():
    """列出表——看 schema 有没有真的建上。"""
    return [r["TABLE_NAME"] for r in
            query("SELECT TABLE_NAME FROM information_schema.TABLES "
                  "WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME", (DB_NAME,))]


def apply_schema_files(paths):
    """执行 SQL 文件（按顺序）。返回 (ok, 消息)。"""
    for p in paths:
        if not os.path.exists(p):
            continue
        sql = open(p, encoding="utf-8").read()
        # 去掉注释行，按 ; 拆语句
        stmts = []
        for chunk in sql.split(";"):
            lines = [ln for ln in chunk.split("\n")
                     if not ln.strip().startswith("--")]
            s = "\n".join(lines).strip()
            if s:
                stmts.append(s)
        for s in stmts:
            try:
                with cursor(commit=True) as cur:
                    if cur is None:
                        return False, "无 pymysql"
                    cur.execute(s)
            except Exception as e:
                return False, f"{os.path.basename(p)}: {type(e).__name__}: {e} | {s[:120]}"
    return True, "ok"


# ---------- 业务：项目 ----------

def list_projects():
    """项目列表。视图 v_project_overview 的主键列名是 project_id（不是 id）。"""
    t = tables()
    if "v_project_overview" in t:
        return query("SELECT * FROM v_project_overview ORDER BY created_at DESC")
    return query("SELECT *, id AS project_id FROM projects ORDER BY created_at DESC")


def get_project(pid):
    return query_one("SELECT * FROM projects WHERE id=%s", (pid,))


def create_project(name, root_dir, title="", platform="红果短剧",
                   total_episodes=30, width=1080, height=1920, fps=25,
                   render_fps=24, created_by="system", logline="", synopsis=""):
    """建项目。root_dir 唯一 → 已存在就返回那一行（幂等）。"""
    ex = get_project_by_root(root_dir)
    if ex:
        return ex["id"], False
    execute(
        "INSERT INTO projects (name, root_dir, title, platform, logline, synopsis,"
        " total_episodes, width, height, fps, render_fps, status, created_by)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s)",
        (name, root_dir, title, platform, logline, synopsis, total_episodes,
         width, height, fps, render_fps, created_by))
    row = get_project_by_root(root_dir)
    return (row["id"] if row else None), True


def get_project_by_root(root_dir):
    return query_one("SELECT * FROM projects WHERE root_dir=%s", (root_dir,))


def delete_project(pid):
    return execute("DELETE FROM projects WHERE id=%s", (pid,))


# ---------- 业务：分集 ----------

def list_episodes(pid):
    """项目下的集（按集号排）。"""
    return query("SELECT * FROM episodes WHERE project_id=%s ORDER BY ep_no", (pid,))


def get_episode(eid):
    return query_one("SELECT * FROM episodes WHERE id=%s", (eid,))


def count_episodes(project_id):
    """项目下已有多少集。加新集时算 ep_no 用。"""
    row = query_one("SELECT COUNT(*) AS n FROM episodes WHERE project_id=%s",
                    (project_id,))
    return int(row["n"]) if row else 0


def upsert_episode(pid, ep_no, episode_json_path, code="", title="",
                   status="draft", stage="script", shot_table=None,
                   frames_total=0, segments_total=0, audio_master=None,
                   duration_sec=None):
    """分集 upsert。写完回读校验——这是 001 schema 定的规矩。"""
    ex = query_one("SELECT * FROM episodes WHERE project_id=%s AND ep_no=%s", (pid, ep_no))
    if ex:
        execute("UPDATE episodes SET episode_json_path=%s, code=%s, title=%s,"
                " status=%s, stage=%s, shot_table=%s, frames_total=%s,"
                " segments_total=%s, audio_master=%s, duration_sec=%s"
                " WHERE id=%s",
                (episode_json_path, code, title, status, stage, shot_table,
                 frames_total, segments_total, audio_master, duration_sec, ex["id"]))
        return ex["id"]
    execute("INSERT INTO episodes (project_id, ep_no, code, title, episode_json_path,"
            " shot_table, status, stage, frames_total, segments_total,"
            " audio_master, duration_sec) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (pid, ep_no, code, title, episode_json_path, shot_table, status, stage,
             frames_total, segments_total, audio_master, duration_sec))
    row = query_one("SELECT * FROM episodes WHERE project_id=%s AND ep_no=%s", (pid, ep_no))
    return row["id"] if row else None


def set_episode_stage(eid, stage, status=None):
    if status:
        return execute("UPDATE episodes SET stage=%s, status=%s WHERE id=%s",
                       (stage, status, eid))
    return execute("UPDATE episodes SET stage=%s WHERE id=%s", (stage, eid))


def upsert_episode_file(pid, ep_no, episode_json_path, **kw):
    """按 episode_json_path 优先定位集，避免同项目里 ep_no 撞车互相覆盖。

    episode.json 的 ep_no 是「剧集序号」，**文件路径才是这一集的唯一键**：
    历史数据里存在同项目两集 ep_no 相同的情况（如某项目里有一集代号
    等于项目名、ep_no=2，与真正的 EP02 冲突）。只按 (project_id, ep_no)
    upsert 会把别人那一行改掉，正文/镜头就会在两集之间来回覆盖。
    """
    ex = query_one("SELECT id FROM episodes WHERE project_id=%s"
                   " AND episode_json_path=%s ORDER BY id DESC LIMIT 1",
                   (pid, episode_json_path))
    if ex:
        execute("UPDATE episodes SET ep_no=%s, code=%s, title=%s, status=%s,"
                " stage=%s, shot_table=%s, frames_total=%s, segments_total=%s,"
                " audio_master=%s, duration_sec=%s WHERE id=%s",
                (ep_no, kw.get("code", ""), kw.get("title", ""),
                 kw.get("status", "draft"), kw.get("stage", "script"),
                 kw.get("shot_table"), kw.get("frames_total", 0),
                 kw.get("segments_total", 0), kw.get("audio_master"),
                 kw.get("duration_sec"), ex["id"]))
        return ex["id"]
    row = query_one("SELECT id FROM episodes WHERE project_id=%s AND ep_no=%s",
                    (pid, ep_no))
    if row:
        m = query_one("SELECT MAX(ep_no) AS m FROM episodes WHERE project_id=%s",
                      (pid,))
        ep_no = int((m or {}).get("m") or 0) + 1
    return upsert_episode(pid, ep_no, episode_json_path, **kw)


# ---------- 业务：用户 ----------

def ensure_user(name, role="editor", agent_kind=None, api_token=None):
    ex = query_one("SELECT * FROM users WHERE name=%s", (name,))
    if ex:
        if agent_kind and ex.get("agent_kind") != agent_kind:
            execute("UPDATE users SET agent_kind=%s WHERE id=%s", (agent_kind, ex["id"]))
        return ex["id"]
    execute("INSERT INTO users (name, role, agent_kind, api_token) VALUES (%s,%s,%s,%s)",
            (name, role, agent_kind, api_token))
    row = query_one("SELECT id FROM users WHERE name=%s", (name,))
    return row["id"] if row else None


def list_users():
    return query("SELECT id,name,role,agent_kind,email,is_active,created_at FROM users "
                 "ORDER BY id")


def user_by_token(tok):
    if not tok:
        return None
    return query_one("SELECT * FROM users WHERE api_token=%s AND is_active=1", (tok,))


# ---------- 业务：任务 ----------

def create_job(episode_id, kind, params=None):
    execute("INSERT INTO jobs (episode_id, kind, params_json, status) VALUES (%s,%s,%s,'queued')",
            (episode_id, kind, json.dumps(params or {}, ensure_ascii=False)))
    row = query_one("SELECT id FROM jobs WHERE episode_id=%s ORDER BY id DESC LIMIT 1",
                    (episode_id,))
    return row["id"] if row else None


def update_job(job_id, status=None, rc=None, log_path=None):
    sets, args = [], []
    if status:
        sets.append("status=%s"); args.append(status)
        if status == "running":
            sets.append("started_at=NOW()")
        if status in ("succeeded", "failed", "cancelled"):
            sets.append("finished_at=NOW()")
    if rc is not None:
        sets.append("rc=%s"); args.append(rc)
    if log_path:
        sets.append("log_path=%s"); args.append(log_path)
    if not sets:
        return 0
    args.append(job_id)
    return execute(f"UPDATE jobs SET {','.join(sets)} WHERE id=%s", args)


def get_job(job_id):
    return query_one("SELECT * FROM jobs WHERE id=%s", (job_id,))


def list_jobs(episode_id=None, limit=50, project_id=None):
    """任务列表。episode_id 精确到集；project_id 收窄到项目（join episodes）。

    项目/集号一并带出来，任务中心（全局）才看得出每条任务属于哪部剧。
    """
    sel = ("SELECT j.*, e.code AS episode_code, p.name AS project_name,"
           " p.title AS project_title FROM jobs j"
           " LEFT JOIN episodes e ON e.id=j.episode_id"
           " LEFT JOIN projects p ON p.id=e.project_id")
    if episode_id:
        return query(sel + " WHERE j.episode_id=%s ORDER BY j.id DESC LIMIT %s",
                     (episode_id, limit))
    if project_id:
        return query(sel + " WHERE e.project_id=%s ORDER BY j.id DESC LIMIT %s",
                     (project_id, limit))
    return query(sel + " ORDER BY j.id DESC LIMIT %s", (limit,))


def fail_stale_jobs(note="服务重启，任务中断"):
    """把上次进程残留的 running 任务标成 failed；重试由用户或调度器发起。"""
    rows = query("SELECT id FROM jobs WHERE status='running'")
    for row in rows:
        update_job(row["id"], status="failed", rc=1)
        add_job_event(row["id"], note, "error")
    return len(rows)


def add_job_event(job_id, msg, level="info"):
    return execute("INSERT INTO job_events (job_id, level, msg) VALUES (%s,%s,%s)",
                   (job_id, level, msg))


def job_events(job_id, limit=200):
    return query("SELECT * FROM job_events WHERE job_id=%s ORDER BY id LIMIT %s",
                 (job_id, limit))


# ---------- 业务：外部渲染任务 ----------

def create_render_job(project_id, episode_id, engine, task_type, params=None,
                      shot_ref=None, segment_ref=None, tier=None,
                      duration_sec=None, status="queued", job_row_id=None):
    execute("INSERT INTO render_jobs (project_id, episode_id, job_row_id, engine,"
            " task_type, shot_ref, segment_ref, tier, duration_sec, status, params)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (project_id, episode_id, job_row_id, engine, task_type, shot_ref,
             segment_ref, tier, duration_sec, status,
             json.dumps(params or {}, ensure_ascii=False)))
    row = query_one("SELECT id FROM render_jobs WHERE episode_id=%s ORDER BY id DESC LIMIT 1",
                     (episode_id,))
    return row["id"] if row else None


def update_render_job(rj_id, status=None, external_job_id=None, result=None,
                      error=None, cost_credits=None):
    sets, args = [], []
    if status:
        sets.append("status=%s"); args.append(status)
        if status == "running":
            sets.append("started_at=NOW()")
        if status in ("done", "failed", "cancelled"):
            sets.append("finished_at=NOW()")
    if external_job_id:
        sets.append("external_job_id=%s"); args.append(external_job_id)
    if result is not None:
        sets.append("result=%s"); args.append(json.dumps(result, ensure_ascii=False))
    if error:
        sets.append("error=%s"); args.append(error)
    if cost_credits is not None:
        sets.append("cost_credits=%s"); args.append(cost_credits)
    if not sets:
        return 0
    args.append(rj_id)
    return execute(f"UPDATE render_jobs SET {','.join(sets)} WHERE id=%s", args)


def list_render_jobs(episode_id=None, limit=100):
    if episode_id:
        return query("SELECT * FROM render_jobs WHERE episode_id=%s ORDER BY id DESC LIMIT %s",
                     (episode_id, limit))
    return query("SELECT * FROM render_jobs ORDER BY id DESC LIMIT %s", (limit,))


def find_render_job_by_external(external_job_id):
    return query_one("SELECT * FROM render_jobs WHERE external_job_id=%s"
                     " ORDER BY id DESC LIMIT 1", (external_job_id,))


# ---------- 业务：资产 / 成片 / 验收 / 流水 ----------

def upsert_asset(project_id, kind, ref_id, episode_id=None, display_name="",
                 file_path=None, md5=None, bytes_=None, meta=None):
    execute("INSERT INTO assets (project_id, episode_id, kind, ref_id, display_name,"
            " file_path, md5, bytes, meta) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)"
            " ON DUPLICATE KEY UPDATE display_name=VALUES(display_name),"
            " file_path=VALUES(file_path), md5=VALUES(md5), bytes=VALUES(bytes),"
            " meta=VALUES(meta)",
            (project_id, episode_id, kind, ref_id, display_name, file_path, md5,
             bytes_, json.dumps(meta or {}, ensure_ascii=False)))
    return 1


def list_assets(project_id, kind=None):
    if kind:
        return query("SELECT * FROM assets WHERE project_id=%s AND kind=%s ORDER BY ref_id",
                     (project_id, kind))
    return query("SELECT * FROM assets WHERE project_id=%s ORDER BY kind, ref_id",
                 (project_id,))


def add_delivery(episode_id, file_path, file_name, md5="", bytes_=0,
                 width=None, height=None, frames=None, duration_sec=None, is_final=0):
    execute("INSERT INTO deliveries (episode_id, file_path, md5, bytes, width, height,"
            " frames, duration_sec, is_final) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (episode_id, file_path, md5, bytes_, width, height, frames,
             duration_sec, is_final))
    row = query_one("SELECT id FROM deliveries WHERE episode_id=%s ORDER BY id DESC LIMIT 1",
                    (episode_id,))
    return row["id"] if row else None


def list_deliveries(episode_id):
    return query("SELECT * FROM deliveries WHERE episode_id=%s ORDER BY created_at DESC",
                 (episode_id,))


def set_final_delivery(episode_id, delivery_id):
    execute("UPDATE deliveries SET is_final=0 WHERE episode_id=%s", (episode_id,))
    return execute("UPDATE deliveries SET is_final=1 WHERE id=%s", (delivery_id,))


def add_acceptance(episode_id, project_id, check_key, label="", threshold=None,
                   measured=None, status="pending", method=None, note=None,
                   delivery_id=None):
    execute("INSERT INTO acceptance_results (project_id, episode_id, delivery_id,"
            " check_key, label, threshold, measured, status, method, note)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (project_id, episode_id, delivery_id, check_key, label, threshold,
             measured, status, method, note))
    return 1


def list_acceptance(episode_id):
    return query("SELECT * FROM acceptance_results WHERE episode_id=%s ORDER BY id",
                 (episode_id,))


def log_activity(project_id, episode_id, actor, action, target=None,
                 detail=None, ok=True, message=None):
    return execute("INSERT INTO activity_log (project_id, episode_id, actor, action,"
                   " target, detail, ok, message) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                   (project_id, episode_id, actor, action, target,
                    json.dumps(detail or {}, ensure_ascii=False),
                    1 if ok else 0, message))


def list_activity(project_id=None, limit=100):
    if project_id:
        return query("SELECT * FROM activity_log WHERE project_id=%s"
                     " ORDER BY id DESC LIMIT %s", (project_id, limit))
    return query("SELECT * FROM activity_log ORDER BY id DESC LIMIT %s", (limit,))


# ---------- 业务：正文归档（003） ----------
# episode.json 是流水线工作副本，这里是权威归档。doc_json 存整份正文快照，
# doc_md5 用来跳过没变过的集，避免每 5 秒把全部镜头重写一遍。

def get_episode_document(episode_id):
    return query_one("SELECT * FROM episode_documents WHERE episode_id=%s", (episode_id,))


def upsert_episode_document(episode_id, project_id, code, doc_md5, doc_json):
    execute("INSERT INTO episode_documents (episode_id, project_id, code, doc_md5,"
            " doc_json) VALUES (%s,%s,%s,%s,%s)"
            " ON DUPLICATE KEY UPDATE project_id=VALUES(project_id),"
            " code=VALUES(code), doc_md5=VALUES(doc_md5), doc_json=VALUES(doc_json)",
            (episode_id, project_id, code, doc_md5, doc_json))
    return 1


def upsert_project_document(project_id, doc_md5, doc_json):
    execute("INSERT INTO project_documents (project_id, doc_md5, doc_json)"
            " VALUES (%s,%s,%s)"
            " ON DUPLICATE KEY UPDATE doc_md5=VALUES(doc_md5),"
            " doc_json=VALUES(doc_json)",
            (project_id, doc_md5, doc_json))
    return 1


def replace_shots(episode_id, rows):
    """整集镜头重建：先删后插。rows 是 dict 列表，字段对应 shots 表。"""
    execute("DELETE FROM shots WHERE episode_id=%s", (episode_id,))
    seq = []
    for r in rows:
        seq.append((
            episode_id, r.get("shot_key") or "", int(r.get("seq") or 0),
            r.get("scene_id"), r.get("shot_type"), r.get("duration_sec"),
            r.get("text"), r.get("prompt"), r.get("character_id"),
            r.get("emotion"),
            json.dumps(r.get("video") or {}, ensure_ascii=False),
            json.dumps(r.get("voice") or {}, ensure_ascii=False),
            json.dumps(r.get("still") or {}, ensure_ascii=False),
            json.dumps(r.get("meta") or {}, ensure_ascii=False)))
    if not seq:
        return 0
    return execute_many(
        "INSERT INTO shots (episode_id, shot_key, seq, scene_id, shot_type,"
        " duration_sec, text, prompt, character_id, emotion, video_json,"
        " voice_json, still_json, meta_json)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
        " ON DUPLICATE KEY UPDATE seq=VALUES(seq), scene_id=VALUES(scene_id),"
        " shot_type=VALUES(shot_type), duration_sec=VALUES(duration_sec),"
        " text=VALUES(text), prompt=VALUES(prompt),"
        " character_id=VALUES(character_id), emotion=VALUES(emotion),"
        " video_json=VALUES(video_json), voice_json=VALUES(voice_json),"
        " still_json=VALUES(still_json), meta_json=VALUES(meta_json)", seq)


def upsert_character(project_id, name, episode_id=None, role=None, appearance=None,
                     personality=None, voice_id=None, meta=None):
    execute("INSERT INTO characters (project_id, episode_id, name, role, appearance,"
            " personality, voice_id, meta_json) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)"
            " ON DUPLICATE KEY UPDATE episode_id=VALUES(episode_id),"
            " role=VALUES(role), appearance=VALUES(appearance),"
            " personality=VALUES(personality), voice_id=VALUES(voice_id),"
            " meta_json=VALUES(meta_json)",
            (project_id, episode_id, name, role, appearance, personality, voice_id,
             json.dumps(meta or {}, ensure_ascii=False)))
    return 1


def upsert_scene(project_id, name, description=None, meta=None):
    execute("INSERT INTO scenes (project_id, name, description, meta_json)"
            " VALUES (%s,%s,%s,%s)"
            " ON DUPLICATE KEY UPDATE description=VALUES(description),"
            " meta_json=VALUES(meta_json)",
            (project_id, name, description,
             json.dumps(meta or {}, ensure_ascii=False)))
    return 1


# ---------- 业务：生成调用审计（003） ----------
# 每一次 t2v 静帧 / TTS / a2v / ComfyUI 提交都 start + finish 一对。
# 参数、prompt、请求体、外部 job id、产物路径、耗时、错误全部留痕，
# 任务页的「生成调用」页签直接读这张表。

def start_generation_call(kind, provider, operation, project_id=None,
                          episode_id=None, job_id=None, stage=None,
                          shot_ref=None, params=None, prompt="", request=None):
    execute("INSERT INTO generation_calls (project_id, episode_id, job_id, stage,"
            " kind, provider, operation, shot_ref, params_json, prompt,"
            " request_json, status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'running')",
            (project_id, episode_id, job_id, stage, kind, provider, operation,
             shot_ref, json.dumps(params or {}, ensure_ascii=False), prompt or "",
             json.dumps(request or {}, ensure_ascii=False)))
    # LAST_INSERT_ID 是连接级的；cursor() 用线程本地连接，取到的就是这一行
    row = query_one("SELECT LAST_INSERT_ID() AS id")
    return row["id"] if row else None


def finish_generation_call(call_id, status, output_path=None, error=None,
                           response=None, external_job_id=None,
                           duration_ms=None):
    if not call_id:
        return 0
    return execute("UPDATE generation_calls SET status=%s, output_path=%s, error=%s,"
                   " response_json=%s, external_job_id=%s, duration_ms=%s,"
                   " finished_at=NOW() WHERE id=%s",
                   (status, output_path, (error or None),
                    json.dumps(response or {}, ensure_ascii=False, default=str),
                    external_job_id, int(duration_ms) if duration_ms is not None else None,
                    call_id))


def list_generation_calls(project_id=None, episode_id=None, kind=None, limit=200):
    """生成调用列表。带出项目名/剧名/集号，任务页不用再查一次。"""
    where, args = [], []
    if episode_id:
        where.append("g.episode_id=%s")
        args.append(episode_id)
    elif project_id:
        where.append("g.project_id=%s")
        args.append(project_id)
    if kind:
        where.append("g.kind=%s")
        args.append(kind)
    sql = ("SELECT g.id, g.project_id, g.episode_id, g.job_id, g.stage, g.kind,"
           " g.provider, g.operation, g.shot_ref, g.external_job_id,"
           " g.output_path, g.status, g.error, g.duration_ms,"
           " g.created_at, g.finished_at,"
           " p.name AS project_name, p.title AS project_title,"
           " e.code AS episode_code, e.title AS episode_title"
           " FROM generation_calls g"
           " LEFT JOIN projects p ON p.id=g.project_id"
           " LEFT JOIN episodes e ON e.id=g.episode_id")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY g.id DESC LIMIT %s"
    args.append(limit)
    return query(sql, tuple(args))


def get_generation_call(call_id):
    return query_one("SELECT * FROM generation_calls WHERE id=%s", (call_id,))


def count_rows(tables=None):
    """各表行数，给 /api/db/status 用。表不存在就跳过。"""
    out = {}
    for t in (tables or ["projects", "episodes", "jobs", "job_events", "assets",
                         "render_jobs", "deliveries", "acceptance_results",
                         "episode_documents", "project_documents", "shots",
                         "characters", "scenes", "generation_calls"]):
        row = query_one("SELECT COUNT(*) AS n FROM `%s`" % t)
        if row is not None:
            out[t] = int(row["n"])
    return out
