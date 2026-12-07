package com.yqing.controller;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.yqing.assistant.AssistantOrchestrator;
import com.yqing.assistant.AssistantProperties;
import com.yqing.assistant.AssistantService;
import com.yqing.assistant.IntentRouter;
import com.yqing.assistant.JobManager;
import com.yqing.assistant.QuickActions;
import com.yqing.assistant.Reply;
import com.yqing.assistant.SessionStore;
import com.yqing.assistant.ToolRegistry;
import com.yqing.assistant.UploadStore;
import com.yqing.common.Result;
import com.yqing.entity.AssistantActionLog;
import com.yqing.assistant.AlertThresholds;
import com.yqing.mapper.AssistantActionLogMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.core.io.FileSystemResource;
import org.springframework.core.io.Resource;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * 「蕾姆」AI 工作流助手 · REST 门面。
 *
 *   POST /api/assistant/chat              对话（ReAct 编排：模型 ↔ 工具，带规则兜底）
 *   POST /api/assistant/quick             快捷动作（不经模型：待审核 / 导出 / 送检 / 策略 / 健康 / 日报 / 门禁）
 *   POST /api/assistant/upload            上传 TXT/CSV（批量送检用），返回 fileId
 *   GET  /api/assistant/jobs[/{id}]       任务中心（长耗时工具的进度与结果）
 *   POST /api/assistant/apply             应用策略（阈值 / 门槛 / 金标回流 / 跑门禁），写审计
 *   GET  /api/assistant/actions           应用审计
 *   GET  /api/assistant/tools|thresholds  能力清单 / 当前预警阈值
 *   GET  /api/assistant/files/{name}.csv  下载导出的报表
 *   GET|DELETE /api/assistant/session[/{id}] 会话记忆
 *
 * /chat 与 /quick 返回同一形状 {reply, mode, steps, cards, jobId}（前端一套渲染）；
 * 其余接口走统一 Result 包装。
 */
@RestController
@RequestMapping("/api/assistant")
@RequiredArgsConstructor
public class AssistantController {

    private final AssistantOrchestrator orchestrator;
    private final QuickActions quick;
    private final IntentRouter router;
    private final AssistantService service;
    private final JobManager jobs;
    private final ToolRegistry registry;
    private final UploadStore uploads;
    private final AssistantActionLogMapper logMapper;
    private final AlertThresholds thresholds;
    private final SessionStore sessions;
    private final AssistantProperties props;

    public record ChatReq(String message, String sessionId) {}

    public record QuickReq(String type, String kind, Integer days, List<String> texts, String fileId,
                           String suite, String target, Integer limit, String sessionId) {}

    public record ApplyReq(String action, Map<String, Object> params, String sessionId) {}

    @PostMapping("/chat")
    public Map<String, Object> chat(@RequestBody ChatReq req) {
        String sid = req == null || req.sessionId() == null || req.sessionId().isBlank()
                ? UUID.randomUUID().toString().replace("-", "").substring(0, 12) : req.sessionId().trim();
        String msg = req == null || req.message() == null ? "" : req.message().trim();
        if (msg.isEmpty() || msg.length() > 4000) {
            return Reply.text("(歪头) 昴君，请给蕾姆一句 4000 字以内的吩咐哦 ♡", "RULE");
        }
        Map<String, Object> out = orchestrator.handle(sid, msg, "web");
        out.put("sessionId", sid);
        return out;
    }

    @PostMapping("/quick")
    public Map<String, Object> quickAction(@RequestBody QuickReq req) {
        String type = req == null || req.type() == null ? "" : req.type().trim();
        Map<String, Object> out = switch (type) {
            case "pending" -> quick.pending();
            case "overview" -> quick.overview();
            case "report" -> quick.latestReport();
            case "generate-report" -> quick.runReport("web");
            case "health" -> quick.health();
            case "strategy" -> quick.strategy();
            case "thresholds" -> quick.thresholds();
            case "export" -> quick.export(req.kind(), req.days() == null ? 30 : req.days());
            case "batch" -> quick.batch(req.texts(), req.fileId(), "web");
            case "regression" -> quick.runRegression(req.suite(), req.target(), req.limit() == null ? 15 : req.limit(), "web");
            case "regression-status" -> quick.regressionStatus();
            default -> router.route(type, "web");
        };
        if (req != null && req.sessionId() != null && !req.sessionId().isBlank()) {
            out.put("sessionId", req.sessionId());
        }
        return out;
    }

