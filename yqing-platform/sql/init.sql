-- 舆情业务管理平台 · 建库建表脚本
CREATE DATABASE IF NOT EXISTS yqing DEFAULT CHARSET utf8mb4 COLLATE utf8mb4_general_ci;
USE yqing;

-- 待审内容（引擎检测结果随内容落库）
CREATE TABLE IF NOT EXISTS content_item (
    id            BIGINT AUTO_INCREMENT PRIMARY KEY,
    text          VARCHAR(2000) NOT NULL COMMENT '原文',
    source        VARCHAR(64)   DEFAULT 'web' COMMENT '来源渠道',
    engine_label  VARCHAR(32)   NULL COMMENT '初筛动机标签(英文)',
    engine_label_zh VARCHAR(32) NULL COMMENT '初筛动机标签(中文)',
    engine_confidence DECIMAL(5,2) NULL COMMENT '初筛置信度',
    engine_route  VARCHAR(32)   NULL COMMENT '引擎路由(是否建议深查)',
    engine_reason VARCHAR(512)  NULL COMMENT '引擎理由',
    deep_label    VARCHAR(32)   NULL COMMENT '深查事实结论',
    deep_summary  TEXT          NULL COMMENT '深查摘要',
    misjudge_flag TINYINT DEFAULT 0 COMMENT '误报标记(1=复核判误报,回流语料)',
    tenant_code  VARCHAR(32)  NULL COMMENT 'SaaS 租户编码(source=saas:<code> 解析;平台自有内容为空)',
    created_at    DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_created (created_at),
    INDEX idx_label (engine_label),
    INDEX idx_misjudge (misjudge_flag),
    INDEX idx_tenant (tenant_code)
) COMMENT '舆情内容表';

-- 风险工单（检测结果按业务规则生成，人工复核流转）
CREATE TABLE IF NOT EXISTS risk_ticket (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    ticket_no   VARCHAR(32) NOT NULL UNIQUE COMMENT '工单号',
    content_id  BIGINT NOT NULL,
    risk_level  VARCHAR(16) NOT NULL COMMENT 'HIGH/MID/LOW',
    status      VARCHAR(24) NOT NULL DEFAULT 'PENDING'
                COMMENT 'PENDING待审/PENDING_MANUAL引擎降级转人工/CONFIRMED确认风险/FALSE_ALARM误报',
    spot_check  TINYINT NOT NULL DEFAULT 0 COMMENT '1=抽检单(normal+route=deep)',
    reviewer    VARCHAR(64) NULL,
    reviewed_at DATETIME NULL,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_status (status),
    INDEX idx_level (risk_level)
) COMMENT '风险工单表';

-- 复核记录（审计留痕）
CREATE TABLE IF NOT EXISTS review_log (
    id         BIGINT AUTO_INCREMENT PRIMARY KEY,
    ticket_id  BIGINT NOT NULL,
    reviewer   VARCHAR(64) NOT NULL,
    action     VARCHAR(16) NOT NULL COMMENT 'CONFIRM/FALSE_ALARM',
    comment    VARCHAR(512) DEFAULT '',
    true_label VARCHAR(32)  NULL COMMENT '复核员给的真实标签(回流评测集金标;空=按规则推导)',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_ticket (ticket_id)
) COMMENT '复核记录表';

-- 平台用户（ADMIN 管理员 / AUDITOR 审核员）
CREATE TABLE IF NOT EXISTS sys_user (
    id       BIGINT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(64) NOT NULL UNIQUE,
    password VARCHAR(128) NOT NULL COMMENT 'SHA-256',
    role     VARCHAR(16) NOT NULL DEFAULT 'AUDITOR',
    enabled  TINYINT NOT NULL DEFAULT 1 COMMENT '1=启用 0=禁用',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
) COMMENT '平台用户';

INSERT IGNORE INTO sys_user (username, password, role, enabled) VALUES
('admin',   '240be518fabd2724ddb6f04eeb1da5967448d7e831c08c8fa822809f74c720a9', 'ADMIN',   1),
('auditor', '0b26f7caa1c2e5e3f11adfd22f47403ed214a1d4451117a18ea726b451a3aa61', 'AUDITOR', 1);

