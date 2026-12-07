package com.yqing.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

@Data
@TableName("content_item")
public class ContentItem {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String text;
    private String source;
    private String engineLabel;
    private String engineLabelZh;
    private BigDecimal engineConfidence;
    private String engineRoute;
    private String engineReason;
    private String deepLabel;
    private String deepSummary;
    private Integer misjudgeFlag;
    /** SaaS 租户编码（source=saas:<code> 解析；平台自有内容为 null） */
    private String tenantCode;
    private LocalDateTime createdAt;
}
