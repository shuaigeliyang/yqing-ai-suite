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

/**
 * 清源云控制面客户端（:8700，可选）：租户用量报表 / 数据飞轮同步。
 * 未配置 CLOUD_ADMIN_TOKEN 时 enabled()=false，相关能力在小助手里显示「未接入」而不是报错。
 */
@Slf4j
@Service
public class CloudApi {

    private final RestTemplate rest;
    private final String baseUrl;
    private final String adminToken;

    public CloudApi(@Qualifier("cloudRest") RestTemplate rest,
                    @Value("${cloud.base-url}") String baseUrl,
                    @Value("${cloud.admin-token:}") String adminToken) {
        this.rest = rest;
        this.baseUrl = baseUrl;
        this.adminToken = adminToken == null ? "" : adminToken.trim();
    }

    public boolean enabled() {
        return !adminToken.isBlank();
    }

    public JsonNode usageSummary(String month) {
        return get("/v1/admin/usage/summary?month=" + month);
    }

    public JsonNode feedbackStats() {
        return get("/v1/admin/feedback/stats");
    }

    /** 同步复核金标并跑门禁（数据飞轮）：true=同步后立刻跑一轮 feedback suite */
    public JsonNode syncFeedback(boolean runGate) {
        HttpHeaders h = admin();
        h.setContentType(MediaType.APPLICATION_JSON);
        try {
            JsonNode n = rest.exchange(baseUrl + "/v1/admin/feedback/sync?runGate=" + runGate, HttpMethod.POST,
                    new HttpEntity<>(h), JsonNode.class).getBody();
            return unwrap(n);
        } catch (RestClientException e) {
            throw new IllegalStateException("控制面不可达：" + e.getMessage());
        }
    }

    private JsonNode get(String path) {
        try {
            return unwrap(rest.exchange(baseUrl + path, HttpMethod.GET, new HttpEntity<>(admin()), JsonNode.class).getBody());
        } catch (RestClientException e) {
            throw new IllegalStateException("控制面不可达：" + e.getMessage());
        }
    }

    private HttpHeaders admin() {
        HttpHeaders h = new HttpHeaders();
        h.set("X-Admin-Token", adminToken);
        return h;
    }

    private static JsonNode unwrap(JsonNode n) {
        if (n == null) {
            throw new IllegalStateException("控制面空响应");
        }
        if (n.has("code") && n.path("code").asInt(0) != 0) {
            throw new IllegalStateException("控制面业务错误：" + n.path("msg").asText());
        }
        return n.path("data").isMissingNode() ? n : n.path("data");
    }
}
