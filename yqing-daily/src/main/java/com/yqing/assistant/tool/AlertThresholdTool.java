package com.yqing.assistant.tool;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.yqing.assistant.AlertThresholds;
import com.yqing.assistant.Tool;
import com.yqing.assistant.ToolContext;
import com.yqing.assistant.ToolResult;
import com.yqing.entity.AlertRecord;
import com.yqing.mapper.AlertRecordMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.TreeMap;

/** 预警阈值与近 7 日触发情况（只读）：配合「策略顾问 → 应用」做阈值的依据展示。 */
@Component
@RequiredArgsConstructor
public class AlertThresholdTool implements Tool {

    private final AlertThresholds thresholds;
    private final AlertRecordMapper alertMapper;

    @Override
    public String name() {
        return "get_alert_thresholds";
    }

    @Override
    public String description() {
        return "日报预警三条规则的当前阈值（HIGH_SPIKE / MANUAL_BACKLOG / MISJUDGE_BURST）与近 7 天各规则触发次数";
    }

    @Override
    public ToolResult execute(Map<String, Object> args, ToolContext ctx) {
        Map<String, Object> cur = thresholds.snapshot();
        Map<String, Integer> fired = new TreeMap<>();
        for (AlertRecord a : alertMapper.selectList(new QueryWrapper<AlertRecord>()
                .ge("created_at", LocalDateTime.now().minusDays(7)))) {
            fired.merge(a.getRuleCode(), 1, Integer::sum);
        }
        Map<String, Object> rules = new LinkedHashMap<>();
        StringBuilder sb = new StringBuilder("预警阈值（近 7 天触发次数）：");
        AlertThresholds.RULES.forEach((code, desc) -> {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("threshold", cur.get(code));
            m.put("fired7d", fired.getOrDefault(code, 0));
            m.put("desc", desc);
            rules.put(code, m);
            sb.append("\n- ").append(code).append("：阈值 ").append(cur.get(code)).append("，近 7 天触发 ")
              .append(fired.getOrDefault(code, 0)).append(" 次（").append(desc).append("）");
        });
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("rules", rules);
        data.put("thresholds", cur);
        return ToolResult.card("thresholds", "预警阈值与近 7 日触发", data, sb.toString());
    }
}
