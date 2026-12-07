package com.yqing.assistant;

import com.fasterxml.jackson.databind.JsonNode;
import com.yqing.client.GlmClient;
import com.yqing.client.PlatformApi;
import com.yqing.mapper.DailyReportMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.web.client.RestTemplate;

import java.lang.reflect.Proxy;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 编排器协议测试：模型输出全部打桩（手写桩，不用 Mockito——JDK 25 下 Boot 3.2 自带的 mockito 内联模拟器不认新类文件版本），
 * 验证「工具调用 → 观察 → 最终回答」与三级兜底。
 */
@DisplayName("小助手 ReAct 编排")
class AssistantOrchestratorTest {

    /** 脚本化 GLM：按顺序吐预设回复，记录每次收到的 messages */
    static class ScriptedGlm extends GlmClient {
        final Deque<String> script = new ArrayDeque<>();
        final List<List<Map<String, String>>> calls = new ArrayList<>();
        RuntimeException failure;

        ScriptedGlm() {
            super(new RestTemplate(), "http://glm.invalid", "k", "m", 0.3);
        }

        ScriptedGlm reply(String... replies) {
            script.addAll(List.of(replies));
            return this;
        }

        @Override
        public String chat(List<Map<String, String>> messages, Double temperatureOverride) {
            calls.add(messages);
            if (failure != null) {
                throw failure;
            }
            return script.poll();
        }
    }

    static class FailingPlatformApi extends PlatformApi {
        FailingPlatformApi() {
            super(new RestTemplate(), "http://platform.invalid", "u", "p");
        }

        @Override
        public JsonNode data(String path) {
            throw new IllegalStateException("平台不可达：连接被拒");
        }
    }

    static class RouterStub extends IntentRouter {
        int routed;
        String lastMessage;

        RouterStub() {
            super(null);
        }

        @Override
        public Map<String, Object> route(String message, String operator) {
            routed++;
            lastMessage = message;
            return Reply.text("规则兜底回答", "RULE_FALLBACK");
        }
    }

    private static DailyReportMapper noopMapper() {
        return (DailyReportMapper) Proxy.newProxyInstance(DailyReportMapper.class.getClassLoader(),
                new Class<?>[]{DailyReportMapper.class}, NOOP);
    }

    private static final java.lang.reflect.InvocationHandler NOOP = (proxy, method, args) -> {
        if (method.getName().equals("selectOne") || method.getName().equals("selectList")) {
            return null;
        }
        Class<?> rt = method.getReturnType();
        return rt == boolean.class ? false : rt == int.class ? 0 : rt == long.class ? 0L : null;
    };

    private static com.yqing.mapper.AlertRecordMapper noopAlertMapper() {
        return (com.yqing.mapper.AlertRecordMapper) Proxy.newProxyInstance(com.yqing.mapper.AlertRecordMapper.class.getClassLoader(),
                new Class<?>[]{com.yqing.mapper.AlertRecordMapper.class}, NOOP);
    }

    private ScriptedGlm glm;
    private RouterStub router;
    private JobManager jobs;
    private AssistantOrchestrator orch;

    @BeforeEach
    void setUp() {
        glm = new ScriptedGlm();
        router = new RouterStub();
        jobs = new JobManager();
        Tool echo = new Tool() {
            @Override
            public String name() {
                return "echo";
            }

            @Override
            public String description() {
                return "回声测试工具";
            }

            @Override
            public ToolResult execute(Map<String, Object> args, ToolContext ctx) {
                return ToolResult.text("工具说：x=" + args.get("x"));
            }
        };
        Tool slow = new Tool() {
            @Override
            public String name() {
                return "slow";
            }

            @Override
            public String description() {
                return "慢工具";
            }

            @Override
            public boolean longRunning() {
                return true;
            }

            @Override
            public ToolResult execute(Map<String, Object> args, ToolContext ctx) {
                return ToolResult.text("慢工具完成");
            }
        };
        AssistantProperties props = new AssistantProperties(4, 6, "target/test-exports", 50, 5, 100);
        orch = new AssistantOrchestrator(glm, new ToolRegistry(List.of(echo, slow)), new SessionStore(props),
                jobs, router, new FailingPlatformApi(), noopMapper(), noopAlertMapper(), props);
    }

