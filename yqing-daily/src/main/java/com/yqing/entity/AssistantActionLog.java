package com.yqing.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/** 小助手操作审计：每一次「应用策略」类写操作都留痕（谁、何时、做了什么、结果如何）。 */
@Data
@TableName("assistant_action_log")
public class AssistantActionLog {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String sessionId;
    /** set_alert_threshold / set_engine_thresholds / set_engine_gate / add_feedback_case / rerun_regression / sync_feedback */
    private String action;
    private String paramsJson;
    private Integer ok;
    private String detail;
    private String operator;
    private LocalDateTime createdAt;
}
