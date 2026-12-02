# 短剧生成平台 · 使用说明

统一入口：**http://localhost:8955** —— 打开就是制作控制台（根路径自动跳到 8080 界面）
直连界面：**http://localhost:8080**
局域网：**http://192.168.0.68:8955** 或 **http://192.168.0.68:8080**

接口入口与界面同一个端口：`http://localhost:8955/api/...`

---

## 一、这是什么

一个从零到成片的短剧生产平台，覆盖九个环节：

```
剧本 → 分镜 → 出图 → 段落 → 配音 → 角色 → 美术 → 验收 → 发布
```

三条产线**都是真的**，没有模拟数据：

| 环节 | 承接者 | 状态 |
|---|---|---|
| 大模型（大纲/分集/台词/角色卡/场景卡/画面提示词） | DeepSeek `deepseek-flash` | 真实调用 |
| 音视频生成（H3 t2v / a2v / TTS） | Phosphene（本机 MLX，权重 56GB 已装） | 真实渲染 |
| 工作流编排、节点图 | ComfyUI 0.47.0（本机 MPS） | 真实在线，35 个 H3 节点 |
| 账本（项目/集/任务/资产/验收/交付/活动） | MySQL 8（`127.0.0.1:3307`，12 张表） | 真实读写 |

**分工（2026-12-02 定案）**：H3 音视频全部出 Phosphene，ComfyUI 负责编排与云端备用通道，
**ComfyUI 不下载任何 H3 权重**（官方权重仓库 535GB，本机磁盘装不下也不需要）。

---

## 二、控制台（8955 根路径 / 8080）

顶栏右侧是引擎状态灯，中间是**项目切换下拉**（EP01 / EP02 / EP03），下面九个页签。

| 页签 | 看什么 |
|---|---|
| 剧本 | 集-镜-台词结构、写作模型、时长版本、「生成这集台词」 |
| 分镜 | 画面/音频/配音/镜头四条进度、镜头表、T1–T5 硬门槛、流水线按钮 |
| 出图 | 静帧与音频资产清单（含 md5）、归属段 |
| 段落 | 帧级执行段（起止帧、时长、状态、备注） |
| 配音 | 台词音频台账、md5 通过数、TTS 引擎能力 |
| 角色 | 角色卡（外形/性格/情绪/音色/参考图） |
| 美术 | 场景卡与风格 PROMPT |
| 验收 | 7 项交付硬校验（blk_max_min / scale_max / 死帧率 / 口型等） |
| 发布 | 成片版本列表、交付规格（画幅/帧率/编码/BGM/字幕）、缺口清单 |

**切项目**：顶栏下拉。切换后所有页数据都跟着换（EP01 走扁平布局，EP02+ 走
`项目/<code>/` 独立目录，后端自动解析）。

---

## 三、API（8955）—— 人和 AI 用同一套

身份走 header，两种身份调**同一批** stage 函数：

```bash
# 人
curl 'http://127.0.0.1:8955/api/projects' -H 'X-Actor: human:ican'

# AI（token 在 users 表）
curl 'http://127.0.0.1:8955/api/health' -H 'X-Token: tok_hermes_demo'
```

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/health` | DB / LLM / 引擎健康 |
| GET | `/api/engines` | Phosphene + ComfyUI 实时状态与能力矩阵 |
| GET | `/api/projects` | 全部短剧项目（含每集状态） |
| GET | `/api/project/<code>` | 单集详情 + 库里的任务/资产/验收/交付/活动 |
| POST | `/api/project` | 新建短剧项目 |
| POST | `/api/stage/<code>` | 触发阶段：`大纲` `拆镜头` `角色` `资产` `首帧` `配音` `音轨母版` `渲染` `拼接` `验收` `交付` |
| POST | `/api/llm/outline` `/api/llm/shots` `/api/llm/prompt` | 直接调大模型 |
| GET | `/api/running` | 正在跑的动作 + 最近动作日志 |

**并发守卫（两把）**：
1. 同一集同时只允许一个动作在跑，第二个请求返回 `409`；
2. Phosphene 正在渲染时提交渲染/资产/配音也返回 `409` —— 不白烧卡时。

实测：`1st=200 / 2nd=409 → EP03 正在跑 角色`。

渲染这类小时级任务传 `{"background": true}`，用 `GET /api/running` 轮询。

---

## 四、怎么起

```bash
cd ~/clawd-team-repo/AI红果短剧/平台/v2
docker compose up -d --build          # 起 mysql + platform(8080) + platform-v2(8955)
```

引擎（宿主侧）：

```bash
# Phosphene 转发口 8931 → 面板 8930
python3 平台/引擎/转发器.py 8931 8930
# ComfyUI 转发口 8189 → 本体 8188
python3 平台/引擎/转发器.py 8189 8188
```

两个转发器已交给 launchd 保活（`com.ai-team.forwarders` / `-8189`，
RunAtLoad + KeepAlive），kill 掉会自动拉起。plist 在 `平台/launchd/`。

**ComfyUI 本体**暂时需要手动起（它的代码在外接盘 `/Volumes/SSD-HFS`，
launchd 读外接盘会被 macOS 拒绝 —— 实测连 `cat pyvenv.cfg` 都报
`Operation not permitted`）：

```bash
cd /Volumes/SSD-HFS/ComfyUI/ComfyUI && .venv/bin/python main.py \
  --listen 127.0.0.1 --port 8188 --disable-auto-launch
```

---

## 五、已知限制

1. **Phosphene 单条 3 秒片约 15 分钟**（H3 draft 档实测）。整集 13 条 a2v
   约 8 小时，所以渲染阶段是小时级任务，不是分钟级。
2. **ComfyUI 本体没有开机自启**（外接盘 TCC 限制，见上）。平台会如实显示
   「ComfyUI 未启动」，不会假装在线。
3. **Phosphene 端口会漂移**：面板重启后 8930/8931/8932 都出现过。引擎适配层
   按候选顺序探测并回读校验，不写死端口。
4. **Phosphene 提交必须 `application/x-www-form-urlencoded`**：用 JSON body
   会被参数白名单静默丢弃，任务回落到默认引擎 LTX，**提交本身不报错**。
   所以每个提交 helper 内部都带回读断言（`engine=h3`）。
5. **成片放行以人眼为准**：验收脚本给的是辅助读数，数字与人眼冲突时以人眼为准。
6. **清队列用 `POST /queue/clear`**，它只清排队中的，不动正在跑的那条。

---

## 六、目录

```
平台/
  服务端.py            v1 控制台后端（九页 + 多项目切换）
  配置.py              路径与端口的唯一收口处
  web/                 前端（index.html / app.js / style.css）
  引擎/
    引擎适配.py        Phosphene + ComfyUI 统一适配（端口自动探测）
    转发器.py          TCP 转发 + Host 头改写
    抽取-角色卡.py     从剪辑稿抽角色/场景卡
  v2/
    服务.py            v2 API（多项目 + 阶段 + AI/人类双身份）
    流水线.py          十一个阶段的完整流水线
    数据层.py          MySQL 访问层
    大模型.py          DeepSeek 接入
    schema/            建表 SQL
  launchd/             保活 plist
  参考/                SOP、ComfyUI-H3 落地清单
项目/<code>/           每个短剧项目独立目录（01-剧本/03-分镜/04-音频/05-成片）
```
