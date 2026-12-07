-- 舆情日报/预警服务（yqing-daily）建库脚本
CREATE DATABASE IF NOT EXISTS yqing_daily DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
USE yqing_daily;

-- 日报表（按天一份，重复触发生成 = 幂等覆盖）
CREATE TABLE IF NOT EXISTS daily_report (
    id             BIGINT AUTO_INCREMENT PRIMARY KEY,
    report_date    DATE NOT NULL UNIQUE COMMENT '报告日期',
    period_start   DATETIME NOT NULL COMMENT '统计窗口起',
    period_end     DATETIME NOT NULL COMMENT '统计窗口止',
    total_new      INT DEFAULT 0 COMMENT '窗口内新增工单数',
    high_count     INT DEFAULT 0,
    mid_count      INT DEFAULT 0,
    low_count      INT DEFAULT 0,
    manual_backlog INT DEFAULT 0 COMMENT '转人工积压',
    engine_up      TINYINT DEFAULT NULL COMMENT '引擎健康',
    platform_up    TINYINT DEFAULT NULL COMMENT '平台可达',
    misjudge_total INT DEFAULT 0 COMMENT '累计误报标记数',
    alert_count    INT DEFAULT 0,
    gen_mode       VARCHAR(20) COMMENT 'AI / RULE_FALLBACK',
    summary_md     MEDIUMTEXT COMMENT '日报 Markdown 全文',
    created_at     DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='舆情日报';

-- 预警记录表
CREATE TABLE IF NOT EXISTS alert_record (
    id         BIGINT AUTO_INCREMENT PRIMARY KEY,
    report_id  BIGINT COMMENT '所属日报',
    rule_code  VARCHAR(40) NOT NULL COMMENT 'PLATFORM_DOWN/ENGINE_DOWN/HIGH_SPIKE/MANUAL_BACKLOG/MISJUDGE_BURST',
    level      VARCHAR(10) NOT NULL COMMENT 'CRITICAL/WARN/INFO',
    message    VARCHAR(500) NOT NULL,
    stat_value INT COMMENT '当前值',
    threshold  INT COMMENT '阈值',
    status     VARCHAR(10) DEFAULT 'OPEN' COMMENT 'OPEN/SENT/CLOSED',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_report (report_id),
    INDEX idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='预警记录';

-- AI 工作流助手操作审计（2026-11-25：策略顾问「应用」类写操作留痕）
CREATE TABLE IF NOT EXISTS assistant_action_log (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id  VARCHAR(64) COMMENT '会话 id',
    action      VARCHAR(40) NOT NULL COMMENT 'set_alert_threshold / set_engine_thresholds / set_engine_gate / add_feedback_case / rerun_regression / sync_feedback',
    params_json VARCHAR(1000) COMMENT '应用时的参数',
    ok          TINYINT NOT NULL DEFAULT 1 COMMENT '1 成功 0 失败',
    detail      VARCHAR(500) COMMENT '执行结果摘要',
    operator    VARCHAR(64),
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI 小助手操作审计';
