-- 短剧制作平台 v2 · 数据落库 schema（003）
--
-- 001/002 定的是「DB 是账本，正文留 episode.json」。003 把这条升级为
-- 「MySQL 是权威归档，episode.json 是流水线工作副本」：
--   · 正文（集文档 / 项目文档 / 镜头 / 角色 / 场景）双写入库，可按集恢复
--   · 二进制仍然不进库：图片/音频/视频只存路径 + md5 + 生成参数
--   · 新增 generation_calls：每一次 t2v 静帧 / TTS / a2v / ComfyUI 调用
--     的完整参数、prompt、外部 job id、产物路径、耗时、错误都留痕
--
-- 注意：本文件只允许 CREATE TABLE IF NOT EXISTS / 简单 INSERT，
-- **不能出现 DELIMITER、存储过程，语句内部也不能有分号**——
-- 数据层.apply_schema_files() 是按分号切分并丢弃 "--" 注释行的。
-- 本文件必须可重复执行（服务每次启动都会 apply 一次）。

CREATE TABLE IF NOT EXISTS episode_documents (
  episode_id   BIGINT       NOT NULL,
  project_id   BIGINT       NULL,
  code         VARCHAR(64)  NOT NULL DEFAULT '',
  doc_md5      CHAR(32)     NOT NULL DEFAULT '',
  doc_json     LONGTEXT     NULL,
  updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                            ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (episode_id),
  KEY idx_epdoc_project (project_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS project_documents (
  project_id   BIGINT       NOT NULL,
  doc_md5      CHAR(32)     NOT NULL DEFAULT '',
  doc_json     LONGTEXT     NULL,
  updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                            ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (project_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS shots (
  id           BIGINT       NOT NULL AUTO_INCREMENT,
  episode_id   BIGINT       NOT NULL,
  shot_key     VARCHAR(64)  NOT NULL DEFAULT '',
  seq          INT          NOT NULL DEFAULT 0,
  scene_id     VARCHAR(32)  NULL,
  shot_type    VARCHAR(32)  NULL,
  duration_sec DECIMAL(8,3) NULL,
  text         MEDIUMTEXT   NULL,
  prompt       TEXT         NULL,
  character_id VARCHAR(128) NULL,
  emotion      VARCHAR(64)  NULL,
  video_json   LONGTEXT     NULL,
  voice_json   LONGTEXT     NULL,
  still_json   LONGTEXT     NULL,
  meta_json    LONGTEXT     NULL,
  updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                            ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_shot_ep_key (episode_id, shot_key),
  KEY idx_shot_ep_seq (episode_id, seq)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS characters (
  id           BIGINT       NOT NULL AUTO_INCREMENT,
  project_id   BIGINT       NOT NULL,
  episode_id   BIGINT       NULL,
  name         VARCHAR(128) NOT NULL,
  role         VARCHAR(64)  NULL,
  appearance   TEXT         NULL,
  personality  TEXT         NULL,
  voice_id     VARCHAR(128) NULL,
  meta_json    LONGTEXT     NULL,
  updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                            ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_char_proj_name (project_id, name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS scenes (
  id           BIGINT       NOT NULL AUTO_INCREMENT,
  project_id   BIGINT       NOT NULL,
  name         VARCHAR(128) NOT NULL,
  description  TEXT         NULL,
  meta_json    LONGTEXT     NULL,
  updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                            ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_scene_proj_name (project_id, name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS generation_calls (
  id             BIGINT       NOT NULL AUTO_INCREMENT,
  project_id     BIGINT       NULL,
  episode_id     BIGINT       NULL,
  job_id         BIGINT       NULL,
  stage          VARCHAR(32)  NULL,
  kind           VARCHAR(16)  NOT NULL DEFAULT 'image',
  provider       VARCHAR(64)  NULL,
  operation      VARCHAR(64)  NULL,
  shot_ref       VARCHAR(64)  NULL,
  params_json    LONGTEXT     NULL,
  prompt         MEDIUMTEXT   NULL,
  request_json   LONGTEXT     NULL,
  response_json  LONGTEXT     NULL,
  external_job_id VARCHAR(128) NULL,
  output_path    TEXT         NULL,
  status         VARCHAR(16)  NOT NULL DEFAULT 'running',
  error          TEXT         NULL,
  duration_ms    INT          NULL,
  created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  finished_at    DATETIME     NULL,
  PRIMARY KEY (id),
  KEY idx_call_project (project_id, created_at),
  KEY idx_call_episode (episode_id, created_at),
  KEY idx_call_kind (kind, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
