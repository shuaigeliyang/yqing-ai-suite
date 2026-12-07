package com.yqing.assistant;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** 对话回复的统一形状：{reply, mode, steps, cards, jobId}（/chat 与 /quick 同形，前端一套渲染）。 */
public final class Reply {

    private Reply() {}

    public static Map<String, Object> of(String reply, String mode, List<Map<String, Object>> steps,
                                         List<Map<String, Object>> cards, String jobId) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("reply", reply);
        m.put("mode", mode);
        m.put("steps", steps == null ? List.of() : steps);
        m.put("cards", cards == null ? List.of() : cards);
        m.put("jobId", jobId);
        m.put("at", java.time.LocalDateTime.now().toString());
        return m;
    }

    public static Map<String, Object> text(String reply, String mode) {
        return of(reply, mode, List.of(), List.of(), null);
    }
}
