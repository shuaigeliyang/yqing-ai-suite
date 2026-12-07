package com.yqing.assistant;

import com.fasterxml.jackson.databind.JsonNode;
import com.yqing.client.CloudApi;
import com.yqing.client.EngineApi;
import com.yqing.client.RegressApi;
import com.yqing.entity.AssistantActionLog;
import com.yqing.mapper.AssistantActionLogMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 策略应用（写操作的唯一入口）：前端点「应用」→ 这里执行 → 写审计。
 * 可应用动作白名单（与 StrategyEvidence.ACTIONS 对齐）：
 *   set_alert_threshold   {rule, value}                 日报预警阈值（本地，立即生效+落盘）
 *   set_engine_thresholds {normal_min_conf?, risk_min_conf?}   引擎置信分流阈值（PUT /engine/config，需口令）
 *   set_engine_gate       {gate?: {min_f1,min_support}, downgrade_classes?: [...]}   引擎上线门槛
 *   add_feedback_case     {input, gold, note?}          把一条样本直接变成门禁金标用例
 *   rerun_regression      {suite, target, limit}        异步跑一轮门禁（返回 jobId）
 *   sync_feedback         {}                            清源云：同步复核金标并跑门禁（需管理令牌）
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class AssistantService {

    private final AlertThresholds thresholds;
    private final EngineApi engine;
    private final RegressApi regress;
    private final CloudApi cloud;
    private final ToolRegistry registry;
    private final JobManager jobs;
    private final AssistantActionLogMapper logMapper;

    public Map<String, Object> apply(String action, Map<String, Object> params, String operator, String sessionId) {
        long t0 = System.currentTimeMillis();
        boolean ok = true;
        String detail;
        String jobId = null;
        try {
            Object r = doApply(action, params == null ? Map.of() : params, operator);
            if (r instanceof JobManager.Job job) {
                jobId = job.id;
                detail = "已提交后台任务 " + job.id + "（" + job.title + "）";
            } else {
                detail = String.valueOf(r);
            }
        } catch (Exception e) {
            ok = false;
            detail = e.getMessage() == null ? e.toString() : e.getMessage();
            log.warn("[小助手·应用] {} 失败：{}", action, detail);
        }
        audit(sessionId, action, params, ok, detail, operator);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("ok", ok);
        out.put("action", action);
        out.put("message", detail);
        out.put("jobId", jobId);
        out.put("elapsedMs", System.currentTimeMillis() - t0);
        if (jobId != null) {
            JobManager.Job job = jobs.get(jobId);
            if (job != null) {
                out.put("job", QuickActions.jobCard(job));
            }
        }
        return out;
    }

    private Object doApply(String action, Map<String, Object> p, String operator) throws Exception {
        return switch (action) {
            case "set_alert_threshold" -> {
                String rule = req(p, "rule").toUpperCase();
                int value = (int) Math.round(Double.parseDouble(req(p, "value")));
                int saved = thresholds.set(rule, value);
                yield "预警规则 " + rule + " 的阈值已改为 " + saved + "（立即生效，已落盘 data/alert-thresholds.json）";
            }
            case "set_engine_thresholds" -> {
                Map<String, Object> updates = new LinkedHashMap<>();
                if (p.get("normal_min_conf") != null) updates.put("normal_min_conf", p.get("normal_min_conf"));
                if (p.get("risk_min_conf") != null) updates.put("risk_min_conf", p.get("risk_min_conf"));
                if (updates.isEmpty()) throw new IllegalArgumentException("至少提供 normal_min_conf / risk_min_conf 之一");
                JsonNode r = engine.updateConfig(updates);
                yield "引擎置信分流阈值已热更新：" + updates + "；当前门槛命中类 " + r.path("gatedClasses");
            }
            case "set_engine_gate" -> {
                Map<String, Object> updates = new LinkedHashMap<>();
                if (p.get("gate") instanceof Map<?, ?> g) updates.put("gate", g);
                if (p.get("downgrade_classes") instanceof List<?> l) updates.put("downgrade_classes", l);
                if (updates.isEmpty()) throw new IllegalArgumentException("至少提供 gate 或 downgrade_classes");
                JsonNode r = engine.updateConfig(updates);
                yield "引擎上线门槛已更新：" + updates + "；当前门槛命中类 " + r.path("gatedClasses");
            }
            case "add_feedback_case" -> {
                String input = req(p, "input");
                String gold = req(p, "gold").toLowerCase();
                if (input.length() < 4) throw new IllegalArgumentException("样本文本至少 4 个字");
                if (!gold.matches("[a-z_]{2,32}")) throw new IllegalArgumentException("gold 需是七类标签之一（英文）");
                String id = "ast-" + LocalDateTime.now().format(DateTimeFormatter.ofPattern("yyyyMMddHHmmss"));
                JsonNode r = regress.addFeedbackCase(id, input, gold, opt(p, "note", ""));
                yield "已回流为门禁金标用例 " + id + "（feedback suite 现有 " + r.path("total").asText("?") + " 条）";
            }
            case "rerun_regression" -> {
                Map<String, Object> args = new LinkedHashMap<>();
                args.put("suite", opt(p, "suite", "feedback"));
                args.put("target", opt(p, "target", "rag"));
                args.put("limit", p.get("limit") == null ? 0 : Integer.parseInt(String.valueOf(p.get("limit"))));
                Tool t = registry.find("run_regression");
                yield jobs.submit("run_regression", "回归门禁", operator, ctx -> t.execute(args, ctx));
            }
            case "sync_feedback" -> {
                if (!cloud.enabled()) throw new IllegalStateException("未配置清源云管理令牌（CLOUD_ADMIN_TOKEN），无法同步");
                JsonNode r = cloud.syncFeedback(true);
                yield "控制面已同步复核金标并触发门禁：" + Jsons.write(r);
            }
            case "guidance", "none", "" -> "该策略为建议类，无需应用（按建议推进即可）";
            default -> throw new IllegalArgumentException("未知动作：" + action);
        };
    }

    private void audit(String sessionId, String action, Map<String, Object> params, boolean ok, String detail, String operator) {
        try {
            AssistantActionLog row = new AssistantActionLog();
            row.setSessionId(sessionId);
            row.setAction(action);
            row.setParamsJson(Jsons.abbreviate(Jsons.write(params == null ? Map.of() : params), 900));
            row.setOk(ok ? 1 : 0);
            row.setDetail(Jsons.abbreviate(detail, 450));
            row.setOperator(operator);
            logMapper.insert(row);
        } catch (Exception e) {
            log.warn("[小助手·审计] 落库失败（不影响应用结果）：{}", e.getMessage());
        }
    }

    private static String req(Map<String, Object> p, String key) {
        Object v = p.get(key);
        if (v == null || String.valueOf(v).isBlank()) {
            throw new IllegalArgumentException("缺少参数：" + key);
        }
        return String.valueOf(v).trim();
    }

    private static String opt(Map<String, Object> p, String key, String def) {
        Object v = p.get(key);
        return v == null || String.valueOf(v).isBlank() ? def : String.valueOf(v).trim();
    }
}
