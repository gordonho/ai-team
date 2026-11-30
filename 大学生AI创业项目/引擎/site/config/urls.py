# -*- coding: utf-8 -*-
from django.urls import path

from trips import views

urlpatterns = [
    path("", views.index, name="index"),
    path("healthz", views.healthz, name="healthz"),
    path("export", views.导出, name="export"),
    path("历史", views.历史, name="历史"),
    path("历史/<str:日>/<str:批>", views.历史详情, name="历史详情"),
    path("历史/<str:日>/<str:批>/原件", views.历史原件, name="历史原件"),
]
