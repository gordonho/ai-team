#!/opt/homebrew/bin/python3
# -*- coding: utf-8 -*-
"""红果短剧 制作平台 · 网页控制台

只读为主：读 episode.json + 镜头表 + 台账 + Phosphene /status，渲染成网页。
写操作只有两个，且都只是「调已有脚本」：渲染（跑全片-H3.py）、拼接（拼成片-H3.py）。
不写任何共享成片路径以外的数据；不碰 05-成片 以外的东西。

启动：
  /opt/homebrew/bin/python3 平台/webserver.py            # 默认 8940
  /opt/homebrew/bin/python3 平台/webserver.py --port 8940
"""
import argparse
import json
import os
import subprocess
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]           # AI红果短剧/
PLATFORM = ROOT / "平台"
EP_DIR = PLATFORM / "01-剧本"
SHOT_TABLE = ROOT / "03-分镜" / "EP01-镜头表.json"
STILLS = ROOT / "03-分镜" / "stills" / "out"
OUT_DIR = ROOT / "05-成片"
AUDIO_DIR = ROOT / "04-音频" / "EP01"
PY = "/opt/homebrew/bin/python3"
def _phosphene_base():
    """不写死端口：面板在 8930-8999 漂，能问到适配层就用它。"""
    try:
        from 引擎.引擎适配 import phosphene_base
        return phosphene_base()[0]
    except Exception:
        return os.environ.get("PHOSPHENE_API") or "http://127.0.0.1:8931"


PHOSPHENE = _phosphene_base()
EP_NAME = "EP01"


# ---------------- 数据层 ----------------

def load_episode():
    p = EP_DIR / f"{EP_NAME}.episode.json"
    if not p.exists():
        return {"error": f"找不到 {p}"}
    return json.loads(p.read_text(encoding="utf-8"))


def flatten(ep):
    segs = []
    for sh in ep.get("shots") or []:
        for s in sh.get("segments") or []:
            s = dict(s)
            s["_shot_key"] = sh.get("key")
            segs.append(s)
    return segs


def engine_status():
    try:
        pr = subprocess.run(["curl", "-sS", "-m", "5", f"{PHOSPHENE}/status"],
                            capture_output=True, text=True, timeout=10)
        d = json.loads(pr.stdout, strict=False)
        return {"ok": True, "running": bool(d.get("running")),
                "queue": len(d.get("queue") or [])}
    except Exception as e:
        return {"ok": False, "error": str(e)[:120]}


def md5_file(p):
    import hashlib
    h = hashlib.md5()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def audio_check(segs):
    """15 条台词 WAV 的存在性与 md5。慢，缓存。"""
    global _AUDIO_CACHE
    if _AUDIO_CACHE is not None:
        return _AUDIO_CACHE
    rows = []
    for s in segs:
        a = s.get("audio") or {}
        wav = a.get("wav")
        if not wav:
            continue
        p = AUDIO_DIR / wav
        if not p.exists():
            rows.append({"seg": s["id"], "wav": wav, "state": "missing"})
            continue
        actual = md5_file(p)
        rows.append({"seg": s["id"], "wav": wav,
                     "state": "ok" if actual == a.get("md5") else "md5_mismatch",
                     "actual": actual[:12], "expect": (a.get("md5") or "")[:12]})
    _AUDIO_CACHE = rows
    return rows


_AUDIO_CACHE = None


def build_state():
    ep = load_episode()
    if "error" in ep:
        return ep
    segs = flatten(ep)

    total_frames = sum(s["frames"] for s in segs)
    rendered = [s for s in segs if (s.get("asset") or {}).get("status") in ("rendered", "composed")]
    pending = [s for s in segs if s.get("src") in ("a2v", "i2v")
               and (s.get("asset") or {}).get("status") not in ("rendered", "composed")]
    aud = audio_check(segs)

    # 段的状态归类
    for s in segs:
        st = (s.get("asset") or {}).get("status")
        if st in ("rendered", "composed"):
            s["_state"] = "done"
        elif s.get("src") in ("a2v", "i2v"):
            s["_state"] = "todo"
        else:
            s["_state"] = "static"
        s["_sec"] = round(s["frames"] / 24.0, 3)

    films = []
    if OUT_DIR.exists():
        for f in sorted(OUT_DIR.glob("*.mp4")):
            films.append({"name": f.name, "bytes": f.stat().st_size,
                          "mtime": int(f.stat().st_mtime)})

    return {
        "episode": ep.get("episode"),
        "spec": ep.get("spec"),
        "audio_master": ep.get("audio_master"),
        "shots": [{"key": sh.get("key"), "scene_id": sh.get("scene_id"),
                   "type": sh.get("type"), "text": sh.get("text"),
                   "nseg": len(sh.get("segments") or [])}
                  for sh in ep.get("shots") or []],
        "segments": segs,
        "stats": {
            "segments": len(segs),
            "total_frames": total_frames,
            "seconds": round(total_frames / 24.0, 3),
            "rendered": len(rendered),
            "pending": len(pending),
            "src": {k: sum(1 for s in segs if s.get("src") == k)
                    for k in ("a2v", "i2v", "still", "vo", "black")},
        },
        "audio_check": aud,
        "engine": engine_status(),
        "films": films,
        "stills": sorted(p.name for p in STILLS.glob("*.png")) if STILLS.exists() else [],
        "accept_thresholds": json.loads(SHOT_TABLE.read_text(encoding="utf-8")).get("accept_thresholds")
        if SHOT_TABLE.exists() else {},
    }


