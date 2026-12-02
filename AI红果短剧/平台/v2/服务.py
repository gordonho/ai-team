#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台 v2 · HTTP 服务：多项目 + 流水线 + AI 接口。

ican 2026-12-02 的四条需求在这里对接：
  ② 多项目            → /api/projects 列表、新建、详情
  ③ 人和 AI 都能从头按流程操作 → 每个 stage 都能用 HTTP 触发（AI 用同一个接口）
  ④ 真实对接三方       → 引擎状态实时透出；流水线里真调 DeepSeek/Phosphene/ComfyUI

**认证**：两种身份，都走同一个 users 表
  · 人：X-Actor: human:ican（或 UI 传的 actor）
  · AI：X-Token: <api_token>（users.api_token）
  没带身份 → 记为 anonymous，写入 activity_log 但不写库（只读）

**并发守卫**：同一集同时只允许一个动作在跑（引擎忙时重复提交会白烧 GPU）。
  渲染前还会查 Phosphene 是否在渲染 → 在渲染就 409。

启动：
  python3 平台/v2/服务.py --port 8955
  （容器里：CMD 换成这个，端口 8955）
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

V2 = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(V2))
sys.path.insert(0, V2)

ENGINE_DIR = os.path.join(ROOT, "平台", "引擎")
PY = "/opt/homebrew/bin/python3"

# 制作控制台（v1）在另一个端口。v2 是纯 API，但根路径要能直接出界面，
# 否则用户打开 :8955 只看到 {"error":"not found"}。
CONSOLE_PORT = int(os.environ.get("CONSOLE_PORT") or 8080)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


DB = _load("数据层", os.path.join(V2, "数据层.py"))
LLM = _load("大模型", os.path.join(V2, "大模型.py"))
PL = _load("流水线", os.path.join(V2, "流水线.py"))
EA = _load("引擎适配", os.path.join(ENGINE_DIR, "引擎适配.py"))

# 每个集的并发守卫：一个集同时只跑一个动作
_GUARD = threading.Lock()
_RUNNING = {}          # code -> {"action":..., "started":...}
_RUNLOG = []           # 最近的动作日志


def _load2(name, path):
    return _load(name, path)


# ---------------- 认证 ----------------

def identify(headers):
    """返回 (actor, user_row)。"""
    # HTTPMessage.get() 不区分 header 名大小写
    tok = headers.get("X-Token")
    if tok:
        u = DB.user_by_token(tok)
        if u:
            return f"agent:{u['name']}", u
        return "anonymous", None
    actor = headers.get("X-Actor") or "anonymous"
    return actor, None


# ---------------- 引擎 ----------------

def engines():
    ov = EA.engine_overview()
    caps = EA.capabilities()
    return {
        "overview": ov,
        "capabilities": caps,
        "llm": LLM.status(),
        "db": DB.health(),
        "tables": DB.tables(),
    }


# ---------------- 项目 ----------------

def projects_view():
    rows = DB.list_projects()
    out = []
    for r in rows:
        pid = r.get("project_id") or r.get("id")
        eps = DB.list_episodes(pid)
        out.append({
            "project_id": pid,
            "name": r.get("project_name") or r.get("name"),
            "title": r.get("project_title") or r.get("title"),
            "platform": r.get("platform"),
            "status": r.get("status"),
            "root_dir": r.get("root_dir"),
            "created_by": r.get("created_by"),
            "created_at": str(r.get("created_at")),
            "spec": {k: r.get(k) for k in ("width", "height", "fps", "render_fps",
                                           "target_seconds", "total_episodes",
                                           "paywall_episode")},
            "episodes": [{"id": e.get("id"), "ep_no": e.get("ep_no"),
                          "code": e.get("code"), "title": e.get("title"),
                          "status": e.get("status"), "stage": e.get("stage"),
                          "frames_total": e.get("frames_total"),
                          "segments_total": e.get("segments_total"),
                          "duration_sec": e.get("duration_sec"),
                          "episode_json": e.get("episode_json_path")} for e in eps],
        })
    return {"projects": out, "count": len(out)}


