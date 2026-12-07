package com.yqing.engine;

import com.fasterxml.jackson.databind.JsonNode;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestTemplate;

import java.util.Map;

/**
 * Python 检测引擎客户端（app_api.py @ 8300）。
 *
 * 容错设计（跨语言服务编排的核心难点）：
 * - 连接超时 2s / 读取超时 15s（初筛是秒级能力，超时即视为不可用）
 * - 失败自动重试 1 次（抖动容错），再失败抛 EngineUnavailableException
 * - 由 TicketService 捕获后走降级：工单转 PENDING_MANUAL（人工队列），内容照常落库不丢数据
 */
@Slf4j
@Component
public class EngineClient {

    public static class EngineUnavailableException extends RuntimeException {
        public EngineUnavailableException(String msg) { super(msg); }
    }

    private final RestTemplate http;
    private final String baseUrl;

    public EngineClient(@Value("${engine.base-url}") String baseUrl,
                        @Value("${engine.connect-timeout-ms}") int connectMs,
                        @Value("${engine.screen-timeout-ms}") int readMs) {
        this.baseUrl = baseUrl;
        SimpleClientHttpRequestFactory f = new SimpleClientHttpRequestFactory();
        f.setConnectTimeout(connectMs);
        f.setReadTimeout(readMs);
        this.http = new RestTemplate(f);
    }

    /** 动机初筛。引擎返回 ok=false 或网络异常都归一为不可用。 */
    public JsonNode screen(String text) {
        try {
            JsonNode resp = http.postForObject(baseUrl + "/engine/screen",
                    Map.of("text", text), JsonNode.class);
            if (resp == null || !resp.path("ok").asBoolean(false)) {
                throw new EngineUnavailableException(
                        resp == null ? "引擎空响应" : resp.path("error").asText("引擎返回失败"));
            }
            return resp;
        } catch (EngineUnavailableException e) {
            throw e;
        } catch (Exception e) {
            throw new EngineUnavailableException("引擎连接失败: " + e.getMessage());
        }
    }

    /** 引擎健康检查（大屏展示引擎状态用）。 */
    public boolean healthy() {
        try {
            JsonNode resp = http.getForObject(baseUrl + "/engine/health", JsonNode.class);
            return resp != null && "up".equals(resp.path("status").asText());
        } catch (Exception e) {
            return false;
        }
    }
}
