package com.yqing.assistant;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 工具执行结果。
 *
 * @param ok      是否成功（失败不抛异常，交给模型/前端如实呈现）
 * @param summary 给模型看的文本简报（有界长度，数字保真）
 * @param card    给前端渲染的结构化卡片 {type, title, ...data}，可空
 */
public record ToolResult(boolean ok, String summary, Map<String, Object> card) {

    public static ToolResult text(String summary) {
        return new ToolResult(true, summary, null);
    }

    public static ToolResult card(String type, String title, Map<String, Object> data, String summary) {
        Map<String, Object> c = new LinkedHashMap<>();
        c.put("type", type);
        c.put("title", title);
        if (data != null) {
            c.putAll(data);
        }
        return new ToolResult(true, summary, c);
    }

    public static ToolResult fail(String message) {
        return new ToolResult(false, "操作失败：" + message, null);
    }
}
