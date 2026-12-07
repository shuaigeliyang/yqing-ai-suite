package com.yqing.assistant.tool;

import com.fasterxml.jackson.databind.JsonNode;
import com.yqing.assistant.Jsons;
import com.yqing.assistant.Tool;
import com.yqing.assistant.ToolContext;
import com.yqing.assistant.ToolResult;
import com.yqing.client.PlatformApi;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;

/** 平台大屏总览（只读）：待审核 / 转人工 / 抽检 / 误报 / 引擎状态 / 近 7 日分布与趋势。 */
@Component
@RequiredArgsConstructor
public class PlatformOverviewTool implements Tool {

    private final PlatformApi platform;

    @Override
    public String name() {
        return "platform_overview";
    }

    @Override
    public String description() {
        return "业务平台实时总览：待审核、转人工积压、抽检待办、误报累计、引擎在线状态、近 7 日动机分布与检测量趋势";
    }

    @Override
    public ToolResult execute(Map<String, Object> args, ToolContext ctx) {
        JsonNode ov = platform.data("/api/stats/overview");
        boolean engineUp = ov.path("engineUp").asBoolean(false);
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("pending", ov.path("pending").asInt(0));
        data.put("manual", ov.path("manual").asInt(0));
        data.put("spotCheck", ov.path("spotCheck").asInt(0));
        data.put("misjudge", ov.path("misjudge").asInt(0));
        data.put("engineUp", engineUp);
        data.put("labelDist", Jsons.toMap(ov.path("labelDist")));
        data.put("riskDist", Jsons.toMap(ov.path("riskDist")));
        data.put("trendDates", Jsons.toStrings(ov.path("trendDates")));
        data.put("trendCounts", ov.path("trendCounts").toString());
        String summary = "平台实时概况：待审核 " + data.get("pending") + "（其中抽检 " + data.get("spotCheck")
                + "），转人工积压 " + data.get("manual") + "，误报累计 " + data.get("misjudge")
                + "，检测引擎" + (engineUp ? "在线" : "离线（内容转人工）") + "。近 7 日动机分布："
                + data.get("labelDist") + "；待办风险等级分布：" + data.get("riskDist")
                + "；近 7 日检测量（日期→数量）：" + data.get("trendDates") + " → " + data.get("trendCounts") + "。";
        return ToolResult.card("stats", "平台实时总览", data, summary);
    }
}
