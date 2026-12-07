package com.yqing.client;

import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestTemplate;

import java.util.HashMap;
import java.util.Map;

/**
 * 上游平台客户端：服务账号登录 → 拉取大屏总览 + 近期工单。
 * 每次快照独立登录（一天一跑，无需缓存；token 失效问题自然规避）。
 */
@Service
public class PlatformClient {

    private final RestTemplate rest;
    private final String baseUrl;
    private final String username;
    private final String password;

    public PlatformClient(@Qualifier("platformRest") RestTemplate rest,
                          @Value("${platform.base-url}") String baseUrl,
                          @Value("${platform.username}") String username,
                          @Value("${platform.password}") String password) {
        this.rest = rest;
        this.baseUrl = baseUrl;
        this.username = username;
        this.password = password;
    }

    /** 上游平台不可达时抛异常，由调用方进入降级分支 */
    public record Snapshot(JsonNode overview, JsonNode ticketRecords) {}

    public Snapshot snapshot(int ticketSize) {
        String token = login();
        HttpEntity<Void> auth = new HttpEntity<>(bearer(token));

        JsonNode overview = exchange("/api/stats/overview", auth).path("data");

        JsonNode tickets = exchange("/api/tickets?page=1&size=" + ticketSize, auth)
                .path("data").path("records");

        return new Snapshot(overview, tickets);
    }

    private String login() {
        Map<String, String> body = new HashMap<>();
        body.put("username", username);
        body.put("password", password);
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        JsonNode resp = rest.exchange(baseUrl + "/api/auth/login", HttpMethod.POST,
                new HttpEntity<>(body, headers), JsonNode.class).getBody();
        String token = resp.path("data").path("token").asText("");
        if (token.isEmpty()) {
            throw new IllegalStateException("平台登录失败: " + resp.path("msg").asText());
        }
        return token;
    }

    private JsonNode exchange(String path, HttpEntity<?> entity) {
        return rest.exchange(baseUrl + path, HttpMethod.GET, entity, JsonNode.class).getBody();
    }

    private HttpHeaders bearer(String token) {
        HttpHeaders h = new HttpHeaders();
        h.setBearerAuth(token);
        return h;
    }
}
