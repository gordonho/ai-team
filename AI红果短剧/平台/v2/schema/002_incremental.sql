-- 短剧制作平台 v2 · 增量 schema（002）
--
-- 与 001_init.sql 的关系：
--   001 是 OpenClaw 的定版（DB 是账本、JSON 是事实、单向写入），**不改它**。
--   002 只**增量加表**，补 ican 追加的四条需求缺的列/表：
--     ① MySQL            → 001 已建，本文件补齐索引与投影表
--     ② 多项目           → projects 补规格/剧集元信息；新增 project_members
--     ③ 人和 AI 都能操作  → users 补 api_token / agent_kind；新增 activity_log
--     ④ 真实对接三方      → 新增 render_jobs（跟踪 Phosphene/ComfyUI 外部 job）
--                            新增 assets（角色/场景/静帧/音频台账）
--                            新增 acceptance_results（验收项）
--
-- 原则不变（见 001 头部）：
--   · DB 只存索引与状态，正文留在 episode.json
--   · 二进制不进 DB，只存路径 + md5
--   · 单向写入：UI 改镜头 = 写 jobs 表，由流水线执行后写回 JSON

USE ai_platform;

-- ---------- 001 的增量列 ----------
-- 注意：MySQL 8.x **不支持** ALTER TABLE ... ADD COLUMN IF NOT EXISTS
-- （那是 MariaDB 语法，MySQL 会报 1064 语法错）。
-- 所以用 INFORMATION_SCHEMA 判断 + PREPARE 动态执行，保证可重复跑。

DROP PROCEDURE IF EXISTS add_col_if_missing;
DELIMITER $$
CREATE PROCEDURE add_col_if_missing(
  IN tbl VARCHAR(64), IN col VARCHAR(64), IN coldef TEXT)
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = tbl AND COLUMN_NAME = col
  ) THEN
    -- coldef 里只放类型与约束（不含列名），列名在这里拼上
    SET @s = CONCAT('ALTER TABLE `', tbl, '` ADD COLUMN `', col, '` ', coldef);
    PREPARE stmt FROM @s; EXECUTE stmt; DEALLOCATE PREPARE stmt;
  END IF;
END$$
DELIMITER ;

DROP PROCEDURE IF EXISTS add_idx_if_missing;
DELIMITER $$
CREATE PROCEDURE add_idx_if_missing(
  IN tbl VARCHAR(64), IN idx VARCHAR(64), IN idxdef TEXT)
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM INFORMATION_SCHEMA.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = tbl AND INDEX_NAME = idx
  ) THEN
    SET @s = CONCAT('ALTER TABLE `', tbl, '` ADD ', idxdef);
    PREPARE stmt FROM @s; EXECUTE stmt; DEALLOCATE PREPARE stmt;
  END IF;
END$$
DELIMITER ;

-- users：AI 账号需要 token 认证；并记录它是哪种 agent
CALL add_col_if_missing('users','api_token',  'VARCHAR(128) NULL AFTER name');
CALL add_col_if_missing('users','agent_kind','VARCHAR(32) NULL AFTER role');
CALL add_col_if_missing('users','email',     'VARCHAR(128) NULL AFTER agent_kind');
CALL add_col_if_missing('users','is_active','TINYINT(1) NOT NULL DEFAULT 1 AFTER email');
CALL add_idx_if_missing('users','uk_users_api_token','UNIQUE KEY uk_users_api_token (api_token)');

