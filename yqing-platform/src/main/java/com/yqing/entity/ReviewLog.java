package com.yqing.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("review_log")
public class ReviewLog {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long ticketId;
    private String reviewer;
    /** CONFIRM / FALSE_ALARM */
    private String action;
    private String comment;
    /** 复核员给的真实标签（可空）：回流回归评测集的金标，缺省按 action/引擎标签推导 */
    private String trueLabel;
    private LocalDateTime createdAt;
}
