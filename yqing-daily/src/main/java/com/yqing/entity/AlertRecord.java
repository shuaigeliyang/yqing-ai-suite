package com.yqing.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("alert_record")
public class AlertRecord {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long reportId;
    private String ruleCode;
    /** CRITICAL / WARN / INFO */
    private String level;
    private String message;
    private Integer statValue;
    private Integer threshold;
    /** OPEN / SENT / CLOSED */
    private String status;
    private LocalDateTime createdAt;
}
