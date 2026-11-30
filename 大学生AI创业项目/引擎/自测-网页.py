# -*- coding: utf-8 -*-
"""Web 路径回归：判据 1（图片进判定）、判据 2（导出）、判据 3（留存）。

守的是「三层都能走通，而且读不准的东西不会被悄悄吞掉」：
① 上传图片 → 出结论，且缺口如实出现在页面上；
② 导出 xlsx 与页面结论同源，不是另算一遍；
③ 留存目录里原件 + 报告都在，少一样就算失败。
"""
import io
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path[:0] = ["site", "."]
os.environ["DJANGO_DB"] = os.path.join(tempfile.mkdtemp(prefix="测试库-"), "t.sqlite3")
os.environ["TRIP_RETAIN_DIR"] = tempfile.mkdtemp(prefix="自测留存-")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ["DJANGO_DEBUG"] = "1"

import django  # noqa: E402

django.setup()


# 测试库是临时新建的空库，必须先建表（账号表 + 单据记录表）
from django.core.management import call_command  # noqa: E402
call_command("migrate", verbosity=0, interactive=False)

from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.test import Client  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from trips import services  # noqa: E402

用例 = []


def 断言(名, 条件, 说明=""):
    用例.append((名, bool(条件), 说明))


图 = "产品/拍摄模拟-斜拍暗光.jpg"
参数 = json.dumps(services.取参数("演示-完整参数"), ensure_ascii=False)
c = Client()
# 账号体系上线后，业务页要求登录；测试用固定账号登录，不依赖匿名
from django.contrib.auth.models import User as _U  # noqa: E402

_U.objects.filter(username="_自测账号").delete()
_U.objects.create_user(username="_自测账号", password="_SelfTest12345")
c.login(username="_自测账号", password="_SelfTest12345")


def 上传():
    with open(图, "rb") as f:
        return SimpleUploadedFile("拍.jpg", f.read(), content_type="image/jpeg")


# ── 判据 1：图片进判定
r = c.post("/", {"单子": 上传(), "参数": 参数, "模式": "真实单"})
html = r.content.decode() if r.status_code == 200 else ""
断言("首页 200", r.status_code == 200, str(r.status_code))
断言("出体检结果", "体检结果" in html, "页面没渲染结果区")
断言("住宿限额判了", "住宿限额" in html)
断言("缺口如实显示", "未能判定" in html or "伙食补助" in html)
断言("图片模式被识别", "图片" in html or "拍.jpg" in html)
# 结果必须以弹窗呈现（而不是追加在页面底部），且是自动打开的原生 dialog
断言("结果在弹窗里", '<dialog id="结果框"' in html, "没找到 dialog 元素")
断言("弹窗会自动打开", "showModal()" in html, "缺 showModal 调用")
断言("弹窗有原生 Esc 关闭", "addEventListener" in html and "close" in html, "缺 close 事件处理")
_框 = html[html.index('<dialog id="结果框"'):html.index("</dialog>")]
断言("结果表在弹窗内", "住宿限额" in _框 and "tag t-" in _框, "结论表没落在 dialog 内部")
# 弹窗外面不许再有一份结论表：判据是「结论表的表头」在整页只出现一次
断言("弹窗外的正文不再重复结论表", html.count("<th>依据</th>") == 1,
     "结论表出现了 %d 次，会重复刷屏" % html.count("<th>依据</th>"))

# 表格文件也走一遍，两条入口都不许坏
with open("样例单/样例3-南审真实结构-合规.xls", "rb") as f:
    xls = SimpleUploadedFile("样例3.xls", f.read())
r2 = c.post("/", {"单子": xls, "参数": 参数, "模式": "真实单"})
断言("表格入口仍可用", r2.status_code == 200 and "体检结果" in r2.content.decode(), str(r2.status_code))

# ── 判据 2：导出
r3 = c.post("/export", {"单子": 上传(), "参数": 参数})
断言("导出 200", r3.status_code == 200, str(r3.status_code))
断言("导出是 xlsx", "spreadsheetml" in r3.get("Content-Type", ""), r3.get("Content-Type", ""))
断言("导出有文件名", "attachment" in r3.get("Content-Disposition", ""))
if r3.status_code == 200:
    wb = load_workbook(io.BytesIO(r3.content))
    行 = list(wb["体检报告"].iter_rows(values_only=True))
    首 = {r0[0]: r0[1] for r0 in 行[1:] if r0 and r0[0]}
    断言("导出含住宿限额", "住宿限额" in 首, str(list(首)[:6]))
    断言("导出结论与页面一致", 首.get("住宿限额") == "可报", str(首.get("住宿限额")))
    断言("导出含单据信息页", "单据信息" in wb.sheetnames, str(wb.sheetnames))

# 参数错要 400，不能 500
r4 = c.post("/export", {"单子": 上传(), "参数": "{不是json"})
断言("坏参数回 400", r4.status_code == 400, str(r4.status_code))
r5 = c.post("/export", {"参数": 参数})
断言("没文件回 400", r5.status_code == 400, str(r5.status_code))

# ── 判据 3：留存
根 = Path(os.environ["TRIP_RETAIN_DIR"])
批次 = [p for p in 根.rglob("*") if p.is_dir() and (p / "报告.json").exists()]
断言("留存有批次", len(批次) >= 1, str(根))
if 批次:
    批 = 批次[0]
    名 = {p.name for p in 批.iterdir()}
    断言("留存有原件", "拍.jpg" in 名 or "样例3.xls" in 名, str(名))
    断言("留存有报告 json", "报告.json" in 名, str(名))
    断言("留存有报告 xlsx", "报告.xlsx" in 名, str(名))
    报 = json.loads((批 / "报告.json").read_text(encoding="utf-8"))
    断言("留存报告有结论", len(报.get("结论") or []) >= 3, str(len(报.get("结论") or [])))
断言("留存清单可列", len(services.留存清单()) >= 1, str(services.留存清单()))

# ── 判据 3 的「可查」：历史页能点开看当时的结论（列表 → 详情 → 原件）
r6 = c.get("/历史")
断言("历史列表 200", r6.status_code == 200, str(r6.status_code))
if 批次:
    日, 批名 = 批.parent.name, 批.name
    页 = r6.content.decode()
    断言("历史列表列出该批次", 批名 in 页, 批名)
    r7 = c.get(f"/历史/{日}/{批名}")
    断言("历史详情 200", r7.status_code == 200, str(r7.status_code))
    详情 = r7.content.decode()
    断言("详情带结论条目", "住宿发票要素" in 详情 or "住宿限额" in 详情, "详情缺结论")
    断言("详情带下载原件入口", "/原件" in 详情, "无原件链接")
    r8 = c.get(f"/历史/{日}/{批名}/原件")
    断言("原件可下载", r8.status_code == 200, str(r8.status_code))
    断言("原件是附件", "attachment" in r8.get("Content-Disposition", ""), r8.get("Content-Disposition", ""))
断言("不存在的批次 404", c.get("/历史/2000-01-01/没有").status_code == 404)
断言("路径穿越被挡", c.get("/历史/2026-11-30/..").status_code in (404, 400))

共 = len(用例)
过 = sum(1 for _, ok, _ in 用例 if ok)
for 名, ok, 说明 in 用例:
    print(("  ✓ " if ok else "  ✗ ") + 名 + ("" if ok else f"  — {说明}"))
print(f"\n共 {共} 项，通过 {过}，失败 {共 - 过}")
sys.exit(0 if 过 == 共 else 1)
