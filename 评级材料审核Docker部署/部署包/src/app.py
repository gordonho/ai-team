# -*- coding: utf-8 -*-
"""评级材料自动审核 —— 本地 Web 服务。

支持三套标准：2025 智慧医疗分级评价 / 2018 电子病历分级评价 / 智慧服务分级评估（4S）。
"""
from __future__ import annotations

import os
import re
import threading

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from core import clauselib, engine, ocr as ocr_mod, report, rules, std4s
from core import version as app_version

from core import paths as _paths

BASE = _paths.BASE
STATIC = os.path.join(BASE, "static")
UPLOADS = os.path.join(_paths.DATA, "uploads")
os.makedirs(UPLOADS, exist_ok=True)

# 单机版加固上限（可用环境变量放宽）
MAX_UPLOAD_MB = int(os.environ.get("ZSAUDIT_MAX_UPLOAD_MB", "300"))
MAX_FILES = int(os.environ.get("ZSAUDIT_MAX_FILES", "40"))

app = FastAPI(title="电子病历评级材料自动审核",
              version=app_version.__version__)

# 只认本机主机名：外部网页把自己的域名解析到 127.0.0.1（DNS rebinding）后，
# 浏览器仍会带上自己的 Host 头来读接口返回值；限死 Host 即可挡掉。
_ALLOWED_HOSTS = [h.strip() for h in
                  os.environ.get("ZSAUDIT_ALLOWED_HOSTS", "127.0.0.1,localhost,::1,[::1]").split(",")
                  if h.strip()]
app.add_middleware(TrustedHostMiddleware, allowed_hosts=_ALLOWED_HOSTS)


