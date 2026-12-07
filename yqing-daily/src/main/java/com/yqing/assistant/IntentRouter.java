package com.yqing.assistant;

import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * 规则意图路由（模型不可用时的兜底）：关键词 → 快捷动作。
 * 不追求覆盖面——只保证最高频的工作流（待审核 / 报表 / 送检 / 策略 / 健康 / 门禁 / 日报）永远有产出。
 */
@Component
@RequiredArgsConstructor
public class IntentRouter {

    private final QuickActions quick;

    public Map<String, Object> route(String message, String operator) {
        String q = message == null ? "" : message.toLowerCase(Locale.ROOT);
        if (containsAny(q, "送检", "批量检测", "检测一下", "帮我检测", "上传检测")) {
            return quick.batch(lines(message), null, operator);
        }
        if (containsAny(q, "策略", "更准", "准确率", "准确", "优化", "提升", "误判", "误报")) {
            return quick.strategy();
        }
        // 导出/下载优先于「工单」："导出待审核工单" 是导出意图，不是查询意图
        if (containsAny(q, "导出", "下载", "报表", "csv")) {
            return quick.export(kindOf(q), daysOf(q));
        }
        if (containsAny(q, "待审核", "待复核", "待办", "积压", "工单", "pending")) {
            return quick.pending();
        }
        if (containsAny(q, "门禁", "回归", "评测", "gate")) {
            return containsAny(q, "跑", "来一轮", "执行", "run") ? quick.runRegression("feedback", "rag", 15, operator)
                    : quick.regressionStatus();
        }
        if (containsAny(q, "健康", "在线", "状态", "引擎", "服务", "探活")) {
            return quick.health();
        }
        if (containsAny(q, "阈值", "预警规则")) {
            return quick.thresholds();
        }
        if (containsAny(q, "日报", "报告", "汇报")) {
            return containsAny(q, "生成", "出一份", "立即") ? quick.runReport(operator) : quick.latestReport();
        }
        if (containsAny(q, "总览", "概况", "大盘", "平台", "数据")) {
            return quick.overview();
        }
        return quick.fallback(message);
    }

    static boolean containsAny(String q, String... keys) {
        for (String k : keys) {
            if (q.contains(k)) {
                return true;
            }
        }
        return false;
    }

    static List<String> lines(String message) {
        return message == null ? List.of() : message.lines().map(String::trim).filter(s -> s.length() >= 4).toList();
    }

    static String kindOf(String q) {
        if (q.contains("复核")) return "reviews";
        if (q.contains("日报")) return "daily";
        if (q.contains("门禁") || q.contains("评测")) return "regress";
        if (q.contains("用量") || q.contains("租户")) return "usage";
        return "tickets";
    }

    static int daysOf(String q) {
        java.util.regex.Matcher m = java.util.regex.Pattern.compile("(\\d{1,4})\\s*天").matcher(q);
        if (m.find()) {
            try {
                return Math.max(1, Math.min(3650, Integer.parseInt(m.group(1))));
            } catch (NumberFormatException ignored) {
                // fallthrough
            }
        }
        return 30;
    }
}