# ---------------- HTTP ----------------

PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>红果短剧 · 制作平台</title>
<style>
:root{--bg:#0d0f12;--panel:#161a20;--line:#242a33;--fg:#e6e9ef;--dim:#8b93a1;
--ok:#3fb950;--warn:#d29922;--bad:#f85149;--acc:#4a9eff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.5 -apple-system,"PingFang SC",system-ui,sans-serif}
header{display:flex;align-items:center;gap:16px;padding:14px 20px;
border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:5}
h1{font-size:16px;margin:0;font-weight:600}
.badge{padding:2px 8px;border-radius:10px;font-size:12px;background:var(--panel);
border:1px solid var(--line)}
.badge.ok{color:var(--ok);border-color:#1f3d26}
.badge.bad{color:var(--bad);border-color:#3d1f1f}
main{padding:20px;display:grid;gap:18px;
grid-template-columns:repeat(auto-fit,minmax(420px,1fr))}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;
padding:14px 16px;min-width:0}
.card h2{font-size:13px;margin:0 0 10px;color:var(--dim);font-weight:600;
letter-spacing:.04em;text-transform:uppercase}
.kv{display:grid;grid-template-columns:auto 1fr;gap:4px 14px;font-size:13px}
.kv dt{color:var(--dim)}.kv dd{margin:0;font-variant-numeric:tabular-nums}
.num{font-variant-numeric:tabular-nums}
.wide{grid-column:1/-1}
/* 时间轴 */
.tl{position:relative;height:64px;background:#10141a;border-radius:6px;
display:flex;overflow:hidden;border:1px solid var(--line)}
.tl .seg{height:100%;border-right:1px solid #000;position:relative;cursor:pointer;
min-width:0;transition:filter .1s}
.tl .seg:hover{filter:brightness(1.5)}
.s-a2v{background:#2d4a73}.s-i2v{background:#3d3a6b}
.s-still{background:#2c2f36}.s-vo{background:#5a4520}.s-black{background:#0a0c0f}
.tl .seg.todo{outline:2px solid var(--warn) inset;outline-offset:-2px}
/* 镜带 */
.shotrow{display:grid;grid-template-columns:64px 1fr 72px;gap:10px;align-items:center;
padding:6px 0;border-bottom:1px solid var(--line);font-size:13px}
.shotrow:last-child{border:0}
.bar{height:18px;background:#10141a;border-radius:3px;display:flex;overflow:hidden}
.bar i{display:block;height:100%}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--dim);margin-top:8px}
.legend span::before{content:"";display:inline-block;width:9px;height:9px;
border-radius:2px;margin-right:5px;vertical-align:-1px}
.l-a2v::before{background:#2d4a73}.l-i2v::before{background:#3d3a6b}
.l-still::before{background:#2c2f36}.l-vo::before{background:#5a4520}
.l-black::before{background:#0a0c0f;border:1px solid #333}
/* 表格 */
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;color:var(--dim);font-weight:500;padding:5px 8px;
border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--panel)}
td{padding:5px 8px;border-bottom:1px solid #1c2129;vertical-align:top}
tr:hover td{background:#1a1f27}
.scroll{max-height:420px;overflow:auto;margin:0 -8px}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px}
.tag{display:inline-block;padding:1px 6px;border-radius:4px;font-size:11px;
background:#20262f;border:1px solid var(--line);color:var(--dim)}
.tag.ok{color:var(--ok);border-color:#1f3d26;background:#122016}
.tag.todo{color:var(--warn);border-color:#3d3318;background:#1f1a0e}
.tag.bad{color:var(--bad);border-color:#3d1f1f;background:#1f1212}
button{background:#20262f;color:var(--fg);border:1px solid var(--line);
padding:6px 14px;border-radius:6px;cursor:pointer;font-size:13px;font-family:inherit}
button:hover{background:#2a323d;border-color:#39424f}
button:disabled{opacity:.45;cursor:not-allowed}
.bar-prog{height:6px;background:#10141a;border-radius:3px;overflow:hidden;margin:8px 0}
.bar-prog i{display:block;height:100%;background:var(--ok);transition:width .3s}
.acts{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
.out{font-family:ui-monospace,monospace;font-size:11.5px;color:var(--dim);
background:#0a0c0f;border:1px solid var(--line);border-radius:6px;padding:10px;
white-space:pre-wrap;max-height:220px;overflow:auto;margin-top:10px}
</style></head><body>
<header>
  <h1>红果短剧 · 制作平台</h1>
  <span id="ep" class="badge"></span>
  <span id="eng" class="badge">引擎…</span>
  <span style="flex:1"></span>
  <span id="clock" class="badge mono"></span>
</header>
<main id="app"></main>

<script>
let S=null;

const fmtTime=t=>{const d=new Date(t*1000);const p=n=>String(n).padStart(2,'0');
return `${d.getMonth()+1}/${d.getDate()} ${p(d.getHours())}:${p(d.getMinutes())}`};
const fmtSz=b=>b>1048576?(b/1048576).toFixed(1)+'MB':(b/1024).toFixed(0)+'KB';
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

async function refresh(){
  const r=await fetch('/api/state');S=await r.json();render();
}
async function act(kind){
  const btn=document.getElementById('act-'+kind);
  if(btn)btn.disabled=true;
  document.getElementById('out').textContent='执行中…';
  const r=await fetch('/api/'+kind,{method:'POST'});
  const j=await r.json();
  document.getElementById('out').textContent=(j.stdout||'')+(j.stderr?('\n[stderr]\n'+j.stderr):'')+
    (j.rc!==undefined?('\n[rc='+j.rc+']'):'');
  if(btn)btn.disabled=false;
  await refresh();
}

function render(){
  if(!S||S.error){document.getElementById('app').innerHTML='<div class="card">'+esc(S?.error||'加载失败')+'</div>';return}
  const st=S.stats, eng=S.engine;
  document.getElementById('ep').textContent=`${S.episode.id} ${S.episode.title} · ${st.seconds}s`;
  const e=document.getElementById('eng');
  e.className='badge '+(eng.ok?(eng.running?'bad':'ok'):'bad');
  e.textContent=eng.ok?`Phosphene ${eng.running?'渲染中':'空闲'} · 队列 ${eng.queue}`:'Phosphene 未响应';

  const aud=S.audio_check;
  const audOk=aud.filter(a=>a.state==='ok').length;

  const tl=S.segments.map(s=>{
    const cls='seg s-'+s.src+(s._state==='todo'?' todo':'');
    const w=(s.frames/st.total_frames*100).toFixed(3);
    return `<div class="${cls}" style="flex:0 0 ${w}%" title="${esc(s.id)} · ${esc(s.src)} · ${s.frames}f · ${s._sec}s · ${esc(s.content||'')}"></div>`;
  }).join('');

  const shotRows=(S.shots||[]).filter(x=>x.nseg).map(sh=>{
    const segs=S.segments.filter(s=>String(s.shot)===String(sh.scene_id));
    const body=segs.map(s=>{
      const w=(s.frames/st.total_frames*100).toFixed(3);
      return `<i class="s-${s.src}" style="flex:0 0 ${w}%"></i>`;
    }).join('');
    return `<div class="shotrow"><span class="tag">镜${esc(sh.scene_id)}</span>
      <div class="bar">${body}</div>
      <span class="num" style="text-align:right;color:var(--dim)">${segs.length} 段</span></div>`;
  }).join('');

  const segRows=S.segments.map(s=>{
    const a=s.asset||{};
    const stateTag=s._state==='done'?'<span class="tag ok">'+(a.status)+'</span>'
      :s._state==='todo'?'<span class="tag todo">未渲</span>'
      :'<span class="tag">静态</span>';
    return `<tr>
      <td class="mono">${esc(s.id)}</td>
      <td class="num">${s.start_frame}–${s.end_frame}</td>
      <td class="num">${s.frames}</td>
      <td><span class="tag">${esc(s.src)}</span></td>
      <td>${esc((s.content||'').slice(0,28))}</td>
      <td class="mono" style="font-size:11px;color:var(--dim)">${esc(a.job_id||'')}</td>
      <td>${stateTag}</td></tr>`;
  }).join('');

  const audRows=aud.map(a=>`<tr><td class="mono">${esc(a.seg)}</td>
    <td class="mono" style="font-size:11px">${esc(a.wav)}</td>
    <td>${a.state==='ok'?'<span class="tag ok">md5 ✓</span>'
      :a.state==='missing'?'<span class="tag bad">缺文件</span>'
      :'<span class="tag bad">md5 不符</span>'}</td></tr>`).join('');

  const filmRows=S.films.map(f=>`<tr><td class="mono" style="font-size:11.5px">${esc(f.name)}</td>
    <td class="num">${fmtSz(f.bytes)}</td><td class="num" style="color:var(--dim)">${fmtTime(f.mtime)}</td></tr>`).join('');

  const done=st.rendered, need=st.rendered+st.pending;
  const pct=need?Math.round(done/need*100):0;

  document.getElementById('app').innerHTML=`
  <div class="card wide">
    <h2>时间轴 · ${st.segments} 段 / ${st.total_frames} 帧 / ${st.seconds}s</h2>
    <div class="tl">${tl}</div>
    <div class="legend">
      <span class="l-a2v">a2v ${st.src.a2v}</span><span class="l-i2v">i2v ${st.src.i2v}</span>
      <span class="l-still">still ${st.src.still}</span><span class="l-vo">vo ${st.src.vo}</span>
      <span class="l-black">black ${st.src.black}</span>
      <span>黄框 = 未渲</span>
    </div>
    <div class="bar-prog"><i style="width:${pct}%"></i></div>
    <div style="font-size:12.5px;color:var(--dim)">
      已渲 <b style="color:var(--fg)">${done}</b> / ${need} 段 · 待渲 <b style="color:var(--warn)">${st.pending}</b>
    </div>
    <div class="acts">
      <button id="act-render" onclick="act('render')">渲染未完成段</button>
      <button id="act-concat" onclick="act('concat')">拼接成片</button>
      <button onclick="refresh()">刷新</button>
    </div>
    <div id="out" class="out" style="display:none"></div>
  </div>

  <div class="card"><h2>分镜分布</h2>${shotRows}</div>

  <div class="card"><h2>关键指标</h2>
    <dl class="kv">
      <dt>规格</dt><dd>${S.spec.width}×${S.spec.height} / 输出 ${S.spec.fps}fps / 渲染 ${S.spec.render_fps}fps</dd>
      <dt>音轨母版</dt><dd class="num">${S.audio_master.frames}f · ${S.audio_master.seconds}s</dd>
      <dt>音画偏移</dt><dd class="num">${S.audio_master.max_offset_ms} ms</dd>
      <dt>台词 WAV</dt><dd class="num">${audOk}/${aud.length} md5 通过</dd>
      <dt>成片版本</dt><dd class="num">${S.films.length} 个</dd>
    </dl>
  </div>

  <div class="card wide"><h2>段落明细</h2><div class="scroll"><table>
    <thead><tr><th>段</th><th>帧位</th><th>帧数</th><th>类型</th><th>内容</th><th>job</th><th>状态</th></tr></thead>
    <tbody>${segRows}</tbody></table></div></div>

  <div class="card"><h2>台词音频校验</h2><div class="scroll"><table>
    <thead><tr><th>段</th><th>文件</th><th>校验</th></tr></thead><tbody>${audRows}</tbody></table></div></div>

  <div class="card"><h2>成片版本</h2><div class="scroll"><table>
    <thead><tr><th>文件</th><th>大小</th><th>时间</th></tr></thead><tbody>${filmRows}</tbody></table></div></div>
  `;
}

setInterval(()=>{document.getElementById('clock').textContent=
  new Date().toLocaleTimeString('zh-CN',{hour12:false})},1000);
refresh();setInterval(refresh,15000);
</script></body></html>"""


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
        self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if path == "/api/state":
            try:
                return self._send(200, json.dumps(build_state(), ensure_ascii=False))
            except Exception as e:
                return self._send(500, json.dumps({"error": f"{type(e).__name__}: {e}"},
                                                  ensure_ascii=False))
        return self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        cmds = {
            "/api/render": [PY, str(ROOT / "03-分镜" / "跑全片-H3.py"), "go"],
            "/api/concat": [PY, str(ROOT / "03-分镜" / "拼成片-H3.py")],
        }
        if path not in cmds:
            return self._send(404, json.dumps({"error": "not found"}))
        # 引擎忙时不提交，避免抢占 GPU
        st = engine_status()
        if st.get("ok") and st.get("running"):
            return self._send(409, json.dumps(
                {"rc": 1, "stdout": "", "stderr": "引擎正在渲染，拒绝重复提交"}, ensure_ascii=False))
        try:
            pr = subprocess.run(cmds[path], cwd=str(ROOT), capture_output=True,
                                text=True, timeout=3600)
            return self._send(200, json.dumps(
                {"rc": pr.returncode, "stdout": pr.stdout[-8000:], "stderr": pr.stderr[-4000:]},
                ensure_ascii=False))
        except subprocess.TimeoutExpired:
            return self._send(500, json.dumps({"rc": 124, "stdout": "", "stderr": "超时"},
                                              ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8940)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"红果短剧制作平台 → http://{a.host}:{a.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
