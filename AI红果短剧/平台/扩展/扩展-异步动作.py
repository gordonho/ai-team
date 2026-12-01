#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台扩展：异步动作执行器 + 缺口清单 + 独立 API。

为什么单独一个文件：
  平台主控制台 `平台/webserver.py` 已由 OpenClaw 提交并验证（39 段时间轴、
  分镜分布、音频 md5 校验、成片版本、渲染/拼接按钮）。
  本扩展**不修改那个文件**——两个 agent 同时改同一个已提交文件会互相覆盖
  （实测发生过：补丁被一次 git 合并冲掉）。
  改为：import 主控制台的模块 → 注入扩展能力 → 另起端口服务。
  好处是主控制台保持可回滚，扩展坏了也不影响它。

扩展提供：
  POST /api/action    异步执行 sync / render / concat（后台线程 + 轮询）
  GET  /api/action    取动作状态与日志
  GET  /api/gaps      缺口清单（待决策 / 缺素材）
  GET  /api/segments  执行段明细（帧级）
  GET  /api/shots     镜头表（剧本视角）

为什么动作必须异步：
  渲染一批段是小时级任务。同步 POST 会让 HTTP 请求挂到超时，
  浏览器只看到"执行中…"然后连接断掉，用户不知道跑到哪了。
  后台线程 + 轮询才能实时看进度。

启动：
  /opt/homebrew/bin/python3 平台/扩展/扩展-异步动作.py            # http://127.0.0.1:8941
  /opt/homebrew/bin/python3 平台/扩展/扩展-异步动作.py --port 8941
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

PLATFORM = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(PLATFORM)
PY = "/opt/homebrew/bin/python3"
ENGINE_DIR = os.path.join(PLATFORM, "引擎")
SHOT_TABLE = os.path.join(ROOT, "03-分镜", "EP01-镜头表.json")


def load_base():
    """import 主控制台模块（复用它的数据层，不复制）。"""
    p = os.path.join(PLATFORM, "webserver.py")
    if not os.path.exists(p):
        raise SystemExit(f"找不到主控制台 {p}")
    spec = importlib.util.spec_from_file_location("base_webserver", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)   # 有 __main__ 保护，不会自动起服务
    return mod


BASE = load_base()


# ---------------- 动作执行 ----------------

ACTION_LOCK = threading.Lock()
ACTION_STATE = {"running": False, "action": "", "started": "", "log": [], "rc": None}


def snapshot():
    with ACTION_LOCK:
        return {k: (list(v) if isinstance(v, list) else v) for k, v in ACTION_STATE.items()}


def start_action(name):
    with ACTION_LOCK:
        if ACTION_STATE["running"]:
            return False, "已有动作在跑"
        ACTION_STATE.update({"running": True, "action": name,
                             "started": time.strftime("%H:%M:%S"), "log": [], "rc": None})

    def worker():
        try:
            if name == "sync":
                # 同步事实源：台账回填 → 合并镜头表（两者都是幂等的）
                for script in ("台账-回填.py", "merge_segments.py"):
                    p = os.path.join(ENGINE_DIR, script)
                    if not os.path.exists(p):
                        ACTION_STATE["log"].append(f"跳过 {script}（不存在）")
                        continue
                    ACTION_STATE["log"].append(f"$ {script}")
                    pr = subprocess.run([PY, p], cwd=ROOT, capture_output=True,
                                        text=True, timeout=300)
                    ACTION_STATE["log"].append((pr.stdout or "")[-3000:] +
                                              (("\n[stderr]\n" + pr.stderr[-1500:]) if pr.stderr else ""))
                    if pr.returncode != 0:
                        ACTION_STATE["rc"] = pr.returncode
                        break
            elif name == "render":
                ACTION_STATE["log"].append("$ 跑全片-H3.py go（后台长任务）")
                pr = subprocess.run([PY, os.path.join(ROOT, "03-分镜", "跑全片-H3.py"), "go"],
                                    cwd=ROOT, capture_output=True, text=True, timeout=7200)
                ACTION_STATE["log"].append((pr.stdout or "")[-4000:] +
                                          (("\n[stderr]\n" + pr.stderr[-2000:]) if pr.stderr else ""))
                ACTION_STATE["rc"] = pr.returncode
            elif name == "concat":
                pr = subprocess.run([PY, os.path.join(ROOT, "03-分镜", "拼成片-H3.py")],
                                    cwd=ROOT, capture_output=True, text=True, timeout=3600)
                ACTION_STATE["log"].append((pr.stdout or "")[-4000:] +
                                          (("\n[stderr]\n" + pr.stderr[-2000:]) if pr.stderr else ""))
                ACTION_STATE["rc"] = pr.returncode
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


