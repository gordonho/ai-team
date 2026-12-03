# 评级材料审核 · Docker 镜像（含 PaddleOCR + AI 语义层）
# 与原仓库 Dockerfile 的差异：
#   1. 额外安装 PaddleOCR 后端（Linux 无 Windows 系统 OCR，必须用 Paddle）
#   2. 构建期预下载 PP-OCR 中文模型到 /opt/ppocr-models，运行时完全离线可跑
#   3. 修正 HOST：原 app.py 硬编码 127.0.0.1，容器内必须 0.0.0.0 才能被映射出来
#   4. 开放 ZSAUDIT_ALLOWED_HOSTS（由反向代理/端口映射决定的 Host 头）
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Debian 官方源 arm64 包经常 502（按包随机失败），换阿里云镜像（国内直连稳定）。
# 只替换 URI，保留 trixie 套件与签名配置。
RUN sed -i 's|http://deb.debian.org|https://mirrors.aliyun.com|g' \
        /etc/apt/sources.list.d/debian.sources \
    && apt-get update -o Acquire::Retries=5 \
    && apt-get install -y --no-install-recommends -o Acquire::Retries=5 \
        libgomp1 libglib2.0-0 libgl1 ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 1) 基础依赖
COPY src/requirements.txt ./
RUN pip install -r requirements.txt

# 2) OCR 依赖：paddleocr 3.7 + paddlepaddle。
#    PyPI 上 paddlepaddle 的 linux-aarch64 wheel 只到 3.2.2，实测该版本在
#    ARM Linux 上推理直接 SIGSEGV；官方包站有 3.3.1/3.4.0 的 linux_aarch64
#    wheel，因此改用官方 CPU 源装 3.3.1（py312/cp312-linux_aarch64）。
ARG PADDLE_VER=3.3.1
ARG PADDLEOCR_VER=3.7.0
ARG PADDLE_INDEX=https://www.paddlepaddle.org.cn/packages/stable/cpu/paddlepaddle/
RUN pip install "paddlepaddle==${PADDLE_VER}" \
        -f "${PADDLE_INDEX}" \
        --extra-index-url https://pypi.org/simple \
    && pip install "paddleocr==${PADDLEOCR_VER}"

# 3) 构建期预下载中文 OCR 模型（运行时完全离线）
#    PaddleOCR 3.7 的模型走 PaddleX 缓存：$PADDLE_PDX_CACHE_HOME/official_models/<模型名>。
#    默认 det/rec 是 PP-OCRv6_medium，另有 UVDoc（文档去畸变）与 LCNet 方向分类。
#    模型识别名会随 PaddleOCR 版本迁移，因此只校验下载是否成功、不按名字硬编码路径。
ENV ZSAUDIT_OCR_BACKEND=paddle \
    ZSAUDIT_PADDLE_LANG=ch \
    ZSAUDIT_PADDLE_MODEL_DIR=/opt/ppocr-models \
    PADDLE_PDX_CACHE_HOME=/opt/paddlex-cache
RUN mkdir -p /opt/ppocr-models /opt/paddlex-cache \
 && python -c "import paddleocr; paddleocr.PaddleOCR(lang='ch', use_textline_orientation=True); print('models ready')" \
 && test -d /opt/paddlex-cache/official_models/PP-OCRv6_medium_det \
 && test -d /opt/paddlex-cache/official_models/PP-OCRv6_medium_rec \
 && ls /opt/paddlex-cache/official_models

# 4) 应用代码
COPY src/core ./core
COPY src/rules ./rules
COPY src/static ./static
COPY src/tools ./tools
COPY src/samples ./samples
COPY src/docs ./docs
COPY src/app.py src/cli.py ./

ENV HOST=0.0.0.0 \
    PORT=8765 \
    ZSAUDIT_ALLOWED_HOSTS=127.0.0.1,localhost,::1,[::1],*

EXPOSE 8765
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8765/api/health',timeout=3)" || exit 1

CMD ["python", "app.py"]
