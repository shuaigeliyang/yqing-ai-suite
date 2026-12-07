package com.yqing.assistant;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.databind.JsonNode;
import com.yqing.client.CloudApi;
import com.yqing.client.PlatformApi;
import com.yqing.client.RegressApi;
import com.yqing.entity.DailyReport;
import com.yqing.mapper.DailyReportMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Stream;

/**
 * 报表导出：把「别的业务的报表」落成 CSV 文件供下载（小助手最常用的工作流动作之一）。
 *
 * 数据源与降级：
 *   tickets / reviews → 平台服务端 CSV（/api/tickets/export、/api/reviews/export）；老平台没有该接口时
 *                      退回 JSON 列表自己拼 CSV；
 *   daily            → 本地 daily_report 表；
 *   regress          → 门禁报告台账（/api/reports）；
 *   usage            → 清源云租户用量（需 CLOUD_ADMIN_TOKEN，未配置则如实说「未接入」）。
 * 文件落 exportDir（reports/exports），UTF-8 BOM；目录只保留最近 100 个文件（自己产的，滚动清理）。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class ExportService {

    public static final Map<String, String> KINDS = Map.of(
            "tickets", "工单台账（平台）", "reviews", "复核台账（平台，含金标列）",
            "daily", "日报汇总（日报中心）", "regress", "门禁报告台账（回归评测）", "usage", "租户用量（清源云，需管理令牌）");

    private final PlatformApi platform;
    private final RegressApi regress;
    private final CloudApi cloud;
    private final DailyReportMapper reportMapper;
    private final AssistantProperties props;

    public Map<String, Object> export(String kind, int days, String status, String level) throws IOException {
        String k = kind == null ? "" : kind.trim().toLowerCase();
        String csv;
        int rows;
        List<String> columns;
        switch (k) {
            case "tickets" -> {
                csv = platformTickets(days, status, level);
                rows = countRows(csv);
                columns = List.of("工单号", "风险等级", "状态", "抽检", "租户", "引擎动机", "置信度", "路由", "内容", "建单时间", "复核人", "复核时间");
            }
            case "reviews" -> {
                try {
                    csv = new String(platform.getBytes("/api/reviews/export?days=" + days), StandardCharsets.UTF_8);
                } catch (IllegalStateException e) {
                    csv = fallbackReviews(days);
                }
                rows = countRows(csv);
                columns = List.of("日志ID", "工单号", "风险等级", "动作", "抽检", "引擎动机", "置信度", "真实标签", "金标(推导)", "内容", "复核人", "备注", "复核时间");
            }
            case "daily" -> {
                List<DailyReport> list = reportMapper.selectList(new QueryWrapper<DailyReport>()
                        .orderByDesc("report_date").last("limit 1000"));
                List<List<Object>> body = new ArrayList<>();
                for (DailyReport r : list) {
                    body.add(List.of(String.valueOf(r.getReportDate()), nz(r.getGenMode()), nz(r.getTotalNew()),
                            nz(r.getHighCount()), nz(r.getMidCount()), nz(r.getLowCount()), nz(r.getManualBacklog()),
                            nz(r.getEngineUp()), nz(r.getPlatformUp()), nz(r.getMisjudgeTotal()), nz(r.getAlertCount())));
                }
                columns = List.of("日期", "生成方式", "新增工单", "HIGH", "MID", "LOW", "转人工积压", "引擎在线", "平台可达", "误报累计", "告警数");
                csv = CsvBuilder.build(columns, body);
                rows = body.size();
            }
            case "regress" -> {
                List<List<Object>> body = new ArrayList<>();
                for (JsonNode r : regress.reports()) {
                    body.add(List.of(nz(r.path("created_at").asText()), nz(r.path("suite").asText()),
                            nz(String.valueOf(r.path("stats").path("total").asText())),
                            nz(String.valueOf(r.path("stats").path("pass").asText())),
                            nz(String.valueOf(r.path("stats").path("regressed").asText())),
                            nz(String.valueOf(r.path("stats").path("new_failed").asText())),
                            nz(String.valueOf(r.path("stats").path("pass_rate").asText())),
                            nz(String.valueOf(r.path("fingerprint")))));
                }
                columns = List.of("时间", "suite", "用例数", "通过", "退化", "新金标未通过", "通过率", "配置指纹");
                csv = CsvBuilder.build(columns, body);
                rows = body.size();
            }
            case "usage" -> {
                if (!cloud.enabled()) {
                    throw new IllegalStateException("租户用量报表需要清源云管理令牌（CLOUD_ADMIN_TOKEN），当前未配置");
                }
                JsonNode u = cloud.usageSummary(LocalDateTime.now().format(DateTimeFormatter.ofPattern("yyyy-MM")));
                List<List<Object>> body = new ArrayList<>();
                body.add(List.of("汇总", "月份", nz(u.path("month").asText())));
                body.add(List.of("汇总", "总调用", nz(String.valueOf(u.path("totalCalls").asInt(0)))));
                body.add(List.of("汇总", "成功调用", nz(String.valueOf(u.path("successCalls").asInt(0)))));
                body.add(List.of("汇总", "费用(元)", nz(String.valueOf(u.path("costYuan").asText("0")))));
                body.add(List.of("汇总", "平均时延ms", nz(String.valueOf(u.path("avgLatencyMs").asInt(0)))));
                u.path("byDay").fields().forEachRemaining(e -> body.add(List.of("按日", nz(e.getKey()), nz(e.getValue().asText()))));
                u.path("byTenant").fields().forEachRemaining(e -> body.add(List.of("按租户ID", nz(e.getKey()), nz(e.getValue().asText()))));
                u.path("byDecision").fields().forEachRemaining(e -> body.add(List.of("按决策", nz(e.getKey()), nz(e.getValue().asText()))));
                columns = List.of("维度", "键", "值");
                csv = CsvBuilder.build(columns, body);
                rows = body.size();
            }
            default -> throw new IllegalArgumentException("未知报表类型：" + kind + "（可选 " + String.join("/", KINDS.keySet()) + "）");
        }
        String name = k + "-" + LocalDateTime.now().format(DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss")) + ".csv";
        Path dir = Paths.get(props.exportDir());
        Files.createDirectories(dir);
        Path file = dir.resolve(name);
        Files.writeString(file, csv.startsWith(CsvBuilder.BOM) ? csv : CsvBuilder.BOM + csv, StandardCharsets.UTF_8);
        trim(dir);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("kind", k);
        out.put("kindName", KINDS.getOrDefault(k, k));
        out.put("filename", name);
        out.put("url", "/api/assistant/files/" + name);
        out.put("rows", rows);
        out.put("bytes", Files.size(file));
        out.put("columns", columns);
        out.put("days", days);
        return out;
    }

    private String platformTickets(int days, String status, String level) {
        StringBuilder path = new StringBuilder("/api/tickets/export?days=").append(days);
        if (status != null && !status.isBlank()) {
            path.append("&status=").append(status.trim().toUpperCase());
        }
        if (level != null && !level.isBlank()) {
            path.append("&level=").append(level.trim().toUpperCase());
        }
        try {
            return new String(platform.getBytes(path.toString()), StandardCharsets.UTF_8);
        } catch (IllegalStateException e) {
            log.warn("[导出] 平台 CSV 接口不可用，退回 JSON 拼 CSV：{}", e.getMessage());
            return fallbackTickets(status, level);
        }
    }

    private String fallbackTickets(String status, String level) {
        StringBuilder path = new StringBuilder("/api/tickets?page=1&size=200");
        if (status != null && !status.isBlank()) {
            path.append("&status=").append(status.trim().toUpperCase());
        }
        if (level != null && !level.isBlank()) {
            path.append("&level=").append(level.trim().toUpperCase());
        }
        List<List<Object>> body = new ArrayList<>();
        for (JsonNode t : platform.data(path.toString()).path("records")) {
            body.add(List.of(nz(t.path("ticketNo").asText()), nz(t.path("riskLevel").asText()),
                    nz(t.path("status").asText()), t.path("spotCheck").asInt(0) == 1 ? "Y" : "N",
                    nz(t.path("tenantCode").asText()), nz(String.valueOf(t.path("createdAt").asText()))));
        }
        return CsvBuilder.build(List.of("工单号", "风险等级", "状态", "抽检", "租户", "建单时间"), body);
    }

    private String fallbackReviews(int days) {
        JsonNode fb = platform.data("/api/tickets/feedback?sinceId=0&limit=200");
        List<List<Object>> body = new ArrayList<>();
        for (JsonNode it : fb.path("items")) {
            body.add(List.of(nz(String.valueOf(it.path("reviewLogId").asText())), nz(it.path("ticketNo").asText()),
                    nz(it.path("riskLevel").asText()), nz(it.path("action").asText()), nz(it.path("engineLabel").asText()),
                    nz(it.path("trueLabel").asText()), nz(it.path("expectedLabel").asText()),
                    nz(it.path("text").asText()), nz(it.path("reviewer").asText()), nz(it.path("reviewedAt").asText())));
        }
        return CsvBuilder.build(List.of("日志ID", "工单号", "风险等级", "动作", "引擎动机", "真实标签", "金标(推导)", "内容", "复核人", "复核时间"), body);
    }

    private static int countRows(String csv) {
        return (int) csv.lines().filter(l -> !l.isBlank()).count() - 1;
    }

    private static String nz(Object o) {
        return o == null ? "" : String.valueOf(o);
    }

    /** 滚动清理：只保留最近 100 个导出文件（都是本服务生成的） */
    private static void trim(Path dir) throws IOException {
        try (Stream<Path> s = Files.list(dir)) {
            List<Path> files = s.filter(p -> p.getFileName().toString().endsWith(".csv"))
                    .sorted(Comparator.comparingLong((Path p) -> p.toFile().lastModified()).reversed()).toList();
            for (int i = 100; i < files.size(); i++) {
                Files.deleteIfExists(files.get(i));
            }
        }
    }
}