-- 旧库升级（幂等：先查 information_schema 再决定是否 ALTER；MySQL 8 不支持 ADD COLUMN IF NOT EXISTS）
SET @has_enabled := (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = 'yqing' AND TABLE_NAME = 'sys_user' AND COLUMN_NAME = 'enabled');
SET @ddl_enabled := IF(@has_enabled = 0,
    'ALTER TABLE sys_user ADD COLUMN enabled TINYINT NOT NULL DEFAULT 1 COMMENT ''1=启用 0=禁用''',
    'SELECT 1');
PREPARE ps_enabled FROM @ddl_enabled; EXECUTE ps_enabled; DEALLOCATE PREPARE ps_enabled;

SET @has_spot := (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = 'yqing' AND TABLE_NAME = 'risk_ticket' AND COLUMN_NAME = 'spot_check');
SET @ddl_spot := IF(@has_spot = 0,
    'ALTER TABLE risk_ticket ADD COLUMN spot_check TINYINT NOT NULL DEFAULT 0 COMMENT ''1=抽检单(normal+route=deep)''',
    'SELECT 1');
PREPARE ps_spot FROM @ddl_spot; EXECUTE ps_spot; DEALLOCATE PREPARE ps_spot;

-- 数据飞轮：复核记录增加真实标签（回流回归评测集的金标）
SET @has_tl := (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = 'yqing' AND TABLE_NAME = 'review_log' AND COLUMN_NAME = 'true_label');
SET @ddl_tl := IF(@has_tl = 0,
    'ALTER TABLE review_log ADD COLUMN true_label VARCHAR(32) NULL COMMENT ''复核员给的真实标签(回流评测集金标;空=按规则推导)''',
    'SELECT 1');
PREPARE ps_tl FROM @ddl_tl; EXECUTE ps_tl; DEALLOCATE PREPARE ps_tl;

-- SaaS 租户隔离（第二期）：内容与工单携带租户编码，工作台可按租户过滤
SET @has_tc1 := (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = 'yqing' AND TABLE_NAME = 'content_item' AND COLUMN_NAME = 'tenant_code');
SET @ddl_tc1 := IF(@has_tc1 = 0,
    'ALTER TABLE content_item ADD COLUMN tenant_code VARCHAR(32) NULL COMMENT ''SaaS 租户编码(source=saas:<code> 解析;平台自有内容为空)'', ADD INDEX idx_tenant (tenant_code)',
    'SELECT 1');
PREPARE ps_tc1 FROM @ddl_tc1; EXECUTE ps_tc1; DEALLOCATE PREPARE ps_tc1;
SET @has_tc2 := (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = 'yqing' AND TABLE_NAME = 'risk_ticket' AND COLUMN_NAME = 'tenant_code');
SET @ddl_tc2 := IF(@has_tc2 = 0,
    'ALTER TABLE risk_ticket ADD COLUMN tenant_code VARCHAR(32) NULL COMMENT ''SaaS 租户编码(从内容来源解析)'', ADD INDEX idx_tenant (tenant_code)',
    'SELECT 1');
PREPARE ps_tc2 FROM @ddl_tc2; EXECUTE ps_tc2; DEALLOCATE PREPARE ps_tc2;

-- 社区帖子（清源社区 · 发帖即审管线）
CREATE TABLE IF NOT EXISTS community_post (
    id            BIGINT AUTO_INCREMENT PRIMARY KEY,
    author        VARCHAR(64) NOT NULL,
    title         VARCHAR(100) NOT NULL,
    content       VARCHAR(2000) NOT NULL,
    status        VARCHAR(24) NOT NULL DEFAULT 'PENDING_REVIEW'
                  COMMENT 'PUBLISHED已发布/PENDING_REVIEW审核中暂存不可见/REJECTED驳回',
    reject_reason VARCHAR(200) NULL,
    content_id    BIGINT NULL COMMENT '关联content_item(引擎判定)',
    published_at  DATETIME NULL,
    created_at    DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_status (status),
    INDEX idx_author (author)
) COMMENT '社区帖子';
