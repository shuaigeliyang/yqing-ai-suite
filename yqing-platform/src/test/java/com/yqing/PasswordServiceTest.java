package com.yqing;

import com.yqing.common.PasswordService;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** 口令哈希策略：新口令 BCrypt；存量 SHA-256 首次登录迁移。 */
@DisplayName("口令策略 PasswordService")
class PasswordServiceTest {

    private final PasswordService svc = new PasswordService();

    @Test
    @DisplayName("encode 产出 BCrypt 且可校验")
    void bcryptEncode() {
        String hash = svc.encode("admin123");
        assertTrue(svc.isBcrypt(hash), "应为 $2 前缀: " + hash);
        assertTrue(svc.matchesBcrypt("admin123", hash));
        assertFalse(svc.matchesBcrypt("wrong", hash));
    }

    @Test
    @DisplayName("同口令两次编码盐不同（自带随机盐）")
    void salted() {
        assertNotEquals(svc.encode("same"), svc.encode("same"));
    }

    @Test
    @DisplayName("存量 SHA-256：校验通过且标记需重哈希")
    void legacyMigration() {
        String legacy = svc.sha256("admin123");
        PasswordService.VerifyResult vr = svc.verify("admin123", legacy);
        assertTrue(vr.matched());
        assertTrue(vr.needsRehash());
    }

    @Test
    @DisplayName("BCrypt 存量：校验通过且不重复重哈希")
    void bcryptNoRehash() {
        String hash = svc.encode("admin123");
        PasswordService.VerifyResult vr = svc.verify("admin123", hash);
        assertTrue(vr.matched());
        assertFalse(vr.needsRehash());
    }

    @Test
    @DisplayName("错误口令 / 空哈希：不通过且不重哈希")
    void reject() {
        PasswordService.VerifyResult bad = svc.verify("nope", svc.sha256("admin123"));
        assertFalse(bad.matched());
        assertFalse(bad.needsRehash());

        PasswordService.VerifyResult none = svc.verify("x", null);
        assertFalse(none.matched());
        assertEquals("正常表达", com.yqing.service.RiskPolicy.labelZh("normal"));
    }
}
