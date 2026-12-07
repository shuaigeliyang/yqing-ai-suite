package com.yqing.assistant.tool;

import com.fasterxml.jackson.databind.JsonNode;
import com.yqing.assistant.AssistantProperties;
import com.yqing.assistant.Jsons;
import com.yqing.assistant.Tool;
import com.yqing.assistant.ToolContext;
import com.yqing.assistant.ToolResult;
import com.yqing.assistant.UploadStore;
import com.yqing.client.PlatformApi;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * 批量送检（写 · 异步）：把一批文本经平台 /api/content/submit 逐条送入「引擎初筛 → 建单」主链路。
 *
 * 为什么绕平台而不直打引擎：建单、租户归属、降级转人工、审计留痕都在平台那条链路上——
 * 小助手是「替人点上报按钮」，不是另起一条检测旁路。单轮上限 batchMax（默认 50），逐条回报进度。
 */
@Component
@RequiredArgsConstructor
public class BatchScreenTool implements Tool {

    private final PlatformApi platform;
    private final UploadStore uploads;
    private final AssistantProperties props;

    @Override
    public String name() {
        return "batch_screen";
    }

    @Override
    public String description() {
        return "把一批文本上传到业务平台做检测并自动建单（走正式上报链路：引擎初筛→按动机建单/转人工），逐条返回动机、置信、风险等级、工单号与汇总";
    }

    @Override
    public Map<String, String> params() {
        Map<String, String> p = new LinkedHashMap<>();
        p.put("texts", "array<string>：待检文本列表（与 text / fileId 三选一）");
        p.put("text", "string：多行文本，每行一条（与 texts / fileId 三选一）");
        p.put("fileId", "string：面板上传文件返回的 fileId（与 texts / text 三选一）");
        p.put("source", "string：内容来源标注（可省，默认 assistant）");
        return p;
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
        List<String> texts = resolveTexts(args);
        if (texts.isEmpty()) {
            return ToolResult.fail("没有可检测的文本（texts / text / fileId 至少给一个；每条 4~2000 字）");
        }
        int max = props.batchMax();
        if (texts.size() > max) {
            texts = texts.subList(0, max);
        }
        String source = str(args, "source", "assistant");
        List<Map<String, Object>> rows = new ArrayList<>();
        Map<String, Integer> byLevel = new TreeMap<>();
        Map<String, Integer> byStatus = new TreeMap<>();
        int created = 0;
        int failed = 0;
        for (int i = 0; i < texts.size(); i++) {
            String t = texts.get(i);
            ctx.progress(i, texts.size(), "检测中 " + (i + 1) + "/" + texts.size());
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("idx", i + 1);
            row.put("text", t.length() > 60 ? t.substring(0, 60) + "…" : t);
            try {
                JsonNode d = platform.post("/api/content/submit", Map.of("text", t, "source", source)).path("data");
                String level = d.path("riskLevel").asText("-");
                String st = d.path("ticketStatus").asText("");
                row.put("label", d.path("engineLabel").asText(""));
                row.put("confidence", d.path("confidence").asText(""));
                row.put("level", level);
                row.put("ticketNo", d.path("ticketNo").asText(""));
                row.put("ticketStatus", st);
                row.put("spotCheck", d.path("spotCheck").asBoolean(false));
                byLevel.merge(level, 1, Integer::sum);
                byStatus.merge(st, 1, Integer::sum);
                if (!"-".equals(d.path("ticketNo").asText("-"))) {
                    created++;
                }
            } catch (IllegalStateException e) {
                failed++;
                row.put("error", e.getMessage());
            }
            rows.add(row);
        }
        ctx.progress(texts.size(), texts.size(), "完成");
        StringBuilder sb = new StringBuilder("批量送检完成：共 ").append(texts.size()).append(" 条，建单 ").append(created)
                .append(" 条，失败 ").append(failed).append(" 条。按风险等级：").append(byLevel)
                .append("；按工单状态：").append(byStatus).append("。明细：");
        for (Map<String, Object> r : rows) {
            sb.append("\n- #").append(r.get("idx")).append(" 「").append(r.get("text")).append("」→ ")
              .append(r.containsKey("error") ? "失败：" + r.get("error")
                      : r.get("label") + "（置信 " + r.get("confidence") + "，" + r.get("level") + "，"
                        + r.get("ticketStatus") + "，工单 " + r.get("ticketNo") + "）");
        }
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("total", texts.size());
        data.put("created", created);
        data.put("failed", failed);
        data.put("byLevel", byLevel);
        data.put("byStatus", byStatus);
        data.put("rows", rows);
        return ToolResult.card("screen", "批量送检结果", data, sb.toString());
    }

    List<String> resolveTexts(Map<String, Object> args) {
        List<String> out = new ArrayList<>();
        Object raw = args == null ? null : args.get("texts");
        if (raw instanceof List<?> l) {
            l.forEach(x -> add(out, String.valueOf(x)));
        } else if (raw instanceof String s && !s.isBlank()) {
            Arrays.stream(s.split("[\\n;；]")).forEach(x -> add(out, x));
        }
        add(out, str(args, "text", ""));
        String fileId = str(args, "fileId", "");
        if (out.isEmpty() && !fileId.isBlank()) {
            UploadStore.Upload u = uploads.get(fileId);
            if (u == null) {
                throw new IllegalArgumentException("上传文件不存在或已过期（30 分钟）：" + fileId);
            }
            u.texts().forEach(t -> add(out, t));
        }
        return out;
    }

    private static void add(List<String> out, String s) {
        String t = s == null ? "" : s.trim();
        if (t.length() >= 4 && t.length() <= 2000 && !out.contains(t)) {
            out.add(t);
        }
    }
}
