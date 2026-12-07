package com.yqing.assistant.tool;

import com.yqing.assistant.Tool;
import com.yqing.assistant.ToolContext;
import com.yqing.assistant.ToolResult;
import com.yqing.service.ReportService;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.Map;

/** 生成今日日报（写 · 异步）：与定时任务、页面按钮共用 ReportService.generate()，按天幂等覆盖。 */
@Component
@RequiredArgsConstructor
public class GenerateReportTool implements Tool {

    private final ReportService reportService;

    @Override
    public String name() {
        return "generate_daily_report";
    }

    @Override
    public String description() {
        return "立即生成今日日报（拉平台快照→24h 聚合→预警规则→AI 撰写，失败规则模板兜底；同日重跑幂等覆盖）";
    }

    @Override
    public boolean write() {
        return true;
    }

    @Override
    public boolean longRunning() {
        return true;
    }

    @Override
    public ToolResult execute(Map<String, Object> args, ToolContext ctx) {
        ctx.progress(0, 1, "拉取平台快照与预警评估");
        Map<String, Object> r = reportService.generate();
        ctx.progress(1, 1, "日报已落库");
        @SuppressWarnings("unchecked")
        var alerts = (java.util.List<Map<String, String>>) r.getOrDefault("alerts", java.util.List.of());
        StringBuilder sb = new StringBuilder("今日日报已生成：日期 ").append(r.get("reportDate")).append("，生成方式 ")
                .append(r.get("genMode")).append("，新增工单 ").append(r.get("totalNew")).append("（HIGH ")
                .append(r.get("highCount")).append("），告警 ").append(r.get("alertCount")).append(" 条");
        for (Map<String, String> a : alerts) {
            sb.append("\n- [").append(a.get("level")).append("] ").append(a.get("rule")).append("：").append(a.get("message"));
        }
        sb.append("。文件：").append(r.get("file"));
        Map<String, Object> data = new java.util.LinkedHashMap<>(r);
        return ToolResult.card("report-generated", "今日日报已生成", data, sb.toString());
    }
}