-- projects：补剧集元信息与规格（001 只有 name/root_dir）
CALL add_col_if_missing('projects','title',           'VARCHAR(255) NOT NULL DEFAULT "" AFTER name');
CALL add_col_if_missing('projects','platform',        'VARCHAR(64) NOT NULL DEFAULT "红果短剧" AFTER title');
CALL add_col_if_missing('projects','logline',         'TEXT NULL AFTER platform');
CALL add_col_if_missing('projects','synopsis',        'TEXT NULL AFTER logline');
CALL add_col_if_missing('projects','total_episodes',  'INT NOT NULL DEFAULT 30 AFTER synopsis');
CALL add_col_if_missing('projects','paywall_episode','INT NULL AFTER total_episodes');
CALL add_col_if_missing('projects','width',           'INT NOT NULL DEFAULT 1080 AFTER paywall_episode');
CALL add_col_if_missing('projects','height',          'INT NOT NULL DEFAULT 1920 AFTER width');
CALL add_col_if_missing('projects','fps',             'INT NOT NULL DEFAULT 25 AFTER height');
CALL add_col_if_missing('projects','render_fps',      'INT NOT NULL DEFAULT 24 AFTER fps');
CALL add_col_if_missing('projects','target_seconds',  'DECIMAL(6,2) NULL AFTER render_fps');
CALL add_col_if_missing('projects','hook_3s',         'VARCHAR(255) NULL AFTER target_seconds');
CALL add_col_if_missing('projects','cliffhanger',     'VARCHAR(255) NULL AFTER hook_3s');
CALL add_col_if_missing('projects','created_by',      'VARCHAR(64) NULL AFTER status');
CALL add_col_if_missing('projects','updated_at',      'DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP AFTER created_at');
CALL add_idx_if_missing('projects','idx_projects_status','KEY idx_projects_status (status)');

-- episodes：补集级元信息（标题、钩子、悬念、阶段）
-- 注意：001 里字段名是 frames_total（不是 total_frames），
-- 且已有 width/height/fps/duration_sec —— 不重复加。
CALL add_col_if_missing('episodes','code',         'VARCHAR(64) NOT NULL DEFAULT "" AFTER ep_no');
CALL add_col_if_missing('episodes','title',        'VARCHAR(255) NOT NULL DEFAULT "" AFTER code');
CALL add_col_if_missing('episodes','stage',        'VARCHAR(32) NOT NULL DEFAULT "script" AFTER status');
CALL add_col_if_missing('episodes','shot_table',   'VARCHAR(255) NULL AFTER episode_json_path');
CALL add_col_if_missing('episodes','audio_master', 'VARCHAR(255) NULL AFTER shot_table');
CALL add_idx_if_missing('episodes','idx_episodes_stage','KEY idx_episodes_stage (stage)');

