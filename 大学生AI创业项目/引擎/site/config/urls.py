# -*- coding: utf-8 -*-
from django.urls import path

from trips import views, 账号

urlpatterns = [
    path("", views.index, name="index"),
    path("注册", 账号.注册, name="注册"),
    path("登录", 账号.登录, name="登录"),
    path("退出", 账号.退出, name="退出"),
    path("我的", 账号.我的, name="我的"),
    path("api/概况", 账号.概况接口, name="概况"),
    path("healthz", views.healthz, name="healthz"),
    path("export", views.导出, name="export"),
    path("历史", views.历史, name="历史"),
    path("历史/<str:日>/<str:批>", views.历史详情, name="历史详情"),
    path("历史/<str:日>/<str:批>/原件", views.历史原件, name="历史原件"),
]