    @GetMapping("/session")
    public Result<Map<String, Object>> session() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("sessionId", UUID.randomUUID().toString().replace("-", "").substring(0, 12));
        m.put("activeSessions", sessions.size());
        return Result.ok(m);
    }

    @DeleteMapping("/session/{id}")
    public Result<String> clearSession(@PathVariable String id) {
        sessions.clear(id);
        return Result.ok("cleared");
    }

    @GetMapping("/tools")
    public Result<List<Map<String, Object>>> tools() {
        return Result.ok(registry.describe());
    }

    @PostMapping(value = "/upload", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public Result<Map<String, Object>> upload(@RequestParam("file") MultipartFile file) throws Exception {
        if (file == null || file.isEmpty()) {
            return new Result<>(1, "文件为空", null);
        }
        if (file.getSize() > 5 * 1024 * 1024) {
            return new Result<>(1, "文件超过 5MB 上限", null);
        }
        String name = file.getOriginalFilename() == null ? "upload.txt" : Paths.get(file.getOriginalFilename()).getFileName().toString();
        UploadStore.Upload u = uploads.put(name, file.getBytes());
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("fileId", u.id());
        m.put("name", u.name());
        m.put("count", u.texts().size());
        m.put("note", u.note());
        m.put("sample", u.texts().stream().limit(5).map(t -> t.length() > 60 ? t.substring(0, 60) + "…" : t).toList());
        return Result.ok(m);
    }

    @GetMapping("/jobs")
    public Result<List<Map<String, Object>>> jobsList() {
        return Result.ok(jobs.recent(30));
    }

    @GetMapping("/jobs/{id}")
    public Result<Map<String, Object>> job(@PathVariable String id) {
        JobManager.Job j = jobs.get(id);
        if (j == null) {
            return new Result<>(1, "任务不存在（服务重启后内存任务清空）", null);
        }
        return Result.ok(j.snapshot());
    }

    @PostMapping("/apply")
    public Map<String, Object> apply(@RequestBody ApplyReq req) {
        String action = req == null || req.action() == null ? "" : req.action().trim();
        return service.apply(action, req == null ? Map.of() : req.params(), "web", req == null ? null : req.sessionId());
    }

    @GetMapping("/actions")
    public Result<List<AssistantActionLog>> actions(@RequestParam(defaultValue = "50") int limit) {
        return Result.ok(logMapper.selectList(new QueryWrapper<AssistantActionLog>()
                .orderByDesc("id").last("limit " + Math.max(1, Math.min(limit, 200)))));
    }

    @GetMapping("/thresholds")
    public Result<Map<String, Object>> thresholds() {
        return Result.ok(thresholds.snapshot());
    }

    /** 下载导出的 CSV：文件名白名单 + 目录逃逸校验（只允许 exportDir 内的 .csv） */
    @GetMapping("/files/{name:.+\\.csv}")
    public ResponseEntity<Resource> file(@PathVariable String name) {
        if (!name.matches("[A-Za-z0-9_-]+\\.csv")) {
            return ResponseEntity.badRequest().build();
        }
        Path base = Paths.get(props.exportDir()).toAbsolutePath().normalize();
        Path p = base.resolve(name).normalize();
        if (!p.startsWith(base) || !Files.exists(p)) {
            return ResponseEntity.notFound().build();
        }
        return ResponseEntity.ok()
                .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"" + name + "\"")
                .contentType(new MediaType("text", "csv", StandardCharsets.UTF_8))
                .body(new FileSystemResource(p));
    }
}
