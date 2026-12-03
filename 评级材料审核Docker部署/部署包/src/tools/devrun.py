# -*- coding: utf-8 -*-
"""开发/复核用跑批：把 PDF 解析结果缓存到磁盘，改规则或报告时不必重跑 OCR。

为什么要有这个：
    五级实证材料 334 页，一次 OCR 约 150 秒；调一条规则措辞就要等两分半，
    根本没法迭代。这里把 pdfdoc.load_doc 换成一个按「文件路径+mtime」缓存的版本，
    其余流程（engine.new_job → engine.run_job → report）全部走真实代码，
    所以跑出来的结果与正式流程一致，不是另一套实现。

用法：
    python tools/devrun.py --files data/uploads/xxx.pdf --level 5 --no-ai
    python tools/devrun.py --files data/uploads/xxx.pdf --level 5 --out 报告.html --xlsx 清单.xlsx
    python tools/devrun.py --files ... --refresh      # 强制重新解析
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pickle
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import engine, pdfdoc, report           # noqa: E402
from core.models import AuditResult              # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "data", "_devcache")
_ORIG = pdfdoc.load_doc


def _cached(path: str, cache_dir: str, dpi: int = 200, use_ocr: bool = True,
            progress=None, **kw):
    key = hashlib.md5(
        f"{os.path.abspath(path)}|{os.path.getmtime(path)}|{dpi}|{use_ocr}".encode()
    ).hexdigest()[:14]
    fp = os.path.join(CACHE, f"{key}.pkl")
    if os.path.exists(fp):
        with open(fp, "rb") as f:
            doc = pickle.load(f)
        if progress:
            progress(doc.page_count, doc.page_count, f"{doc.name}：命中解析缓存")
        return doc
    doc = _ORIG(path, cache_dir, dpi, use_ocr, progress, **kw)
    os.makedirs(CACHE, exist_ok=True)
    with open(fp, "wb") as f:
        pickle.dump(doc, f, protocol=4)
    return doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", nargs="+", required=True)
    ap.add_argument("--level", type=int, default=5)
    ap.add_argument("--standard", default="2025", choices=["2025", "2018", "4s"])
    ap.add_argument("--scope", default="auto", choices=["auto", "both", "option"])
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--no-ocr", action="store_true")
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--refresh", action="store_true", help="忽略解析缓存")
    ap.add_argument("--out", default="审核报告.html")
    ap.add_argument("--xlsx", default="")
    ap.add_argument("--json", default="")
    a = ap.parse_args()

    for p in a.files:
        if not os.path.exists(p):
            sys.exit(f"文件不存在：{p}")
    if a.refresh:
        for f in os.listdir(CACHE) if os.path.isdir(CACHE) else []:
            os.remove(os.path.join(CACHE, f))

    pdfdoc.load_doc = _cached
    jid = engine.new_job(a.files, level=a.level, use_ai=not a.no_ai,
                         scope=a.scope, standard=a.standard)
    engine._JOBS[jid]["status"] = "running"
    engine.run_job(jid, ocr_dpi=a.dpi, use_ocr=not a.no_ocr)
    job = engine.get_job(jid)
    if job["status"] != "done":
        sys.exit(f"审核失败：{job.get('error')}")

    with open(job["result_path"], "r", encoding="utf-8") as f:
        data = json.load(f)
    res = AuditResult.from_payload(data)
    html = report.build_html(res, os.path.join(job["dir"], "annot"))
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(html)
    if a.xlsx:
        report.build_xlsx(res, a.xlsx)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)

    s = res.summary()
    print(f"\n评分 {s['score']} / 100 —— {s['grade']}")
    print(f"必改 {s['blocker']} · 高风险 {s['warn']} · 提示 {s['info']} · "
          f"AI {s.get('ai_total', 0)} · 用时 {res.elapsed_ms/1000:.1f}s")
    ai = res.stats.get("ai") or {}
    print(f"AI: enabled={ai.get('enabled')} model={ai.get('model')} "
          f"units={ai.get('units')} calls={ai.get('calls')} hits={ai.get('cache_hits')}")
    for f in res.findings:
        print(f"  [{f.code:4s}] {f.severity:7s} {f.source:4s} {f.title} :: {f.message[:80]}")
    print("报告:", os.path.abspath(a.out))


if __name__ == "__main__":
    main()
