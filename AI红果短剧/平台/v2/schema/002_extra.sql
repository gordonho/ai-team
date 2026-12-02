-- 短剧制作平台 v2 · 增量 schema（002）
--
-- 与 001 的分工
-- --------------
--   001_init.sql      六张基础表，建库骨架
--   002_extra.sql     后续补的字段与一张新表
--
-- initdb.d 按文件名顺序执行。**不要改 001** —— 回滚只需删掉 002。
--
-- 本次增补（依据「不新增表，改为扩展字段」的结论）：
--   1. episodes 补规格字段：画幅/帧率/时长是**分集属性**，
--      放 episodes 而不是 projects —— 同一项目不同集可能规格不同。
--   2. jobs 补 external_kind + external_id：跟踪外部引擎 job id
--      （Phosphene / ComfyUI）。**不为此新建 render_jobs 表** ——
--      为两个字段单开一张表，会变成"查一个任务要 join 三张表"。
--   3. 新增 assets：静帧/音频/视频素材索引（二进制在磁盘，只存路径+md5）。
--   4. **不加 api_token** —— 本地单机，用 role 区分身份即可；
--      多一个共享密钥文件就多一份要复制到三处的东西。

USE ai_platform;

-- ---------- episodes：补分集规格 ----------
ALTER TABLE episodes
  ADD COLUMN width       INT NULL,
  ADD COLUMN height      INT NULL,
  ADD COLUMN fps         DECIMAL(6,3) NULL,
  ADD COLUMN duration_sec DECIMAL(8,3) NULL;

-- ---------- jobs：补外部引擎 job id 跟踪 ----------
ALTER TABLE jobs
  ADD COLUMN external_kind ENUM('none','phosphene','comfy') NOT NULL DEFAULT 'none',
  ADD COLUMN external_id   VARCHAR(64) NULL,
  ADD KEY idx_jobs_external (external_kind, external_id);

-- ---------- assets：素材索引 ----------
CREATE TABLE IF NOT EXISTS assets (
  id            BIGINT PRIMARY KEY AUTO_INCREMENT,
  episode_id    BIGINT NOT NULL,
  kind          ENUM('still','audio','video','other') NOT NULL DEFAULT 'other',
  path          VARCHAR(255) NOT NULL,
  md5           CHAR(32) NOT NULL DEFAULT '',
  bytes         BIGINT NOT NULL DEFAULT 0,
  width         INT NULL,
  height        INT NULL,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_assets_episode (episode_id, kind),
  CONSTRAINT fk_assets_episode FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
