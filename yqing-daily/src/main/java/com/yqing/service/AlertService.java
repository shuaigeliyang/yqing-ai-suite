package com.yqing.service;

import com.yqing.assistant.AlertThresholds;
import com.yqing.client.PlatformClient;
import com.yqing.entity.AlertRecord;
import com.fasterxml.jackson.databind.JsonNode;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.List;

/**
 * 预警规则引擎：对平台快照做逐条规则评估。
 * 规则失败只记告警、不阻断日报生成——告警是日报的一部分，不是日报的前提。
 * 阈值来自 AlertThresholds（yml 缺省 + 运行时可调：小助手「策略顾问 → 应用」改的就是它）。
 */
@Service
@RequiredArgsConstructor
public class AlertService {

    private final AlertThresholds thresholds;

    /** @param highInWindow 24h 窗口内 HIGH 工单数（由日报服务聚合，规则引擎只做判断） */
    public List<AlertRecord> evaluate(PlatformClient.Snapshot snap, int highInWindow) {
        List<AlertRecord> alerts = new ArrayList<>();
        int highSpikeThreshold = thresholds.highSpike();
        int manualBacklogThreshold = thresholds.manualBacklog();
        int misjudgeThreshold = thresholds.misjudge();

        // R0：平台整体不可达——没有数据可比，先报基础设施故障
        if (snap == null) {
            alerts.add(build("PLATFORM_DOWN", "CRITICAL", "业务平台不可达，今日日报为降级报告", null, null));
            return alerts;
        }

        JsonNode ov = snap.overview();

        // R1：检测引擎离线（联动平台健康探针）
        if (!ov.path("engineUp").asBoolean(false)) {
            alerts.add(build("ENGINE_DOWN", "CRITICAL", "检测引擎离线：平台已降级转人工，新上报内容堆积在人工队列", null, null));
        }

        // R2：24h HIGH 风险工单突增
        int high = highInWindow;
        if (high >= highSpikeThreshold) {
            alerts.add(build("HIGH_SPIKE", "WARN",
                    String.format("24h 内 HIGH 风险工单 %d 条（阈值 %d）：疑似水军/钓鱼/反串集中出现，建议优先复核",
                            high, highSpikeThreshold), high, highSpikeThreshold));
        }

        // R3：转人工积压
        int manual = ov.path("manual").asInt(0);
        if (manual >= manualBacklogThreshold) {
            alerts.add(build("MANUAL_BACKLOG", "WARN",
                    String.format("转人工队列积压 %d 条（阈值 %d）：引擎存疑内容待人工消化，注意审核人力排班",
                            manual, manualBacklogThreshold), manual, manualBacklogThreshold));
        }

        // R4：误报标记累积（模型质量预警 → 触发语料回流）
        int misjudge = ov.path("misjudge").asInt(0);
        if (misjudge >= misjudgeThreshold) {
            alerts.add(build("MISJUDGE_BURST", "INFO",
                    String.format("累计误报标记 %d 条（阈值 %d）：建议导出误报语料回流算法组，驱动下一轮引擎迭代",
                            misjudge, misjudgeThreshold), misjudge, misjudgeThreshold));
        }

        return alerts;
    }

    private AlertRecord build(String rule, String level, String message, Integer value, Integer threshold) {
        AlertRecord a = new AlertRecord();
        a.setRuleCode(rule);
        a.setLevel(level);
        a.setMessage(message);
        a.setStatValue(value);
        a.setThreshold(threshold);
        a.setStatus("OPEN");
        return a;
    }
}
