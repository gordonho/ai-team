# -*- coding: utf-8 -*-
"""命令行审核：适合批处理或嵌入现有流程。

用法：
  python cli.py --files samples/示例_基本项.pdf samples/示例_选择项.pdf \
                samples/示例_数据质量.pdf --clause 条款库.xlsx --out 报告.html
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from core import engine, report
from core.models import AuditResult


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", nargs="+", required=True, help="待审 PDF")
    ap.add_argument("--clause", default=None, help="条款库 xlsx/csv/txt/pdf")
    ap.add_argument("--out", default="审核报告.html")
    ap.add_argument("--xlsx", default="")
    ap.add_argument("--no-ocr", action="store_true", help="关闭 OCR，仅用文本层")
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--json", default="", help="同时输出原始 JSON")
    ap.add_argument("--level", type=int, default=4, help="目标评级级别（1-8），默认 4")
    ap.add_argument("--no-ai", action="store_true", help="关闭本地大模型语义审核（只跑规则层）")
    ap.add_argument("--scope", default="auto", choices=["auto", "both", "option"],
                    help="评级口径：auto=按提交分册自动判断，both=全量，option=仅选择项")
    ap.add_argument("--standard", default="2025", choices=["2025", "2018", "4s"],
                    help="评价标准：2025（智慧医疗分级评价，默认）/ 2018（电子病历分级评价试行）"
                         " / 4s（医院智慧服务分级评估）")
    a = ap.parse_args()

    for p in a.files:
        if not os.path.exists(p):
            sys.exit(f"文件不存在：{p}")

    jid = engine.new_job(a.files, level=a.level, use_ai=not a.no_ai,
                         scope=a.scope, standard=a.standard)
    if a.clause:
        engine._JOBS[jid]["clause_lib"] = a.clause
    engine._JOBS[jid]["status"] = "running"
    t0 = time.time()
    engine.run_job(jid, ocr_dpi=a.dpi, use_ocr=not a.no_ocr)
    job = engine.get_job(jid)
    if job["status"] != "done":
        sys.exit(f"审核失败：{job.get('error')}")

    with open(job["result_path"], "r", encoding="utf-8") as f:
        data = json.load(f)
    # from_payload 会原样带回 source，AI 提示不会被算进评分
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
    print(f"评分 {s['score']} / 100 —— {s['grade']}")
    print(f"必改 {s['blocker']} · 高风险 {s['warn']} · 提示 {s['info']} · 用时 {res.elapsed_ms/1000:.1f}s")
    for f in res.findings:
        print(f"  [{f.code}] {f.severity:7s} {f.title} :: {f.message[:90]}")
    print("报告:", os.path.abspath(a.out))


if __name__ == "__main__":
    main()
