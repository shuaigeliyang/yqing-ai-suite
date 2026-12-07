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

import java.util.List;
import java.util.Map;

/**
 * 回归门禁客户端（:8600）：报告列表 / 异步任务 / 质量证据 / 金标用例回流。
 * 门禁与引擎同 venv 直连被测（不绕 HTTP），所以这里只拿「结果」不拿「过程」。
 */
@Slf4j
@Service
public class RegressApi {

    private final RestTemplate rest;
    private final String baseUrl;

    public RegressApi(@Qualifier("regressRest") RestTemplate rest, @Value("${regress.base-url}") String baseUrl) {
        this.rest = rest;
        this.baseUrl = baseUrl;
    }

    public JsonNode reports() {
        return get("/api/reports").path("data");
    }

    public JsonNode suites() {
        return get("/api/suites").path("data");
    }

    public JsonNode evidence(String suite, int limit) {
        return get("/api/evidence?suite=" + suite + "&limit=" + limit).path("data");
    }

    public JsonNode createJob(String target, String suite, int limit) {
        return post("/api/jobs", Map.of("target", target, "suite", suite, "limit", limit)).path("data");
    }

    public JsonNode job(String id) {
        return get("/api/jobs/" + id).path("data");
    }

    /** 金标用例回流（幂等 upsert）：小助手把一条误判样本直接变成门禁用例 */
    public JsonNode addFeedbackCase(String id, String input, String gold, String note) {
        Map<String, Object> row = new java.util.LinkedHashMap<>();
        row.put("id", id);
        row.put("input", input);
        row.put("gold", gold);
        row.put("tags", List.of("assistant"));
        if (note != null && !note.isBlank()) {
            row.put("note", note);
        }
        return post("/api/feedback/cases", Map.of("source", "assistant", "cases", List.of(row))).path("data");
    }

    private JsonNode get(String path) {
        try {
            JsonNode n = rest.getForObject(baseUrl + path, JsonNode.class);
            if (n == null) {
                throw new IllegalStateException("门禁空响应：" + path);
            }
            if (n.has("code") && n.path("code").asInt(0) != 0) {
                throw new IllegalStateException("门禁业务错误：" + n.path("msg").asText());
            }
            return n;
        } catch (RestClientException e) {
            throw new IllegalStateException("门禁不可达：" + e.getMessage());
        }
    }

    private JsonNode post(String path, Object body) {
        HttpHeaders h = new HttpHeaders();
        h.setContentType(MediaType.APPLICATION_JSON);
        try {
            JsonNode n = rest.exchange(baseUrl + path, HttpMethod.POST, new HttpEntity<>(body, h), JsonNode.class).getBody();
            if (n == null) {
                throw new IllegalStateException("门禁空响应：" + path);
            }
            if (n.has("code") && n.path("code").asInt(0) != 0) {
                throw new IllegalStateException("门禁业务错误：" + n.path("msg").asText());
            }
            return n;
        } catch (RestClientException e) {
            throw new IllegalStateException("门禁不可达：" + e.getMessage());
        }
    }
}
