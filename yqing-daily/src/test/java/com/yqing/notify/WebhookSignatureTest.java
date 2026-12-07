package com.yqing.notify;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;

/** Webhook 报文签名：HMAC-SHA256 可复现、随密钥变化、与 RFC 向量一致。 */
@DisplayName("告警推送签名")
class WebhookSignatureTest {

    @Test
    @DisplayName("RFC 4231 测试向量")
    void knownVector() {
        assertEquals("f7bc83f430538424b13298e6aa6fb143ef4d59a14946175997479dbc2d1a3cd8",
                WebhookChannel.hmac("key", "The quick brown fox jumps over the lazy dog"));
    }

    @Test
    @DisplayName("同输入可复现，换密钥签名必变")
    void deterministicAndKeyed() {
        String a = WebhookChannel.hmac("secret-a", "1700000000.{\"rule\":\"HIGH_SPIKE\"}");
        assertEquals(a, WebhookChannel.hmac("secret-a", "1700000000.{\"rule\":\"HIGH_SPIKE\"}"));
        assertNotEquals(a, WebhookChannel.hmac("secret-b", "1700000000.{\"rule\":\"HIGH_SPIKE\"}"));
    }
}