def gaps():
    if not os.path.exists(SHOT_TABLE):
        return {}
    try:
        with open(SHOT_TABLE, encoding="utf-8") as f:
            return json.load(f).get("gaps") or {}
    except Exception:
        return {}


# ---------------- HTTP ----------------

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if path == "/api/action":
            return self._send(200, json.dumps(snapshot(), ensure_ascii=False))
        if path == "/api/gaps":
            return self._send(200, json.dumps(gaps(), ensure_ascii=False))
        if path == "/api/segments":
            ep = BASE.load_episode()
            segs = BASE.flatten(ep)
            for s in segs:
                a = s.get("asset") or {}
                s["_state"] = ("done" if a.get("status") in ("rendered", "composed")
                               else ("todo" if s.get("src") in ("a2v", "i2v") else "static"))
                s["_sec"] = round(s["frames"] / 24.0, 3)
            return self._send(200, json.dumps(
                {"segments": segs,
                 "stats": {"total_frames": sum(s["frames"] for s in segs),
                           "seconds": round(sum(s["frames"] for s in segs) / 24.0, 3)},
                 "gaps": gaps()}, ensure_ascii=False))
        if path == "/api/shots":
            ep = BASE.load_episode()
            return self._send(200, json.dumps({
                "shots": ep.get("shots") or [],
                "spec": ep.get("spec"),
                "audio_master": ep.get("audio_master"),
                "delivery": ep.get("delivery"),
                "assets": ep.get("assets"),
            }, ensure_ascii=False))
        if path == "/api/state":
            return self._send(200, json.dumps(BASE.build_state(), ensure_ascii=False))
        return self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path != "/api/action":
            return self._send(404, json.dumps({"error": "not found"}))
        name = path.rsplit("/", 1)[-1]
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            name = body.get("name") or name
        except Exception:
            pass
        ok, msg = start_action(name)
        return self._send(200 if ok else 409,
                          json.dumps({"ok": ok, "msg": msg, "state": snapshot()},
                                     ensure_ascii=False))


PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>平台扩展 · 异步动作与缺口</title>
<style>
:root{--bg:#0d0f12;--panel:#161a20;--line:#242a33;--fg:#e6e9ef;--dim:#8b93a1;
--ok:#3fb950;--warn:#d29922;--bad:#f85149;--acc:#4a9eff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.55 -apple-system,"PingFang SC",system-ui,sans-serif;padding:20px}
h1{font-size:17px;margin:0 0 4px}
h2{font-size:13px;color:var(--dim);margin:0 0 10px;text-transform:uppercase;letter-spacing:.5px}
.sub{color:var(--dim);font-size:12px;margin-bottom:18px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;
padding:14px 16px;margin-bottom:14px}
button{background:var(--acc);color:#fff;border:none;border-radius:6px;padding:7px 14px;
cursor:pointer;font-size:13px;margin-right:8px}
button:disabled{opacity:.45;cursor:not-allowed}
button.ghost{background:transparent;border:1px solid var(--line);color:var(--fg)}
pre{background:#0a0d12;border:1px solid var(--line);border-radius:6px;padding:12px;
font-family:ui-monospace,monospace;font-size:12px;max-height:340px;overflow:auto;
white-space:pre-wrap;word-break:break-all;color:#c9d1d9;min-height:70px}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;color:var(--dim);font-weight:500;font-size:11px;padding:6px 7px;
border-bottom:1px solid var(--line)}
td{padding:6px 7px;border-bottom:1px solid rgba(36,42,51,.6)}
.scroll{max-height:300px;overflow:auto}
.num{font-family:ui-monospace,monospace}
.warn{color:var(--warn)}
</style></head><body>
<h1>平台扩展 · 异步动作与缺口清单</h1>
<div class="sub">主控制台在 8940；本扩展在 8941，提供异步动作执行（渲染是小时级任务，不能同步等）、
缺口清单与执行段明细。</div>

<div class="card">
  <h2>动作</h2>
  <button id="b-sync" onclick="act('sync')">同步事实源</button>
  <button id="b-render" onclick="act('render')">渲染未完成段</button>
  <button id="b-concat" onclick="act('concat')">拼接成片</button>
  <button class="ghost" onclick="load()">刷新</button>
  <div id="st" class="sub" style="margin:10px 0 6px"></div>
  <pre id="log"></pre>
</div>

<div class="card"><h2>缺口清单</h2><div id="gap" class="sub">加载中…</div></div>

<div class="card"><h2>执行段</h2><div id="seg" class="sub">加载中…</div></div>

<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let poller=null;

async function act(name){
  const b=$('#b-'+name); if(b)b.disabled=true;
  $('#st').textContent='启动中…';
  $('#log').textContent='';
  const r=await fetch('/api/action',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({name})});
  const j=await r.json();
  if(!j.ok){$('#st').textContent=j.msg||'启动失败';if(b)b.disabled=false;return;}
  if(poller)clearInterval(poller);
  poller=setInterval(async()=>{
    const s=await (await fetch('/api/action')).json();
    $('#st').textContent=s.running?`执行中：${s.action}（${s.started}）`
      :(s.rc!==null?`执行结束 ${s.action} rc=${s.rc}`:'空闲');
    $('#log').textContent=(s.log||[]).join('\n');
    if(!s.running){
      clearInterval(poller);poller=null;
      document.querySelectorAll('button').forEach(x=>x.disabled=false);
      load();
    }
  },1500);
}

