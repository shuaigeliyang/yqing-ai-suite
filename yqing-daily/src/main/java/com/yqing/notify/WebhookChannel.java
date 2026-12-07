package com.yqing.notify;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.yqing.entity.AlertRecord;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestTemplate;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Webhook 渠道：POST JSON 告警报文，连接 2s / 读取 5s 超时。
 *
 * 签名：配置了 notify.webhook.secret 时，附 X-YQ-Timestamp + X-YQ-Signature
 * （HMAC-SHA256(secret, timestamp + "." + body)），接收方可验真与防重放。
 * 默认关闭（notify.webhook.enable=false），关闭时不注册本 Bean，行为与升级前完全一致。
 */
@Slf4j
@Component
@ConditionalOnProperty(prefix = "notify.webhook", name = "enable", havingValue = "true")
public class WebhookChannel implements NotifyChannel {

    private final RestTemplate rest;
    private final ObjectMapper om;
    private final String url;
    private final String secret;

    public WebhookChannel(@Value("${notify.webhook.url}") String url,
                          @Value("${notify.webhook.secret:}") String secret,
                          ObjectMapper om) {
        SimpleClientHttpRequestFactory f = new SimpleClientHttpRequestFactory();
        f.setConnectTimeout(2000);
        f.setReadTimeout(5000);
        this.rest = new RestTemplate(f);
        this.om = om;
        this.url = url;
        this.secret = secret == null ? "" : secret.trim();
    }

    @Override
    public String name() {
        return "webhook";
    }

    @Override
    public boolean send(AlertRecord a) {
        if (url == null || url.isBlank()) {
            log.warn("[notify] webhook 已启用但未配置 url，跳过推送");
            return false;
        }
        try {
            Map<String, Object> payload = new LinkedHashMap<>();
            payload.put("event", "alert.opened");
            payload.put("rule", a.getRuleCode());
            payload.put("level", a.getLevel());
            payload.put("message", a.getMessage());
            payload.put("statValue", a.getStatValue());
            payload.put("threshold", a.getThreshold());
            payload.put("reportId", a.getReportId());
            payload.put("createdAt", a.getCreatedAt() == null ? null : a.getCreatedAt().toString());
            String body = om.writeValueAsString(payload);

            HttpHeaders headers = new HttpHeaders();
            headers.setContentType(MediaType.APPLICATION_JSON);
            if (!secret.isEmpty()) {
                String ts = String.valueOf(Instant.now().getEpochSecond());
                headers.set("X-YQ-Timestamp", ts);
                headers.set("X-YQ-Signature", hmac(secret, ts + "." + body));
            }
            rest.postForObject(url, new HttpEntity<>(body, headers), String.class);
            log.info("[notify] webhook 推送成功 rule={} level={}", a.getRuleCode(), a.getLevel());
            return true;
        } catch (Exception e) {
            log.warn("[notify] webhook 推送失败（不影响主流程）: {}", e.getMessage());
            return false;
        }
    }

    static String hmac(String secret, String data) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            return HexFormat.of().formatHex(mac.doFinal(data.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException("HMAC-SHA256 不可用", e);
        }
    }
}
