package com.yqing.assistant;

import java.util.Map;

/**
 * 小助手工具（能力原子）：一个工具 = 对四个系统（引擎 / 平台 / 门禁 / 日报）的一次查询或动作。
 *
 * 协议：模型输出 {"type":"tool","tool":name,"arguments":{...}} → 编排器找到 Tool 执行 →
 * 结果的 summary 回灌给模型、card 交给前端渲染。
 * 纪律：工具自己不编数字——summary 里的每个数字都来自下游响应或本地库。
 */
public interface Tool {

    /** 工具名（模型调用用的标识，kebab/snake 风格保持稳定） */
    String name();

    /** 一句话说明（进 prompt 的工具目录） */
    String description();

    /** 参数说明：参数名 → 「类型：说明」（有序，可省的标"可省"） */
    default Map<String, String> params() {
        return Map.of();
    }

    /** 写操作（会产生业务后果：建单 / 生成日报 / 跑门禁）——prompt 里要求「用户明确要求才调用」 */
    default boolean write() {
        return false;
    }

    /** 长耗时 → 进任务中心异步执行（前端轮询进度），不阻塞对话 */
    default boolean longRunning() {
        return false;
    }

    ToolResult execute(Map<String, Object> args, ToolContext ctx) throws Exception;

    // ---------- 参数解析（模型给的参数类型不稳定：数字可能是字符串，统一容错） ----------

    default String str(Map<String, Object> args, String key, String def) {
        Object v = args == null ? null : args.get(key);
        return v == null || String.valueOf(v).isBlank() ? def : String.valueOf(v).trim();
    }

    default int num(Map<String, Object> args, String key, int def, int min, int max) {
        Object v = args == null ? null : args.get(key);
        if (v == null || String.valueOf(v).isBlank()) {
            return def;
        }
        try {
            int n = (int) Math.round(Double.parseDouble(String.valueOf(v)));
            return Math.max(min, Math.min(max, n));
        } catch (NumberFormatException e) {
            return def;
        }
    }

    default String paramSpec() {
        if (params().isEmpty()) {
            return "（无参数）";
        }
        StringBuilder sb = new StringBuilder();
        params().forEach((k, v) -> sb.append(sb.length() == 0 ? "" : "；").append(k).append('=').append(v));
        return sb.toString();
    }
}
