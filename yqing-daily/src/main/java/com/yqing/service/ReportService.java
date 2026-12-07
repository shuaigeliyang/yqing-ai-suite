package com.yqing.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.yqing.client.GlmClient;
import com.yqing.client.PlatformClient;
import com.yqing.entity.AlertRecord;
import com.yqing.entity.DailyReport;
import com.yqing.mapper.AlertRecordMapper;
import com.yqing.mapper.DailyReportMapper;
import com.yqing.notify.NotifyDispatcher;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 日报生成主流程：
 * 拉平台快照 → 24h 窗口聚合 → 预警规则评估 → GLM 撰写（失败规则模板兜底）→ 落库 + 落盘。
 * 任何一级失败都降级到下一级，日报永远有产出（当天数据缺失就出降级报告）。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class ReportService {

    private static final String SYSTEM_PROMPT = """
            你是清源社区运营团队的资深内容治理分析师。请严格基于给定的统计数据撰写内部治理日报，\
            不得编造数据中没有的信息。输出 Markdown，包含四个小节：\
            ## 总体研判、## 重点风险、## 处置建议、## 明日关注。\
            全文不超过 500 字，语言精炼，面向社区运营管理层。""";

    private final PlatformClient platform;
    private final GlmClient glm;
    private final AlertService alertService;
    private final DailyReportMapper reportMapper;
    private final AlertRecordMapper alertMapper;
    private final NotifyDispatcher notifyDispatcher;
    private final ObjectMapper om;

    @Value("${report.window-hours}")
    private int windowHours;
    @Value("${report.output-dir}")
    private String outputDir;

    public Map<String, Object> generate() {
        LocalDateTime end = LocalDateTime.now();
        LocalDateTime start = end.minusHours(windowHours);

        // 1. 拉上游快照（平台不可达 → snap = null，进降级报告分支）
        PlatformClient.Snapshot snap = null;
        try {
            snap = platform.snapshot(100);
        } catch (Exception e) {
            log.warn("平台快照拉取失败，进入降级报告: {}", e.getMessage());
        }

        // 2. 24h 窗口聚合 + 预警评估
        WindowStats ws = aggregate(snap, start, end);
        List<AlertRecord> alerts = alertService.evaluate(snap, ws.high);

        // 3. GLM 撰写（失败 → 规则模板兜底），告警段落由程序拼装保证准确
        String body;
        String genMode;
        try {
            body = glm.chat(SYSTEM_PROMPT, buildUserPrompt(snap, ws, alerts, start, end));
            genMode = "AI";
        } catch (Exception e) {
            log.warn("GLM 生成失败，使用规则模板兜底: {}", e.getMessage());
            body = ruleTemplate(snap, ws, start, end);
            genMode = "RULE_FALLBACK";
        }
        String md = body + "\n\n---\n\n## 今日告警\n" + alertLines(alerts);

        // 4. 落库（按天幂等覆盖）+ 落盘
        boolean engineUp = snap != null && snap.overview().path("engineUp").asBoolean(false);
        int manual = snap == null ? 0 : snap.overview().path("manual").asInt(0);
        int misjudge = snap == null ? 0 : snap.overview().path("misjudge").asInt(0);
        DailyReport saved = save(end, start, ws, engineUp, snap != null, manual, misjudge, alerts, genMode, md);
        // 告警先落库再推送：推送失败不影响日报，状态留在 FAILED 可重试
        notifyDispatcher.dispatch(alerts);
        Path file = writeToFile(saved.getReportDate(), md);

        Map<String, Object> summary = new LinkedHashMap<>();
        summary.put("reportId", saved.getId());
        summary.put("reportDate", saved.getReportDate().toString());
        summary.put("genMode", genMode);
        summary.put("totalNew", ws.totalNew);
        summary.put("highCount", ws.high);
        summary.put("alertCount", alerts.size());
        summary.put("alerts", alerts.stream().map(a -> Map.of(
                "rule", a.getRuleCode(), "level", a.getLevel(), "message", a.getMessage())).toList());
        summary.put("file", file == null ? null : file.toString());
        return summary;
    }

    // ---------- 窗口聚合 ----------

    private static class WindowStats {
        int totalNew, high, mid, low;
        final List<Map<String, String>> recentHigh = new ArrayList<>();
    }

    private WindowStats aggregate(PlatformClient.Snapshot snap, LocalDateTime start, LocalDateTime end) {
        WindowStats ws = new WindowStats();
        if (snap == null) {
            return ws;
        }
        for (JsonNode t : snap.ticketRecords()) {
            LocalDateTime created = parseTime(t.path("createdAt").asText(null));
            if (created == null || created.isBefore(start) || created.isAfter(end)) {
                continue;
            }
            ws.totalNew++;
            switch (t.path("riskLevel").asText("")) {
                case "HIGH" -> {
                    ws.high++;
                    if (ws.recentHigh.size() < 5) {
                        ws.recentHigh.add(Map.of(
                                "ticketNo", t.path("ticketNo").asText(),
                                "status", t.path("status").asText(),
                                "createdAt", created.toString()));
                    }
                }
                case "MID" -> ws.mid++;
                case "LOW" -> ws.low++;
                default -> { }
            }
        }
        return ws;
    }

    private LocalDateTime parseTime(String s) {
        if (s == null || s.isBlank()) {
            return null;
        }
        try {
            return LocalDateTime.parse(s);
        } catch (Exception e) {
            return null;
        }
    }

    // ---------- Prompt / 兜底模板 ----------

    private String buildUserPrompt(PlatformClient.Snapshot snap, WindowStats ws,
                                   List<AlertRecord> alerts, LocalDateTime start, LocalDateTime end) {
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("period", start + " ~ " + end);
        facts.put("platformUp", snap != null);
        facts.put("engineUp", snap != null && snap.overview().path("engineUp").asBoolean(false));
        facts.put("newTickets", ws.totalNew);
        facts.put("byLevel", Map.of("HIGH", ws.high, "MID", ws.mid, "LOW", ws.low));
        facts.put("recentHigh", ws.recentHigh);
        if (snap != null) {
            JsonNode ov = snap.overview();
            facts.put("manualBacklog", ov.path("manual").asInt(0));
            facts.put("pending", ov.path("pending").asInt(0));
            facts.put("misjudgeTotal", ov.path("misjudge").asInt(0));
            facts.put("labelDist", ov.path("labelDist"));
            facts.put("trendDates", ov.path("trendDates"));
            facts.put("trendCounts", ov.path("trendCounts"));
            facts.put("riskDist", ov.path("riskDist"));
        }
        List<Map<String, String>> alertBrief = alerts.stream().map(a ->
                Map.of("level", a.getLevel(), "rule", a.getRuleCode(), "message", a.getMessage())).toList();
        try {
            return "统计窗口：" + start + " ~ " + end + "\n统计数据："
                    + om.writeValueAsString(facts) + "\n系统告警：" + om.writeValueAsString(alertBrief)
                    + "\n请生成今日舆情日报。";
        } catch (Exception e) {
            throw new IllegalStateException("facts 序列化失败", e);
        }
    }

    private String ruleTemplate(PlatformClient.Snapshot snap, WindowStats ws,
                                LocalDateTime start, LocalDateTime end) {
        StringBuilder sb = new StringBuilder();
        sb.append("# 清源社区 · 内容治理日报 ").append(LocalDate.now()).append("（规则模板兜底版）\n\n");
        sb.append("> AI 生成不可用或平台不可达时的降级产物，数字均来自系统统计。\n\n");
        sb.append("## 总体研判\n");
        if (snap == null) {
            sb.append("- 业务平台不可达，无法统计，请优先检查平台服务。\n");
            return sb.toString();
        }
        sb.append(String.format("- 统计窗口 %s ~ %s：新增工单 %d 条（HIGH %d / MID %d / LOW %d）。%n",
                start.toLocalDate(), end.toLocalDate(), ws.totalNew, ws.high, ws.mid, ws.low));
        JsonNode ov = snap.overview();
        sb.append("- 引擎").append(ov.path("engineUp").asBoolean(false) ? "在线" : "离线（平台已降级转人工）");
        sb.append("，转人工积压 ").append(ov.path("manual").asInt(0))
          .append(" 条，待复核 ").append(ov.path("pending").asInt(0))
          .append(" 条，误报标记累计 ").append(ov.path("misjudge").asInt(0)).append(" 条。\n");
        if (!ws.recentHigh.isEmpty()) {
            sb.append("\n## 近期 HIGH 工单\n");
            for (Map<String, String> t : ws.recentHigh) {
                sb.append("- ").append(t.get("ticketNo")).append("（").append(t.get("status"))
                  .append("）@ ").append(t.get("createdAt")).append("\n");
            }
        }
        return sb.toString();
    }

    private String alertLines(List<AlertRecord> alerts) {
        if (alerts.isEmpty()) {
            return "- 无告警，各项指标正常。";
        }
        StringBuilder sb = new StringBuilder();
        for (AlertRecord a : alerts) {
            sb.append("- `[").append(a.getLevel()).append("]` ").append(a.getRuleCode())
              .append(" — ").append(a.getMessage()).append("\n");
        }
        return sb.toString();
    }

    // ---------- 持久化 ----------

    private DailyReport save(LocalDateTime end, LocalDateTime start, WindowStats ws,
                             boolean engineUp, boolean platformUp, int manualBacklog, int misjudgeTotal,
                             List<AlertRecord> alerts, String genMode, String md) {
        DailyReport r = reportMapper.selectOne(
                new QueryWrapper<DailyReport>().eq("report_date", LocalDate.now()));
        if (r == null) {
            r = new DailyReport();
        }
        r.setReportDate(LocalDate.now());
        r.setPeriodStart(start);
        r.setPeriodEnd(end);
        r.setTotalNew(ws.totalNew);
        r.setHighCount(ws.high);
        r.setMidCount(ws.mid);
        r.setLowCount(ws.low);
        r.setManualBacklog(manualBacklog);
        r.setEngineUp(engineUp);
        r.setPlatformUp(platformUp);
        r.setMisjudgeTotal(misjudgeTotal);
        r.setAlertCount(alerts.size());
        r.setGenMode(genMode);
        r.setSummaryMd(md);
        if (r.getId() == null) {
            reportMapper.insert(r);
        } else {
            reportMapper.updateById(r);
        }
        // 告警随日报重生成：先清旧再插新（幂等）
        alertMapper.delete(new QueryWrapper<AlertRecord>().eq("report_id", r.getId()));
        for (AlertRecord a : alerts) {
            a.setReportId(r.getId());
            alertMapper.insert(a);
        }
        return r;
    }

    private Path writeToFile(LocalDate date, String md) {
        try {
            Path dir = Paths.get(outputDir);
            Files.createDirectories(dir);
            Path file = dir.resolve("daily-" + date + ".md");
            Files.writeString(file, md, StandardCharsets.UTF_8);
            return file;
        } catch (Exception e) {
            log.warn("日报落盘失败（DB 已保存）: {}", e.getMessage());
            return null;
        }
    }
}
