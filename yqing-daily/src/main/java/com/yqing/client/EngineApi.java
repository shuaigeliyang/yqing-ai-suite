package com.yqing.client;

import com.fasterxml.jackson.databind.JsonNode;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestTemplate;

import java.util.Map;

/**
 * 检测引擎直连客户端（:8300）：健康自检 / 策略 / 成绩单 / 历史 / 策略下发。
 * 日报此前只经平台间接感知引擎（PlatformClient 的 engineUp 探针）；小助手要回答
 * 「引擎现在什么数据基座、什么门槛、逐类 F1 多少」，所以开这条直连只读通道 + 带口令的配置写入。
 */
@Slf4j
@Service
public class EngineApi {

    private final RestTemplate rest;
    private final String baseUrl;
    private final String adminToken;

    public EngineApi(@Qualifier("engineRest") RestTemplate rest,
                     @Value("${engine.base-url}") String baseUrl,
                     @Value("${engine.admin-token:}") String adminToken) {
        this.rest = rest;
        this.baseUrl = baseUrl;
        this.adminToken = adminToken == null ? "" : adminToken.trim();
    }

    public boolean writable() {
        return !adminToken.isBlank();
    }

    public JsonNode health() {
        return get("/engine/health");
    }

    public JsonNode config() {
        return get("/engine/config");
    }

    public JsonNode metrics() {
        return get("/engine/metrics");
    }

    public JsonNode history(int limit) {
        return get("/engine/history?page=1&size=" + Math.max(1, Math.min(limit, 100)));
    }

    /** 策略热更新（PUT /engine/config，X-Engine-Token）。未配口令 → 引擎 403 → 抛 IllegalStateException。 */
    public JsonNode updateConfig(Map<String, Object> updates) {
        HttpHeaders h = new HttpHeaders();
        h.setContentType(MediaType.APPLICATION_JSON);
        h.set("X-Engine-Token", adminToken);
        try {
            JsonNode n = rest.exchange(baseUrl + "/engine/config", HttpMethod.PUT,
                    new HttpEntity<>(Map.of("updates", updates), h), JsonNode.class).getBody();
            if (n == null || !n.path("ok").asBoolean(false)) {
                throw new IllegalStateException(n == null ? "引擎空响应" : n.path("error").asText("引擎拒绝"));
            }
            return n;
        } catch (RestClientException e) {
            throw new IllegalStateException("引擎配置下发失败：" + e.getMessage());
        }
    }

    private JsonNode get(String path) {
        try {
            JsonNode n = rest.getForObject(baseUrl + path, JsonNode.class);
            if (n == null) {
                throw new IllegalStateException("引擎空响应：" + path);
            }
            return n;
        } catch (RestClientException e) {
            throw new IllegalStateException("引擎不可达：" + e.getMessage());
        }
    }
}