async function load(){
  const [g,s]=await Promise.all([
    (await fetch('/api/gaps')).json(),
    (await fetch('/api/segments')).json()
  ]);
  const dec=g.needs_decision_static||[], need=g.needs_new_asset||[];
  let h=`<div style="margin-bottom:10px">共 ${g.total_without_asset??0} 段缺素材 ·
    待决策 ${dec.length} · 缺新素材 ${need.length}</div>`;
  const blk=(title,arr)=>!arr.length?'':
    `<h3 style="font-size:13px;margin:12px 0 6px">${title}（${arr.length}）</h3>
     <div class="scroll"><table><thead><tr><th>ID</th><th>镜</th><th>帧</th><th>秒</th>
     <th>内容</th><th>需要</th></tr></thead><tbody>`+
    arr.map(x=>`<tr><td>${esc(x.id)}</td><td>${esc(x.shot)}</td><td>${x.frames}</td>
      <td class="num">${(x.frames/24).toFixed(2)}s</td><td>${esc(x.content||'')}</td>
      <td class="warn">${esc(x.needs||x.notes||'')}</td></tr>`).join('')+`</tbody></table></div>`;
  h+=blk('待决策（静帧 vs 动态素材）',dec)+blk('缺新素材',need);
  $('#gap').innerHTML=h;

  const segs=s.segments||[];
  const st=s.stats||{};
  const done=segs.filter(x=>x._state==='done').length;
  const todo=segs.filter(x=>x._state==='todo').length;
  const stat=segs.filter(x=>x._state==='static').length;
  $('#seg').innerHTML=
    `<div style="margin-bottom:8px">${segs.length} 段 / ${st.total_frames||0} 帧 /
      ${st.seconds||0}s · 已渲 ${done} · 待渲 ${todo} · 静态 ${stat}</div>
     <div class="scroll"><table><thead><tr><th>ID</th><th>镜</th><th>类型</th>
     <th>内容</th><th>帧</th><th>秒</th><th>帧区间</th><th>状态</th></tr></thead><tbody>`+
    segs.map(x=>`<tr><td>${esc(x.id)}</td><td>${esc(x.shot)}</td><td>${esc(x.src)}</td>
      <td>${esc(x.content||'')}</td><td>${x.frames}</td>
      <td class="num">${(x.frames/24).toFixed(2)}s</td>
      <td class="num">${x.start_frame}–${x.end_frame}</td>
      <td class="${x._state==='done'?'':'warn'}">${esc((x.asset||{}).status||x._state)}</td>
      </tr>`).join('')+`</tbody></table></div>`;
}
load();
</script></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8941)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"平台扩展 → http://{a.host}:{a.port}", flush=True)
    print(f"主控制台 → http://{a.host}:8940", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n停了")
    return 0


if __name__ == "__main__":
    sys.exit(main())
