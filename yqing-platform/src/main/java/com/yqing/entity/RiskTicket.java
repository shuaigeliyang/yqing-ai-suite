package com.yqing.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("risk_ticket")
public class RiskTicket {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String ticketNo;
    private Long contentId;
    /** HIGH / MID / LOW */
    private String riskLevel;
    /** PENDING / PENDING_MANUAL / CONFIRMED / FALSE_ALARM */
    private String status;
    /** 1=抽检单（引擎判 normal 但 route=deep：不放行只分流） */
    private Integer spotCheck;
    /** SaaS 租户编码（从内容来源解析，工作台按租户过滤用） */
    private String tenantCode;
    private String reviewer;
    private LocalDateTime reviewedAt;
    private LocalDateTime createdAt;
}
