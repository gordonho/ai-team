# 部署说明 · 评级材料自动审核（含 OCR + AI）

镜像：`ratingdoc-audit:1.2.0-ocr-ai`（上源码 v1.2.0 + PaddleOCR + ARM 兼容层）
验证机：Mac mini M4 / Docker Desktop 27.4 / linux-arm64
验证结论：镜像构建通过，容器 `healthy`，离线跑完整审核出 HTML/Excel/JSON（示例材料 5 必改 10 高风险，1.6 秒），OCR 后端 `paddleocr` 可用。

## 一键启动

```bash
cd ~/clawd/team/评级材料审核Docker部署/部署包
cp .env.example .env          # 填 AI 服务地址/模型（不填则只跑规则层）
mkdir -p data
docker compose -p ratingdoc up -d --build
curl -s http://127.0.0.1:8765/api/health
```

浏览器打开 http://127.0.0.1:8765 。

## 本次为了"能跑"改了什么（都在部署层）

1. **OCR 用 PaddleOCR，且模型烤进镜像**
   PaddleOCR 3.7.0 + PP-OCRv6 medium（det/rec）+ 方向分类 + UVDoc，
   构建期下载到 `/opt/paddlex-cache/official_models`，运行时完全离线。

2. **paddlepaddle 装 3.3.1（官方源，非 PyPI）**
   PyPI 的 linux-aarch64 wheel 最高 3.2.2，实测在该机必 SIGSEGV；
   3.3.1 从 `https://www.paddlepaddle.org.cn/packages/stable/cpu/paddlepaddle/` 安装。

3. **ARM 兼容层 `src/core/paddle_ocr_arm.py`（新增文件，不改上游逻辑）**
   现象：3.2.2 和 3.3.1 在 PaddleX 的批次 pipeline 里都 SIGSEGV；
   但同一份 `inference.json` 用 `paddle.inference` 单线程跑正常
   （已验证：det 输出 (1,1,960,960)，能出真实概率图）。
   做法：用官方模型文件 + 单线程原始 predictor，自己复刻 det 的
   resize/归一化/概率图→框，和 rec 的裁剪/归一化/CTC 解码。
   `src/core/ocr.py` 里加了一个开关：aarch64 默认启用（`ZSAUDIT_PADDLE_ARM_COMPAT=1`），
   x86 机器不受影响，仍走官方 PaddleOCR。

4. **`src/app.py` 启动 host 可配置**
   上游写死 `host="127.0.0.1"`，容器内只绑回环，端口映射出来的请求会被丢弃
   （curl 返回空响应）。改成 `HOST` 环境变量（默认仍是 127.0.0.1，compose 里设 0.0.0.0）。
   宿主侧仍只绑 `127.0.0.1:8765`，对局域网不可见。

5. **apt 换阿里云镜像**
   Debian 官方源 arm64 包频繁 502（libxml2、libxshmfence 都命中过）。

## AI 层（语义审核）

不配也能用，只是少了 L1–L4 提示（不影响评分）。启用：

```bash
AUDIT_LLM_ENABLED=1
AUDIT_LLM_BASE_URL=http://host.docker.internal:8000/v1   # Linux 用网关 IP 或容器名
AUDIT_LLM_API_KEY=...
AUDIT_LLM_MODEL=qwen2.5-14b-instruct
```

要点：
- 模型必须支持 JSON 输出，带思维链的模型会污染解析；
- 容器内访问宿主服务用 `host.docker.internal`（Docker Desktop 自带）；
- 地址填错不会报错，只是 AI 结论为 0，看 `docker logs` 里的 llm 日志。

## 冒烟命令

```bash
docker exec ratingdoc-test python samples/make_sample.py
docker exec ratingdoc-test python cli.py \
  --files samples/示例_基本项.pdf samples/示例_选择项.pdf samples/示例_数据质量.pdf \
  --standard 2018 --level 5 \
  --out /app/data/smoke.html --xlsx /app/data/smoke.xlsx --json /app/data/smoke.json
```

## 已知限制

- ARM64 上 OCR 走兼容层，单张 1920×1080 截图约 2–4 秒（比 x86 CPU 慢）；
- 兼容层的框来自概率图连通域 + NMS，与官方 PaddleOCR 的文本框会有细微差别，
  不影响「是否有截图/是否有字/字里有没有测试账号」这类判据；
- 端口只绑本机；要多机访问，前面必须套反向代理并加认证（项目设计上无登录鉴权）；
- `data/` 下是上传的原始材料，含患者信息，审完请删除。
