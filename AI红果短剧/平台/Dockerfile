# 短剧制作平台 · 单容器
#
# 设计约束（任务书「四、硬约束」）：
#   · 不装 GPU 依赖 —— 渲染走宿主机的 Phosphene（host.docker.internal:8931）
#   · 零非必要依赖 —— 只用 Python 标准库
#   · 非 root 用户
#   · HEALTHCHECK
#   · LANG=C.UTF-8 —— 中文路径与中文文件名
#   · episode.json 是唯一事实源，容器不生成新的事实
#
# 构建上下文设为 AI红果短剧/ 目录（compose 里 context: ..），
# 所以这里用相对路径 COPY。

FROM python:3.12-slim

LABEL org.opencontainers.image.title="ai-team-platform" \
      org.opencontainers.image.description="短剧制作平台（六模块）"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    EP_NAME=EP01 \
    PLATFORM_HOST=0.0.0.0 \
    PLATFORM_PORT=8080 \
    PHOSPHENE_API=http://host.docker.internal:8931 \
    COMFY_API=http://host.docker.internal:8188

# 非 root 用户
RUN groupadd -r app && useradd -r -g app -d /app -s /sbin/nologin app

WORKDIR /app

# 先 COPY 代码（小层，缓存友好），再 COPY 数据（挂载卷会覆盖）
COPY 平台/ /app/平台/
COPY 03-分镜/ /app/03-分镜/
COPY 04-音频/ /app/04-音频/

# 注意：不 COPY 05-成片/。
#   1) 宿主机上 05-成片 是软链（指向 ~/.artifacts/ai-team/05-成片，在仓库外），
#      docker build context 不跟随软链，会报 "not found"；
#   2) 成片走 compose 的 volume 挂载，不需要进镜像层。

# pymysql（MySQL 驱动）：离线装，构建时不需要连 PyPI。
# 平台 v2 的数据层要它；v1 服务端不用，但同一个镜像两边都能跑。
COPY 平台/wheels/ /tmp/wheels/
RUN pip install --no-cache-dir --no-index --find-links=/tmp/wheels pymysql \
    && rm -rf /tmp/wheels

# ffmpeg / ffprobe：音轨母版、拼接、验收、封面截帧四个阶段都要用。
# curl：Phosphene 的文件上传走 curl -F（见 流水线.py 的 _ph_upload）。
# 之前这里都没装，而流水线把 ffmpeg 路径写死成宿主机的 /opt/homebrew/bin/ffmpeg，
# 容器里既没有 ffmpeg 也找不到那个路径 —— 于是「音轨母版 / 拼接 / 验收」
# 三个阶段在容器内必然失败（子进程 return code 127），
# 连上传首帧/音频到 Phosphene 这一步都过不去。
# 这条是「普通人点一下就能拿到成片」的硬前提。
#
# 用阿里云镜像：debian 官方源在国内经常 502，构建会随机失败。
# mirrors 源与官方源内容一致，构建期可随时改回。
RUN sed -i 's|http://deb.debian.org/debian|https://mirrors.aliyun.com/debian|g; \
            s|http://security.debian.org/debian-security|https://mirrors.aliyun.com/debian-security|g' \
        /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg curl \
    && rm -rf /var/lib/apt/lists/*

# 数据目录属主交给非 root
RUN mkdir -p /app/03-分镜 /app/04-音频 /app/05-成片 /app/平台 /app/项目 \
    && chown -R app:app /app

USER app

EXPOSE 8080 8955

HEALTHCHECK --interval=30s --timeout=8s --start-period=10s --retries=3 \
  CMD python3 -c "import urllib.request,sys; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/api/state',timeout=5).status==200 else 1)"

# 入口可切换：默认 v1 控制台（8080）；v2 用 --build-arg PLATFORM_ENTRY=v2
#
# **必须用 ENV 不能用 ARG**：CMD 的 shell 形式在**运行时**才展开变量，
# 而 ARG 只是构建期的替换值、不是运行时环境变量 —— 用 ARG 时
# ${PLATFORM_ENTRY} 展开成空，`python3 --host 0.0.0.0` 直接被 python
# 当成自己的选项报 "unknown option --host"，容器起不来。
ENV PLATFORM_ENTRY=平台/服务端.py
ENV PORT=8080
CMD ["sh", "-c", "python3 \"${PLATFORM_ENTRY}\" --host 0.0.0.0 --port \"${PORT}\""]
