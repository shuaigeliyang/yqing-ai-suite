package com.yqing.assistant;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.databind.JsonNode;
import com.yqing.client.GlmClient;
import com.yqing.client.PlatformApi;
import com.yqing.entity.AlertRecord;
import com.yqing.entity.DailyReport;
import com.yqing.mapper.AlertRecordMapper;
import com.yqing.mapper.DailyReportMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 小助手编排器（ReAct 式，JSON 动作协议，模型无关）。
 *
 * 循环：system(人设+纪律+工具目录+当前上下文) + 会话历史 + 用户消息 → GLM 输出一个 JSON：
 *   {"type":"tool","tool":name,"arguments":{...},"say":"..."} → 执行工具 → 观察结果回灌 → 继续；
 *   {"type":"final","text":"..."}                                                   → 作为回答返回。
 * 最多 maxSteps 步；长耗时工具进任务中心（立即返回 jobId + 任务卡片，前端轮询）。
 * 任何一级失败（模型超时 / 野 JSON / 工具异常）→ IntentRouter 规则兜底，回答永远有产出。
 *
 * 为什么不用原生 function calling：JSON 协议模型无关（换模型只改配置），可单测（模拟模型输出），
 * 且 response_format=json_object 约束下足够稳；原生 tools 作为后续可选项。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class AssistantOrchestrator {

    private final GlmClient glm;
    private final ToolRegistry registry;
    private final SessionStore sessions;
    private final JobManager jobs;
    private final IntentRouter router;
    private final PlatformApi platform;
    private final DailyReportMapper reportMapper;
    private final AlertRecordMapper alertMapper;
    private final AssistantProperties props;

    public Map<String, Object> handle(String sessionId, String message, String operator) {
        List<Map<String, Object>> steps = new ArrayList<>();
        List<Map<String, Object>> cards = new ArrayList<>();
        List<Map<String, String>> messages = new ArrayList<>();
        messages.add(Jsons.msg("system", systemPrompt()));
        messages.addAll(sessions.history(sessionId));
        messages.add(Jsons.msg("user", message));
        String lastObservation = "";
        try {
            for (int step = 1; step <= props.maxSteps(); step++) {
                String raw = glm.chat(messages, 0.2);
                JsonNode act;
                try {
                    act = Jsons.extractObject(raw);
                } catch (IllegalArgumentException e) {
                    act = null;   // 模型没按协议包 JSON：当纯文本最终回答
                }
                if (act == null) {
                    return finish(sessionId, message, raw.trim(), "AI", steps, cards);
                }
                if (!"tool".equals(act.path("type").asText("")) || !act.hasNonNull("tool")) {
                    String text = act.path("text").asText("").trim();
                    return finish(sessionId, message, text.isEmpty() ? raw.trim() : text, "AI", steps, cards);
                }
                String toolName = act.get("tool").asText().trim();
                Tool tool = registry.find(toolName);
                Map<String, Object> args = Jsons.toMap(act.path("arguments"));
                if (tool == null) {
                    messages.add(Jsons.msg("assistant", Jsons.abbreviate(raw, 400)));
                    messages.add(Jsons.msg("user", "工具 " + toolName + " 不存在。可用工具：" + registry.names()
                            + "。请改用正确的工具名，或直接 {\"type\":\"final\",\"text\":\"...\"} 作答。"));
                    continue;
                }
                if (tool.longRunning()) {
                    JobManager.Job job = jobs.submit(tool.name(), tool.description(), operator,
                            ctx -> tool.execute(args, ctx));
                    String say = act.path("say").asText("");
                    String reply = "(点头) 收到，昴君。" + (say.isBlank() ? "" : say + "。")
                            + "这一步要花点时间，蕾姆已放进任务中心后台执行，进度与结果会在任务卡片里更新。";
                    sessions.add(sessionId, "user", message);
                    sessions.add(sessionId, "assistant", reply);
                    cards.add(QuickActions.jobCard(job));
                    steps.add(step(toolName, args, true, "已受理为后台任务 " + job.id));
                    return Reply.of(reply, "JOB", steps, cards, job.id);
                }
                ToolResult r;
                try {
                    r = tool.execute(args, new ToolContext(sessionId, operator, null));
                } catch (Exception e) {
                    log.warn("[小助手] 工具 {} 异常：{}", toolName, e.toString());
                    r = ToolResult.fail(e.getMessage() == null ? e.toString() : e.getMessage());
                }
                steps.add(step(toolName, args, r.ok(), Jsons.abbreviate(r.summary(), 160)));
                if (r.card() != null) {
                    cards.add(r.card());
                }
                lastObservation = "工具结果（" + toolName + (r.ok() ? "" : "·失败") + "）：\n" + Jsons.abbreviate(r.summary(), 2500)
                        + (r.card() == null ? "" : "\n结构化数据：" + Jsons.abbreviate(Jsons.write(r.card()), 1800));
                messages.add(Jsons.msg("assistant", Jsons.abbreviate(raw, 600)));
                messages.add(Jsons.msg("user", lastObservation
                        + "\n请基于以上结果继续：若信息足够，输出 {\"type\":\"final\",\"text\":\"...\"} 作答；否则调用下一个工具。"));
            }
            // 步数用尽：不再给工具机会，要求直接作答
            messages.add(Jsons.msg("user", "步数已用完，不要再调用工具。请直接输出 {\"type\":\"final\",\"text\":\"...\"}，"
                    + "基于已有信息作答，没拿到的信息如实说明。"));
            String raw = glm.chat(messages, 0.2);
            JsonNode act = Jsons.extractObject(raw);
            String text = act == null ? raw.trim() : act.path("text").asText(raw.trim());
            return finish(sessionId, message, text, "AI", steps, cards);
        } catch (Exception e) {
            log.warn("[小助手] 编排失败，走规则兜底：{}", e.toString());
            Map<String, Object> out = router.route(message, operator);
            if (!cards.isEmpty()) {
                @SuppressWarnings("unchecked")
                List<Map<String, Object>> merged = new ArrayList<>((List<Map<String, Object>>) out.get("cards"));
                merged.addAll(cards);
                out.put("cards", merged);
            }
            out.put("steps", steps);
            return out;
        }
    }

    private Map<String, Object> finish(String sessionId, String message, String text, String mode,
                                       List<Map<String, Object>> steps, List<Map<String, Object>> cards) {
        sessions.add(sessionId, "user", message);
        sessions.add(sessionId, "assistant", text);
        return Reply.of(text, mode, steps, cards, null);
    }

    private static Map<String, Object> step(String tool, Map<String, Object> args, boolean ok, String summary) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("tool", tool);
        m.put("args", args);
        m.put("ok", ok);
        m.put("summary", summary);
        return m;
    }

    /** system prompt：人设 + 输出协议 + 纪律 + 工具目录 + 当前上下文（日期 / 最新日报 / 平台概况）。 */
    String systemPrompt() {
        StringBuilder sb = new StringBuilder();
        sb.append("你是「蕾姆」，清源社区内容治理体系的 AI 工作流助手（蓝发女仆工程师人设：称呼用户「昴君」，温柔专业，")
          .append("括号小动作点到为止，技术内容清晰准确）。你能调用工具查询并操作四个相连的系统：")
          .append("检测引擎（动机七分类）、业务平台（工单/复核）、回归门禁（质量守门）、日报中心（预警/日报）。\n")
          .append("【当前上下文】").append(contextBrief()).append('\n')
          .append("【输出协议】每次只输出一个 JSON 对象，不输出其他文字：\n")
          .append("  需要数据或执行操作：{\"type\":\"tool\",\"tool\":\"工具名\",\"arguments\":{...},\"say\":\"一句话说明你在做什么\"}\n")
          .append("  信息足够、可以回答：{\"type\":\"final\",\"text\":\"给昴君的回答（纯文本，≤240字，先结论后建议）\"}\n")
          .append("【纪律】\n")
          .append("1. 数字只能来自工具结果或当前上下文，绝不编造；没有的数据就说「数据里没有」，并建议怎么拿到；\n")
          .append("2. 读类工具可以自主连续调用；写类工具（生成日报 / 批量送检 / 跑门禁 / 导出报表）只在昴君明确要求时调用，")
          .append("参数不确定就先用 final 反问一句；\n")
          .append("3. 改阈值、改引擎门槛这类配置变更不要在对话里直接做——用 final 给出建议，并提示昴君点卡片上的「应用」按钮；\n")
          .append("4. 昴君粘贴多行文本或提到上传文件并要求检测时，用 batch_screen（texts 传文本数组，或 fileId 传文件 id）；\n")
          .append("5. 一次只调一个工具，最多 ").append(props.maxSteps()).append(" 步；用中文作答，不用 Markdown 标题。\n")
          .append("【工具目录】\n").append(registry.catalog());
        return sb.toString();
    }

    /** 当前上下文：今天 / 最新日报 / 平台实时概况（三个数）。任一项不可达就如实写。 */
    private String contextBrief() {
        StringBuilder sb = new StringBuilder("今天 ").append(LocalDate.now()).append("；");
        try {
            DailyReport r = reportMapper.selectOne(new QueryWrapper<DailyReport>().orderByDesc("report_date").last("limit 1"));
            sb.append("最新日报 ").append(r == null ? "尚无" : r.getReportDate() + "（" + r.getGenMode() + "，HIGH "
                    + r.getHighCount() + "）").append("；");
        } catch (Exception e) {
            sb.append("最新日报读取失败；");
        }
        try {
            JsonNode ov = platform.data("/api/stats/overview");
            long todayAlerts = alertMapper.selectCount(new QueryWrapper<AlertRecord>().ge("created_at", LocalDate.now().atStartOfDay()));
            sb.append("平台：待审核 ").append(ov.path("pending").asInt(0)).append("，转人工 ").append(ov.path("manual").asInt(0))
              .append("，误报累计 ").append(ov.path("misjudge").asInt(0)).append("，检测引擎")
              .append(ov.path("engineUp").asBoolean(false) ? "在线" : "离线（内容转人工）")
              .append("；今日已记录预警 ").append(todayAlerts).append(" 条。");
        } catch (Exception e) {
            sb.append("平台当前不可达（").append(Jsons.abbreviate(e.getMessage(), 60)).append("）。");
        }
        sb.append("上下文里没有的数字（例如某级告警数）不要断言，需要就用工具查。");
        return sb.toString();
    }
}
