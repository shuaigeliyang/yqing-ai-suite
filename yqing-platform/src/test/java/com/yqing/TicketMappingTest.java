package com.yqing;

import com.yqing.service.RiskPolicy;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;

import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 引擎动机 → 风险等级 / 工单状态 的映射表（表驱动）。
 * 覆盖历史上真翻过车的三个点：unclear 转人工、引擎故障转人工、normal+deep 抽检。
 */
@DisplayName("风险判定策略 RiskPolicy")
class TicketMappingTest {

    static Stream<Arguments> cases() {
        return Stream.of(
                Arguments.of("normal + route=fast → 不建单", "normal", "fast", true, false, null, null, false),
                Arguments.of("normal + route=deep → LOW 抽检单", "normal", "deep", true, true, "LOW", "PENDING", true),
                Arguments.of("hotblood → LOW", "hotblood", "deep", true, true, "LOW", "PENDING", false),
                Arguments.of("instigator → MID", "instigator", "deep", true, true, "MID", "PENDING", false),
                Arguments.of("baiter → HIGH", "baiter", "deep", true, true, "HIGH", "PENDING", false),
                Arguments.of("shill → HIGH", "shill", "deep", true, true, "HIGH", "PENDING", false),
                Arguments.of("falseflag → HIGH", "falseflag", "deep", true, true, "HIGH", "PENDING", false),
                Arguments.of("unclear → 转人工 PENDING_MANUAL", "unclear", "deep", true, true, "MID", "PENDING_MANUAL", false),
                Arguments.of("引擎异常 → 转人工 PENDING_MANUAL", "normal", "fast", false, true, "MID", "PENDING_MANUAL", false),
                Arguments.of("野标签 → 转人工（不漏风险）", "weird_label", "fast", true, true, "MID", "PENDING_MANUAL", false)
        );
    }

    @ParameterizedTest(name = "[{index}] {0}")
    @MethodSource("cases")
    void mapping(String name, String label, String route, boolean engineOk,
                 boolean create, String level, String status, boolean spotCheck) {
        RiskPolicy.Decision d = RiskPolicy.decide(label, route, engineOk);
        assertEquals(create, d.createTicket(), name + " / createTicket");
        assertEquals(level, d.level(), name + " / level");
        assertEquals(status, d.status(), name + " / status");
        assertEquals(spotCheck, d.spotCheck(), name + " / spotCheck");
    }

    @ParameterizedTest(name = "抽检判定 {0}")
    @org.junit.jupiter.params.provider.CsvSource({
            "normal,deep,true",
            "normal,fast,false",
            "shill,deep,false",
            "normal,'',false"
    })
    void spotCheckRule(String label, String route, boolean expected) {
        assertEquals(expected, RiskPolicy.isSpotCheck(label, route));
    }

    @org.junit.jupiter.api.Test
    @DisplayName("空值不炸：null label / null route")
    void nullSafe() {
        RiskPolicy.Decision d = RiskPolicy.decide(null, null, true);
        assertTrue(d.createTicket());
        assertEquals("PENDING_MANUAL", d.status());
        assertFalse(RiskPolicy.isSpotCheck(null, null));
    }
}
