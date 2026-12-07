package com.yqing.assistant;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** JSON 工具：模型输出容错解析（代码块 / 前后缀 / 野格式都尽量救回来）。 */
public final class Jsons {

    public static final ObjectMapper OM = new ObjectMapper();

    private Jsons() {}

    /** 三层尝试：直接解析 → 截取首个 { 到最后一个 }。都不是 JSON 时抛 IllegalArgumentException。 */
    public static JsonNode extract(String raw) throws Exception {
        if (raw == null || raw.isBlank()) {
            throw new IllegalArgumentException("模型返回空内容");
        }
        String s = raw.trim();
        try {
            return OM.readTree(s);
        } catch (Exception ignored) {
            // 继续尝试
        }
        int f = s.indexOf('{');
        int l = s.lastIndexOf('}');
        if (f >= 0 && l > f) {
            return OM.readTree(s.substring(f, l + 1));
        }
        throw new IllegalArgumentException("模型未返回合法 JSON：" + s.substring(0, Math.min(120, s.length())));
    }

    /** 非对象（模型直接吐了一段纯文本）→ null，由调用方当作最终回答 */
    public static JsonNode extractObject(String raw) throws Exception {
        JsonNode n = extract(raw);
        return n != null && n.isObject() ? n : null;
    }

    public static Map<String, Object> toMap(JsonNode n) {
        if (n == null || n.isNull() || !n.isObject()) {
            return new LinkedHashMap<>();
        }
        return OM.convertValue(n, new TypeReference<LinkedHashMap<String, Object>>() {});
    }

    public static List<String> toStrings(JsonNode n) {
        List<String> out = new ArrayList<>();
        if (n != null && n.isArray()) {
            n.forEach(x -> out.add(x.asText()));
        }
        return out;
    }

    public static String write(Object o) {
        try {
            return OM.writeValueAsString(o);
        } catch (Exception e) {
            return String.valueOf(o);
        }
    }

    public static Map<String, String> msg(String role, String content) {
        Map<String, String> m = new LinkedHashMap<>();
        m.put("role", role);
        m.put("content", content);
        return m;
    }

    public static String abbreviate(String s, int max) {
        if (s == null) {
            return "";
        }
        return s.length() <= max ? s : s.substring(0, max) + "…(截断)";
    }
}
