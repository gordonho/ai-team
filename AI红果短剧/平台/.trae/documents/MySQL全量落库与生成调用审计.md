# MySQL 全量落库 + 生成调用审计

## Context

平台现在只有"账本"进 MySQL（projects / episodes / jobs / render_jobs / assets…），真正的业务数据仍在 `episode.json`：分集正文、镜头表、角色、场景都没有入库；图片 / 音频 / 视频的生成调用只留了 `render_jobs` 一条渲染明细，静帧 t2v、TTS、ComfyUI 的调用参数完全没记录，任务页看不到"这一帧是用什么提示词、什么参数、打到哪个外部 job 生成的"。

本次做两件事（用户原文）：
1. **所有数据都要保存到 MySQL** —— 采用「MySQL 权威归档 + episode.json 继续作为流水线工作副本」：结构化数据全量双写入库，图片 / 音频 / 视频只存路径 + md5 + 参数，不存二进制。
2. **所有生成图片 / 音频 / 视频的调用与详细参数都要记录，并能在「任务」页查看** —— 新增 `generation_calls` 审计表，覆盖 Phosphene t2v 静帧、TTS、H3 a2v 渲染、ComfyUI 提交四个入口，前端任务页增加「生成调用」页签与详情抽屉。

约束：不改 001 / 002 schema；003 必须幂等（服务已存在旧库，只在首次建卷执行 init 脚本）；DB 不可用时平台照常按文件流程跑，不崩。

## 改动清单

### 1. 新增 `平台/v2/schema/003_data.sql`

纯 `CREATE TABLE IF NOT EXISTS`，**不使用 DELIMITER / 存储过程 / `;` 出现在语句内部**——`数据层.apply_schema_files()` 按 `;` 拆语句且会丢掉 `--` 行。

- `episode_documents(episode_id BIGINT PK, project_id, code, doc_md5 CHAR(32), doc_json LONGTEXT, updated_at)`
- `project_documents(project_id BIGINT PK, doc_md5, doc_json LONGTEXT, updated_at)`
- `shots(id BIGINT AI PK, episode_id, shot_key, seq, scene_id, shot_type, duration_sec, text MEDIUMTEXT, prompt TEXT, character_id, emotion, video_json, voice_json, still_json, meta_json, updated_at, UNIQUE(episode_id, shot_key), KEY(episode_id, seq))`
- `characters(id AI PK, project_id, episode_id NULL, name, role, appearance TEXT, personality TEXT, voice_id, meta_json, updated_at, UNIQUE(project_id, name))`
- `scenes(id AI PK, project_id, name, description TEXT, meta_json, updated_at, UNIQUE(project_id, name))`
- `generation_calls(id BIGINT AI PK, project_id, episode_id, job_id, stage VARCHAR(32), kind ENUM/VARCHAR(16) 注释 image/audio/video/comfy, provider, operation, shot_ref, params_json LONGTEXT, prompt MEDIUMTEXT, request_json LONGTEXT, response_json LONGTEXT, external_job_id, output_path, status VARCHAR(16), error TEXT, duration_ms INT, created_at, finished_at, KEY(project_id, created_at), KEY(episode_id, created_at), KEY(kind, created_at))`

### 2. 新增 `平台/v2/数据同步.py`

职责：`episode.json` → MySQL 全量归档，供启动后台线程与手动 `/api/db/sync` 调用。

- 扫描 `项目/<项目>/<集号>/01-剧本/<集号>.episode.json` 与旧扁平布局，复用与 `服务端.list_projects / list_episodes` 相同的目录规则。
- `sync_all()` / `sync_project(proj)` / `sync_episode(proj, code)`：
  - 文件 md5 与 `episode_documents.doc_md5` 相同 → 跳过正文与镜头重写（只补 projects / episodes 索引行，成本很低）；
  - 变化时：`DB.create_project` / `DB.upsert_episode`（复用现有幂等函数）→ 写 `project_documents` / `episode_documents`（`INSERT ... ON DUPLICATE KEY UPDATE`）→ 重建该集 `shots`（先删后插）→ 按项目 upsert `characters` / `scenes`；
  - 任一表不存在或 DB 不可用 → 捕获异常返回统计，不抛。
- `counts()`：给 `/api/db/status` 返回各表行数（含 projects/episodes/jobs/render_jobs/assets 等旧表）。

### 3. `平台/v2/数据层.py` 增加生成调用接口

- `start_generation_call(kind, provider, operation, project_id=None, episode_id=None, job_id=None, stage=None, shot_ref=None, params=None, prompt="", request=None) -> id|None`
- `finish_generation_call(call_id, status, output_path=None, error=None, response=None, external_job_id=None, duration_ms=None)`
- `list_generation_calls(project_id=None, episode_id=None, kind=None, limit=200)`：LEFT JOIN projects / episodes 带出项目名、集号、标题
- `get_generation_call(call_id)`
- `count_rows()`：information_schema 统计表行数（供 db/status）