@app.middleware("http")
async def _harden_headers(request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    resp.headers.setdefault("X-App-Version", app_version.__version__)
    return resp


def _safe_name(raw: str) -> str:
    """上传文件名只取最后一段。

    原实现把浏览器给的文件名直接拼进路径，`../../../x.pdf` 会写到 data/ 之外
    （已实测复现：data/uploads/ → data/）。这里剥掉目录部分、控制字符与保留字符。
    """
    name = (raw or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name).strip(" .")
    if not name or name in (".", ".."):
        name = "upload.pdf"
    return name[:120]


async def _save_upload(f: UploadFile, limit_mb: int | None = None) -> str:
    """落盘一个上传文件，边读边统计体积，超限即删并报错。"""
    limit = (limit_mb or MAX_UPLOAD_MB) * 1024 * 1024
    dst = os.path.join(UPLOADS, f"{os.urandom(4).hex()}_{_safe_name(f.filename)}")
    size = 0
    with open(dst, "wb") as out:
        while True:
            chunk = await f.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                out.close()
                try:
                    os.unlink(dst)
                except OSError:
                    pass
                raise HTTPException(413, f"文件过大：{_safe_name(f.filename)}（上限 {limit // (1024*1024)}MB）")
            out.write(chunk)
    return dst
if os.path.isdir(STATIC):
    app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", response_class=HTMLResponse)
def index():
    p = os.path.join(STATIC, "index.html")
    if not os.path.exists(p):
        return HTMLResponse("<h1>缺少 static/index.html</h1>", status_code=500)
    with open(p, "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.get("/api/health")
def health():
    ai_cfg = engine.load_ai_cfg()
    return {"ok": True, "ocr": ocr_mod.status(),
            "version": app_version.__version__,
            "version_line": app_version.version_line(),
            "rules": len(rules.ALL_RULES),
            "ai": {"enabled": bool(ai_cfg.get("enabled", True)),
                   "model": ai_cfg.get("model", ""),
                   "base_url": ai_cfg.get("base_url", "")},
            "cfg": rules.load_cfg(engine.RULES_YAML)}


@app.get("/api/standards")
def standards():
    """可选评价标准版本（前端下拉用）。"""
    from core import std2025
    l25 = std2025.load()
    l18 = clauselib.load()
    l4s = std4s.load()
    m4s = std4s.load_items()
    return {
        "default": engine.STD_2025,
        "items": [
            {"id": engine.STD_2025, "label": "2025版（智慧医疗分级评价）",
             "name": l25.get("name", ""), "doc_no": l25.get("doc_no", ""),
             "issued": l25.get("issued", ""),
             "mode": "指标要求对照", "levels": "1-8级",
             "note": (f"赋分制；官方附表已还原 {len(std2025.matrix_items(std2025.load_items()))} 条指标，"
                      f"报告出本级要求清单 + AI 逐条比对，不复现官方赋分")},
            {"id": engine.STD_4S, "label": "智慧服务分级评估（试行）",
             "name": l4s.get("name", ""), "doc_no": l4s.get("doc_no", ""),
             "issued": l4s.get("issued", ""),
             "mode": "要求对照 + 材料缺项", "levels": "1-5级",
             "note": (f"面向患者的智慧服务（非电子病历）；{len(std4s.projects(l4s))} 个项目 / "
                      f"{len(std4s.items(m4s))} 条分级要求 / "
                      f"{sum(len(i.get('points') or []) for i in std4s.items(m4s))} 个功能点，"
                      f"按 1—N 级累计口径核验；含附件2 基本项/选择项门槛")},
            {"id": engine.STD_2018, "label": "2018试行版（电子病历分级评价）",
             "name": l18.get("version", ""), "doc_no": "国卫办医函〔2018〕1079号",
             "issued": "2018-12", "mode": "基本项+选择项", "levels": "0-8级",
             "note": "内置附录2完整矩阵，可精确算基本项缺件与选择项达标数"},
        ],
    }


@app.post("/api/audit")
async def audit(files: list[UploadFile] = File(...),
                clause_lib: UploadFile | None = File(None),
                use_ocr: bool = Form(True),
                ocr_dpi: int = Form(200),
                level: int = Form(4),
                use_ai: bool = Form(True),
                standard: str = Form("2025"),
                scope: str = Form("auto")):
    pdfs = [f for f in files if f.filename]
    if not pdfs:
        raise HTTPException(400, "请至少上传一个 PDF")
    if len(pdfs) > MAX_FILES:
        raise HTTPException(400, f"一次最多 {MAX_FILES} 个文件，当前 {len(pdfs)} 个")
    tmp = []
    for f in pdfs:
        if not _safe_name(f.filename).lower().endswith(".pdf"):
            raise HTTPException(400, f"仅支持 PDF：{f.filename}")
        tmp.append(await _save_upload(f))

    lib_path = None
    if clause_lib is not None and clause_lib.filename:
        lib_path = await _save_upload(clause_lib, limit_mb=20)

    jid = engine.new_job(tmp, level=level, use_ai=use_ai, scope=scope, standard=standard)
    if lib_path:
        engine._JOBS[jid]["clause_lib"] = lib_path
    engine._JOBS[jid]["status"] = "running"
    t = threading.Thread(target=engine.run_job, args=(jid, ocr_dpi, use_ocr), daemon=True)
    t.start()
    return {"job_id": jid}


@app.post("/api/audit/demo")
def audit_demo(use_ocr: bool = Form(True), level: int = Form(4),
               use_ai: bool = Form(True), scope: str = Form("auto"),
               standard: str = Form("2025")):
    """一键试跑：生成带典型缺陷的示例材料并立即审核。

    打包成单文件 exe 后不能再 fork 子进程跑 .py（sys.executable 是 exe 本身，
    解包目录还是只读的），改为进程内直接调用生成函数。
    """
    sample_dir = _paths.writable("samples")
    try:
        import samples.make_sample as _ms

        _ms.BASE = sample_dir
        _ms.TMP = os.path.join(sample_dir, ".tmp")
        os.makedirs(_ms.TMP, exist_ok=True)
        for _build in (_ms.build_basic, _ms.build_option, _ms.build_quality):
            _build()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"示例材料生成失败：{type(e).__name__}: {e}")
    pdfs = [os.path.join(sample_dir, f) for f in
            ("示例_基本项.pdf", "示例_选择项.pdf", "示例_数据质量.pdf")
            if os.path.exists(os.path.join(sample_dir, f))]
    if not pdfs:
        raise HTTPException(500, "示例材料生成失败")
    jid = engine.new_job(pdfs, level=level, use_ai=use_ai, scope=scope, standard=standard)
    engine._JOBS[jid]["status"] = "running"
    threading.Thread(target=engine.run_job, args=(jid, 200, use_ocr), daemon=True).start()
    return {"job_id": jid}


@app.get("/api/job/{jid}")
def job_status(jid: str):
    job = engine.get_job(jid)
    if not job:
        raise HTTPException(404, "任务不存在")
    out = {"id": jid, "status": job["status"], "progress": job["progress"],
           "error": job["error"]}
    if job["status"] == "done" and job["result_path"]:
        import json
        with open(job["result_path"], "r", encoding="utf-8") as f:
            out["result"] = json.load(f)
    return out


@app.get("/api/report/{jid}", response_class=HTMLResponse)
def get_report(jid: str):
    job = engine.get_job(jid)
    if not job or job["status"] != "done":
        raise HTTPException(404, "报告尚未生成")
    import json
    from core.models import AuditResult
    with open(job["result_path"], "r", encoding="utf-8") as f:
        data = json.load(f)
    res = AuditResult.from_payload(data)   # 保留 source，AI 结论不参与评分
    return HTMLResponse(report.build_html(res, os.path.join(job["dir"], "annot")))


@app.get("/api/xlsx/{jid}")
def get_xlsx(jid: str):
    job = engine.get_job(jid)
    if not job or job["status"] != "done":
        raise HTTPException(404, "报告尚未生成")
    import json
    from core.models import AuditResult
    with open(job["result_path"], "r", encoding="utf-8") as f:
        data = json.load(f)
    res = AuditResult.from_payload(data)
    out = os.path.join(job["dir"], "整改清单.xlsx")
    report.build_xlsx(res, out)
    return FileResponse(out, filename=f"整改清单_{jid}.xlsx")


@app.get("/api/annot/{jid}/{fname}")
def get_annot(jid: str, fname: str):
    job = engine.get_job(jid)
    if not job:
        raise HTTPException(404, "任务不存在")
    p = os.path.join(job["dir"], "annot", os.path.basename(fname))
    if not os.path.exists(p):
        raise HTTPException(404, "图片不存在")
    return FileResponse(p)


@app.get("/api/ai/ping")
def ai_ping():
    """探测本地大模型：连通性 + 模型是否存在 + 能否真生成。"""
    cfg = engine.load_ai_cfg()
    client = engine.make_client(cfg, cache_dir="")
    return client.ping()


@app.get("/api/ai/config")
def ai_config_get():
    """返回当前 AI 配置（api_key 脱敏）。"""
    cfg = engine.load_ai_cfg()
    key = cfg.get("api_key") or ""
    return {**cfg, "api_key": (key[:4] + "****" + key[-2:]) if len(key) > 8 else ("****" if key else ""),
            "has_key": bool(key)}


@app.post("/api/ai/config")
async def ai_config_set(payload: dict):
    """保存 AI 配置到 rules/ai.yaml（保留未提交的字段）。"""
    import yaml
    cur = engine.load_ai_cfg()
    for k in ("enabled", "base_url", "model", "timeout", "concurrency",
              "max_chars", "max_tokens", "max_units"):
        if k in payload and payload[k] not in (None, ""):
            cur[k] = payload[k]
    if payload.get("api_key") and "****" not in str(payload["api_key"]):
        cur["api_key"] = payload["api_key"]
    with open(engine.AI_YAML, "w", encoding="utf-8") as f:
        yaml.safe_dump(cur, f, allow_unicode=True, sort_keys=False)
    return {"ok": True, "cfg": {**cur, "api_key": "****"}}


@app.get("/api/ocr/config")
def ocr_config_get():
    """OCR 引擎设置：当前后端 + 各后端可用性（下拉用）。"""
    cfg = ocr_mod.load_cfg()
    rem = dict(cfg.get("remote") or {})
    if rem.get("api_key"):
        rem["api_key"] = "****"
    mnr = dict(cfg.get("mineru") or {})
    if mnr.get("api_key"):
        mnr["api_key"] = "****"
    return {"backend": cfg.get("backend", "auto"), "remote": rem, "mineru": mnr,
            "options": ocr_mod.options(), "status": ocr_mod.status()}


@app.post("/api/ocr/config")
async def ocr_config_set(payload: dict):
    """切换 OCR 后端（写 rules/ocr.yaml 并立即生效，不用重启服务）。"""
    allowed = {"auto", "windows", "paddle", "remote", "mineru", "none"}
    b = str(payload.get("backend") or "").strip().lower()
    if b and b not in allowed:
        raise HTTPException(400, f"未知 OCR 后端：{b}")
    cfg = ocr_mod.load_cfg()
    if b:
        cfg["backend"] = b
    rem = payload.get("remote")
    if isinstance(rem, dict):
        for k, v in rem.items():
            if k == "api_key" and "****" in str(v):
                continue                      # 页面回传的脱敏值不要覆盖真 key
            if k in ("base_url", "api_key", "model", "timeout", "max_tokens",
                     "max_side", "prompt") and v not in (None, ""):
                cfg["remote"][k] = v
    mnr = payload.get("mineru")
    if isinstance(mnr, dict):
        for k, v in mnr.items():
            if k == "api_key" and "****" in str(v):
                continue
            if k in ("base_url", "api_key", "tier", "ocr_mode", "timeout",
                     "max_side", "concurrency") and v not in (None, ""):
                cfg["mineru"][k] = v
    ocr_mod.save_cfg(cfg)
    return {"ok": True, "backend": cfg["backend"], "status": ocr_mod.status(),
            "options": ocr_mod.options()}


@app.get("/api/ocr/ping")
def ocr_ping():
    """用内置合成图跑一遍当前后端，验证切换是否真的生效。"""
    return ocr_mod.self_test()


@app.get("/api/ai/cache")
def ai_cache_info():
    """AI 结论缓存规模（命中缓存时重跑同一材料结论完全一致）。"""
    d = engine.LLM_CACHE
    n, size = 0, 0
    if os.path.isdir(d):
        for root, _dirs, fs in os.walk(d):
            for fn in fs:
                if fn.endswith(".json"):
                    n += 1
                    try:
                        size += os.path.getsize(os.path.join(root, fn))
                    except OSError:
                        pass
    return {"files": n, "size_kb": int(size / 1024), "dir": d}


@app.get("/api/clause-lib")
def clause_lib_download(level: int = 4):
    """下载解析好的官方条款库（含目标级别必查清单）。"""
    p = os.path.join(BASE, "rules", "clause_lib.xlsx")
    if not os.path.exists(p):
        raise HTTPException(404, "条款库尚未生成，请先运行 tools/build_clause_lib.py")
    return FileResponse(p, filename=f"条款库_2018试行_含{level}级清单.xlsx")


@app.get("/api/clause-needed/{level}")
def clause_needed(level: int):
    """某目标级别下的必查基本项 / 选择项要求，供前端展示。"""
    from core import clauselib
    lib = clauselib.load()
    if not lib:
        return {"ok": False}
    req = clauselib.requirement(lib, level)
    return {"ok": True, "level": level, "version": lib.get("version", ""),
            "basic": [{"no": n, "name": nm} for n, nm in req["basic"]],
            "option_total": len(req["option"]), "need_option": req["need_option"],
            "min_total": req["min_total"]}


@app.get("/api/clause-template")
def clause_template():
    """下载条款库模板。"""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "条款库"
    ws.append(["条款号", "条款名称", "分册", "级别", "必查"])
    for row in [("3.1", "病房医嘱处理", "基本项", "4级", "是"),
                ("3.2", "病房护理", "基本项", "4级", "是"),
                ("4.1", "门诊就诊流程", "选择项", "4级", "否")]:
        ws.append(list(row))
    for i, w in enumerate([12, 32, 12, 10, 8], 1):
        ws.column_dimensions[chr(64 + i)].width = w
    p = os.path.join(UPLOADS, "条款库模板.xlsx")
    wb.save(p)
    return FileResponse(p, filename="条款库模板.xlsx")


if __name__ == "__main__":
    import uvicorn
    # 容器内必须绑 0.0.0.0 才能被端口映射/反向代理访问；
    # 宿主侧用 -p 127.0.0.1:8765:8765 保证不暴露到局域网。
    # 安全性由 HOST 绑定 + TrustedHost + 反向代理认证共同保证，见 README-DEPLOY.md。
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"),
                port=int(os.environ.get("PORT", "8765")))
