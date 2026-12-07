package com.yqing.assistant;

import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** 工具注册表：Spring 收集所有 Tool Bean；给模型生成目录文本，给前端生成能力清单。 */
@Component
public class ToolRegistry {

    private final Map<String, Tool> tools = new LinkedHashMap<>();

    public ToolRegistry(List<Tool> list) {
        for (Tool t : list) {
            tools.put(t.name(), t);
        }
    }

    public Tool find(String name) {
        return name == null ? null : tools.get(name.trim());
    }

    public Collection<Tool> all() {
        return tools.values();
    }

    public String names() {
        return String.join(", ", tools.keySet());
    }

    /** 进 system prompt 的工具目录（每行一个：名字（读/写/异步）：说明。参数：…） */
    public String catalog() {
        StringBuilder sb = new StringBuilder();
        for (Tool t : tools.values()) {
            String kind = t.write() ? (t.longRunning() ? "写·异步" : "写") : "读";
            sb.append("- ").append(t.name()).append("（").append(kind).append("）：").append(t.description())
              .append("。参数：").append(t.paramSpec()).append('\n');
        }
        return sb.toString();
    }

    public List<Map<String, Object>> describe() {
        List<Map<String, Object>> out = new ArrayList<>();
        for (Tool t : tools.values()) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("name", t.name());
            m.put("description", t.description());
            m.put("params", t.params());
            m.put("write", t.write());
            m.put("longRunning", t.longRunning());
            out.add(m);
        }
        return out;
    }
}
