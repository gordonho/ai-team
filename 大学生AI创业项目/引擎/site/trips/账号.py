# -*- coding: utf-8 -*-
"""账号：注册、登录、退出。用 Django 自带 auth，不自造密码存储。"""
import json

from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import User
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from .services import 取参数

# 首页视图在 views 里；这里用字符串反向解析，避免循环 import
首页 = "index"


def _安全下一步(request, 默认="/"):
    """只接受本站相对路径，挡住 ?next=https://evil.com 这类开放重定向。"""
    下一步 = (request.POST.get("next") or request.GET.get("next") or "").strip()
    if 下一步.startswith("/") and not 下一步.startswith("//"):
        return 下一步
    return 默认


@require_http_methods(["GET", "POST"])
def 注册(request):
    if request.user.is_authenticated:
        return redirect("/")
    错误 = {}
    值 = {"用户名": "", "邮箱": "", "姓名": ""}

    if request.method == "POST":
        值 = {k: (request.POST.get(k) or "").strip() for k in ("用户名", "邮箱", "姓名")}
        密码 = request.POST.get("密码") or ""
        密码2 = request.POST.get("密码2") or ""
        协议 = request.POST.get("同意")

        if not 值["用户名"]:
            错误["用户名"] = "要填"
        elif User.objects.filter(username=值["用户名"]).exists():
            错误["用户名"] = "这个用户名已经有人用了"
        if len(密码) < 8:
            错误["密码"] = "至少 8 位"
        elif 密码.isdigit():
            错误["密码"] = "不能全是数字"
        elif 密码 != 密码2:
            错误["密码2"] = "两次输入不一致"
        if not 协议:
            错误["同意"] = "要用这个系统得先同意条款"

        if not 错误:
            with transaction.atomic():
                用户 = User.objects.create_user(
                    username=值["用户名"], password=密码, email=值["邮箱"],
                    first_name=值["姓名"][:30],
                )
            # 新用户默认带一套可用参数，否则一进门什么都判不了
            try:
                参数 = 取参数("演示-完整参数")
            except Exception:
                参数 = None
            login(request, 用户)
            request.session["注册参数"] = json.dumps(参数, ensure_ascii=False) if 参数 else ""
            return redirect(reverse(首页) + "?新用户=1")

    return render(request, "trips/注册.html", {"错误": 错误, "值": 值})


@require_http_methods(["GET", "POST"])
def 登录(request):
    if request.user.is_authenticated:
        return redirect("/")
    错误 = ""
    用户名 = ""
    # GET 也要留着 next：登录页的隐藏域从 ?next= 读
    下一步 = _安全下一步(request, 默认="")

    if request.method == "POST":
        用户名 = (request.POST.get("用户名") or "").strip()
        密码 = request.POST.get("密码") or ""
        用户 = authenticate(request, username=用户名, password=密码)
        if 用户 is None:
            错误 = "用户名或密码不对"
        elif not 用户.is_active:
            错误 = "这个账号已停用，联系管理员"
        else:
            login(request, 用户)
            return redirect(下一步 or "/")

    return render(request, "trips/登录.html", {"错误": 错误, "用户名": 用户名, "下一步": 下一步})


@require_http_methods(["GET", "POST"])
def 退出(request):
    """POST 才真退；GET 只给个确认页，避免 <img src=/退出> 这种把人生踢下线。"""
    if request.method == "POST":
        logout(request)
        return redirect("/登录")
    return render(request, "trips/退出.html")


@login_required(login_url="/登录")
def 我的(request):
    """主界面：概览 + 最近单据 + 从这里进「传一张新单子」。"""
    from .models import 单据记录

    记录 = 单据记录.objects.filter(归属=request.user)
    计数 = {"总": 记录.count(),
            "可报": sum(r.可报 for r in 记录[:200]),
            "存疑": sum(r.存疑 for r in 记录[:200]),
            "不可报": sum(r.不可报 for r in 记录[:200])}
    return render(request, "trips/我的.html", {
        "最近": 记录[:10],
        "计数": 计数,
        "名字": request.user.first_name or request.user.username,
    })


@login_required(login_url="/登录")
def 概况接口(request):
    """给前端角标用：当前账号名下有多少单据。"""
    from .models import 单据记录
    return JsonResponse({"单据数": 单据记录.objects.filter(归属=request.user).count()})
