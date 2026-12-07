package com.yqing.service;

/**
 * 社区发帖路由策略（纯函数，便于单测覆盖）。
 *
 * 帖子可见性由工单结论决定：
 *   无风险未建单  → PUBLISHED（AI 初审通过，立即可见）
 *   其余（PENDING / PENDING_MANUAL）→ PENDING_REVIEW（暂存不可见，复核定生死）
 * 不做额外豁免：normal + route=deep 的抽检单同样进暂存队列（抽检 = 人看一眼）。
 */
public final class PostPolicy {

    private PostPolicy() {}

    public static final String PUBLISHED = "PUBLISHED";
    public static final String PENDING_REVIEW = "PENDING_REVIEW";

    public static String postStatus(String ticketStatus) {
        return isCleared(ticketStatus) ? PUBLISHED : PENDING_REVIEW;
    }

    /** 是否「无风险，未建单」——ticketStatus 为空或以「无风险」开头。 */
    public static boolean isCleared(String ticketStatus) {
        return ticketStatus == null || ticketStatus.isBlank() || ticketStatus.startsWith("无风险");
    }

    public static String userHint(String ticketStatus) {
        if (isCleared(ticketStatus)) {
            return "✅ 已通过 AI 初审，发布到广场";
        }
        if ("PENDING_MANUAL".equals(ticketStatus)) {
            return "⏳ AI 无法判定，已转人工审核，通过后可见";
        }
        return "⏳ AI 初审发现风险特征，已提交人工复核，通过后可见";
    }
}
