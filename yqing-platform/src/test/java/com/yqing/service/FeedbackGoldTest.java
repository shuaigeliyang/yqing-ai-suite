package com.yqing.service;

import com.yqing.entity.ContentItem;
import com.yqing.entity.ReviewLog;
import com.yqing.entity.RiskTicket;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

/**
 * 数据飞轮 · 复核结果 → 回归评测金标 的推导规则（纯函数，表驱动）。
 * 守住的口径：显式标签优先；误报默认 normal；确认默认引擎标签；
 * 抽检单（引擎判 normal）确认风险却未给标签 → 语义不确定，宁可不出金标。
 */
@DisplayName("复核金标推导 TicketService.expectedLabel")
class FeedbackGoldTest {

    private static ReviewLog log(String action, String trueLabel) {
        ReviewLog l = new ReviewLog();
        l.setAction(action);
        l.setTrueLabel(TicketService.normalizeLabel(trueLabel));
        return l;
    }

    private static RiskTicket ticket(int spotCheck) {
        RiskTicket t = new RiskTicket();
        t.setSpotCheck(spotCheck);
        return t;
    }

    private static ContentItem content(String engineLabel) {
        ContentItem c = new ContentItem();
        c.setEngineLabel(engineLabel);
        return c;
    }

    @ParameterizedTest(name = "[{index}] {0}")
    @CsvSource({
            "误报未给标签 → normal,            FALSE_ALARM, '',            shill,  0, normal",
            "误报但显式改判 shill → shill,      FALSE_ALARM, shill,        baiter, 0, shill",
            "确认风险未给标签 → 引擎标签,        CONFIRM,     '',            baiter, 0, baiter",
            "确认但显式改判 falseflag → falseflag, CONFIRM,   falseflag,     baiter, 0, falseflag",
            "抽检单确认未给标签 → 跳过(null),    CONFIRM,     '',            normal, 1, ",
            "抽检单确认且给标签 → 用标签,        CONFIRM,     instigator,    normal, 1, instigator",
            "抽检单误报 → normal,                FALSE_ALARM, '',            normal, 1, normal",
            "非法标签视为未提供 → 回退规则,      FALSE_ALARM, 'not a label', shill,  0, normal",
            "大写标签归一 → 小写,               CONFIRM,     SHILL,         baiter, 0, shill"
    })
    void gold(String name, String action, String trueLabel, String engineLabel,
              int spotCheck, String expected) {
        ReviewLog l = log(action, trueLabel);
        assertEquals(expected == null || expected.isBlank() ? null : expected,
                TicketService.expectedLabel(l, ticket(spotCheck), content(engineLabel)), name);
    }

    @Test
    @DisplayName("空值不炸：无内容/无工单")
    void nullSafe() {
        ReviewLog l = log("CONFIRM", "");
        assertNull(TicketService.expectedLabel(l, null, null));
        assertEquals("normal", TicketService.expectedLabel(log("FALSE_ALARM", null), null, null));
    }

    @ParameterizedTest(name = "租户解析 [{index}] {0} → {1}")
    @CsvSource({
            "saas:acme:channel,acme",
            "saas:acme,acme",
            "saas:ACME,acme",
            "web,",
            "saas:,",
            "saas:bad code!,",
            "smoke,",
            ","
    })
    void tenantParse(String source, String expected) {
        assertEquals(expected, TicketService.tenantOf(source));
    }
}