-- ---------- 项目成员（谁能改这个项目）----------
CREATE TABLE IF NOT EXISTS project_members (
  id         BIGINT PRIMARY KEY AUTO_INCREMENT,
  project_id BIGINT NOT NULL,
  user_id    BIGINT NOT NULL,
  perm       ENUM('owner','editor','viewer') NOT NULL DEFAULT 'editor',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_pm_project_user (project_id, user_id),
  KEY idx_pm_user (user_id),
  CONSTRAINT fk_pm_project FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
  CONSTRAINT fk_pm_user    FOREIGN KEY (user_id)    REFERENCES users(id)    ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 资产台账（角色卡 / 场景卡 / 静帧 / 音频）----------
-- 不存二进制，只存路径 + md5 + 元数据
CREATE TABLE IF NOT EXISTS assets (
  id           BIGINT PRIMARY KEY AUTO_INCREMENT,
  project_id   BIGINT NOT NULL,
  episode_id   BIGINT NULL,
  kind         ENUM('character','scene','still','audio','cover','subtitle') NOT NULL,
  ref_id       VARCHAR(64)  NOT NULL,          -- 林晚 / 镜1 / STILL-01_v1.png
  display_name VARCHAR(255) NOT NULL DEFAULT '',
  file_path    VARCHAR(255) NULL,
  md5          CHAR(32)     NULL,
  bytes        BIGINT       NULL,
  meta         JSON         NULL,              -- 音色 / 情绪 / prompt / 被引用段
  created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_assets_scope (project_id, episode_id, kind, ref_id),
  KEY idx_assets_kind (project_id, kind),
  CONSTRAINT fk_assets_project FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
  CONSTRAINT fk_assets_episode FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 外部渲染任务（跟踪 Phosphene / ComfyUI 的作业）----------
-- ican 要求「实际对接」：这里记外部 job id，就能查进度、断点续跑、算成本
CREATE TABLE IF NOT EXISTS render_jobs (
  id              BIGINT PRIMARY KEY AUTO_INCREMENT,
  project_id      BIGINT NOT NULL,
  episode_id      BIGINT NOT NULL,
  job_row_id      BIGINT NULL,                 -- 对应 jobs.id（我们的账本行）
  engine          ENUM('phosphene','comfyui') NOT NULL,
  task_type       ENUM('a2v','t2v','tts','image','upscale') NOT NULL,
  shot_ref        VARCHAR(32)  NULL,           -- 镜头 key
  segment_ref     VARCHAR(32)  NULL,           -- 段 id s01…
  external_job_id VARCHAR(64)  NULL,           -- Phosphene job id / Comfy prompt_id
  tier            VARCHAR(32)  NULL,
  duration_sec    DECIMAL(6,2) NULL,           -- 计费/预估时长
  cost_credits    DECIMAL(10,2) NULL,          -- ComfyUI credits
  status          ENUM('queued','running','done','failed','cancelled') NOT NULL DEFAULT 'queued',
  params          JSON NULL,
  result          JSON NULL,
  error           TEXT NULL,
  started_at      DATETIME NULL,
  finished_at     DATETIME NULL,
  created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_rjobs_episode_status (episode_id, status),
  KEY idx_rjobs_external (external_job_id),
  KEY idx_rjobs_engine (engine, task_type),
  CONSTRAINT fk_rjobs_project FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
  CONSTRAINT fk_rjobs_episode FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 验收结果（每项硬校验一条）----------
CREATE TABLE IF NOT EXISTS acceptance_results (
  id          BIGINT PRIMARY KEY AUTO_INCREMENT,
  project_id  BIGINT NOT NULL,
  episode_id  BIGINT NOT NULL,
  delivery_id BIGINT NULL,
  check_key   VARCHAR(64)  NOT NULL,           -- blk_max_min / av_offset_ms …
  label       VARCHAR(128) NOT NULL DEFAULT '',
  threshold   DECIMAL(12,6) NULL,
  measured    DECIMAL(12,6) NULL,
  status      ENUM('pass','fail','pending','manual') NOT NULL DEFAULT 'pending',
  method      VARCHAR(255) NULL,
  note        TEXT NULL,
  checked_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_accept_episode (episode_id),
  CONSTRAINT fk_accept_episode FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 操作流水（人和 AI 都往这里写，可追溯谁做了什么）----------
CREATE TABLE IF NOT EXISTS activity_log (
  id         BIGINT PRIMARY KEY AUTO_INCREMENT,
  project_id BIGINT NULL,
  episode_id BIGINT NULL,
  actor      VARCHAR(64)  NOT NULL,            -- human:ican / agent:hermes / system
  action     VARCHAR(64)  NOT NULL,            -- create_project / render / concat …
  target     VARCHAR(128) NULL,
  detail     JSON NULL,
  ok         TINYINT(1) NOT NULL DEFAULT 1,
  message    TEXT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_log_project (project_id, created_at),
  KEY idx_log_actor (actor, created_at),
  CONSTRAINT fk_log_project FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
  CONSTRAINT fk_log_episode FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 视图：项目总览（列表页用）----------
CREATE OR REPLACE VIEW v_project_overview AS
SELECT
  p.id                AS project_id,
  p.name              AS project_name,
  p.title             AS project_title,
  p.platform          AS platform,
  p.root_dir          AS root_dir,
  p.status            AS status,
  p.width, p.height, p.fps, p.render_fps, p.target_seconds,
  p.total_episodes    AS total_episodes,
  p.paywall_episode   AS paywall_episode,
  p.created_by        AS created_by,
  p.created_at        AS created_at,
  COUNT(DISTINCT e.id)            AS episodes_count,
  SUM(e.status = 'delivered')     AS episodes_delivered,
  SUM(e.status = 'failed')        AS episodes_failed
FROM projects p
LEFT JOIN episodes e ON e.project_id = p.id
GROUP BY p.id;