### 4. 埋点：`平台/v2/流水线.py`（三个入口）

- 加模块级 `_db_ctx(code)`：`DB.get_project_by_root(os.path.relpath(proj_dir(code), ROOT))` + `DB.upsert_episode(...)` → `{project_id, episode_id, job_id}`；`job_id` 从 `os.environ.get("PLATFORM_JOB_ID")` 读（服务端起阶段任务时写入，子进程默认继承）。
- `_phosphene_t2v_still(prompt, out_path, wait, ctx=None)`：记录 params（mode/engine/h3_tier/h3_quality/h3_length/h3_orientation/h3_upscale/seed）、prompt、提交响应、外部 job id、产物路径、成功/失败、耗时（用 `try/finally` 保证每条返回路径都 finish）。
- `phosphene_tts(text, voice, out_wav, ..., ctx=None)`：记录 text/voice/style/speed/instruct/language、job id、wav 路径、耗时。
- `stage_stills` / `stage_voice` 在循环前算一次 `ctx`，逐条传给上面两个函数。
- `stage_render`：`_ph_submit_a2v` 前后成对 `start/finish_generation_call`，params 记录 tier、image、audio、seed、h3_* 字段与 prompt，external_job_id=jid，output_path=clip，失败带 error；保留现有 `render_jobs` 记录不动。

### 5. 埋点：`平台/服务端.py` 的 `comfy_submit`

- 提交前 `start_generation_call(kind="comfy", provider="comfyui", operation=name, params=overrides, request={"workflow": name, "overrides": overrides})`；返回后 `finish_generation_call(status, external_job_id=prompt_id, response=r)`。

### 6. `平台/服务端.py` 启动与接口

- 启动时：`DB.apply_schema_files([PLATFORM/"v2"/"schema"/"003_data.sql"])`，失败仅打印告警；随后启动 daemon 线程每 5 秒 `数据同步.sync_all()`（首轮立即跑，异常吞掉并延时重试）。
- `start_stage` 的 worker 里 `os.environ["PLATFORM_JOB_ID"] = str(job_id)` 供流水线埋点，finally 清理。
- 新增 GET：
  - `/api/db/status` → `{ok, health, tables, counts}`
  - `/api/calls?scope=all|project|episode&kind=&limit=` → `{calls, counts, scope, project_id, episode_id, db_ok}`（范围解析复用 `_db_ctx()`）
  - `/api/calls/<id>` → 单条完整记录
- 新增 POST `/api/db/sync` → 立即全量同步并返回统计。

### 7. 前端 `web/index.html` + `web/app.js`（任务页）

- `#v-jobs`：标题下加页签「任务 / 生成调用」，新增 `#callsBody` 面板；保留原 `#jobsBody` 与重试逻辑。说明文案补充"生成调用记录保存在 generation_calls，含参数与外部任务号"。
- `app.js`：
  - 新增"生成调用"表格：时间 / 类型 / 项目 / 集 / 操作 / 镜头 / 状态 / 耗时 / 外部任务号 / 详情；`kind` 用彩色 badge。
  - 「详情」复用 `openDrawer` + `$("#drawerLog")`：格式化展示 `params_json / request_json / response_json / output_path / error`。
  - 页签切换与刷新按钮按当前页签加载（`loadJobs` / `loadCalls`），范围下拉两个列表共用。
  - 复用现有 `tbl() / esc() / api() / post() / toast() / openDrawer`，不引入新组件。

### 8. 不做的事

- 不改 001/002；不把二进制写库；不动 `项目/` 下真实 episode.json；不删除旧 `render_jobs` / `assets` 逻辑。

## 验证

1. `node --check web/app.js`；`python3 -c "import ast;ast.parse(open('服务端.py',encoding='utf-8').read())"`；同法检查 `v2/流水线.py`、`v2/数据层.py`、`v2/数据同步.py`。
2. 重建并启动：`docker compose -f v2/docker-compose.yml up -d --no-deps --build platform`，等 healthy。
3. `curl -s localhost:8080/api/db/status` → 003 六张表存在、counts 有值（episode_documents/shots/characters/scenes 应大于 0）。
4. `curl -s "localhost:8080/api/calls?limit=5"` → 返回结构正常；`POST /api/db/sync` 后再查计数增长/不变（幂等）。
5. 打开任务页，切到「生成调用」，确认表格与详情抽屉能渲染（无数据时显示空态）。
6. 快速回归：任务页原「任务」列表、日志抽屉、重试按钮仍可用。
