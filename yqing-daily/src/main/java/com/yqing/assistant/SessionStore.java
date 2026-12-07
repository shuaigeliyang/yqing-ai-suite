package com.yqing.assistant;

import org.springframework.stereotype.Component;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * 会话记忆：每会话保留最近 N 轮「用户问 / 助手答」的最终文本（工具观察不进历史，省 token）。
 * 内存态 + 30 分钟不活跃即过期（懒清理）；单实例口径。
 */
@Component
public class SessionStore {

    private static final long TTL_MS = 30 * 60 * 1000L;

    private static final class Session {
        final Deque<Map<String, String>> msgs = new ArrayDeque<>();
        volatile long touched = System.currentTimeMillis();
    }

    private final ConcurrentHashMap<String, Session> sessions = new ConcurrentHashMap<>();
    private final int maxMessages;

    public SessionStore(AssistantProperties props) {
        this.maxMessages = Math.max(2, props.historyTurns() * 2);
    }

    public List<Map<String, String>> history(String sessionId) {
        cleanup();
        Session s = sessionId == null ? null : sessions.get(sessionId);
        if (s == null) {
            return List.of();
        }
        synchronized (s) {
            return new ArrayList<>(s.msgs);
        }
    }

    public void add(String sessionId, String role, String content) {
        if (sessionId == null || sessionId.isBlank() || content == null || content.isBlank()) {
            return;
        }
        Session s = sessions.computeIfAbsent(sessionId, k -> new Session());
        synchronized (s) {
            s.msgs.addLast(Jsons.msg(role, content));
            while (s.msgs.size() > maxMessages) {
                s.msgs.pollFirst();
            }
            s.touched = System.currentTimeMillis();
        }
    }

    public void clear(String sessionId) {
        sessions.remove(sessionId);
    }

    public int size() {
        cleanup();
        return sessions.size();
    }

    private void cleanup() {
        long now = System.currentTimeMillis();
        sessions.entrySet().removeIf(e -> now - e.getValue().touched > TTL_MS);
    }
}
