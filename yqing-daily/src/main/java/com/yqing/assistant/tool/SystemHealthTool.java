package com.yqing.assistant.tool;

import com.fasterxml.jackson.databind.JsonNode;
import com.yqing.assistant.Jsons;
import com.yqing.assistant.Tool;
import com.yqing.assistant.ToolContext;
import com.yqing.assistant.ToolResult;
import com.yqing.client.CloudApi;
import com.yqing.client.EngineApi;
import com.yqing.client.PlatformApi;
import com.yqing.client.RegressApi;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** 四系统健康全景（只读）：平台自探三件套 + 引擎自检（数据基座/索引/策略）+ 门禁 suite 规模 + 控制面接入状态。 */
@Component
@RequiredArgsConstructor
public class SystemHealthTool implements Tool {

    private final PlatformApi platform;
    private final EngineApi engine;
    private final RegressApi regress;
    private final CloudApi cloud;

    @Override
    public String name() {
        return "system_health";
    }

    @Override
    public String description() {
        return "四系统健康全景：引擎/平台/日报/门禁是否在线与响应毫秒，引擎数据基座与索引规模、策略版本、门槛命中类，门禁各评测集用例数";
    }

    @Override
    public ToolResult execute(Map<String, Object> args, ToolContext ctx) {
        List<Map<String, Object>> services = new ArrayList<>();
        StringBuilder sb = new StringBuilder("系统健康：");
        try {
            for (JsonNode s : platform.data("/api/system/health")) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("name", s.path("name").asText());
                m.put("up", s.path("up").asBoolean(false));
                m.put("latencyMs", s.path("latencyMs").asLong(-1));
                services.add(m);
                sb.append("\n- ").append(m.get("name")).append(m.get("up").equals(true)
                        ? " 在线 " + m.get("latencyMs") + "ms" : " 不可达");
            }
        } catch (IllegalStateException e) {
            sb.append("\n- 业务平台不可达（").append(e.getMessage()).append("），其余服务无法经平台探活");
        }
        Map<String, Object> eng = new LinkedHashMap<>();
        try {
            JsonNode h = engine.health();
            eng.put("status", h.path("status").asText(""));
            eng.put("dataset", h.path("dataset").asText(""));
            eng.put("datasetRows", h.path("datasetRows").asInt(0));
            eng.put("indexRows", h.hasNonNull("indexRows") ? h.get("indexRows").asInt() : null);
            eng.put("indexState", h.path("indexState").asText(""));
            eng.put("embedModel", h.path("embedModel").asText(""));
            eng.put("policyVersion", h.path("policyVersion").asText(""));
            eng.put("k", h.path("k").asInt(0));
            eng.put("gatedClasses", h.path("gatedClasses").toString());
            eng.put("model", h.path("model").asText(""));
            sb.append("\n- 检测引擎自检：数据基座 ").append(eng.get("dataset")).append("（").append(eng.get("datasetRows"))
              .append(" 条），索引 ").append(eng.get("indexRows") == null ? "冷（首次调用时构建）" : eng.get("indexRows") + " 条")
              .append("，嵌入 ").append(eng.get("embedModel")).append("，策略 ").append(eng.get("policyVersion"))
              .append("，k=").append(eng.get("k")).append("，门槛命中类 ").append(eng.get("gatedClasses"))
              .append("，判定模型 ").append(eng.get("model"));
        } catch (IllegalStateException e) {
            eng.put("error", e.getMessage());
            sb.append("\n- 检测引擎不可达：").append(e.getMessage());
        }
        Map<String, Object> gate = new LinkedHashMap<>();
        try {
            JsonNode suites = regress.suites();
            suites.fields().forEachRemaining(e -> gate.put(e.getKey(), e.getValue().asInt(0)));
            sb.append("\n- 回归门禁在线，评测集规模：").append(gate);
        } catch (IllegalStateException e) {
            gate.put("error", e.getMessage());
            sb.append("\n- 回归门禁不可达：").append(e.getMessage());
        }
        sb.append("\n- 清源云控制面：").append(cloud.enabled() ? "已配置管理令牌（用量/飞轮可查）" : "未配置管理令牌（用量报表不可用）");
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("services", services);
        data.put("engine", eng);
        data.put("gate", gate);
        data.put("cloudEnabled", cloud.enabled());
        return ToolResult.card("health", "四系统健康全景", data, sb.toString());
    }
}
