package com.yqing.assistant.tool;

import com.fasterxml.jackson.databind.JsonNode;
import com.yqing.assistant.AssistantProperties;
import com.yqing.assistant.Tool;
import com.yqing.assistant.ToolContext;
import com.yqing.assistant.ToolResult;
import com.yqing.client.RegressApi;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 跑一轮回归门禁（写 · 异步）：门禁侧起异步任务 → 本侧轮询到结束 → 汇报通过率/退化/新金标未通过/门禁判定。
 * 门禁的执行与判分都在 llm-regress（它直连被测引擎），小助手只做「触发 + 翻译结果」。
 */
@Component
@RequiredArgsConstructor
public class RegressionTool implements Tool {

    private final RegressApi regress;
    private final AssistantProperties props;

    @Override
    public String name() {
        return "run_regression";
    }

    @Override
    public String description() {
        return "触发回归门禁（质量守门）：跑一轮评测集，返回通过率、退化数、新金标未通过数与门禁是否拦截";
    }

    @Override
    public Map<String, String> params() {
        Map<String, String> p = new LinkedHashMap<>();
        p.put("suite", "string：评测集 motive(动机七分类) / feedback(线上复核金标) / golden(深查黄金用例)（可省，默认 feedback 没有用例时退回 motive）");
        p.put("target", "string：rag(生产检索配置，慢) / svm(本地毫秒基线)（可省，默认 rag）");
        p.put("limit", "int：只跑前 N 条做冒烟，0=全量（可省，默认 15）");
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
    public ToolResult execute(Map<String, Object> args, ToolContext ctx) throws InterruptedException {
        String target = str(args, "target", "rag");
        String suite = str(args, "suite", "feedback");
        int limit = num(args, "limit", 15, 0, 500);
        try {
            JsonNode suites = regress.suites();
            if (suites.path(suite).asInt(0) == 0 && suites.path("motive").asInt(0) > 0) {
                ctx.progress(0, 1, "评测集 " + suite + " 没有用例，改跑 motive");
                suite = "motive";
            }
        } catch (IllegalStateException ignored) {
            // 探测失败不阻断：由创建任务时的校验兜底
        }
        ctx.progress(0, 1, "向门禁提交任务");
        JsonNode job = regress.createJob(target, suite, limit);
        String jobId = job.path("id").asText("");
        long deadline = System.currentTimeMillis() + props.jobTimeoutSeconds() * 1000L;
        String status = job.path("status").asText("RUNNING");
        int tick = 0;
        while ("RUNNING".equals(status) && System.currentTimeMillis() < deadline) {
            Thread.sleep(2000);
            tick++;
            JsonNode j = regress.job(jobId);
            status = j.path("status").asText("RUNNING");
            ctx.progress(Math.min(tick, 20), 20, "门禁执行中（" + target + " / " + suite + "）…");
        }
        if ("RUNNING".equals(status)) {
            return ToolResult.fail("门禁任务 " + jobId + " 超过 " + props.jobTimeoutSeconds() + "s 仍未结束，可稍后到门禁大盘查看");
        }
        JsonNode result = regress.job(jobId).path("result");
        JsonNode summary = result.path("summary");
        if (!"DONE".equals(status) || summary.isMissingNode() || summary.isNull()) {
            return ToolResult.fail("门禁任务失败：" + regress.job(jobId).path("logTail").asText("无日志"));
        }
        boolean blocked = result.path("gateBlocked").asBoolean(false);
        int total = summary.path("total").asInt(0);
        int pass = summary.path("pass").asInt(0);
        int regressed = summary.path("regressed").asInt(0);
        int newFailed = summary.path("new_failed").asInt(0);
        String rate = summary.path("pass_rate").isNumber()
                ? Math.round(summary.path("pass_rate").asDouble() * 1000) / 10 + "%"
                : summary.path("pass_rate").asText("");
        String text = "门禁一轮完成（被测 " + target + "，suite " + suite + "，用例 " + total + " 条）：通过 " + pass
                + "（" + rate + "），退化 " + regressed + " 条，新金标未通过 " + newFailed + " 条 → 门禁"
                + (blocked ? "拦截（存在退化）" : "放行") + "。";
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("jobId", jobId);
        data.put("target", target);
        data.put("suite", suite);
        data.put("total", total);
        data.put("pass", pass);
        data.put("regressed", regressed);
        data.put("newFailed", newFailed);
        data.put("passRate", rate);
        data.put("gateBlocked", blocked);
        data.put("report", summary);
        return ToolResult.card("gate", blocked ? "门禁拦截" : "门禁放行", data, text);
    }
}