    @Test
    @DisplayName("模型直接 final → 原样返回")
    void finalDirectly() {
        glm.reply("{\"type\":\"final\",\"text\":\"今天待审核 3 条\"}");
        Map<String, Object> out = orch.handle("s1", "待审核多少", "tester");
        assertEquals("AI", out.get("mode"));
        assertEquals("今天待审核 3 条", out.get("reply"));
    }

    @Test
    @DisplayName("先调工具再作答：工具结果回灌给模型，steps 记录在案")
    void toolThenFinal() {
        glm.reply("{\"type\":\"tool\",\"tool\":\"echo\",\"arguments\":{\"x\":\"1\"},\"say\":\"查一下\"}",
                "{\"type\":\"final\",\"text\":\"根据工具：x=1\"}");
        Map<String, Object> out = orch.handle("s2", "查一下", "tester");
        assertEquals("根据工具：x=1", out.get("reply"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> steps = (List<Map<String, Object>>) out.get("steps");
        assertEquals(1, steps.size());
        assertEquals("echo", steps.get(0).get("tool"));
        assertEquals(true, steps.get(0).get("ok"));
        assertEquals(2, glm.calls.size());
        List<Map<String, String>> second = glm.calls.get(1);
        String last = second.get(second.size() - 1).get("content");
        assertTrue(last.contains("工具结果（echo）") && last.contains("x=1"), "观察结果应回灌给模型");
        assertEquals("assistant", second.get(second.size() - 2).get("role"));
    }

    @Test
    @DisplayName("未知工具：把可用工具清单回灌，模型改正后作答")
    void unknownToolThenRecover() {
        glm.reply("{\"type\":\"tool\",\"tool\":\"nope\",\"arguments\":{}}", "{\"type\":\"final\",\"text\":\"好的\"}");
        Map<String, Object> out = orch.handle("s3", "x", "tester");
        assertEquals("好的", out.get("reply"));
        List<Map<String, String>> msgs = glm.calls.get(1);
        String obs = msgs.get(msgs.size() - 1).get("content");
        assertTrue(obs.contains("不存在") && obs.contains("echo"), obs);
    }

    @Test
    @DisplayName("模型挂了 → 规则兜底，mode=RULE_FALLBACK，回答不为空")
    void glmFailureFallsBackToRules() {
        glm.failure = new RuntimeException("GLM 连续调用失败");
        Map<String, Object> out = orch.handle("s4", "待审核", "tester");
        assertEquals("RULE_FALLBACK", out.get("mode"));
        assertEquals("规则兜底回答", out.get("reply"));
        assertEquals(1, router.routed);
        assertEquals("待审核", router.lastMessage);
    }

    @Test
    @DisplayName("模型吐了野格式（不是 JSON）→ 当纯文本最终回答，不崩")
    void plainTextTreatedAsFinal() {
        glm.reply("昴君，蕾姆觉得今天一切正常。");
        Map<String, Object> out = orch.handle("s4b", "随便聊聊", "tester");
        assertEquals("AI", out.get("mode"));
        assertEquals("昴君，蕾姆觉得今天一切正常。", out.get("reply"));
    }

    @Test
    @DisplayName("长耗时工具 → 进任务中心，立即返回 jobId 与任务卡片，后台跑完有结果")
    void longRunningToolBecomesJob() throws Exception {
        glm.reply("{\"type\":\"tool\",\"tool\":\"slow\",\"arguments\":{},\"say\":\"跑一下\"}");
        Map<String, Object> out = orch.handle("s5", "跑一下慢工具", "tester");
        assertEquals("JOB", out.get("mode"));
        assertNotNull(out.get("jobId"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> cards = (List<Map<String, Object>>) out.get("cards");
        assertEquals("job", cards.get(0).get("type"));
        String jobId = String.valueOf(out.get("jobId"));
        for (int i = 0; i < 100 && jobs.get(jobId).status == JobManager.Status.RUNNING; i++) {
            Thread.sleep(20);
        }
        assertEquals(JobManager.Status.DONE, jobs.get(jobId).status);
        assertEquals("慢工具完成", jobs.get(jobId).result.summary());
        assertTrue(jobs.recent(5).get(0).get("summary").equals("慢工具完成"));
    }

    @Test
    @DisplayName("任务体抛异常 → 任务 FAILED 且带错误信息，不影响对话")
    void jobFailureIsReported() throws Exception {
        Tool bomb = new Tool() {
            @Override
            public String name() {
                return "bomb";
            }

            @Override
            public String description() {
                return "爆炸工具";
            }

            @Override
            public boolean longRunning() {
                return true;
            }

            @Override
            public ToolResult execute(Map<String, Object> args, ToolContext ctx) throws Exception {
                throw new Exception("下游炸了");
            }
        };
        AssistantProperties props = new AssistantProperties(4, 6, "target/test-exports", 50, 5, 100);
        JobManager jm = new JobManager();
        AssistantOrchestrator o = new AssistantOrchestrator(glm, new ToolRegistry(List.of(bomb)), new SessionStore(props),
                jm, router, new FailingPlatformApi(), noopMapper(), noopAlertMapper(), props);
        glm.reply("{\"type\":\"tool\",\"tool\":\"bomb\",\"arguments\":{}}");
        Map<String, Object> out = o.handle("s5b", "x", "tester");
        String jobId = String.valueOf(out.get("jobId"));
        for (int i = 0; i < 100 && jm.get(jobId).status == JobManager.Status.RUNNING; i++) {
            Thread.sleep(20);
        }
        assertEquals(JobManager.Status.FAILED, jm.get(jobId).status);
        assertEquals("下游炸了", jm.get(jobId).error);
    }

    @Test
    @DisplayName("步数用尽：追加「直接作答」指令后仍能给出回答")
    void stepExhaustionStillAnswers() {
        glm.reply("{\"type\":\"tool\",\"tool\":\"echo\",\"arguments\":{\"x\":\"1\"}}",
                "{\"type\":\"tool\",\"tool\":\"echo\",\"arguments\":{\"x\":\"2\"}}",
                "{\"type\":\"tool\",\"tool\":\"echo\",\"arguments\":{\"x\":\"3\"}}",
                "{\"type\":\"tool\",\"tool\":\"echo\",\"arguments\":{\"x\":\"4\"}}",
                "{\"type\":\"final\",\"text\":\"步数用尽后的总结\"}");
        Map<String, Object> out = orch.handle("s6", "循环", "tester");
        assertEquals("步数用尽后的总结", out.get("reply"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> steps = (List<Map<String, Object>>) out.get("steps");
        assertEquals(4, steps.size());
        List<Map<String, String>> lastCall = glm.calls.get(glm.calls.size() - 1);
        assertTrue(lastCall.get(lastCall.size() - 1).get("content").contains("步数已用完"));
    }

    @Test
    @DisplayName("会话记忆：上一轮问答进入下一轮 messages；system prompt 含工具目录与诚实的平台状态")
    void sessionMemoryCarriesOver() {
        glm.reply("{\"type\":\"final\",\"text\":\"第一轮回答\"}", "{\"type\":\"final\",\"text\":\"第二轮回答\"}");
        orch.handle("s7", "第一轮问题", "tester");
        orch.handle("s7", "第二轮问题", "tester");
        assertEquals(2, glm.calls.size());
        List<Map<String, String>> msgs = glm.calls.get(1);
        String joined = msgs.toString();
        assertTrue(joined.contains("第一轮问题") && joined.contains("第一轮回答"), "历史应进入下一轮");
        assertEquals("system", msgs.get(0).get("role"));
        assertTrue(msgs.get(0).get("content").contains("echo"), "system prompt 应含工具目录");
        assertTrue(msgs.get(0).get("content").contains("平台当前不可达"), "平台不可达要如实写，不编数字");
    }
}
