# -*- coding: utf-8 -*-
from django.urls import path

from trips import views

urlpatterns = [
    path("", views.index, name="index"),
    path("healthz", views.healthz, name="healthz"),
    path("export", views.导出, name="export"),
]
