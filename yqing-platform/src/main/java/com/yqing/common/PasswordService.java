package com.yqing.common;

import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HexFormat;

/**
 * 口令哈希策略（P0-3 安全收口）：
 *  - 新口令一律 BCrypt（自带随机盐、成本因子 10），不再用无盐 SHA-256；
 *  - 存量账号首次登录走「旧哈希校验 → 通过即重哈希落库」的惰性迁移，不需要停机刷库；
 *  - 旧哈希仅用于兼容识别，不产生新的 SHA-256 落库记录。
 */
@Component
public class PasswordService {

    private static final BCryptPasswordEncoder ENCODER = new BCryptPasswordEncoder();

    /** 新口令编码：BCrypt（$2a$ 前缀，含盐与成本因子）。 */
    public String encode(String raw) {
        return ENCODER.encode(raw);
    }

    /** 是否已是 BCrypt 格式（$2a/$2b/$2y 前缀）。 */
    public boolean isBcrypt(String hash) {
        return hash != null && hash.startsWith("$2");
    }

    public boolean matchesBcrypt(String raw, String hash) {
        return hash != null && ENCODER.matches(raw, hash);
    }

    /** 旧版无盐 SHA-256，仅用于存量账号兼容校验。 */
    public String sha256(String raw) {
        try {
            byte[] d = MessageDigest.getInstance("SHA-256").digest(raw.getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(d);
        } catch (Exception e) {
            throw new IllegalStateException("SHA-256 不可用", e);
        }
    }

    /** 校验结果：matched=是否通过；needsRehash=通过但仍是旧哈希，调用方应立即重哈希。 */
    public record VerifyResult(boolean matched, boolean needsRehash) {}

    public VerifyResult verify(String raw, String storedHash) {
        if (storedHash == null) {
            return new VerifyResult(false, false);
        }
        if (isBcrypt(storedHash)) {
            return new VerifyResult(matchesBcrypt(raw, storedHash), false);
        }
        boolean ok = storedHash.equalsIgnoreCase(sha256(raw));
        return new VerifyResult(ok, ok);
    }
}
