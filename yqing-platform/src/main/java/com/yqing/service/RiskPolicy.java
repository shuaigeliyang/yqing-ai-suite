package com.yqing.service;

import java.util.Map;

/**
 * 风险判定策略（纯函数，便于单测覆盖）。
 *
 * 业务规则：引擎输出「发言动机」，平台按业务翻译成「风险等级 + 是否建单 + 工单状态」。
 *   normal        → 不建单（route=deep 时建 LOW 抽检单：漏判管理，不放行只分流）
 *   hotblood      → LOW
 *   instigator    → MID
 *   baiter/shill/falseflag → HIGH
 *   unclear / 引擎不可用 → PENDING_MANUAL（宁可人工，不漏风险）
 */
public final class RiskPolicy {

    private RiskPolicy() {}

    public static final Map<String, String> LEVEL_MAP = Map.of(
            "hotblood", "LOW", "instigator", "MID",
            "baiter", "HIGH", "shill", "HIGH", "falseflag", "HIGH");

    public static final Map<String, String> LABEL_ZH = Map.of(
            "normal", "正常表达", "hotblood", "热血表态", "instigator", "拱火带节奏",
            "baiter", "钓鱼提问", "shill", "水军刷评", "falseflag", "反串黑",
            "unclear", "存疑待核");

    /**
     * @param createTicket 是否建单
     * @param level        风险等级（HIGH/MID/LOW），不建单时为 null
     * @param status       工单状态（PENDING/PENDING_MANUAL），不建单时为 null
     * @param spotCheck    是否为抽检单（normal + route=deep）
     */
    public record Decision(boolean createTicket, String level, String status, boolean spotCheck) {
        public static final Decision NONE = new Decision(false, null, null, false);
    }

    public static Decision decide(String label, String route, boolean engineOk) {
        if (!engineOk) {
            return new Decision(true, "MID", "PENDING_MANUAL", false);
        }
        if (label == null || label.isBlank()) {
            return new Decision(true, "MID", "PENDING_MANUAL", false);
        }
        if ("normal".equals(label)) {
            return isSpotCheck(label, route)
                    ? new Decision(true, "LOW", "PENDING", true)
                    : Decision.NONE;
        }
        if ("unclear".equals(label)) {
            return new Decision(true, "MID", "PENDING_MANUAL", false);
        }
        String level = LEVEL_MAP.get(label);
        if (level == null) {                       // 模型吐野标签：当存疑处理
            return new Decision(true, "MID", "PENDING_MANUAL", false);
        }
        return new Decision(true, level, "PENDING", false);
    }

    /** 抽检判定：引擎说正常、但路由仍建议深查 → 不放行只分流。 */
    public static boolean isSpotCheck(String label, String route) {
        return "normal".equals(label) && "deep".equals(route);
    }

    public static String levelOf(String label) {
        return label == null ? null : LEVEL_MAP.get(label);
    }

    public static String labelZh(String label) {
        if (label == null || label.isBlank()) {   // 引擎不可用时 engineLabel 为 null：Map.of 不收 null 键，先挡住
            return "转人工";
        }
        return LABEL_ZH.getOrDefault(label, label);
    }
}
