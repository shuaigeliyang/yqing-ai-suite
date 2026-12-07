package com.yqing.assistant.tool;

import com.yqing.assistant.Jsons;
import com.yqing.assistant.StrategyEvidence;
import com.yqing.assistant.Tool;
import com.yqing.assistant.ToolContext;
import com.yqing.assistant.ToolResult;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** 质量策略顾问（读 + 一次 GLM）：「如何检验得更准」的证据包 → 规则建议 + AI 建议 → 带动作参数的卡片。 */
@Component
@RequiredArgsConstructor
public class QualityStrategyTool implements Tool {

    private final StrategyEvidence evidence;

    @Override
    public String name() {
        return "quality_strategy";
    }

    @Override
    public String description() {
        return "质量策略顾问：汇总平台复核/误报、门禁失败用例、引擎逐类 F1 与当前策略，给出提升检测准确率的可执行策略"
                + "（每条带可一键应用的动作与参数）";
    }

    @Override
    public ToolResult execute(Map<String, Object> args, ToolContext ctx) {
        Map<String, Object> ev = evidence.build();
        List<Map<String, Object>> rules = evidence.ruleStrategies(ev);
        List<Map<String, Object>> ai = evidence.aiStrategies(ev, rules);
        List<Map<String, Object>> all = new ArrayList<>();
        int n = 1;
        for (Map<String, Object> s : rules) {
            s.put("id", "S" + n++);
            all.add(s);
        }
        for (Map<String, Object> s : ai) {
            s.put("id", "S" + n++);
            all.add(s);
        }
        StringBuilder sb = new StringBuilder("质量证据已汇总（平台 / 复核台账 / 门禁 / 引擎逐类 F1 / 当前策略），共给出 ")
                .append(all.size()).append(" 条策略：");
        for (Map<String, Object> s : all) {
            sb.append("\n- ").append(s.get("id")).append("［").append(s.get("source").equals("rule") ? "规则" : "AI").append("·")
              .append(s.get("risk")).append("风险］").append(s.get("title")).append("：").append(s.get("rationale"))
              .append("（动作 ").append(s.get("action")).append(" ").append(s.get("params")).append("；预期：")
              .append(s.get("expected")).append("）");
        }
        sb.append("\n提醒昴君：改阈值/门槛类策略需点卡片上的「应用」按钮，由您确认后生效。");
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("strategies", all);
        data.put("evidence", evidence.compact(ev));
        return ToolResult.card("strategies", "质量策略顾问", data, sb.toString());
    }
}
