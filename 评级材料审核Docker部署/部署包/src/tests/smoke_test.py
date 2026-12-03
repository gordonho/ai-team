# -*- coding: utf-8 -*-
"""冒烟测试：不依赖任何真实材料，现场造一份极小 PDF 跑完整链路。

覆盖点：
  1. 三套标准都能加载（规则包结构未损坏）；
  2. 规则层能出结论、能算分；
  3. 报告 HTML 与 Excel 能生成；
  4. AI 默认关闭时不会尝试联网。

用法：python tests/smoke_test.py
CI 也直接跑这一条，作为「改崩了没」的第一道闸。
"""
from __future__ import annotations

import os
import sys
import tempfile

import pymupdf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import clauselib, engine, report, rules, std2025, std4s  # noqa: E402
from core.models import AuditResult  # noqa: E402


def build_pdf(path: str) -> None:
    """造一份 4 页、有目录但无书签的假材料（故意留缺陷，确保规则有东西可判）。"""
    doc = pymupdf.open()
    pages = [
        ("XX市第一人民医院", "电子病历系统应用水平分级评价 实证材料"),
        ("目录", "1.1 病房医嘱处理 …… 3"),
        ("1.1 病房医嘱处理", "实现方式说明：系统在医生工作站提供医嘱录入、审核、执行闭环。\n"
                          "截图说明：图 1 为病房医嘱处理界面。"),
        ("3.1 病房护理", "实现方式说明：护理记录在系统内完成。"),
    ]
    for i, (title, body) in enumerate(pages):
        p = doc.new_page(width=595, height=842)
        p.insert_text((72, 90), title, fontname="china-s", fontsize=16)
        y = 140
        for line in body.split("\n"):
            p.insert_text((72, y), line, fontname="china-s", fontsize=11)
            y += 20
        p.insert_text((72, 800), f"第 {i + 1} 页", fontname="china-s", fontsize=9)
    doc.save(path)
    doc.close()


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print(f"  ok  {msg}")


def main() -> int:
    print("[1/4] 标准规则包加载")
    l25, l18, l4s = std2025.load(), clauselib.load(), std4s.load()
    check(bool(l25.get("name")), f"2025 版：{l25.get('name')}")
    check(bool(l18.get("projects")), f"2018 版：{len(l18.get('projects') or [])} 个项目")
    check(bool(l4s.get("projects")), f"4S：{len(l4s.get('projects') or [])} 个项目 / "
                                     f"{len(std4s.load_items().get('items') or [])} 条")
    check(len(rules.ALL_RULES) > 10, f"规则数 {len(rules.ALL_RULES)}")

    print("[2/4] 规则层跑通（2025 版，关闭 OCR 与 AI）")
    with tempfile.TemporaryDirectory() as tmp:
        pdf = os.path.join(tmp, "smoke.pdf")
        build_pdf(pdf)
        jid = engine.new_job([pdf], level=4, use_ai=False, scope="both", standard="2025")
        engine._JOBS[jid]["status"] = "running"
        engine.run_job(jid, ocr_dpi=150, use_ocr=False)
        job = engine.get_job(jid)
        check(job["status"] == "done", f"任务状态 {job['status']}")
        import json
        with open(job["result_path"], "r", encoding="utf-8") as f:
            payload = json.load(f)
        res = AuditResult.from_payload(payload)

    print("[3/4] 结论与产物")
    s = res.summary()
    check(isinstance(s.get("score"), (int, float)), f"评分 {s['score']} / 100（{s['grade']}）")
    check(len(res.findings) > 0, f"问题 {len(res.findings)} 条")
    check(not any(f.source == "ai" for f in res.findings), "AI 关闭时无 AI 结论")

    print("[4/4] 报告与 Excel 生成")
    with tempfile.TemporaryDirectory() as tmp:
        html_path = os.path.join(tmp, "报告.html")
        xlsx_path = os.path.join(tmp, "清单.xlsx")
        html = report.build_html(res, os.path.join(tmp, "annot"))
        check(len(html) > 5000 and "<html" in html, f"HTML {len(html) // 1024} KB")
        report.build_xlsx(res, xlsx_path)
        check(os.path.getsize(xlsx_path) > 4000, f"Excel {os.path.getsize(xlsx_path) // 1024} KB")

    print("\n全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
