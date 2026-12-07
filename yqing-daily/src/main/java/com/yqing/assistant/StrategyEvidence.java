package com.yqing.assistant;

import com.fasterxml.jackson.databind.JsonNode;
import com.yqing.client.EngineApi;
import com.yqing.client.PlatformApi;
import com.yqing.client.RegressApi;
import com.yqing.client.GlmClient;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Supplier;

/**
 * 质量策略顾问（「如何检验得更准」）：证据包 → 规则建议 + AI 建议 → 可执行的策略卡片。
 *
 * 证据包（全部来自真实系统，任一不可达就标 unavailable 而不是猜）：
 *   平台  待审核 / 转人工 / 误报累计；复核台账里的金标 vs 引擎标签混淆对、误报率
 *   门禁  最近一轮 feedback suite 的通过率 / 新金标未通过 / 失败明细（金标 vs 实判）
 *   引擎  最近评测的逐类 F1 与支持数、当前策略（k / 阈值 / 门槛命中类）、数据基座与索引规模
 *
 * 规则建议（确定性，优先级排序）：门槛未覆盖的低 F1 类 → 纳入降级；误报率高 → 收紧风险直出阈值；
 * 误报率低且积压高 → 放宽 normal 直出；新金标未通过 > 0 → 复跑门禁确认；金标少 → 引导复核时填真实标签。
 * AI 建议：把证据包（有界）交给 GLM 产出 3 条可执行策略，动作类型限定白名单，与规则建议去重合并。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class StrategyEvidence {

    public static final Set<String> ACTIONS = Set.of("set_alert_threshold", "set_engine_thresholds",
            "set_engine_gate", "add_feedback_case", "rerun_regression", "sync_feedback", "guidance");

    private final PlatformApi platform;
    private final RegressApi regress;
    private final EngineApi engine;
    private final AlertThresholds thresholds;
    private final GlmClient glm;

    /** 全量证据包（给前端卡片 / 日志留档） */
    public Map<String, Object> build() {
        Map<String, Object> ev = new LinkedHashMap<>();
        ev.put("platform", safe(() -> {
            JsonNode ov = platform.data("/api/stats/overview");
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("pending", ov.path("pending").asInt(0));
            m.put("manual", ov.path("manual").asInt(0));
            m.put("spotCheck", ov.path("spotCheck").asInt(0));
            m.put("misjudge", ov.path("misjudge").asInt(0));
            m.put("engineUp", ov.path("engineUp").asBoolean(false));
            return m;
        }));
        ev.put("feedback", safe(this::feedbackSummary));
        ev.put("gate", safe(() -> regress.evidence("feedback", 20)));
        ev.put("engineMetrics", safe(() -> engine.metrics().path("per_class")));
        ev.put("engineConfig", safe(() -> engine.config().path("config")));
        ev.put("engineHealth", safe(() -> {
            JsonNode h = engine.health();
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("dataset", h.path("dataset").asText(""));
            m.put("datasetRows", h.path("datasetRows").asInt(0));
            m.put("indexRows", h.hasNonNull("indexRows") ? h.get("indexRows").asInt() : null);
            m.put("policyVersion", h.path("policyVersion").asText(""));
            m.put("gatedClasses", h.path("gatedClasses").toString());
            m.put("model", h.path("model").asText(""));
            return m;
        }));
        ev.put("alertThresholds", thresholds.snapshot());
        return ev;
    }

    /** 复核台账摘要：总复核数 / 误报数 / 误报率 / 金标 vs 引擎标签混淆对 / 样例 */
    Map<String, Object> feedbackSummary() {
        JsonNode fb = platform.data("/api/tickets/feedback?sinceId=0&limit=200");
        int total = 0;
        int falseAlarm = 0;
        int withGold = 0;
        Map<String, Integer> pairs = new LinkedHashMap<>();
        List<Map<String, Object>> samples = new ArrayList<>();
        for (JsonNode it : fb.path("items")) {
            total++;
            if ("FALSE_ALARM".equals(it.path("action").asText())) {
                falseAlarm++;
            }
            String gold = it.path("expectedLabel").asText("");
            String eng = it.path("engineLabel").asText("");
            if (!gold.isBlank() && !"null".equals(gold)) {
                withGold++;
                if (!gold.equals(eng)) {
                    String key = "金标 " + gold + " → 引擎 " + eng;
                    pairs.merge(key, 1, Integer::sum);
                    if (samples.size() < 5) {
                        Map<String, Object> s = new LinkedHashMap<>();
                        s.put("ticketNo", it.path("ticketNo").asText(""));
                        s.put("engineLabel", eng);
                        s.put("gold", gold);
                        s.put("text", Jsons.abbreviate(it.path("text").asText(""), 60));
                        samples.add(s);
                    }
                }
            }
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("reviews", total);
        m.put("falseAlarm", falseAlarm);
        m.put("falseAlarmRate", total == 0 ? null : Math.round(falseAlarm * 1000.0 / total) / 1000.0);
        m.put("withGold", withGold);
        m.put("confusion", pairs);
        m.put("samples", samples);
        m.put("hasMore", fb.path("hasMore").asBoolean(false));
        return m;
    }

    /** 给模型的精简证据（有界 ~3k 字） */
    public Map<String, Object> compact(Map<String, Object> ev) {
        Map<String, Object> c = new LinkedHashMap<>();
        c.put("platform", ev.get("platform"));
        c.put("feedback", ev.get("feedback"));
        Object gate = ev.get("gate");
        if (gate instanceof JsonNode g) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("lastRun", g.path("lastRun"));
            m.put("failureCount", g.path("failureCount"));
            m.put("confusion", g.path("confusion"));
            List<Map<String, Object>> fails = new ArrayList<>();
            for (JsonNode f : g.path("failures")) {
                Map<String, Object> x = new LinkedHashMap<>();
                x.put("gold", f.path("gold").asText(""));
                x.put("got", f.path("got").asText(""));
                x.put("input", Jsons.abbreviate(f.path("input").asText(""), 40));
                fails.add(x);
                if (fails.size() >= 8) {
                    break;
                }
            }
            m.put("failures", fails);
            c.put("gate", m);
        } else {
            c.put("gate", gate);
        }
        c.put("enginePerClassF1", ev.get("engineMetrics"));
        c.put("enginePolicy", ev.get("engineConfig"));
        c.put("engineHealth", ev.get("engineHealth"));
        c.put("alertThresholds", ev.get("alertThresholds"));
        return c;
    }

    // ---------- 规则建议（确定性） ----------

    public List<Map<String, Object>> ruleStrategies(Map<String, Object> ev) {
        List<Map<String, Object>> out = new ArrayList<>();
        JsonNode per = ev.get("engineMetrics") instanceof JsonNode n ? n : null;
        JsonNode cfg = ev.get("engineConfig") instanceof JsonNode n2 ? n2 : null;
        double minF1 = cfg == null ? 0.45 : cfg.path("gate").path("min_f1").asDouble(0.45);
        int minSupport = cfg == null ? 10 : cfg.path("gate").path("min_support").asInt(10);
        List<String> gated = new ArrayList<>();
        List<String> downgrade = new ArrayList<>();
        if (cfg != null) {
            cfg.path("gatedClasses").forEach(x -> gated.add(x.asText()));
            cfg.path("downgrade_classes").forEach(x -> downgrade.add(x.asText()));
        }
        if (per != null && per.isObject()) {
            List<String> weak = new ArrayList<>();
            per.fields().forEachRemaining(e -> {
                double f1 = e.getValue().path("f1").asDouble(1);
                int sup = e.getValue().path("support").asInt(0);
                if (f1 < minF1 && sup >= minSupport && !gated.contains(e.getKey())) {
                    weak.add(e.getKey() + "(F1 " + e.getValue().path("f1").asText() + "/n=" + sup + ")");
                }
            });
            if (!weak.isEmpty()) {
                Map<String, Object> params = new LinkedHashMap<>();
                params.put("gate", Map.of("min_f1", minF1, "min_support", minSupport));
                params.put("reason", "刷新门槛命中类（按最近评测逐类 F1）");
                out.add(strategy("把低 F1 类纳入上线门槛", "这些类 F1 低于 " + minF1 + " 且样本足够，自动断言只会制造误报："
                        + String.join("、", weak) + "。降级为 unclear 转人工，精度换人工量。", "逐类 F1 成绩单",
                        "set_engine_gate", params, "风险类误报下降；对应类召回转为人工兜底", "低"));
            }
        }
        if (ev.get("feedback") instanceof Map<?, ?> fb) {
            double rate = fb.get("falseAlarmRate") instanceof Number x ? x.doubleValue() : -1;
            int reviews = fb.get("reviews") instanceof Number x ? x.intValue() : 0;
            int manual = ev.get("platform") instanceof Map<?, ?> p && p.get("manual") instanceof Number x ? x.intValue() : 0;
            double riskConf = cfg == null ? 0.6 : cfg.path("risk_min_conf").asDouble(0.6);
            double normalConf = cfg == null ? 0.6 : cfg.path("normal_min_conf").asDouble(0.6);
            if (reviews >= 10 && rate >= 0.35) {
                Map<String, Object> params = new LinkedHashMap<>();
                params.put("risk_min_conf", Math.min(0.9, Math.round((riskConf + 0.05) * 100) / 100.0));
                out.add(strategy("收紧风险直出阈值", "复核台账里误报率 " + Math.round(rate * 100) + "%（" + reviews
                        + " 条复核），说明引擎把太多内容直接判成风险：risk_min_conf " + riskConf + " → "
                        + params.get("risk_min_conf") + "，让低置信风险转人工复核而不是直接建 HIGH 单。",
                        "平台复核台账", "set_engine_thresholds", params, "HIGH 单误报下降，转人工量略升", "低"));
            } else if (reviews >= 10 && rate >= 0 && rate <= 0.10 && manual >= thresholds.manualBacklog()) {
                Map<String, Object> params = new LinkedHashMap<>();
                params.put("normal_min_conf", Math.max(0.5, Math.round((normalConf - 0.05) * 100) / 100.0));
                out.add(strategy("放宽 normal 直出阈值", "误报率只有 " + Math.round(rate * 100) + "%，但转人工积压 " + manual
                        + " 条：normal_min_conf " + normalConf + " → " + params.get("normal_min_conf")
                        + "，让更多高置信 normal 直接放行，减轻人工队列。", "平台总览 + 复核台账",
                        "set_engine_thresholds", params, "转人工积压下降；需一周后回看误报率", "中"));
            }
            int withGold = fb.get("withGold") instanceof Number x ? x.intValue() : 0;
            if (withGold < 20) {
                out.add(strategy("复核时补真实标签", "金标用例只有 " + withGold + " 条——门禁的 feedback suite 靠它长肉。"
                        + "建议审核员复核 HIGH/转人工单时填写真实标签（normal/hotblood/instigator/baiter/shill/falseflag），"
                        + "控制面同步后自动变成回归用例。", "平台复核台账", "guidance", new LinkedHashMap<>(),
                        "金标用例增长，门禁覆盖真实业务分布", "无"));
            }
        }
        if (ev.get("gate") instanceof JsonNode g && g.path("lastRun").hasNonNull("new_failed")
                && g.path("lastRun").path("new_failed").asInt(0) > 0) {
            Map<String, Object> params = new LinkedHashMap<>();
            params.put("suite", "feedback");
            params.put("target", "rag");
            params.put("limit", 0);
            out.add(strategy("复跑 feedback 门禁确认退化", "最近一轮门禁有 " + g.path("lastRun").path("new_failed").asInt(0)
                    + " 条新金标未通过——先用生产配置复跑一轮，排除采样噪声后再决定是否迭代引擎。",
                    "门禁最近报告", "rerun_regression", params, "确认是真退化还是 LLM 采样翻转", "无"));
        }
        if (ev.get("engineHealth") instanceof Map<?, ?> h) {
            String ds = String.valueOf(h.get("dataset"));
            Map<String, Object> params = new LinkedHashMap<>();
            if ("v2".equals(ds)) {
                out.add(strategy("核对 v2 证据池是否经过口径对齐", "引擎当前数据基座是 v2。2026-11-26 实测：五席扩编与原标注口径不一致，"
                        + "v2 证据池在旧 108 条基准上只有 48%（v1 证据池 68%）。若还没做人工抽验与口径对齐，建议切回 v1（RAG_DATASET=v1）。",
                        "引擎自检 + corpus/数据扩编报告.md", "guidance", params, "避免把带偏的证据池留在生产", "高"));
            } else {
                out.add(strategy("推进人工抽验再切 v2 证据池", "证据池留在 v1 是对的（同日复测 67.6%）；v2 数据基座（2826 条）已就位，"
                        + "但五席 red 82 条 + 仲裁定案 98 条尚未抽验、与原标注口径未对齐。抽验改判后重跑 eval_v2，"
                        + "旧 108 条子集回到 ≥ 同日基线再切。", "引擎自检 + corpus/数据扩编报告.md", "guidance", params,
                        "数据扩编真正转化为线上收益的前置条件", "无"));
            }
        }
        return out;
    }

    // ---------- AI 建议（证据包 → GLM → 白名单动作） ----------

    public List<Map<String, Object>> aiStrategies(Map<String, Object> ev, List<Map<String, Object>> rules) {
        Set<String> seen = new java.util.HashSet<>();
        for (Map<String, Object> r : rules) {
            seen.add(r.get("action") + "|" + r.get("params"));
        }
        List<Map<String, Object>> out = new ArrayList<>();
        try {
            String sys = "你是内容风控算法顾问。基于【质量证据】给出提升检测准确率的可执行策略，只输出 JSON 对象："
                    + "{\"strategies\":[{\"title\":\"...\",\"rationale\":\"...\",\"action\":\"" + String.join("|", ACTIONS)
                    + "\",\"params\":{},\"expected\":\"...\",\"risk\":\"低|中|高\"}]}。最多 3 条，按预期收益排序；"
                    + "数字只能引用证据里的；action 只能从白名单选；没有把握的写成 guidance。";
            String user = "【质量证据】\n" + Jsons.write(compact(ev)) + "\n\n【已由规则给出的建议（不要重复）】\n"
                    + Jsons.write(rules.stream().map(r -> r.get("title")).toList());
            JsonNode n = Jsons.extractObject(glm.chat(
                    List.of(Jsons.msg("system", sys), Jsons.msg("user", user)), 0.2));
            if (n == null) {
                return out;
            }
            for (JsonNode s : n.path("strategies")) {
                String action = s.path("action").asText("guidance");
                if (!ACTIONS.contains(action)) {
                    action = "guidance";
                }
                Map<String, Object> params = Jsons.toMap(s.path("params"));
                String key = action + "|" + params;
                if (!seen.add(key) || out.size() >= 3) {
                    continue;
                }
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("title", s.path("title").asText("（未命名策略）"));
                m.put("rationale", s.path("rationale").asText(""));
                m.put("evidence", "AI 综合判断（证据包）");
                m.put("action", action);
                m.put("params", params);
                m.put("expected", s.path("expected").asText(""));
                m.put("risk", s.path("risk").asText("中"));
                m.put("source", "ai");
                out.add(m);
            }
        } catch (Exception e) {
            log.warn("[策略顾问] AI 建议生成失败，只给规则建议：{}", e.getMessage());
        }
        return out;
    }

    private static Map<String, Object> strategy(String title, String rationale, String evidence, String action,
                                                Map<String, Object> params, String expected, String risk) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("title", title);
        m.put("rationale", rationale);
        m.put("evidence", evidence);
        m.put("action", action);
        m.put("params", params);
        m.put("expected", expected);
        m.put("risk", risk);
        m.put("source", "rule");
        return m;
    }

    private static Object safe(Supplier<Object> s) {
        try {
            return s.get();
        } catch (Exception e) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("unavailable", e.getMessage() == null ? e.toString() : e.getMessage());
            return m;
        }
    }
}
