package com.yqing.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 社区帖子（清源社区）。
 *
 * 发布管线状态机（发帖即审）：
 *   PENDING_REVIEW 审核中（暂存不可见）→ CONFIRMED 风险 → REJECTED 驳回
 *                                      → FALSE_ALARM → PUBLISHED 放行
 *   PUBLISHED       AI 判 normal 直接发布（立即可见）
 */
@Data
@TableName("community_post")
public class CommunityPost {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String author;
    private String title;
    private String content;
    /** PUBLISHED / PENDING_REVIEW / REJECTED */
    private String status;
    private String rejectReason;
    /** 关联 content_item（引擎判定快照） */
    private Long contentId;
    private LocalDateTime publishedAt;
    private LocalDateTime createdAt;
}
