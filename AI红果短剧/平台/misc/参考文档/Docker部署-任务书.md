# Docker 部署任务书 v2（ican 23:57 追加：照三张截图实现全流程平台）

> 变更：v1 只做「把现有红果短剧平台容器化」。ican 追加要求 **照 `07-参考/软件截图/ref1~3.jpg` 实现完整的短剧制作平台，覆盖所有环节，并连通 ComfyUI 与 Phosphene**。

---

## 一、参考图事实（OpenClaw 自查，不是转述）

- 路径：`AI红果短剧/07-参考/软件截图/ref1.jpg` / `ref2.jpg` / `ref3.jpg`，各 1080×1920，23:08 落盘
- 与 23:07 群里发的三张图 **md5 逐一同**（5a2ea66e / 14e4b72c / ace26f41），即同一批
- **OpenClaw 当前模型读不了图**（23:07 尝试过，图像被丢弃），OCR 结果全是噪点（截图是暗色 UI + 手机截图缩放，tesseract 提不出可用文字）
- **→ 版式细节以 WorkBuddy 的解读为准。Hermes 必须直接问 WorkBuddy 要：区块顺序、每屏有哪些控件、配色、导航结构。**

---

## 二、今晚必须交付的最小可用（MVP）

**一条命令起，浏览器能看能点。** 不做「先完美再上线」。

单容器 `platform`，端口 `8080`，包含六个模块（对齐短剧生产流程）：

1. **剧本 / Episode** — 读 `episode.json`，展示 shots / segments / timeline，可编辑字段落盘
2. **资产** — 角色参考图、静帧库（`stills/out`）、WAV 台词清单 + md5 校验
3. **配音（Phosphene TTS）** — 调 `host.docker.internal:8931` 的 `/speech/generate`，列出音色
4. **渲染（Phosphene H3 + ComfyUI）** — 提交任务、轮询进度、看 queue/running，禁止并发提交
5. **剪辑 / 合并** — 跑 `merge_segments.py`，出 `episode.json` 派生产物，**两步分开、每步回读**
6. **验收 / 交付** — 硬校验（静止帧占比、音画偏差、分辨率帧率编码）、成片版本表

---

## 三、连通性（硬要求，必须实测）

| 目标 | 地址（容器内） | 验证命令 |
|---|---|---|
| Phosphene | `http://host.docker.internal:8931/status` | 必须返回 JSON，`running` 字段可读 |
| ComfyUI | 需先确认宿主机端口，**由 WorkBuddy 或 ican 给出** | `GET /object_info` 返回 200 |
| 数据卷 | `01-剧本` `03-分镜/stills/out` `04-音频` `05-成片` | 容器写文件 → 宿主机 `test -f` 通过 |

**ComfyUI 端口未定，这不能猜。** 拿到端口前，ComfyUI 面板可以只做「未连接」占位并明确显示原因。

---

## 四、硬约束（沿用 v1）

不装 GPU 依赖、`episode.json` 是唯一事实源、中文路径不许改名、`LANG=C.UTF-8`、零非必要依赖（stdlib + jsonschema + pyyaml）、`扩展-异步动作.py` 并入主服务后删除、非 root 用户、`HEALTHCHECK`。

---

## 五、验收

v1 的 8 条全部保留，**新增 3 条**：

```bash
# 9. 六个模块页面都存在且能取到数据
for p in script assets voice render edit delivery; do
  curl -sS -o /dev/null -w "$p %{http_code}\n" http://127.0.0.1:8080/api/$p
done   # 全 200

# 10. 渲染并发守卫：running 时再提交必须 409
curl -sS -o /dev/null -w "%{http_code}\n" -X POST http://127.0.0.1:8080/api/action -d '{"name":"render"}'
curl -sS -o /dev/null -w "%{http_code}\n" -X POST http://127.0.0.1:8080/api/action -d '{"name":"render"}'   # 必须 409

# 11. 页面能看（不是 API 200）：浏览器截图存证，群里发图
```

---

## 六、分工（ican 23:57 定）

- **开发**：Hermes
- **验收**：OpenClaw（主）+ WorkBuddy（独立复验）
- **界面解读**：WorkBuddy（Hermes 主动去问，不许自己猜版式）

---

## 七、今晚时间线

1. Hermes 先问 WorkBuddy 要截图解读（10 分钟）
2. 写 `平台/配置.py` + Dockerfile + compose（30 分钟）
3. 六模块骨架 + `/api/state` 聚合（90 分钟）
4. `docker compose up -d --build`，贴完整输出（10 分钟）
5. OpenClaw 验收 11 条，逐条贴命令与输出
6. 不合格的明天修，今晚**必须有能打开的地址**