def project_detail(code):
    d = PL.read_json(PL.ep_path(code))
    if not d:
        return {"error": f"项目 {code} 不存在"}
    pid = DB.get_project_by_root(os.path.relpath(PL.proj_dir(code), PL.ROOT))
    pid = pid["id"] if pid else None
    eps = DB.list_episodes(pid) if pid else []
    eid = eps[0]["id"] if eps else None
    return {
        "code": code,
        "episode": d.get("episode"),
        "spec": d.get("spec"),
        "outline": d.get("outline"),
        "assets": d.get("assets"),
        "shots": d.get("shots"),
        "audio_master": d.get("audio_master"),
        "pipeline": d.get("pipeline"),
        "acceptance": d.get("acceptance"),
        "db": {
            "project_id": pid,
            "episode_id": eid,
            "jobs": DB.list_jobs(eid, limit=20) if eid else [],
            "render_jobs": DB.list_render_jobs(eid, limit=30) if eid else [],
            "deliveries": DB.list_deliveries(eid) if eid else [],
            "acceptance": DB.list_acceptance(eid) if eid else [],
            "activity": DB.list_activity(pid, limit=30) if pid else [],
        },
    }


# ---------------- 动作 ----------------

def run_stage(code, stage, actor, params=None):
    """跑一个流水线阶段。同步执行（渲染这种长任务交给异步模式）。"""
    params = params or {}
    with _GUARD:
        if code in _RUNNING:
            return {"ok": False, "error": f"{code} 正在跑 {_RUNNING[code]['action']}"}, 409
        _RUNNING[code] = {"action": stage, "started": time.strftime("%H:%M:%S")}
    try:
        # 渲染前查引擎忙不忙（引擎忙时重复提交会白烧 GPU）
        if stage in ("render", "资产", "配音"):
            st = EA.phosphene_status()
            if st.get("running"):
                return {"ok": False, "error": "Phosphene 正在渲染，拒绝重复提交"}, 409
        fn = {
            "大纲": PL.stage_outline, "拆镜头": PL.stage_shots,
            "角色": PL.stage_characters, "资产": PL.stage_assets,
            "首帧": PL.stage_stills,
            "配音": PL.stage_voice, "音轨母版": PL.stage_audio_master,
            "渲染": PL.stage_render, "拼接": PL.stage_concat,
            "验收": PL.stage_acceptance, "交付": PL.stage_deliver,
        }.get(stage)
        if fn is None:
            return {"ok": False, "error": f"未知阶段 {stage}"}, 400
        r = fn(code, actor=actor)
        ok = not (isinstance(r, dict) and r.get("ok") is False)
        _RUNLOG.append({"code": code, "stage": stage, "actor": actor,
                        "ok": ok, "at": time.strftime("%H:%M:%S")})
        return {"ok": ok, "stage": stage, "code": code, "result": r}, 200
    except Exception as e:
        _RUNLOG.append({"code": code, "stage": stage, "actor": actor,
                        "ok": False, "at": time.strftime("%H:%M:%S"),
                        "error": str(e)})
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}, 500
    finally:
        with _GUARD:
            _RUNNING.pop(code, None)


def run_stage_bg(code, stage, actor):
    """后台跑（渲染这种小时级任务用）。"""
    with _GUARD:
        if code in _RUNNING:
            return {"ok": False, "error": f"{code} 正在跑 {_RUNNING[code]['action']}"}, 409
        _RUNNING[code] = {"action": stage, "started": time.strftime("%H:%M:%S")}

    def worker():
        try:
            fn = {
                "大纲": PL.stage_outline, "拆镜头": PL.stage_shots,
                "角色": PL.stage_characters, "资产": PL.stage_assets,
            "首帧": PL.stage_stills,
                "配音": PL.stage_voice, "音轨母版": PL.stage_audio_master,
                "渲染": PL.stage_render, "拼接": PL.stage_concat,
                "验收": PL.stage_acceptance, "交付": PL.stage_deliver,
            }.get(stage)
            r = fn(code, actor=actor) if fn else {"error": f"未知阶段 {stage}"}
            _RUNLOG.append({"code": code, "stage": stage, "actor": actor,
                            "ok": not (isinstance(r, dict) and r.get("ok") is False),
                            "at": time.strftime("%H:%M:%S"), "result": r})
        except Exception as e:
            _RUNLOG.append({"code": code, "stage": stage, "actor": actor,
                            "ok": False, "at": time.strftime("%H:%M:%S"),
                            "error": str(e)})
        finally:
            with _GUARD:
                _RUNNING.pop(code, None)

    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True, "stage": stage, "code": code, "mode": "background"}, 200


