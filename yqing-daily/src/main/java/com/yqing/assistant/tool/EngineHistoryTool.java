package com.yqing.assistant.tool;

import com.fasterxml.jackson.databind.JsonNode;
import com.yqing.assistant.Jsons;
import com.yqing.assistant.Tool;
import com.yqing.assistant.ToolContext;
import com.yqing.assistant.ToolResult;
import com.yqing.client.EngineApi;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** 引擎检测历史（只读）：最近做过哪些初筛/深查、判定与置信。 */
@Component
@RequiredArgsConstructor
public class EngineHistoryTool implements Tool {

    private final EngineApi engine;

    @Override
    public String name() {
        return "recent_screenings";
    }

    @Override
    public String description() {
        return "检测引擎最近的历史记录（初筛/深查的文本、判定、置信、是否预警、调用方）";
    }

    @Override
    public Map<String, String> params() {
        Map<String, String> p = new LinkedHashMap<>();
        p.put("limit", "int：条数 1~50（可省，默认 10）");
        p.put("kind", "string：screen / deep（可省，全部）");
        return p;
    }

    @Override
    public ToolResult execute(Map<String, Object> args, ToolContext ctx) {
        int limit = num(args, "limit", 10, 1, 50);
        String kind = str(args, "kind", "");
        JsonNode h = engine.history(limit);
        List<Map<String, Object>> rows = new ArrayList<>();
        StringBuilder sb = new StringBuilder("引擎最近 ").append(h.path("total").asInt(0)).append(" 条记录，本页：");
        for (JsonNode r : h.path("rows")) {
            if (!kind.isBlank() && !kind.equals(r.path("kind").asText())) {
                continue;
            }
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("kind", r.path("kind").asText());
            m.put("text", r.path("text").asText(""));
            m.put("label", r.path("label").asText(""));
            m.put("confidence", r.path("confidence").asText(""));
            m.put("warn", r.path("warn").asBoolean(false));
            m.put("caller", r.path("caller").asText(""));
            m.put("createdAt", r.path("ts").asText(""));
            rows.add(m);
            sb.append("\n- [").append(m.get("kind")).append("] ").append(m.get("label")).append("（置信 ")
              .append(m.get("confidence")).append(m.get("warn").equals(true) ? "，预警" : "").append("，")
              .append(m.get("caller")).append("）：").append(Jsons.abbreviate(String.valueOf(m.get("text")), 50));
        }
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("rows", rows);
        return ToolResult.card("history", "引擎检测历史", data, sb.toString());
    }
}
