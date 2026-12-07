package com.yqing.assistant;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import java.nio.file.Path;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** 规则兜底与基础组件：意图路由 / CSV / 上传解析 / 阈值运行时调整（手写桩，不依赖 Mockito）。 */
@DisplayName("小助手基础组件")
class AssistantComponentsTest {

    /** 记录被调到的快捷动作（构造参数传 null：只覆盖用到的几个方法） */
    static class RecordingQuick extends QuickActions {
        String called;
        String kindArg;

        RecordingQuick() {
            super(null, null, null, null);
        }

        private Map<String, Object> hit(String name) {
            called = name;
            return Map.of("reply", name);
        }

        @Override
        public Map<String, Object> pending() {
            return hit("pending");
        }

        @Override
        public Map<String, Object> strategy() {
            return hit("strategy");
        }

        @Override
        public Map<String, Object> regressionStatus() {
            return hit("gate");
        }

        @Override
        public Map<String, Object> runRegression(String suite, String target, int limit, String operator) {
            return hit("run-gate");
        }

        @Override
        public Map<String, Object> export(String kind, int days) {
            kindArg = kind;
            return hit("export");
        }

        @Override
        public Map<String, Object> fallback(String message) {
            return hit("fb");
        }

        @Override
        public Map<String, Object> overview() {
            return hit("overview");
        }

        @Override
        public Map<String, Object> health() {
            return hit("health");
        }
    }

    @Test
    @DisplayName("意图路由：关键词命中走对应快捷动作（送检 > 策略 > 导出 > 门禁 > 健康 > 日报 > 总览 > 兜底）")
    void intentRouting() {
        RecordingQuick quick = new RecordingQuick();
        IntentRouter router = new IntentRouter(quick);
        assertEquals("pending", router.route("现在有哪些待审核的工单？", "t").get("reply"));
        assertEquals("strategy", router.route("怎么让检测更准？", "t").get("reply"));
        assertEquals("export", router.route("帮我导出工单报表", "t").get("reply"));
        assertEquals("tickets", quick.kindArg);
        assertEquals("gate", router.route("门禁大盘什么情况", "t").get("reply"));
        assertEquals("run-gate", router.route("跑一轮回归评测", "t").get("reply"));
        assertEquals("fb", router.route("今天天气如何", "t").get("reply"));
        assertEquals("reviews", IntentRouter.kindOf("导出复核台账"));
        assertEquals("daily", IntentRouter.kindOf("下载日报汇总"));
        assertEquals(7, IntentRouter.daysOf("导出最近 7 天的工单"));
        assertEquals(30, IntentRouter.daysOf("导出工单"));
    }

    @Test
    @DisplayName("CSV：BOM + RFC4180 转义 + null 单元格")
    void csv() {
        String csv = CsvBuilder.build(List.of("a", "b"),
                List.of(List.of("x,y", "q\"uote"), Arrays.asList("line\nbreak", null)));
        assertTrue(csv.startsWith(CsvBuilder.BOM));
        assertTrue(csv.contains("\"x,y\""));
        assertTrue(csv.contains("\"q\"\"uote\""));
        assertTrue(csv.contains("\"line\nbreak\""));
        assertTrue(csv.contains("\r\n"));
    }

    @Test
    @DisplayName("上传解析：带表头的 CSV 取 text 列；无表头 TXT 逐行；短行丢弃；引号内逗号不切")
    void uploadParse() {
        List<String> csv = UploadStore.parse("id,text\n1,\" quoted, text \"\n2,这条够长了可以\n".getBytes());
        assertEquals(List.of("quoted, text", "这条够长了可以"), csv);
        List<String> txt = UploadStore.parse("\uFEFF第一行文本内容\n短\n第二行文本内容\n".getBytes());
        assertEquals(List.of("第一行文本内容", "第二行文本内容"), txt);
    }

    @Test
    @DisplayName("预警阈值：运行时调整立即生效、落盘、重启可恢复；非法值拒绝")
    void thresholds() throws Exception {
        Path dir = java.nio.file.Files.createTempDirectory("yq-thr");
        Path store = dir.resolve("alert-thresholds.json");
        AlertThresholds t = new AlertThresholds(1, 2, 1, store.toString());
        assertEquals(1, t.highSpike());
        t.set("HIGH_SPIKE", 5);
        assertEquals(5, t.highSpike());
        assertTrue(java.nio.file.Files.readString(store).contains("\"HIGH_SPIKE\":5"));
        AlertThresholds reloaded = new AlertThresholds(1, 2, 1, store.toString());
        assertEquals(5, reloaded.highSpike(), "重启后应从落盘文件恢复");
        assertThrows(IllegalArgumentException.class, () -> t.set("NOPE", 1));
        assertThrows(IllegalArgumentException.class, () -> t.set("HIGH_SPIKE", -1));
    }
}
