# 差旅费报销体检 — Django + gunicorn，非 root 运行
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    OCR_BACKEND=rapidocr \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DJANGO_SETTINGS_MODULE=config.settings

# rapidocr 依赖 opencv，而 opencv 需要这几个系统库；slim 镜像里没有
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       libxcb1 libgl1 libglib2.0-0 libsm6 libxext6 libxrender1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先装依赖，利用层缓存
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# 收录引擎与 Django 工程（引擎是唯一判定源，不另存副本）
COPY check.py parse.py 参数残缺.py 检查.py /app/
COPY 分段.py 读真实单.py 接入真实单.py /app/
COPY OCR.py OCR到表格.py OCREntry.py /app/
COPY 参数示例.json 参数-安徽师大-v1.json 参数-示例完整.json /app/
COPY 参数库 /app/参数库
COPY site /app/site
COPY 样例单 /app/样例单

# 判据 3 的单据留存目录：容器里必须可写，且要能挂出去（匿名卷/宿主目录）
RUN mkdir -p /data/留存 \
    && useradd -m -u 10001 appuser \
    && cd /app/site \
    && python manage.py collectstatic --noinput \
    && chown -R appuser:appuser /app/site /data/留存

ENV TRIP_RETAIN_DIR=/data/留存
VOLUME ["/data/留存"]

WORKDIR /app/site
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=2).read()" || exit 1

CMD ["gunicorn", "config.wsgi:application", \
     "--no-control-socket", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "2", \
     "--threads", "4", \
     "--timeout", "60", \
     "--access-logfile", "-", \
     "--error-logfile", "-"]