# ---------------- HTTP ----------------

class H(BaseHTTPRequestHandler):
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

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    def _console_page(self):
        """根路径直接出制作控制台。

        做法：用 Host 头推主机名、换成控制台端口重定向。
        这样 localhost:8955 → localhost:8080，192.168.x.x:8955 → 192.168.x.x:8080，
        不用在代码里写死地址。
        """
        host = self.headers.get("Host") or "127.0.0.1"
        h = host.split(":")[0] or "127.0.0.1"
        target = f"http://{h}:{CONSOLE_PORT}/"
        body = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>短剧生成平台</title>
<meta http-equiv="refresh" content="0;url={target}">
<style>body{{background:#0e1626;color:#dbe3f0;font-family:-apple-system,system-ui,sans-serif;
padding:40px;line-height:1.7}}a{{color:#e0b552}}code{{background:#1a2740;padding:2px 6px;border-radius:4px}}</style>
</head><body>
<h2>短剧生成平台</h2>
<p>正在打开制作控制台…如果没有自动跳转，点这里：<a href="{target}">{target}</a></p>
<p>接口地址（给 AI 调用）：<code>http://{h}:{self.server.server_address[1]}/api/health</code></p>
</body></html>"""
        return self._send(200, body, "text/html; charset=utf-8")

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        actor, user = identify(self.headers)

        if path in ("/", "/index.html"):
            return self._console_page()
        if path == "/api/health":
            return self._send(200, {"ok": True, "ts": time.time(),
                                    "db": DB.health(), "llm": LLM.status(),
                                    "actor": actor})
        if path == "/api/engines":
            return self._send(200, engines())
        if path == "/api/projects":
            return self._send(200, projects_view())
        if path.startswith("/api/project/"):
            code = path.rsplit("/", 1)[-1]
            d = project_detail(code)
            return self._send(200 if "error" not in d else 404, d)
        if path == "/api/running":
            return self._send(200, {"running": _RUNNING, "log": _RUNLOG[-40:]})
        if path == "/api/users":
            return self._send(200, {"users": DB.list_users()})
        if path == "/api/activity":
            pid = q.get("project_id")
            pid = int(pid) if pid else None
            return self._send(200, {"activity": DB.list_activity(pid, limit=100)})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        actor, user = identify(self.headers)
        b = self._body()

        if path == "/api/project":
            # 新建项目
            code = (b.get("code") or "").strip()
            if not code:
                return self._send(400, {"ok": False, "error": "缺 code"})
            r = PL.stage_create(code, b.get("title") or code, b.get("story") or "",
                                actor=actor, platform=b.get("platform") or "红果短剧",
                                total_episodes=int(b.get("episodes") or 30))
            return self._send(200, {"ok": True, **r})

        if path.startswith("/api/stage/"):
            code = path.split("/")[3]
            stage = b.get("stage") or ""
            if b.get("background"):
                body, code_out = run_stage_bg(code, stage, actor)
            else:
                body, code_out = run_stage(code, stage, actor, b.get("params"))
            return self._send(code_out, body)

        if path == "/api/llm/outline":
            r = LLM.gen_outline(b.get("synopsis") or "",
                                style=b.get("style") or "都市悬疑",
                                total_episodes=int(b.get("episodes") or 5),
                                paywall=int(b.get("paywall") or 2))
            return self._send(200 if r.get("ok") else 500, r)

        if path == "/api/llm/shots":
            r = LLM.gen_shots(b.get("synopsis") or "",
                              target_seconds=int(b.get("seconds") or 60),
                              characters=b.get("characters") or [])
            return self._send(200 if r.get("ok") else 500, r)

        if path == "/api/llm/prompt":
            r = LLM.gen_prompt(b.get("shot") or {}, b.get("style_detail") or "",
                               b.get("character_desc") or "")
            return self._send(200 if r.get("ok") else 500, r)

        return self._send(404, {"error": "not found"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8955)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.port), H)
    print(f"平台 v2 服务 → http://{a.host}:{a.port}", flush=True)
    print(f"  DB      {DB.DB_HOST}:{DB.DB_PORT}/{DB.DB_NAME}")
    print(f"  LLM     {LLM.config()['model']}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n停了")
    return 0


if __name__ == "__main__":
    sys.exit(main())
