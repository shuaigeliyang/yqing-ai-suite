package com.yqing.assistant.tool;

import com.fasterxml.jackson.databind.JsonNode;
import com.yqing.assistant.Jsons;
import com.yqing.assistant.Tool;
import com.yqing.assistant.ToolContext;
import com.yqing.assistant.ToolResult;
import com.yqing.client.PlatformApi;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 待审核工单查询（只读）：分级计数 + 最老等待时长 + 最近 N 条（含内容摘要与引擎判定）。
 * 数据源是平台新增的 /api/tickets/pending-summary（一次请求把「有多少、等多久、是哪些」答完）。
 */
@Component
@RequiredArgsConstructor
public class PendingTicketsTool implements Tool {

    private final PlatformApi platform;

    @Override
    public String name() {
        return "list_pending_tickets";
    }

    @Override
    public String description() {
        return "查询待审核工单：按状态/风险等级过滤，返回分级计数、最老工单已等待小时数、最近若干条（含内容摘要与引擎判定）";
    }

    @Override
    public Map<String, String> params() {
        Map<String, String> p = new LinkedHashMap<>();
        p.put("status", "string：PENDING / PENDING_MANUAL / ALL（可省，默认 ALL）");
        p.put("level", "string：HIGH / MID / LOW（可省）");
        p.put("limit", "int：返回条数 1~50（可省，默认 10）");
        return p;
    }

    @Override
    public ToolResult execute(Map<String, Object> args, ToolContext ctx) {
        String status = str(args, "status", "ALL").toUpperCase();
        String level = str(args, "level", "").toUpperCase();
        int limit = num(args, "limit", 10, 1, 50);
        JsonNode s = platform.data("/api/tickets/pending-summary?limit=" + Math.max(limit, 20));
        List<Map<String, Object>> items = new ArrayList<>();
        for (JsonNode it : s.path("items")) {
            String st = it.path("status").asText("");
            String lv = it.path("riskLevel").asText("");
            if (!status.equals("ALL") && !status.equals(st)) {
                continue;
            }
            if (!level.isBlank() && !level.equals(lv)) {
                continue;
            }
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("ticketNo", it.path("ticketNo").asText());
            m.put("riskLevel", lv);
            m.put("status", st);
            m.put("spotCheck", it.path("spotCheck").asBoolean(false));
            m.put("label", it.path("engineLabelZh").asText(""));
            m.put("confidence", it.path("confidence").asText(""));
            m.put("text", it.path("text").asText(""));
            m.put("ageHours", it.path("ageHours").asDouble(0));
            items.add(m);
            if (items.size() >= limit) {
                break;
            }
        }
        StringBuilder sb = new StringBuilder("待审核工单共 ").append(s.path("total").asInt(0)).append(" 条：待复核 ")
                .append(s.path("pending").asInt(0)).append("，转人工 ").append(s.path("manual").asInt(0))
                .append("，其中抽检单 ").append(s.path("spotCheck").asInt(0));
        if (s.hasNonNull("oldestHours")) {
            sb.append("，最老一条已等待 ").append(s.path("oldestHours").asDouble(0)).append(" 小时");
        }
        sb.append("。分级明细（状态:等级→数量）").append(s.path("byStatusLevel")).append("。");
        if (items.isEmpty()) {
            sb.append("按当前过滤条件没有匹配的工单。");
        } else {
            sb.append("最近 ").append(items.size()).append(" 条：");
            for (Map<String, Object> m : items) {
                sb.append("\n- ").append(m.get("ticketNo")).append(" [").append(m.get("riskLevel")).append("/")
                  .append(m.get("status")).append(m.get("spotCheck").equals(true) ? "/抽检" : "").append("] 引擎判「")
                  .append(m.get("label")).append("」置信 ").append(m.get("confidence")).append("，等待 ")
                  .append(m.get("ageHours")).append("h：").append(m.get("text"));
            }
        }
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("total", s.path("total").asInt(0));
        data.put("pending", s.path("pending").asInt(0));
        data.put("manual", s.path("manual").asInt(0));
        data.put("spotCheck", s.path("spotCheck").asInt(0));
        data.put("oldestHours", s.hasNonNull("oldestHours") ? s.get("oldestHours").asDouble() : null);
        data.put("items", items);
        return ToolResult.card("tickets", "待审核工单", data, sb.toString());
    }
}
