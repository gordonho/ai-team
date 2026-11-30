# -*- coding: utf-8 -*-
"""账号体系回归：注册、登录、退出、单据归属、跨账号隔离。

守的四件事：
① 未登录进不了任何业务页，且跳转带回 next；
② 注册有校验（弱密码、重名、未同意条款都不许建号）；
③ 体检完的单子登记在当前用户名下，历史只列自己的；
④ 别人的批次即使知道路径也打不开（权限不能靠「猜不到」）。
"""
import io
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path[:0] = ["site", "."]
os.environ["DJANGO_DB"] = os.path.join(tempfile.mkdtemp(prefix="测试库-"), "t.sqlite3")
os.environ["TRIP_RETAIN_DIR"] = tempfile.mkdtemp(prefix="账号留存-")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ["DJANGO_DEBUG"] = "1"

import django  # noqa: E402
django.setup()


# 测试库是临时新建的空库，必须先建表（账号表 + 单据记录表）
from django.core.management import call_command  # noqa: E402
call_command("migrate", verbosity=0, interactive=False)

from django.contrib.auth.models import User  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.test import Client  # noqa: E402
from trips import services  # noqa: E402
from trips.models import 单据记录  # noqa: E402

图 = "产品/拍摄模拟-斜拍暗光.jpg"
参数 = json.dumps(services.取参数("演示-完整参数"), ensure_ascii=False)

用例 = []


def 断言(名, ok, 说明=""):
    用例.append((名, bool(ok), str(说明)))


def 上传(c):
    with open(图, "rb") as f:
        return SimpleUploadedFile("拍.jpg", f.read(), content_type="image/jpeg")


for u in ("甲会计", "乙会计"):
    User.objects.filter(username=u).delete()
单据记录.objects.all().delete()

# ── ① 未登录
c = Client()
for 路径 in ("/", "/我的", "/历史", "/export"):
    r = c.get(路径)
    断言(f"未登录访问{路径}→302", r.status_code == 302, str(r.status_code))
断言("跳转带 next", "next=" in c.get("/我的").get("Location", ""), c.get("/我的").get("Location", ""))
断言("登录页可匿名访问", c.get("/登录").status_code == 200)
断言("注册页可匿名访问", c.get("/注册").status_code == 200)
断言("健康检查不需要登录", c.get("/healthz").status_code == 200)

# ── ② 注册校验
r = c.post("/注册", {"用户名": "甲会计", "密码": "12345678", "密码2": "12345678", "姓名": "甲", "同意": "1"})
断言("纯数字密码被拒", "不能全是数字" in r.content.decode(), "没拦住")
断言("被拒后不建号", not User.objects.filter(username="甲会计").exists())
r = c.post("/注册", {"用户名": "甲会计", "密码": "Test12345", "密码2": "Test12345", "姓名": "甲"})
断言("未同意条款被拒", "同意条款" in r.content.decode(), "没拦住")
r = c.post("/注册", {"用户名": "甲会计", "密码": "Test12345", "密码2": "Test99999", "姓名": "甲", "同意": "1"})
断言("两次密码不一致被拒", "不一致" in r.content.decode(), "没拦住")
r = c.post("/注册", {"用户名": "甲会计", "密码": "Test12345", "密码2": "Test12345", "姓名": "甲会计", "同意": "1"})
断言("正常注册→302", r.status_code == 302, str(r.status_code))
断言("注册后已登录", c.get("/我的").status_code == 200)

# 重名
c2 = Client()
r = c2.post("/注册", {"用户名": "甲会计", "密码": "Test12345", "密码2": "Test12345", "姓名": "重复", "同意": "1"})
断言("重名被拒", "已经有人用了" in r.content.decode(), "没拦住")

# ── ③ 上传后归属到当前用户
r = c.post("/", {"单子": 上传(c), "参数": 参数, "模式": "真实单"})
断言("甲上传 200", r.status_code == 200, str(r.status_code))
甲 = User.objects.get(username="甲会计")
甲记录 = 单据记录.objects.filter(归属=甲)
断言("登记了归属记录", 甲记录.count() == 1, 甲记录.count())
if 甲记录.exists():
    记 = 甲记录.first()
    断言("记录有批次名", bool(记.批), 记.批)
    断言("记录有计数", 记.可报 + 记.存疑 + 记.不可报 > 0, f"{记.可报}/{记.存疑}/{记.不可报}")
    甲批 = (记.日, 记.批)

# ── ④ 跨账号隔离：乙登录后看不到甲的单据
c2.login(username="甲会计", password="Test12345")  # 占位后退出
c2.post("/退出")
c2.post("/注册", {"用户名": "乙会计", "密码": "Test12345", "密码2": "Test12345", "姓名": "乙会计", "同意": "1"})
断言("乙已登录", c2.get("/我的").status_code == 200, "")
乙历史 = c2.get("/历史").content.decode()
断言("乙的历史不含甲的批次", 甲批[1] not in 乙历史 if 甲记录.exists() else True, 甲批[1] if 甲记录.exists() else "")
if 甲记录.exists():
    r = c2.get(f"/历史/{甲批[0]}/{甲批[1]}")
    断言("乙打不开甲的详情→404", r.status_code == 404, str(r.status_code))
    r = c2.get(f"/历史/{甲批[0]}/{甲批[1]}/原件")
    断言("乙下不了甲的原件→404", r.status_code == 404, str(r.status_code))
    # 甲自己能看到
    r = c.get(f"/历史/{甲批[0]}/{甲批[1]}")
    断言("甲自己打得开", r.status_code == 200, str(r.status_code))

# ── ⑤ 登录与开放重定向
c3 = Client()
r = c3.post("/登录", {"用户名": "甲会计", "密码": "错的"})
断言("错密码被拒", "用户名或密码不对" in r.content.decode(), "没拦住")
from urllib.parse import unquote  # noqa: E402


def 试登录(next值):
    """每条 next 用新 client：已登录后再 POST /登录 会被顶回首页，测不出 next。"""
    新建 = Client()
    应答 = 新建.post("/登录", {"用户名": "甲会计", "密码": "Test12345", "next": next值})
    return unquote(应答.get("Location", ""))


断言("外站 next 被丢弃", 试登录("https://evil.example.com/") == "/", 试登录("https://evil.example.com/"))
断言("站内 next 被尊重", 试登录("/历史") == "/历史", 试登录("/历史"))
断言("协议相对 next 被丢弃", 试登录("//evil.example.com") == "/", 试登录("//evil.example.com"))

# ── ⑥ 退出必须 POST
r = c3.get("/退出")
断言("GET /退出 不直接退", r.status_code == 200 and "确定要退出" in r.content.decode(), str(r.status_code))
c3.post("/退出")
断言("POST /退出 生效", c3.get("/我的").status_code == 302)

共 = len(用例)
过 = sum(1 for _, ok, _ in 用例 if ok)
for 名, ok, 说明 in 用例:
    print(("  ✓ " if ok else "  ✗ ") + 名 + ("" if ok else f"  — {说明}"))
print(f"\n共 {共} 项，通过 {过}，失败 {共 - 过}")
sys.exit(0 if 过 == 共 else 1)
