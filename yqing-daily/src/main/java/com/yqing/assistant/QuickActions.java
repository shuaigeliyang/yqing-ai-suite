package com.yqing.assistant;

import com.yqing.client.RegressApi;
import com.fasterxml.jackson.databind.JsonNode;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 快捷动作（确定性，不经模型）：前端能力面板的按钮、以及模型不可用时的规则兜底都走这里。
 * 每个动作 = 调一个已注册的工具 + 用固定话术（蕾姆语调）把工具结果念给昴君听——
 * 数字全部来自工具结果，话术里不出现任何模型编的数。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class QuickActions {

    private static final ToolContext CTX = new ToolContext("quick", "quick", null);

    private final ToolRegistry registry;
    private final JobManager jobs;
    private final RegressApi regress;
    private final AssistantProperties props;

    private ToolResult run(String tool, Map<String, Object> args) {
        Tool t = registry.find(tool);
        if (t == null) {
            return ToolResult.fail("工具未注册：" + tool);
        }
        try {
            return t.execute(args, CTX);
        } catch (Exception e) {
            log.warn("[快捷动作] {} 失败：{}", tool, e.toString());
            return ToolResult.fail(e.getMessage() == null ? e.toString() : e.getMessage());
        }
    }

    private static Map<String, Object> withCard(ToolResult r, String intro) {
        List<Map<String, Object>> cards = new ArrayList<>();
        if (r.card() != null) {
            cards.add(r.card());
        }
        String reply = r.ok() ? intro + "\n" + r.summary() : "(掩唇轻咳) 昴君，蕾姆这一步没走通——" + r.summary();
        return Reply.of(reply, r.ok() ? "QUICK" : "QUICK_FAILED", List.of(), cards, null);
    }

    public Map<String, Object> overview() {
        return withCard(run("platform_overview", Map.of()), "(端上红茶) 昴君，蕾姆为您念一下平台现状：");
    }

    public Map<String, Object> pending() {
        return withCard(run("list_pending_tickets", Map.of("limit", 10)),
                "(翻开待办簿) 昴君，待审核的工单如下：");
    }

    public Map<String, Object> latestReport() {
        return withCard(run("get_daily_report", Map.of()), "(展开日报) 昴君，最新一期日报：");
    }

    public Map<String, Object> health() {
        return withCard(run("system_health", Map.of()), "(取出听诊器) 蕾姆来探一圈四个系统的脉搏：");
    }

    public Map<String, Object> thresholds() {
        return withCard(run("get_alert_thresholds", Map.of()), "当前的预警阈值与近 7 天触发情况：");
    }

    public Map<String, Object> strategy() {
        return withCard(run("quality_strategy", Map.of()),
                "(戴上小眼镜，翻开证据卷宗) 昴君，「怎样检验得更准」蕾姆从四个系统里翻出了这些证据与策略：");
    }

    public Map<String, Object> export(String kind, int days) {
        ToolResult r = run("export_business_report", Map.of("kind", kind == null ? "" : kind, "days", days <= 0 ? 30 : days));
        if (!r.ok()) {
            return Reply.text("(歪头) 报表没导出来——" + r.summary()
                    + "。可选类型：tickets 工单台账 / reviews 复核台账 / daily 日报汇总 / regress 门禁台账 / usage 租户用量。", "QUICK_FAILED");
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> file = (Map<String, Object>) r.card();
        return Reply.of("(把文件递给昴君) 「" + file.get("kindName") + "」已备好，共 " + file.get("rows") + " 行，"
                + "点下方卡片的下载链接就能拿到 CSV（Excel 可直接打开）。", "QUICK", List.of(), List.of(file), null);
    }

    /** 批量送检（异步任务）：texts / fileId 任一 */
    public Map<String, Object> batch(List<String> texts, String fileId, String operator) {
        Map<String, Object> args = new LinkedHashMap<>();
        if (texts != null && !texts.isEmpty()) {
            args.put("texts", texts);
        }
        if (fileId != null && !fileId.isBlank()) {
            args.put("fileId", fileId);
        }
        JobManager.Job job = jobs.submit("batch_screen", "批量送检", operator, ctx -> {
            Tool t = registry.find("batch_screen");
            return t.execute(args, ctx);
        });
        return Reply.of("(撸起袖子) 收到，昴君。蕾姆这就把这批文本送到平台逐条检测并建单，进度看任务卡片。",
                "JOB", List.of(), List.of(jobCard(job)), job.id);
    }

    public Map<String, Object> runRegression(String suite, String target, int limit, String operator) {
        Map<String, Object> args = new LinkedHashMap<>();
        args.put("suite", suite == null || suite.isBlank() ? "feedback" : suite);
        args.put("target", target == null || target.isBlank() ? "rag" : target);
        args.put("limit", limit <= 0 ? 15 : limit);
        JobManager.Job job = jobs.submit("run_regression", "回归门禁", operator, ctx -> {
            Tool t = registry.find("run_regression");
            return t.execute(args, ctx);
        });
        return Reply.of("(拉下门禁闸刀) 好的昴君，蕾姆已向门禁提交一轮评测（" + args.get("target") + " / "
                + args.get("suite") + "），结果出来会汇报通过率、退化数与是否拦截。", "JOB", List.of(),
                List.of(jobCard(job)), job.id);
    }

    /** 门禁最近一轮状态（只读，不跑） */
    public Map<String, Object> regressionStatus() {
        try {
            JsonNode reports = regress.reports();
            if (!reports.isArray() || reports.isEmpty()) {
                return Reply.text("(歪头) 门禁大盘上还没有任何评测报告——要让蕾姆跑一轮吗？说「跑一轮门禁」就好。", "QUICK");
            }
            JsonNode last = reports.get(0);
            StringBuilder sb = new StringBuilder("(翻开门禁台账) 最近一轮：").append(last.path("created_at").asText(""))
                    .append("，suite ").append(last.path("suite").asText("")).append("，用例 ").append(last.path("total").asInt(0))
                    .append("，通过 ").append(last.path("pass").asInt(0)).append("（").append(last.path("pass_rate").asText(""))
                    .append("），退化 ").append(last.path("regressed").asInt(0)).append("，新金标未通过 ")
                    .append(last.path("new_failed").asInt(0)).append("。被测配置：").append(last.path("fingerprint"));
            Map<String, Object> data = new LinkedHashMap<>();
            List<Map<String, Object>> rows = new ArrayList<>();
            for (JsonNode r : reports) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("createdAt", r.path("created_at").asText(""));
                m.put("suite", r.path("suite").asText(""));
                m.put("total", r.path("total").asInt(0));
                m.put("pass", r.path("pass").asInt(0));
                m.put("regressed", r.path("regressed").asInt(0));
                m.put("newFailed", r.path("new_failed").asInt(0));
                m.put("passRate", r.path("pass_rate").asText(""));
                rows.add(m);
            }
            data.put("reports", rows);
            return Reply.of(sb.toString(), "QUICK", List.of(), List.of(card("gate-list", "门禁报告台账", data)), null);
        } catch (IllegalStateException e) {
            return Reply.text("(低下头) 门禁大盘（:8600）暂时联系不上——" + e.getMessage(), "QUICK_FAILED");
        }
    }

    /** 生成今日日报（异步任务）：与页面按钮、定时任务同一条 generate() */
    public Map<String, Object> runReport(String operator) {
        JobManager.Job job = jobs.submit("generate_daily_report", "生成今日日报", operator,
                ctx -> registry.find("generate_daily_report").execute(Map.of(), ctx));
        return Reply.of("(提起裙摆) 好的昴君，蕾姆这就去拉平台数据、评估预警、撰写今日日报，大约 10~30 秒，进度看任务卡片。",
                "JOB", List.of(), List.of(jobCard(job)), job.id);
    }

    public Map<String, Object> fallback(String message) {
        String hint = "蕾姆现在能帮昴君做这些事：查待审核工单、下载各业务的报表（工单/复核/日报/门禁台账）、"
                + "把一批文本送去平台检测并建单、跑一轮回归门禁、问「怎样检验得更准」拿策略并一键应用、看四系统健康。"
                + "也可以直接用自然语言吩咐，比如「把待审核的 HIGH 单列出来」或「导出最近 7 天的复核台账」。";
        return Reply.of("(轻轻掩唇) 咳咳…昴君，大模型通道暂时打盹了，蕾姆先用规则应答。\n" + hint, "RULE_FALLBACK",
                List.of(), List.of(), null);
    }

    public static Map<String, Object> jobCard(JobManager.Job job) {
        Map<String, Object> c = job.snapshot();
        c.put("type", "job");
        c.put("title", job.title);
        return c;
    }

    private static Map<String, Object> card(String type, String title, Map<String, Object> data) {
        Map<String, Object> c = new LinkedHashMap<>();
        c.put("type", type);
        c.put("title", title);
        c.putAll(data);
        return c;
    }
}
