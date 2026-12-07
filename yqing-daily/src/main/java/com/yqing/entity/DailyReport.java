package com.yqing.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;

@Data
@TableName("daily_report")
public class DailyReport {
    @TableId(type = IdType.AUTO)
    private Long id;
    private LocalDate reportDate;
    private LocalDateTime periodStart;
    private LocalDateTime periodEnd;
    private Integer totalNew;
    private Integer highCount;
    private Integer midCount;
    private Integer lowCount;
    private Integer manualBacklog;
    private Boolean engineUp;
    private Boolean platformUp;
    private Integer misjudgeTotal;
    private Integer alertCount;
    /** AI / RULE_FALLBACK */
    private String genMode;
    private String summaryMd;
    private LocalDateTime createdAt;
}
