package com.yqing.assistant;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 预警阈值的运行时可调版（application.yml 仍是缺省值来源）。
 * 小助手「策略顾问 → 应用」改的是这里：立即生效 + 落盘 data/alert-thresholds.json（重启不丢）。
 * 纪律：值域校验 0~100000；落盘失败只告警不回滚内存值（下一次重启回落到上次成功落盘的值）。
 */
@Slf4j
@Component
public class AlertThresholds {

    public static final Map<String, String> RULES = Map.of(
            "HIGH_SPIKE", "24h 内 HIGH 工单数 ≥ 阈值触发 WARN",
            "MANUAL_BACKLOG", "转人工积压 ≥ 阈值触发 WARN",
            "MISJUDGE_BURST", "误报标记累计 ≥ 阈值触发 INFO");

    private final Path store;
    private volatile int highSpike;
    private volatile int manualBacklog;
    private volatile int misjudge;

    public AlertThresholds(@Value("${alert.high-spike-threshold}") int highSpike,
                           @Value("${alert.manual-backlog-threshold}") int manualBacklog,
                           @Value("${alert.misjudge-threshold}") int misjudge,
                           @Value("${assistant.threshold-store:data/alert-thresholds.json}") String storePath) {
        this.highSpike = highSpike;
        this.manualBacklog = manualBacklog;
        this.misjudge = misjudge;
        this.store = Paths.get(storePath);
        load();
    }

    private void load() {
        if (!Files.exists(store)) {
            return;
        }
        try {
            JsonNode n = new ObjectMapper().readTree(Files.readString(store, StandardCharsets.UTF_8));
            highSpike = n.path("HIGH_SPIKE").asInt(highSpike);
            manualBacklog = n.path("MANUAL_BACKLOG").asInt(manualBacklog);
            misjudge = n.path("MISJUDGE_BURST").asInt(misjudge);
            log.info("[预警阈值] 已从 {} 恢复：{}", store, snapshot());
        } catch (Exception e) {
            log.warn("[预警阈值] 恢复失败，沿用 yml 缺省：{}", e.getMessage());
        }
    }

    public int highSpike() { return highSpike; }

    public int manualBacklog() { return manualBacklog; }

    public int misjudge() { return misjudge; }

    public Map<String, Object> snapshot() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("HIGH_SPIKE", highSpike);
        m.put("MANUAL_BACKLOG", manualBacklog);
        m.put("MISJUDGE_BURST", misjudge);
        return m;
    }

    /** 调整单条规则阈值：立即生效 + 落盘。非法规则/值域抛 IllegalArgumentException。 */
    public synchronized int set(String rule, int value) {
        if (!RULES.containsKey(rule)) {
            throw new IllegalArgumentException("未知规则：" + rule + "（可选 " + String.join("/", RULES.keySet()) + "）");
        }
        if (value < 0 || value > 100000) {
            throw new IllegalArgumentException("阈值需在 0~100000：" + value);
        }
        switch (rule) {
            case "HIGH_SPIKE" -> highSpike = value;
            case "MANUAL_BACKLOG" -> manualBacklog = value;
            case "MISJUDGE_BURST" -> misjudge = value;
            default -> throw new IllegalArgumentException("未知规则：" + rule);
        }
        persist();
        return value;
    }

    private void persist() {
        try {
            Files.createDirectories(store.getParent() == null ? Paths.get(".") : store.getParent());
            Files.writeString(store, Jsons.write(snapshot()), StandardCharsets.UTF_8);
        } catch (Exception e) {
            log.warn("[预警阈值] 落盘失败（内存值已生效）：{}", e.getMessage());
        }
    }
}
