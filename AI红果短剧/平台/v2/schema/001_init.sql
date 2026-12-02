-- 短剧制作平台 v2 · 数据库 schema
--
-- 设计原则（定版，别改）：
--   1. **DB 是任务的账本，episode.json 是成片的事实。**
--      任务试图改事实，必须走同一条路。
--   2. **只允许单向写入**：
--        · DB → 只读展示和派生（项目列表、分集列表、任务队列、操作历史）
--        · episode.json → 只由流水线写入；写完必须回读校验
--          （帧数、段数、资产数）
--        · DB 里的分集/任务状态是 episode.json 的**投影**，
--          只能由那条流水线更新，**不能由 UI 直接改**
--      UI 上任何「改镜头」的操作都写成**任务**，由流水线执行再写回文件。
--   3. **不把 episode.json 拆进表。**
--      镜头的帧位、台词、运镜、素材引用全部留在 JSON 里 —— 那是唯一可读事实源。
--      DB 只存**索引**（路径 + 计数 + 状态），不存正文。
--   4. 视频/音频二进制不进 DB（磁盘只有 20GB），只存路径 + md5 + 元数据。
--   5. SQL 文件而非 ORM 自动建表 —— 可以 review，可以 diff。
--
-- 首次启动时由 /docker-entrypoint-initdb.d 自动执行。

CREATE DATABASE IF NOT EXISTS ai_platform
  DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE ai_platform;

-- ---------- 用户 ----------
CREATE TABLE IF NOT EXISTS users (
  id            BIGINT PRIMARY KEY AUTO_INCREMENT,
  name          VARCHAR(64)  NOT NULL,
  role          ENUM('owner','editor','viewer','agent') NOT NULL DEFAULT 'editor',
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_users_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 项目 ----------
-- root_dir 用 project_id 命名，不用中文名（避免中文路径问题）
CREATE TABLE IF NOT EXISTS projects (
  id            BIGINT PRIMARY KEY AUTO_INCREMENT,
  name          VARCHAR(128) NOT NULL,
  root_dir      VARCHAR(255) NOT NULL,
  status        ENUM('active','archived') NOT NULL DEFAULT 'active',
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_projects_root (root_dir)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 分集 ----------
-- episode_json_path 是**路径**，不是 JSON 正文。
-- frames_total / segments_total 是流水线的投影，写入后必须回读 JSON 校验。
CREATE TABLE IF NOT EXISTS episodes (
  id            BIGINT PRIMARY KEY AUTO_INCREMENT,
  project_id    BIGINT NOT NULL,
  ep_no         INT NOT NULL,
  episode_json_path VARCHAR(255) NOT NULL,
  status        ENUM('draft','scripting','storyboard','rendering','editing','review','delivered','failed')
                NOT NULL DEFAULT 'draft',
  frames_total  INT NOT NULL DEFAULT 0,
  segments_total INT NOT NULL DEFAULT 0,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_episodes_project_no (project_id, ep_no),
  CONSTRAINT fk_episodes_project FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 任务队列 ----------
-- UI 的「改镜头」也写在这里（kind='mutate'），由流水线执行后写回 JSON
CREATE TABLE IF NOT EXISTS jobs (
  id            BIGINT PRIMARY KEY AUTO_INCREMENT,
  episode_id    BIGINT NOT NULL,
  kind          VARCHAR(48) NOT NULL,          -- render / concat / sync / mutate / tts / llm
  params_json   JSON NOT NULL,
  status        ENUM('queued','running','succeeded','failed','cancelled') NOT NULL DEFAULT 'queued',
  started_at    DATETIME NULL,
  finished_at   DATETIME NULL,
  rc            INT NULL,
  log_path      VARCHAR(255) NULL,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_jobs_episode_status (episode_id, status),
  KEY idx_jobs_status (status, created_at),
  CONSTRAINT fk_jobs_episode FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 任务事件（操作历史） ----------
CREATE TABLE IF NOT EXISTS job_events (
  id            BIGINT PRIMARY KEY AUTO_INCREMENT,
  job_id        BIGINT NOT NULL,
  ts            DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  level         ENUM('info','warn','error') NOT NULL DEFAULT 'info',
  msg           TEXT NOT NULL,
  KEY idx_job_events_job_ts (job_id, ts),
  CONSTRAINT fk_job_events_job FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 成片版本 ----------
-- 交付物索引。二进制在磁盘，这里只存路径 + md5 + 规格。
CREATE TABLE IF NOT EXISTS deliveries (
  id            BIGINT PRIMARY KEY AUTO_INCREMENT,
  episode_id    BIGINT NOT NULL,
  file_path     VARCHAR(255) NOT NULL,
  md5           CHAR(32) NOT NULL DEFAULT '',
  bytes         BIGINT NOT NULL DEFAULT 0,
  width         INT NULL,
  height        INT NULL,
  frames        INT NULL,
  duration_sec  DECIMAL(8,3) NULL,
  is_final      TINYINT NOT NULL DEFAULT 0,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_deliveries_episode (episode_id, created_at),
  CONSTRAINT fk_deliveries_episode FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
