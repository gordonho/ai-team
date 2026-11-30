# -*- coding: utf-8 -*-
"""Django 配置。不落数据库；密钥全部走环境变量。

上传单据按「判据 3」留存在 TRIP_RETAIN_DIR（默认 site/留存/），
每批一个目录：原件 + 报告.json + 报告.xlsx。除此之外不保存任何上传内容。
"""
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent      # .../引擎/site
ENGINE_DIR = BASE_DIR.parent                            # .../引擎（判定引擎所在目录）

# 引擎模块（check/parse/参数残缺）在上一层，加进 path 才能 import
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me")

# 判据 3：单据留存目录（每批一个子目录，见 trips/services.py 的 留存()）
TRIP_RETAIN_DIR = Path(os.environ.get("TRIP_RETAIN_DIR") or (BASE_DIR / "留存"))
DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "trips",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]

WSGI_APPLICATION = "config.wsgi.application"

# 账号、会话、单据归属都在这个库里。容器里必须放到可写卷上（根文件系统只读）。
# 单机演示用 SQLite 足够：并发几十人、写入只在登录和留存时发生。
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": Path(os.environ.get("DJANGO_DB")
                     or ((BASE_DIR.parent / "data" / "db.sqlite3") if os.environ.get("TRIP_RETAIN_DIR")
                         else (BASE_DIR / "db.sqlite3"))),
        "OPTIONS": {"timeout": 20},
    }
}

# ── 账号体系 ──
# 登录后统一跳首页；未登录访问业务页自动去 /登录?next=...
LOGIN_URL = "/登录"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/登录"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# 会话两周；HR 共用电脑可能不合适，所以 8 小时就过期
SESSION_COOKIE_AGE = 8 * 3600
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# 报销单最大 10MB；超出直接 413，不落盘
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

# 放在反向代理后面（nginx/宝塔）时，信任 X-Forwarded-Proto
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
