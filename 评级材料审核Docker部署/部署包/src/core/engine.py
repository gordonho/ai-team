# -*- coding: utf-8 -*-
"""审核编排：任务管理、并发进度、证据标注、结果落盘。"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime
from typing import Optional

import pymupdf
from PIL import Image, ImageDraw

from . import ocr as ocr_mod
from . import clauselib, pdfdoc, rules, std2025, std4s
from . import ai_rules, llm
from .models import AuditResult, Doc, Evidence, KIND_BASIC, KIND_OPTION

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
JOBS = os.path.join(DATA, "jobs")
RULES_YAML = os.path.join(BASE, "rules", "rules.yaml")
AI_YAML = os.path.join(BASE, "rules", "ai.yaml")
POINTS_JSON = os.path.join(BASE, "rules", "clause_points.json")
LLM_CACHE = os.path.join(DATA, "llm_cache")
os.makedirs(JOBS, exist_ok=True)

_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_job(job_id: str) -> Optional[dict]:
    return _JOBS.get(job_id)


STD_2025 = "2025"
STD_2018 = "2018"
STD_4S = "4s"


def normalize_standard(v: str) -> str:
    """评价标准版本归一。

    三套标准并存：
      · 2025 —— 《智慧医疗分级评价方法及标准》（默认，替代 2018 电子病历试行版）
      · 2018 —— 《电子病历系统应用水平分级评价标准（试行）》
      · 4s   —— 《医院智慧服务分级评估标准体系（试行）》，评的是**面向患者的服务**，
                不是电子病历，材料与项目体系完全不同，不能复用 2018/2025 的条款库
    """
    s = (v or "").strip().lower()
    if s in ("4s", "4ss", "智慧服务", "smart", "smartservice", "service", "服务"):
        return STD_4S
    if s in ("2018", "old", "2018版", "试行", "emr"):
        return STD_2018
    return STD_2025


def new_job(file_paths: list[str], level: int = 4, use_ai: bool = True,
            scope: str = "auto", standard: str = STD_2025) -> str:
    jid = uuid.uuid4().hex[:12]
    jdir = os.path.join(JOBS, jid)
    os.makedirs(os.path.join(jdir, "input"), exist_ok=True)
    os.makedirs(os.path.join(jdir, "annot"), exist_ok=True)
    saved = []
    for p in file_paths:
        # 上传时为防重名加了 8 位随机前缀，落到任务目录时去掉，
        # 否则报告/清单里全是 "825f29f2_电子病历…"，用户对不上自己的文件。
        name = re.sub(r"^(?:[0-9a-f]{8}_)+", "", os.path.basename(p))
        dst = os.path.join(jdir, "input", name)
        if os.path.abspath(p) != os.path.abspath(dst):
            shutil.copy2(p, dst)
        saved.append(dst)
    _JOBS[jid] = {
        "id": jid, "dir": jdir, "files": saved, "status": "created",
        "progress": {"stage": "待开始", "done": 0, "total": 0, "msg": ""},
        "result_path": None, "error": None, "created_at": _now(),
        "clause_lib": None, "level": level, "use_ai": bool(use_ai),
        "scope": (scope or "auto").lower(),
        "standard": normalize_standard(standard),
    }
    return jid


def _set(jid: str, **kw):
    with _LOCK:
        _JOBS[jid].update(kw)


def _progress(jid: str, stage: str, done: int, total: int, msg: str = ""):
    with _LOCK:
        _JOBS[jid]["progress"] = {"stage": stage, "done": done, "total": total, "msg": msg}


def resolve_scope(job: dict, docs: list[Doc]) -> tuple[str, str]:
    """评级口径：both=全量（基本项+选择项）/ option=仅选择项。

    auto 时按提交的分册判断——只交了选择项分册，就没有必要拿"基本项缺材料"
    去压这次评价，否则选择项分册本身的质量问题会被完全掩盖。
    """
    want = (job.get("scope") or "auto").lower()
    kinds = {d.kind for d in docs}
    has_basic = KIND_BASIC in kinds
    has_option = KIND_OPTION in kinds
    if want in ("both", "all", "full"):
        return clauselib.SCOPE_BOTH, "手动指定：全量口径（基本项+选择项）"
    if want in ("option", "option_only", "options"):
        return clauselib.SCOPE_OPTION, "手动指定：仅选择项口径"
    if has_option and not has_basic:
        return clauselib.SCOPE_OPTION, "自动识别：未提交基本项分册，按选择项口径评价"
    return clauselib.SCOPE_BOTH, "自动识别：按全量口径评价"


def _build_coverage(job: dict, docs: list[Doc], level: int, scope: str = "both") -> dict:
    """按评价标准版本生成覆盖度。

    · 用户自带条款表 → 按表判定（优先级最高，院方可自行维护院内条款体系）
    · 2025 版 → 赋分制、无基本项/选择项，改出门槛覆盖（mode="gate"）
    · 2018 版 → 内置条款库的附录2 矩阵，算基本项缺件 + 选择项达标数
    """
    custom = job.get("clause_lib")
    if custom and os.path.exists(custom):
        try:
            rows = pdfdoc.load_clause_library(custom)
            if rows:
                return clauselib.coverage_from_rows(rows, docs, level, scope)
        except Exception:
            pass
    if normalize_standard(job.get("standard")) == STD_2025:
        lib25 = std2025.load()
        if lib25:
            return std2025.coverage(lib25, level, docs, scope)
        # 标准包缺失时退回 2018 条款库，不能让审核直接空转
    if normalize_standard(job.get("standard")) == STD_4S:
        lib4s = std4s.load()
        if lib4s:
            return std4s.coverage(lib4s, level, docs, scope)
        # 规则包缺失时同样退回 2018 条款库（会在报告里标出标准包缺失）
    lib = clauselib.load()
    if not lib:
        return {}
    return clauselib.coverage(lib, level, docs, scope)


def load_ai_cfg(path: str = "") -> dict:
    """AI 配置：文件优先，缺失时用内置默认（保证删除 ai.yaml 也能跑）。

    环境变量优先级最高，方便容器/CI 里注入而不把密钥写进仓库：
      AUDIT_LLM_BASE_URL / AUDIT_LLM_API_KEY / AUDIT_LLM_MODEL / AUDIT_LLM_ENABLED
    """
    p = path or AI_YAML
    cfg = {}
    try:
        import yaml
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
        else:
            cfg = yaml.safe_load(llm.DEFAULT_AI_YAML) or {}
    except Exception:
        cfg = {}
    return _apply_ai_env(cfg)


_AI_ENV = {
    "AUDIT_LLM_BASE_URL": "base_url",
    "AUDIT_LLM_API_KEY": "api_key",
    "AUDIT_LLM_MODEL": "model",
    "AUDIT_LLM_ENABLED": "enabled",
}


def _apply_ai_env(cfg: dict) -> dict:
    out = dict(cfg or {})
    for env, key in _AI_ENV.items():
        val = os.environ.get(env)
        if val is None or not val.strip():
            continue
        if key == "enabled":
            out[key] = val.strip().lower() in ("1", "true", "yes", "on")
        else:
            out[key] = val.strip()
    return out


def _load_points() -> tuple[dict, list]:
    """条款功能点原文 + 39 个项目清单（L3 规则需要）。"""
    pts = {}
    try:
        with open(POINTS_JSON, "r", encoding="utf-8") as f:
            pts = json.load(f)
    except Exception:
        pts = {}
    lib = clauselib.load() or {}
    return pts, (lib.get("projects") or [])


def _load_points_2025() -> tuple[dict, list]:
    """2025 版：把官方指标矩阵整理成 (功能点库, 项目清单)，供 AI-2 使用。

    矩阵来自 rules/standard_2025_items.json（官方附表扫描件还原），
    结构为「一个业务项目 × 一个级别 = 一条主要评价内容」，
    正好对应 AI-2 需要的 points_lib[项目序号][级别].content。
    数据质量评价内容一并拼进同一段，让 AI 同时核对质量侧要求。
    """
    mat = std2025.load_items() or {}
    items = std2025.matrix_items(mat)
    pts: dict[str, dict] = {}
    projects: list[dict] = []
    index: dict[str, int] = {}
    for it in items:
        code = str(it.get("code") or "")
        key = code[:5]
        if key not in index:
            index[key] = len(projects) + 1
            projects.append({"project_no": index[key], "name": it.get("project", ""),
                             "role": it.get("role", ""), "code": key})
        no = index[key]
        content = (it.get("content") or "").strip()
        dq = (it.get("dq") or "").strip()
        if dq in ("无", "元"):
            dq = ""
        # ⚠️ 数据质量要求**不要拼进 content**：它和「主要评价内容」是两套要求
        # （一个是功能、一个是数据规范），拼在一起按（n）切分点会把两者混成一列，
        # 还会切出「【数据质量要求】」这种假功能点，让 AI 判出一堆假缺失。
        pts.setdefault(str(no), {})[str(it.get("level"))] = {
            "content": content, "dq": dq, "code": code, "page": it.get("page"),
        }
    return pts, projects


def _load_points_4s(level: int) -> tuple[dict, list]:
    """智慧服务（4S）：17 个项目 × **目标级累计**功能点，供 AI-2 逐条比对。

    4S 是累计口径（原文「评为某一级别必须达到前几级相应的要求」），所以
    pts["7"]["4"].points 直接给 1—4 级的全部功能点。AI-2 拿它逐条判，
    和 2025 版的差别只在于「要求本身已经累计过」，不用改 AI 侧逻辑。

    projects 项带 `std="4s"`：AI 侧看到它就**不做**2018→2025 的项目名翻译
    （两套体系没有可翻译的对应关系，硬翻会把「诊疗预约」错配成别的项目）。
    """
    lib = std4s.load()
    mat = std4s.load_items()
    pts: dict[str, dict] = {}
    projects: list[dict] = []
    for r in std4s.target_requirements(lib, mat, level):
        no = int(r["no"])
        projects.append({"project_no": no, "name": r["project"], "std": STD_4S,
                         "code": f"{no:02d}", "category": r["category"],
                         "basic": r["basic"]})
        for lv in sorted(set(r["levels"] or []) | {int(level)}):
            sub = [p["text"] for p in r["points"] if int(p["level"]) <= int(lv)]
            pts.setdefault(str(no), {})[str(lv)] = {
                "content": "；".join(sub), "points": sub, "dq": "",
                "code": f"{no:02d}", "basic": r["basic"],
                "apply": r["apply"], "apply_type": r["apply_type"],
            }
    return pts, projects


def make_client(cfg: dict = None, cache_dir: str = "") -> llm.LLMClient:
    cfg = cfg if cfg is not None else load_ai_cfg()
    return llm.LLMClient(
        base_url=cfg.get("base_url", ""),
        api_key=cfg.get("api_key", ""),
        model=cfg.get("model", ""),
        timeout=int(cfg.get("timeout") or 120),
        concurrency=int(cfg.get("concurrency") or 6),
        cache_dir=cache_dir or (LLM_CACHE if cfg.get("cache", True) else ""),
        max_chars=int(cfg.get("max_chars") or 1200),
        max_tokens=int(cfg.get("max_tokens") or 600),
    )


def run_job(jid: str, ocr_dpi: int = 200, use_ocr: bool = True):
    """后台线程执行审核。"""
    job = _JOBS[jid]
    cfg = rules.load_cfg(RULES_YAML)
    t0 = time.time()

    lib = []
    if job.get("clause_lib") and os.path.exists(job["clause_lib"]):
        try:
            lib = pdfdoc.load_clause_library(job["clause_lib"])
        except Exception as e:
            lib = []

    docs: list[Doc] = []
    files = job["files"]
    _progress(jid, "解析材料", 0, len(files), "读取 PDF 结构")
    try:
        for i, path in enumerate(files):
            def cb(done, total, msg, i=i):
                stage = "OCR 识别截图" if "OCR" in msg else "解析材料"
                _progress(jid, stage, done, total, msg)
            _progress(jid, "解析材料", i, len(files), f"{os.path.basename(path)}：解析中")
            d = pdfdoc.load_doc(path, os.path.join(job["dir"], "cache"), ocr_dpi,
                                use_ocr, cb,
                                ocr_area_ratio=float(cfg.get("ocr_area_ratio") or 0.25),
                                ocr_workers=int(cfg.get("ocr_workers") or 4),
                                ocr_max_pages=int(cfg.get("ocr_max_pages") or 0))
            docs.append(d)
            _progress(jid, "解析材料", i + 1, len(files),
                      f"{d.name}：{d.page_count} 页，OCR {d.ocr_pages} 页，分册={d.kind}")
    except Exception as e:
        _set(jid, status="failed", error=f"解析失败：{type(e).__name__}: {e}")
        return

    _progress(jid, "规则判定", 0, len(rules.ALL_RULES), "执行规则")
    scope, scope_reason = resolve_scope(job, docs)
    standard = normalize_standard(job.get("standard"))
    level = int(job.get("level") or 4)
    cov = _build_coverage(job, docs, level, scope)
    ctx = {"docs": docs, "cfg": cfg, "clause_lib": lib, "coverage": cov,
           "stats": {}, "level": level}
    ctx["stats"]["scope"] = scope
    ctx["stats"]["scope_label"] = "仅选择项口径" if scope == "option" else "全量口径"
    ctx["stats"]["scope_reason"] = scope_reason
    ctx["stats"]["standard"] = standard
    ctx["stats"]["level"] = level
    if standard == STD_2025:
        lib25 = std2025.load()
        if lib25:
            ctx["std2025"] = lib25
            ctx["std2025_eval"] = std2025.evaluate(lib25, level, docs)
            ctx["stats"]["standard_name"] = lib25.get("name", "")
            ctx["stats"]["standard_doc_no"] = lib25.get("doc_no", "")
    elif standard == STD_4S:
        lib4s = std4s.load()
        if lib4s:
            ctx["std4s"] = lib4s
            ctx["stats"]["standard_name"] = lib4s.get("name", "")
            ctx["stats"]["standard_doc_no"] = lib4s.get("doc_no", "")
            ctx["stats"]["standard_issued"] = lib4s.get("issued", "")
    elif cov:
        ctx["stats"]["clause_version"] = cov.get("version", "")
        ctx["stats"]["standard_name"] = cov.get("version", "")
    findings = rules.run_all(ctx)

    # ---------------- AI 语义审核（可选，不影响规则层结论） ----------------
    ai_stats = {"enabled": False, "reason": "本次未启用"}
    if job.get("use_ai"):
        _progress(jid, "AI 语义审核", 0, 4, "本地大模型判定说明质量 / 功能点覆盖 / 纸质搬家 / 危急值闭环")
        try:
            ai_cfg = load_ai_cfg()
            if not ai_cfg.get("enabled", False):
                ai_stats = {"enabled": False, "reason": "AI 未启用（rules/ai.yaml 中 enabled=false）"}
            elif not ai_cfg.get("base_url") or not ai_cfg.get("model"):
                ai_stats = {"enabled": False,
                            "reason": "AI 已启用但未配置 base_url/model（见 rules/ai.yaml 或环境变量）"}
            else:
                client = make_client(ai_cfg)
                if client.broken:
                    ai_stats = {"enabled": False, "reason": "模型不可用"}
                else:
                    pts, projects = _load_points()
                    if standard == STD_2025:
                        # 用官方附表还原出的 12 角色 × 38 项目指标矩阵，
                        # 按 (项目序号, 级别) 建索引喂给 AI-2「条款实质」：
                        # 这样 AI 比对的是**2025 版原文要求**，而不是 2018 的 clause_points.json
                        # （后者按 2018 项目编号建索引，编号体系不同，硬套会错配）。
                        pts, projects = _load_points_2025()
                    elif standard == STD_4S:
                        # 智慧服务是另一套项目体系（17 个项目、累计口径），
                        # 且与电子病历 39 项目没有可翻译的对应关系，必须单独建表
                        pts, projects = _load_points_4s(level)
                    ctx["clause_points"] = pts
                    ctx["projects"] = projects
                    ai_findings, ai_stats = ai_rules.run_ai(
                        ctx, client, ai_cfg, int(job.get("level") or 4))
                    findings = findings + ai_findings
                    ai_stats["found"] = len(ai_findings)
        except Exception as e:
            ai_stats = {"enabled": False, "reason": f"{type(e).__name__}: {e}"}
        _progress(jid, "AI 语义审核", 4, 4,
                  (f"AI 提示 {ai_stats.get('found', 0)} 条"
                   if ai_stats.get("enabled") else str(ai_stats.get("reason") or ""))[:60])

    # 规则层结论在前、AI 提示在后，各自按严重度排
    order = {"blocker": 0, "warn": 1, "info": 2}
    findings.sort(key=lambda f: (0 if f.source == "rule" else 1,
                                 order.get(f.severity, 3), -f.count))

    result = AuditResult(job_id=jid, findings=findings, stats=ctx["stats"],
                         started_at=_now())
    result.files = [{"name": d.name, "kind": d.kind, "pages": d.page_count,
                     "toc": len(d.toc), "hospital": d.hospital_hint,
                     "ocr_pages": d.ocr_pages, "ocr_only_pages": d.ocr_only_pages}
                    for d in docs]
    result.elapsed_ms = int((time.time() - t0) * 1000)
    result.finished_at = _now()
    result.stats["ai"] = ai_stats

    _progress(jid, "生成证据标注", 0, 1, "在截图上绘制问题定位框")
    try:
        annot = annotate(result, docs, os.path.join(job["dir"], "annot"))
        result.stats["annot"] = annot
    except Exception as e:
        result.stats["annot"] = {}
        result.stats["annot_error"] = f"{type(e).__name__}: {e}"

    path = os.path.join(job["dir"], "result.json")
    payload = {
        "job_id": jid, "files": result.files, "stats": result.stats,
        "started_at": result.started_at, "finished_at": result.finished_at,
        "elapsed_ms": result.elapsed_ms, "summary": result.summary(),
        "findings": [f.to_dict() for f in findings],
        "ocr": ocr_mod.status(), "clause_lib": len(lib),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    _set(jid, status="done", result_path=path)
    _progress(jid, "完成", 1, 1, f"用时 {result.elapsed_ms/1000:.1f}s")


def annotate(result: AuditResult, docs: list[Doc], out_dir: str) -> dict:
    """把每条问题的证据框画到对应页面截图上，返回 {(doc,page): 文件名}。"""
    os.makedirs(out_dir, exist_ok=True)
    by_path = {os.path.basename(d.path): d for d in docs}
    groups: dict[tuple[str, int], list] = {}
    for idx, f in enumerate(result.findings):
        for ev in f.evidence:
            if ev.page <= 0 or ev.doc not in by_path:
                continue
            groups.setdefault((ev.doc, ev.page), []).append((idx + 1, f.severity, ev))

    out: dict[str, str] = {}
    colors = {"blocker": (214, 48, 49), "warn": (230, 138, 0), "info": (30, 110, 200)}
    for (doc_name, page_no), items in groups.items():
        doc = by_path[doc_name]
        png = os.path.join(out_dir, f"p_{abs(hash((doc_name, page_no))) % 10**9}.png")
        try:
            pdfdoc.render_page(doc.path, page_no, png, dpi=110)
        except Exception:
            continue
        pg = doc.page(page_no)
        scale = 110 / 72.0
        im = Image.open(png).convert("RGB")
        dr = ImageDraw.Draw(im)
        for num, sev, ev in items[:12]:
            col = colors.get(sev, (214, 48, 49))
            if ev.bbox:
                x0, y0, x1, y1 = [v * scale for v in ev.bbox]
                pad = 3
                dr.rectangle([x0 - pad, y0 - pad, x1 + pad, y1 + pad],
                             outline=col, width=3)
                tx, ty = max(2, x0 - 26), max(2, y0 - 6)
                dr.rectangle([tx, ty, tx + 22, ty + 18], fill=col)
                dr.text((tx + 6, ty + 3), str(num), fill=(255, 255, 255))
            else:
                dr.rectangle([6, 6, 34, 34], outline=col, width=3)
                dr.text((14, 14), str(num), fill=col)
        im.save(png, "PNG", optimize=True)
        out[f"{doc_name}|{page_no}"] = os.path.basename(png)
    return out
