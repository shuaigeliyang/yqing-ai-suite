package com.yqing;

import com.yqing.service.PostPolicy;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** 社区发帖三级路由：无风险放行 / 其余暂存待审。 */
@DisplayName("发帖路由 PostPolicy")
class PostRoutingTest {

    @ParameterizedTest(name = "[{index}] ticketStatus={0} → {1}")
    @CsvSource({
            "无风险，未建单, PUBLISHED",
            "'', PUBLISHED",
            "PENDING_MANUAL, PENDING_REVIEW",
            "PENDING, PENDING_REVIEW"
    })
    void routing(String ticketStatus, String expected) {
        assertEquals(expected, PostPolicy.postStatus(ticketStatus));
    }

    @ParameterizedTest(name = "提示语 {0}")
    @CsvSource({
            "无风险，未建单, 发布到广场",
            "PENDING_MANUAL, 转人工",
            "PENDING, 人工复核"
    })
    void userHint(String ticketStatus, String keyword) {
        assertTrue(PostPolicy.userHint(ticketStatus).contains(keyword),
                "提示语应包含: " + keyword);
    }
}
