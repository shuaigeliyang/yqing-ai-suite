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
import org.springframework.web.client.HttpStatusCodeException;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestTemplate;

import java.nio.charset.StandardCharsets;
import java.util.Map;

/**
 * 业务平台通用 API 客户端（小助手 / 导出用）。
 * 与 ReportService 用的 PlatformClient 分开：那边一天一跑、每次独立登录；这边一轮对话可能连打几个接口，
 * 所以 token 缓存 20 分钟，401 自动重登一次。服务账号仍是 auditor（最小权限）。
 */
@Slf4j
@Service
public class PlatformApi {

    private static final long TOKEN_TTL_MS = 20 * 60 * 1000L;

    private final RestTemplate rest;
    private final String baseUrl;
    private final String username;
    private final String password;
    private volatile String token = "";
    private volatile long tokenUntil;

    public PlatformApi(@Qualifier("platformRest") RestTemplate rest,
                       @Value("${platform.base-url}") String baseUrl,
                       @Value("${platform.username}") String username,
                       @Value("${platform.password}") String password) {
        this.rest = rest;
        this.baseUrl = baseUrl;
        this.username = username;
        this.password = password;
    }

    /** GET 返回整个响应体（含 code/msg/data）；业务错误（code≠0）或网络错误统一抛 IllegalStateException */
    public JsonNode get(String path) {
        return exchange(path, HttpMethod.GET, null);
    }

    /** GET 直接取 data 节点 */
    public JsonNode data(String path) {
        return get(path).path("data");
    }

    public JsonNode post(String path, Object body) {
        return exchange(path, HttpMethod.POST, body);
    }

    public byte[] getBytes(String path) {
        HttpHeaders h = new HttpHeaders();
        h.setBearerAuth(login());
        try {
            byte[] body = rest.exchange(baseUrl + path, HttpMethod.GET, new HttpEntity<>(h), byte[].class).getBody();
            return body == null ? new byte[0] : body;
        } catch (HttpStatusCodeException e) {
            throw new IllegalStateException("平台 HTTP " + e.getStatusCode().value() + "：" + brief(e));
        } catch (RestClientException e) {
            throw new IllegalStateException("平台不可达：" + e.getMessage());
        }
    }

    private JsonNode exchange(String path, HttpMethod method, Object body) {
        try {
            return doExchange(path, method, body, false);
        } catch (IllegalStateException e) {
            if (e.getMessage() != null && e.getMessage().startsWith("平台 HTTP 401")) {
                token = "";
                tokenUntil = 0;
                return doExchange(path, method, body, true);
            }
            throw e;
        }
    }

    private JsonNode doExchange(String path, HttpMethod method, Object body, boolean retried) {
        HttpHeaders h = new HttpHeaders();
        h.setBearerAuth(login());
        if (body != null) {
            h.setContentType(MediaType.APPLICATION_JSON);
        }
        JsonNode n;
        try {
            n = rest.exchange(baseUrl + path, method, new HttpEntity<>(body, h), JsonNode.class).getBody();
        } catch (HttpStatusCodeException e) {
            throw new IllegalStateException("平台 HTTP " + e.getStatusCode().value() + "：" + brief(e));
        } catch (RestClientException e) {
            throw new IllegalStateException("平台不可达：" + e.getMessage());
        }
        if (n == null) {
            throw new IllegalStateException("平台空响应：" + path);
        }
        if (n.has("code") && n.path("code").asInt(0) != 0) {
            if (retried) {
                throw new IllegalStateException("平台业务错误：" + n.path("msg").asText());
            }
            throw new IllegalStateException("平台 HTTP 401：登录态失效");
        }
        return n;
    }

    private synchronized String login() {
        if (!token.isBlank() && System.currentTimeMillis() < tokenUntil) {
            return token;
        }
        Map<String, String> body = Map.of("username", username, "password", password);
        HttpHeaders h = new HttpHeaders();
        h.setContentType(MediaType.APPLICATION_JSON);
        JsonNode resp;
        try {
            resp = rest.exchange(baseUrl + "/api/auth/login", HttpMethod.POST, new HttpEntity<>(body, h),
                    JsonNode.class).getBody();
        } catch (RestClientException e) {
            throw new IllegalStateException("平台登录失败（不可达）：" + e.getMessage());
        }
        String t = resp == null ? "" : resp.path("data").path("token").asText("");
        if (t.isBlank()) {
            throw new IllegalStateException("平台登录失败：" + (resp == null ? "空响应" : resp.path("msg").asText()));
        }
        token = t;
        tokenUntil = System.currentTimeMillis() + TOKEN_TTL_MS;
        return t;
    }

    private static String brief(HttpStatusCodeException e) {
        String b = e.getResponseBodyAsString(StandardCharsets.UTF_8);
        String one = b == null ? "" : b.replaceAll("\\s+", " ");
        return one.substring(0, Math.min(160, one.length()));
    }
}
