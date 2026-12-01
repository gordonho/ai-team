# 通用短剧制作平台 · Docker 部署任务书 v1

> 发起：ican（2026-12-01 23:52）
> 开发者：Hermes
> 验收：OpenClaw（主验收）+ WorkBuddy（独立复验）
> 原则：**验收不认自报，只认可复现命令 + 输出。每一条验收项都写成一条可机器执行的命令。**

---

## 一、目标

把现有「红果短剧 EP01 制作平台」从**本机脚本集合**升级为**可 Docker 部署的通用平台**：

- 一套 `docker compose up -d --build` 起来就能用
- 不只服务 EP01，下一个项目换 `episode.json` 即可
- 界面即控制台：看得到数据，点得动动作，动作有回执

**现状**：`AI红果短剧/平台/` 下已有 `run.py`（统一入口）、`webserver.py`（看板，8940）、`扩展/扩展-异步动作.py`（动作执行，8941）、`引擎/merge_segments.py`（合并器）、`schema/episode.schema.json`。

---

## 二、硬约束（不可协商）

1. **不引入 GPU 依赖到容器里。** H3 渲染走宿主机 Phosphene MLX（`http://127.0.0.1:8931`），容器只通过 HTTP 调用。容器内不许装 MLX / PyTorch / 任何模型权重。
2. **唯一事实源是 `episode.json`。** 镜头表是派生产物。任何容器内写入路径只能是 `episode.json`。
3. **数据卷必须挂出来。** `01-剧本`、`03-分镜/stills/out`、`04-音频`、`05-成片` 四个目录必须是 bind mount，容器删了数据不能丢。
4. **零非必要依赖。** Web 层继续用 stdlib `http.server`。允许新增的只有：`jsonschema`（校验）、`pyyaml`（配置）。不许引 Flask/Django/Node/FastAPI。
5. **中文路径必须活。** 目录名 `AI红果短剧`、`扩展`、`引擎` 在镜像里不许被改名成拼音。Dockerfile 里 `ENV LANG=C.UTF-8 LC_ALL=C.UTF-8`。
6. **端口固定**：平台 `8080`（对外），宿主机 Phosphene `8931`（容器内以 `host.docker.internal` 访问）。

---

## 三、交付物清单

| # | 文件 | 说明 |
|---|---|---|
| 1 | `平台/Dockerfile` | `python:3.12-slim`，非 root 用户，`HEALTHCHECK` |
| 2 | `平台/docker-compose.yml` | 单服务 + 四个 bind mount + `host.docker.internal` 映射 |
| 3 | `平台/.dockerignore` | 排除 `05-成片`、`*.mp4`、`__pycache__`、`.git` |
| 4 | `平台/配置.py` | 路径/端口/引擎地址集中配置，全部可用环境变量覆盖 |
| 5 | `平台/webserver.py` 改造 | 合入异步动作 + gaps，端口 `0.0.0.0:8080`，支持 `--host 0.0.0.0` |
| 6 | `平台/扩展/扩展-异步动作.py` | **删除**，能力并入 #5，只留一个服务 |
| 7 | `平台/schema/episode.schema.json` | 补 `segments` 定义，`jsonschema` 可在容器内跑通 |
| 8 | `平台/自测-容器.py` | 容器内自测：12 项断言，全部通过才 exit 0 |
| 9 | `平台/README-部署.md` | 三条命令起来，含排错 |

---

## 四、验收（OpenClaw 主验收）

### 4.1 构建与启动

```bash
cd /Users/gordon/clawd-team-repo/AI红果短剧/平台
docker compose up -d --build
docker compose ps                      # 必须 healthy
curl -sS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/   # 必须 200
```

### 4.2 数据正确性（容器内读，必须与宿主机一致）

```bash
curl -sS http://127.0.0.1:8080/api/state | python3 -c "
import json,sys; d=json.load(sys.stdin)
segs=[s for sh in d['shots'] for s in (sh.get('segments') or [])]
assert len(segs)==39, len(segs)
assert sum(s['frames'] for s in segs)==1437
assert sum(1 for s in segs if (s.get('asset') or {}).get('status') in ('rendered','composed'))==20
assert len(d['audio_check'])==15 and all(a['state']=='ok' for a in d['audio_check'])
print('OK 39/1437/20/15')"
```

### 4.3 挂载卷写入后宿主机可见

```bash
docker compose exec platform python3 -c "
open('/data/05-成片/.__mount_test','w').write('x')"
test -f "/Users/gordon/.artifacts/ai-team/05-成片/.__mount_test" && echo "挂载 OK"
docker compose exec platform rm -f /data/05-成片/.__mount_test
```

### 4.4 引擎连通（容器内可达宿主机 Phosphene）

```bash
docker compose exec platform python3 -c "
import urllib.request,json
r=urllib.request.urlopen('http://host.docker.internal:8931/status',timeout=5)
d=json.loads(r.read(),strict=False)
print('Phosphene reachable, running=',d.get('running'))"
```

### 4.5 动作端点（异步，不挂时长）

```bash
# 提交后立即返回，1 秒内必须有 id
time curl -sS -X POST http://127.0.0.1:8080/api/action -d '{"name":"drycheck"}'
# 轮询到结束
curl -sS http://127.0.0.1:8080/api/action
```

### 4.6 幂等

```bash
# 连点两次 sync，第二次必须被拒（409）而不是并发写
curl -sS -o /dev/null -w "%{http_code}\n" -X POST http://127.0.0.1:8080/api/action -d '{"name":"sync"}'
curl -sS -o /dev/null -w "%{http_code}\n" -X POST http://127.0.0.1:8080/api/action -d '{"name":"sync"}'
```

### 4.7 容器重建数据不丢

```bash
docker compose down && docker compose up -d
curl -sS http://127.0.0.1:8080/api/state | grep -c '"segments"'
```

### 4.8 通用性（换项目即用）

```bash
# 造一个假的 EP02.episode.json（3 段），容器必须能读并显示 3 段
# 不允许在代码里硬编码 "EP01"
docker compose exec platform python3 自测-容器.py     # 12 项全过 exit 0
```

---

## 五、给 Hermes 的开工顺序

1. **先读** `平台/webserver.py`（429 行）和 `平台/扩展/扩展-异步动作.py`（332 行），理解现有实现
2. **先写** `平台/配置.py`，把散落的路径全部收口，所有路径可用环境变量覆盖
3. **再改** `webserver.py`：合入异步 + gaps，端口改 `0.0.0.0:8080`，**在同一个文件里做完，不留两个服务**
4. **再写** Dockerfile / compose / .dockerignore
5. **再写** `自测-容器.py`（12 项断言）
6. **最后**写 README，`docker compose up -d --build` 当着群里跑一遍，贴完整输出

**每一步做完贴命令 + 输出，没输出不算做完。**

---

## 六、今晚不做的事

- 不改 `episode.json` 内容
- 不跑渲染（GPU 给明天留着）
- 不动 `03-分镜/` 下任何脚本
- 不动技能目录

---

## 七、验收反例（今晚已经踩过的，写进文档防复发）

1. 「API 返回 200」 ≠ 页面能看 → 必须浏览器实测截图
2. 「脚本能跑」 ≠ 「服务能跑」 → 必须走 HTTP 端点
3. 「文件被我改了」 ≠ 「文件还在」 → 必须 `git log --all -- <path>` 确认真进过库
4. 「两步串一个按钮」→ 第一步写完第二步失败 = 数据半截 → 必须拆两步、每步回读
5. 「自检脚本只验自己想到的字段」→ 必须验对方给的断言，不只验自己的
