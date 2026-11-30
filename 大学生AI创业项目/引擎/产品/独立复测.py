# -*- coding: utf-8 -*-
"""WorkBuddy 独立复测判据2/3：不复用自测-网页.py，自写逐字核对。

用法（任意目录可跑，自动切到引擎根目录）：
    ./.venv/bin/python 产品/独立复测.py
"""
import io, json, os, sys, tempfile
from pathlib import Path

# 定位引擎根目录（本文件在 引擎/产品/ 下），自动 chdir，避免相对路径踩空
引擎 = Path(__file__).resolve().parent.parent
os.chdir(引擎)
sys.path[:0] = [str(引擎 / "site"), str(引擎)]
os.environ["DJANGO_DB"] = os.path.join(tempfile.mkdtemp(prefix="测试库-"), "t.sqlite3")
os.environ["TRIP_RETAIN_DIR"] = tempfile.mkdtemp(prefix="WB复测留存-")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ["DJANGO_DEBUG"] = "1"

import django; django.setup()


# 测试库是临时新建的空库，必须先建表（账号表 + 单据记录表）
from django.core.management import call_command  # noqa: E402
call_command("migrate", verbosity=0, interactive=False)
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from openpyxl import load_workbook
from trips import services

图 = "产品/拍摄模拟-斜拍暗光.jpg"
参数 = json.dumps(services.取参数("演示-完整参数"), ensure_ascii=False)
c = Client()
# 账号体系上线后，业务页要求登录；测试用固定账号登录，不依赖匿名
from django.contrib.auth.models import User as _U  # noqa: E402

_U.objects.filter(username="_自测账号").delete()
_U.objects.create_user(username="_自测账号", password="_SelfTest12345")
c.login(username="_自测账号", password="_SelfTest12345")
def up():
    with open(图, "rb") as f:
        return SimpleUploadedFile("拍.jpg", f.read(), content_type="image/jpeg")

R = []
def ck(n, ok, info=""):
    R.append((n, bool(ok), str(info)))

# ── 判据 2：导出
e = c.post("/export", {"单子": up(), "参数": 参数})
ck("导出 HTTP 200", e.status_code == 200, e.status_code)
ck("导出 content-type=xlsx", "spreadsheetml" in e.get("Content-Type", ""), e.get("Content-Type", ""))
wb = load_workbook(io.BytesIO(e.content))
ck("两个 sheet", wb.sheetnames == ["体检报告", "单据信息"], wb.sheetnames)
行 = list(wb["体检报告"].iter_rows(values_only=True))
表头, 数据 = 行[0], [r for r in 行[1:] if r and r[0]]
print("导出表头:", 表头)
print("导出行数:", len(数据))
for r in 数据:
    print("  ", r[:4])

# 页面结论 vs 导出结论，逐字核对
h = c.post("/", {"单子": up(), "参数": 参数, "模式": "真实单"})
print("页面 status:", h.status_code)
页 = h.content.decode()
# 页面是 HTML 表格：项目名和判定在不同的 <td> / <span> 里。
# 用「找到含该项目名的 <tr>，再取这一行里第一个 tag 标签的文字」——
# 不依赖 tag 的具体 class 名，样式改了也不会假通过或假失败。
import re as _re
def 页面判定(名):
    for 行 in _re.findall(r"<tr>(.*?)</tr>", 页, _re.S):
        if ">" + 名 + "<" in 行:
            m = _re.search(r'class="tag[^"]*"[^>]*>([^<]+)<', 行)
            if m:
                return m.group(1).strip()
    return "?"
导出表 = {r[0]: r[1] for r in 数据 if r[0]}
for k in ("出差审批单", "住宿发票要素", "出差天数口径", "住宿限额"):
    页v, 导v = 页面判定(k), 导出表.get(k)
    ck(f"导出与页面一致:{k}", 页v != "?" and 页v == 导v, f"页面={页v} 导出={导v}")

# 错误路径
ck("坏参数 400", c.post("/export", {"单子": up(), "参数": "{坏"}).status_code == 400)
ck("无文件 400", c.post("/export", {"参数": 参数}).status_code == 400)

# ── 判据 3：留存
根 = Path(os.environ["TRIP_RETAIN_DIR"])
批次 = [p for p in 根.rglob("*") if p.is_dir() and (p / "报告.json").exists()]
ck("留存批次存在", len(批次) >= 1, str(根))
if 批次:
    批 = 批次[0]; 名 = sorted(p.name for p in 批.iterdir())
    print("留存目录:", 批)
    print("留存文件:", 名)
    ck("原件在", "拍.jpg" in 名, 名)
    ck("报告.json在", "报告.json" in 名, 名)
    ck("报告.xlsx在", "报告.xlsx" in 名, 名)
    报 = json.loads((批 / "报告.json").read_text(encoding="utf-8"))
    print("报告.json keys:", list(报.keys()))
    print("结论数:", len(报.get("结论") or []), " 缺口数:", len(报.get("缺口") or []))
    print("结论:", json.dumps(报.get("结论"), ensure_ascii=False)[:600])
    print("缺口:", json.dumps(报.get("缺口"), ensure_ascii=False)[:600])
    ck("结论恰好4条", len(报.get("结论") or []) == 4, len(报.get("结论") or []))
    ck("缺口恰好3项", len(报.get("缺口") or []) == 3, len(报.get("缺口") or []))

print("\n===== 断言 =====")
for n, ok, info in R:
    print(("✓ " if ok else "✗ ") + n + ("" if ok else f" — {info}"))
print(f"共{len(R)} 过{sum(1 for _, o, _ in R if o)}")
sys.exit(0 if all(o for _, o, _ in R) else 1)
