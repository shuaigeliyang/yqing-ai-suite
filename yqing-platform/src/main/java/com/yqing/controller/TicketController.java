package com.yqing.controller;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.yqing.common.CsvBuilder;
import com.yqing.common.RequireRole;
import com.yqing.common.Result;
import com.yqing.entity.ContentItem;
import com.yqing.entity.RiskTicket;
import com.yqing.service.TicketService;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;

import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.HashMap;
import java.util.Map;

@RestController
@RequestMapping("/api")
@Validated
public class TicketController {

    private final TicketService service;

    public TicketController(TicketService service) { this.service = service; }

    public record SubmitReq(@NotBlank @Size(max = 2000) String text, String source) {}

    /** 内容上报 → 引擎初筛 → 建单（核心链路） */
    @PostMapping("/content/submit")
    public Result<Map<String, Object>> submit(@RequestBody @Validated SubmitReq req) {
        return Result.ok(service.submit(req.text(), req.source()));
    }

    @GetMapping("/tickets")
    public Result<Page<RiskTicket>> tickets(@RequestParam(defaultValue = "1") long page,
                                            @RequestParam(defaultValue = "10") long size,
                                            @RequestParam(required = false) String status,
                                            @RequestParam(required = false) String level,
                                            @RequestParam(required = false) String tenant) {
        return Result.ok(service.page(page, size, status, level, tenant));
    }

    /** 工单详情（含引擎判定原文） */
    @GetMapping("/tickets/{id}/content")
    public Result<Map<String, Object>> detail(@PathVariable Long id,
                                              @RequestParam Long contentId) {
        ContentItem c = service.contentOf(contentId);
        Map<String, Object> m = new HashMap<>();
        m.put("content", c);
        return Result.ok(m);
    }

    /** 待审核概览：分级计数 + 最老等待时长 + 最近 N 条（含内容摘要）——日报小助手「有哪些待审核」的数据源 */
    @GetMapping("/tickets/pending-summary")
    public Result<Map<String, Object>> pendingSummary(@RequestParam(defaultValue = "10") int limit) {
        return Result.ok(service.pendingSummary(limit));
    }

    /** 工单台账 CSV（AUDITOR/ADMIN）：审核工作量对账、周报素材、小助手「下载报表」 */
    @GetMapping("/tickets/export")
    @RequireRole({"ADMIN", "AUDITOR"})
    public ResponseEntity<byte[]> exportTickets(@RequestParam(required = false) String status,
                                                @RequestParam(required = false) String level,
                                                @RequestParam(required = false) String tenant,
                                                @RequestParam(defaultValue = "30") int days) {
        String csv = service.exportTicketsCsv(status, level, tenant, Math.max(1, Math.min(days, 3650)));
        return csvResponse(csv, "tickets");
    }

    /** 复核台账 CSV（AUDITOR/ADMIN）：含金标推导列，可直接做算法回流清单 */
    @GetMapping("/reviews/export")
    @RequireRole({"ADMIN", "AUDITOR"})
    public ResponseEntity<byte[]> exportReviews(@RequestParam(defaultValue = "30") int days) {
        String csv = service.exportReviewsCsv(Math.max(1, Math.min(days, 3650)));
        return csvResponse(csv, "reviews");
    }

    private static ResponseEntity<byte[]> csvResponse(String csv, String prefix) {
        String name = prefix + "-" + DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss").format(LocalDateTime.now()) + ".csv";
        return ResponseEntity.ok()
                .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"" + name + "\"")
                .contentType(new MediaType("text", "csv", StandardCharsets.UTF_8))
                .body(CsvBuilder.bytes(csv));
    }

    public record ReviewReq(@NotBlank String action, String comment, @Size(max = 32) String trueLabel) {}

    /** 复核（可选 trueLabel：复核员给出的真实标签，回流评测集金标） */
    @PostMapping("/tickets/{id}/review")
    public Result<RiskTicket> review(@PathVariable Long id,
                                     @RequestBody @Validated ReviewReq req,
                                     @RequestAttribute("username") String username) {
        return Result.ok(service.review(id, req.action(), req.comment(), req.trueLabel(), username));
    }

    /** 数据飞轮：复核结果增量导出（review_log.id > sinceId），供控制面回流回归评测集。 */
    @GetMapping("/tickets/feedback")
    public Result<Map<String, Object>> feedback(@RequestParam(defaultValue = "0") long sinceId,
                                                @RequestParam(defaultValue = "100") int limit) {
        return Result.ok(service.feedbackExport(sinceId, limit));
    }
}
