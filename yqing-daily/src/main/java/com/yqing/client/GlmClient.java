package com.yqing.client;

import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestTemplate;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * GLM 大模型客户端（日报撰写）。
 * 复用项目② llm_client.py 的实测经验：低温度 + 关闭思考模式 + 有限重试；
 * 与检测引擎同一智谱账号，flash 套餐内零现金成本。
 */
@Service
public class GlmClient {

    private final RestTemplate rest;
    private final String baseUrl;
    private final String apiKey;
    private final String model;
    private final double temperature;

    public GlmClient(@Qualifier("glmRest") RestTemplate rest,
                     @Value("${glm.base-url}") String baseUrl,
                     @Value("${glm.api-key}") String apiKey,
                     @Value("${glm.model}") String model,
                     @Value("${glm.temperature:0.3}") double temperature) {
        this.rest = rest;
        this.baseUrl = baseUrl;
        this.apiKey = apiKey;
        this.model = model;
        this.temperature = temperature;
    }

    public static class GlmException extends RuntimeException {
        public GlmException(String msg, Throwable cause) { super(msg, cause); }
    }

    /** 生成失败抛 GlmException，由调用方走规则模板兜底（评测器/日报器都不因自身故障而放行或空转） */
    public String chat(String system, String user) {
        return chat(List.of(Map.of("role", "system", "content", system),
                           Map.of("role", "user", "content", user)), null);
    }

    /**
     * 多轮消息对话（小助手 ReAct 循环）：messages 元素为 {role: system|user|assistant, content}。
     * temperatureOverride 为空时用配置值。协议与 chat(system,user) 一致：低温度 + 关思考 + 3 次退避重试。
     */
    public String chat(List<Map<String, String>> messages, Double temperatureOverride) {
        if (apiKey == null || apiKey.isBlank()) {
            throw new GlmException("未配置 GLM_API_KEY（环境变量 ZHIPUAI_API_KEY）", null);
        }
        Map<String, Object> body = new HashMap<>();
        body.put("model", model);
        body.put("messages", messages);
        body.put("temperature", temperatureOverride == null ? temperature : temperatureOverride);
        body.put("thinking", Map.of("type", "disabled")); // 日报/小助手都不需要长思考

        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        headers.setBearerAuth(apiKey);
        HttpEntity<Map<String, Object>> entity = new HttpEntity<>(body, headers);

        RuntimeException last = null;
        for (int attempt = 0; attempt < 3; attempt++) {
            try {
                JsonNode resp = rest.postForObject(baseUrl + "/chat/completions", entity, JsonNode.class);
                String content = resp == null ? "" : resp.path("choices").path(0).path("message").path("content").asText("");
                if (!content.isBlank()) {
                    return content;
                }
                last = new GlmException("GLM 返回空内容", null);
            } catch (RuntimeException e) {
                last = e;
            }
            try {
                Thread.sleep(1500L * (attempt + 1));
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
                throw new GlmException("GLM 调用被中断", ie);
            }
        }
        throw new GlmException("GLM 连续调用失败: " + last, last);
    }
}
