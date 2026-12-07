package com.yqing.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.fasterxml.jackson.databind.JsonNode;
import com.yqing.engine.EngineClient;
import com.yqing.entity.CommunityPost;
import com.yqing.entity.ContentItem;
import com.yqing.entity.ReviewLog;
import com.yqing.entity.RiskTicket;
import com.yqing.mapper.ContentMapper;
import com.yqing.mapper.PostMapper;
import com.yqing.mapper.ReviewLogMapper;
import com.yqing.mapper.TicketMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ThreadLocalRandom;

/**
 * 风险工单核心业务：内容上报 → 引擎初筛 → 业务规则建单 → 人工复核流转 → 误报回流。
 *
 * 风险映射（业务规则，面试口径：引擎输出「动机」，平台按业务翻译成「风险等级」）：
 *   normal→不建单　hotblood→LOW　instigator→MID　baiter/shill/falseflag→HIGH
 *   unclear / 引擎不可用 → PENDING_MANUAL（宁可人工，不漏风险）
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class TicketService {

    private final ContentMapper contentMapper;
    private final TicketMapper ticketMapper;
    private final ReviewLogMapper reviewLogMapper;
    private final PostMapper postMapper;
    private final EngineClient engine;

    /** 内容上报 → 引擎初筛 → 建工单。引擎不可用时内容照常落库、工单转人工（降级不丢数据）。 */
    @Transactional
    public Map<String, Object> submit(String text, String source) {
        ContentItem c = new ContentItem();
        c.setText(text);
        c.setSource(source == null ? "web" : source);
        c.setMisjudgeFlag(0);

        RiskPolicy.Decision decision;
        String tenantCode = tenantOf(source);
        c.setTenantCode(tenantCode);
        try {
            JsonNode r = engine.screen(text);
            String label = r.path("label").asText("unclear");
            c.setEngineLabel(label);
            c.setEngineLabelZh(r.hasNonNull("label_zh") ? r.get("label_zh").asText()
                    : RiskPolicy.labelZh(label));
            c.setEngineConfidence(r.path("confidence").decimalValue());
            c.setEngineRoute(r.path("route").asText(""));
            c.setEngineReason(r.path("reason").asText(""));
            decision = RiskPolicy.decide(label, c.getEngineRoute(), true);
        } catch (EngineClient.EngineUnavailableException e) {
            log.warn("引擎不可用，降级转人工: {}", e.getMessage());
            decision = RiskPolicy.decide(null, null, false);
        }
        contentMapper.insert(c);

        String ticketNo = null;
        if (decision.createTicket()) {
            RiskTicket t = new RiskTicket();
            t.setTicketNo(genTicketNo());
            t.setContentId(c.getId());
            t.setRiskLevel(decision.level());
            t.setStatus(decision.status());
            t.setSpotCheck(decision.spotCheck() ? 1 : 0);
            t.setTenantCode(tenantCode);
            ticketMapper.insert(t);
            ticketNo = t.getTicketNo();
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("contentId", c.getId());
        // 降级路径引擎字段全空：Map.of 不允许 null，统一兜底
        out.put("engineLabel", c.getEngineLabelZh() == null ? "转人工" : c.getEngineLabelZh());
        out.put("confidence", c.getEngineConfidence() == null ? "-" : c.getEngineConfidence());
        out.put("riskLevel", decision.level() == null ? "-" : decision.level());
        out.put("ticketNo", ticketNo == null ? "-" : ticketNo);
        out.put("ticketStatus", decision.createTicket() ? decision.status() : "无风险，未建单");
        out.put("spotCheck", decision.spotCheck());
        return out;
    }

    /** 复核流转：PENDING/PENDING_MANUAL → CONFIRMED/FALSE_ALARM，写审计日志；误报打回流标记。
     *  trueLabel 可空：复核员显式给出的真实标签，作为回归评测集金标（缺省按规则推导）。 */
    @Transactional
    public RiskTicket review(Long ticketId, String action, String comment, String trueLabel, String reviewer) {
        RiskTicket t = ticketMapper.selectById(ticketId);
        if (t == null) throw new IllegalStateException("工单不存在");
        if (!"PENDING".equals(t.getStatus()) && !"PENDING_MANUAL".equals(t.getStatus())) {
            throw new IllegalStateException("工单已复核（" + t.getStatus() + "），禁止重复操作");
        }
        if (!"CONFIRM".equals(action) && !"FALSE_ALARM".equals(action)) {
            throw new IllegalStateException("非法复核动作: " + action);
        }
        // 并发安全复核：条件更新（WHERE status IN 待审态）——两个审核员同时点击，只有一人成功
        String newStatus = "CONFIRM".equals(action) ? "CONFIRMED" : "FALSE_ALARM";
        int updated = ticketMapper.update(null, new LambdaUpdateWrapper<RiskTicket>()
                .eq(RiskTicket::getId, ticketId)
                .in(RiskTicket::getStatus, "PENDING", "PENDING_MANUAL")
                .set(RiskTicket::getStatus, newStatus)
                .set(RiskTicket::getReviewer, reviewer)
                .set(RiskTicket::getReviewedAt, LocalDateTime.now()));
        if (updated == 0) {
            throw new IllegalStateException("工单已被复核（并发或重复操作被拒绝）");
        }
        t = ticketMapper.selectById(ticketId);   // 刷新后供下方联动使用

        ReviewLog logRow = new ReviewLog();
        logRow.setTicketId(ticketId);
        logRow.setReviewer(reviewer);
        logRow.setAction(action);
        logRow.setComment(comment == null ? "" : comment);
        logRow.setTrueLabel(normalizeLabel(trueLabel));
        reviewLogMapper.insert(logRow);

        if ("FALSE_ALARM".equals(action)) {          // 误报回流：标记内容，供语料管线再训练
            ContentItem c = contentMapper.selectById(t.getContentId());
            if (c != null) { c.setMisjudgeFlag(1); contentMapper.updateById(c); }
        }

        // 社区帖子可见性联动：审核闭环延伸到内容发布（CONFIRM→驳回 / FALSE_ALARM→放行）
        try {
            CommunityPost post = postMapper.selectOne(new LambdaQueryWrapper<CommunityPost>()
                    .eq(CommunityPost::getContentId, t.getContentId())
                    .eq(CommunityPost::getStatus, "PENDING_REVIEW")
                    .last("limit 1"));
            if (post != null) {
                if ("CONFIRM".equals(action)) {
                    post.setStatus("REJECTED");
                    post.setRejectReason("审核确认风险" + (comment == null || comment.isBlank() ? "" : "：" + comment));
                } else {
                    post.setStatus("PUBLISHED");
                    post.setPublishedAt(LocalDateTime.now());
                }
                postMapper.updateById(post);
            }
        } catch (Exception ex) {
            log.warn("帖子状态联动失败（不影响复核主流程）: {}", ex.getMessage());
        }
        return t;
    }

    public Page<RiskTicket> page(long page, long size, String status, String level, String tenantCode) {
        LambdaQueryWrapper<RiskTicket> w = new LambdaQueryWrapper<RiskTicket>()
                .eq(status != null && !status.isBlank(), RiskTicket::getStatus, status)
                .eq(level != null && !level.isBlank(), RiskTicket::getRiskLevel, level)
                .eq(tenantCode != null && !tenantCode.isBlank(), RiskTicket::getTenantCode, tenantCode)
                .orderByDesc(RiskTicket::getId);
        return ticketMapper.selectPage(new Page<>(page, size), w);
    }

    /** 租户编码解析："saas:acme:channel" → "acme"；非 SaaS 来源（web 等）→ null。 */
    static String tenantOf(String source) {
        if (source == null || !source.startsWith("saas:")) {
            return null;
        }
        String rest = source.substring(5);
        int i = rest.indexOf(':');
        String code = (i < 0 ? rest : rest.substring(0, i)).trim().toLowerCase(Locale.ROOT);
        return code.matches("[a-z0-9_-]{2,32}") ? code : null;
    }

    public ContentItem contentOf(Long contentId) { return contentMapper.selectById(contentId); }

    /**
     * 待审核概览（供日报小助手 / 移动端）：分级计数 + 最老工单等待时长 + 抽检数 + 最近 N 条（含内容摘要）。
     * 一次请求把「有多少、等多久、是哪些」三个问题答完，调用方不用再逐单取内容。
     */
    public Map<String, Object> pendingSummary(int limit) {
        int n = Math.max(1, Math.min(limit, 50));
        List<RiskTicket> open = ticketMapper.selectList(new LambdaQueryWrapper<RiskTicket>()
                .in(RiskTicket::getStatus, "PENDING", "PENDING_MANUAL").orderByAsc(RiskTicket::getId));
        Map<String, Long> byStatusLevel = open.stream().collect(
                java.util.stream.Collectors.groupingBy(t -> t.getStatus() + ":" + t.getRiskLevel(),
                        java.util.stream.Collectors.counting()));
        long pending = open.stream().filter(t -> "PENDING".equals(t.getStatus())).count();
        long manual = open.stream().filter(t -> "PENDING_MANUAL".equals(t.getStatus())).count();
        long spot = open.stream().filter(t -> t.getSpotCheck() != null && t.getSpotCheck() == 1).count();
        Double oldestHours = null;
        if (!open.isEmpty() && open.get(0).getCreatedAt() != null) {
            oldestHours = Math.round(java.time.Duration.between(open.get(0).getCreatedAt(),
                    LocalDateTime.now()).toMinutes() / 6.0) / 10.0;   // 保留 1 位小数
        }
        List<RiskTicket> recent = open.subList(Math.max(0, open.size() - n), open.size());
        java.util.Collections.reverse(recent);
        Map<Long, ContentItem> contents = new HashMap<>();
        for (RiskTicket t : recent) {
            if (t.getContentId() != null) {
                contents.computeIfAbsent(t.getContentId(), contentMapper::selectById);
            }
        }
        List<Map<String, Object>> items = new ArrayList<>();
        for (RiskTicket t : recent) {
            ContentItem c = contents.get(t.getContentId());
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("ticketId", t.getId());
            m.put("ticketNo", t.getTicketNo());
            m.put("riskLevel", t.getRiskLevel());
            m.put("status", t.getStatus());
            m.put("spotCheck", t.getSpotCheck() != null && t.getSpotCheck() == 1);
            m.put("tenantCode", t.getTenantCode());
            m.put("engineLabel", c == null ? null : c.getEngineLabel());
            m.put("engineLabelZh", c == null ? "转人工" : RiskPolicy.labelZh(c.getEngineLabel()));
            m.put("confidence", c == null ? null : c.getEngineConfidence());
            m.put("text", c == null ? "" : abbreviate(c.getText(), 80));
            m.put("createdAt", String.valueOf(t.getCreatedAt()));
            m.put("ageHours", t.getCreatedAt() == null ? null
                    : Math.round(java.time.Duration.between(t.getCreatedAt(), LocalDateTime.now()).toMinutes() / 6.0) / 10.0);
            items.add(m);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("total", open.size());
        out.put("pending", pending);
        out.put("manual", manual);
        out.put("spotCheck", spot);
        out.put("oldestHours", oldestHours);
        out.put("byStatusLevel", byStatusLevel);
        out.put("items", items);
        return out;
    }

    /** 工单台账 CSV（审核工作量对账 / 周报素材）。 */
    public String exportTicketsCsv(String status, String level, String tenant, int days) {
        LambdaQueryWrapper<RiskTicket> w = new LambdaQueryWrapper<RiskTicket>()
                .eq(status != null && !status.isBlank(), RiskTicket::getStatus, status)
                .eq(level != null && !level.isBlank(), RiskTicket::getRiskLevel, level)
                .eq(tenant != null && !tenant.isBlank(), RiskTicket::getTenantCode, tenant)
                .ge(days > 0, RiskTicket::getCreatedAt, LocalDateTime.now().minusDays(days))
                .orderByDesc(RiskTicket::getId).last("limit 5000");
        List<RiskTicket> tickets = ticketMapper.selectList(w);
        Map<Long, ContentItem> contents = new HashMap<>();
        for (RiskTicket t : tickets) {
            if (t.getContentId() != null) {
                contents.computeIfAbsent(t.getContentId(), contentMapper::selectById);
            }
        }
        List<List<Object>> rows = new ArrayList<>();
        for (RiskTicket t : tickets) {
            ContentItem c = contents.get(t.getContentId());
            rows.add(List.of(nz(t.getTicketNo()), nz(t.getRiskLevel()), nz(t.getStatus()),
                    t.getSpotCheck() != null && t.getSpotCheck() == 1 ? "Y" : "N", nz(t.getTenantCode()),
                    c == null ? "" : RiskPolicy.labelZh(c.getEngineLabel()),
                    c == null ? "" : String.valueOf(c.getEngineConfidence()),
                    c == null ? "" : String.valueOf(c.getEngineRoute()),
                    c == null ? "" : abbreviate(c.getText(), 200),
                    String.valueOf(t.getCreatedAt()), nz(t.getReviewer()), String.valueOf(t.getReviewedAt())));
        }
        return com.yqing.common.CsvBuilder.build(
                List.of("工单号", "风险等级", "状态", "抽检", "租户", "引擎动机", "置信度", "路由", "内容(截200)",
                        "建单时间", "复核人", "复核时间"), rows);
    }

    /** 复核台账 CSV（含金标推导列，直接可做算法侧的回流清单）。 */
    public String exportReviewsCsv(int days) {
        List<ReviewLog> logs = reviewLogMapper.selectList(new LambdaQueryWrapper<ReviewLog>()
                .ge(days > 0, ReviewLog::getCreatedAt, LocalDateTime.now().minusDays(days))
                .orderByDesc(ReviewLog::getId).last("limit 5000"));
        Map<Long, RiskTicket> tickets = new HashMap<>();
        Map<Long, ContentItem> contents = new HashMap<>();
        for (ReviewLog l : logs) {
            RiskTicket t = tickets.computeIfAbsent(l.getTicketId(), ticketMapper::selectById);
            if (t != null && t.getContentId() != null) {
                contents.computeIfAbsent(t.getContentId(), contentMapper::selectById);
            }
        }
        List<List<Object>> rows = new ArrayList<>();
        for (ReviewLog l : logs) {
            RiskTicket t = tickets.get(l.getTicketId());
            ContentItem c = t == null ? null : contents.get(t.getContentId());
            rows.add(List.of(l.getId(), t == null ? "" : t.getTicketNo(), t == null ? "" : t.getRiskLevel(),
                    l.getAction(), t != null && t.getSpotCheck() != null && t.getSpotCheck() == 1 ? "Y" : "N",
                    c == null ? "" : RiskPolicy.labelZh(c.getEngineLabel()),
                    c == null ? "" : String.valueOf(c.getEngineConfidence()),
                    l.getTrueLabel() == null ? "" : l.getTrueLabel(),
                    expectedLabel(l, t, c) == null ? "" : expectedLabel(l, t, c),
                    c == null ? "" : abbreviate(c.getText(), 200), l.getReviewer(), l.getComment(),
                    String.valueOf(l.getCreatedAt())));
        }
        return com.yqing.common.CsvBuilder.build(
                List.of("日志ID", "工单号", "风险等级", "动作", "抽检", "引擎动机", "置信度", "真实标签", "金标(推导)",
                        "内容(截200)", "复核人", "备注", "复核时间"), rows);
    }

    private static String nz(Object o) {
        return o == null ? "" : String.valueOf(o);
    }

    private static String abbreviate(String s, int max) {
        if (s == null) {
            return "";
        }
        String one = s.replace('\r', ' ').replace('\n', ' ').trim();
        return one.length() <= max ? one : one.substring(0, max) + "…";
    }

    /**
     * 数据飞轮 · 复核结果增量导出：把人工复核翻译成回归评测的金标用例（供控制面回流评测平台）。
     * 金标推导：复核员显式 trueLabel 优先；否则 误报→normal、确认→引擎标签；
     * 抽检单（引擎判 normal）被确认风险但未给标签 → 语义不确定，跳过（expectedLabel=null），宁缺毋滥。
     */
    public Map<String, Object> feedbackExport(long sinceId, int limit) {
        int n = Math.max(1, Math.min(limit, 200));
        List<ReviewLog> logs = reviewLogMapper.selectList(new LambdaQueryWrapper<ReviewLog>()
                .gt(ReviewLog::getId, sinceId).orderByAsc(ReviewLog::getId).last("limit " + n));
        Map<Long, RiskTicket> tickets = new HashMap<>();
        Map<Long, ContentItem> contents = new HashMap<>();
        for (ReviewLog l : logs) {
            tickets.computeIfAbsent(l.getTicketId(), id -> ticketMapper.selectById(id));
        }
        for (RiskTicket t : tickets.values()) {
            if (t != null && t.getContentId() != null) {
                contents.computeIfAbsent(t.getContentId(), id -> contentMapper.selectById(id));
            }
        }
        List<Map<String, Object>> items = new ArrayList<>();
        long maxId = sinceId;
        for (ReviewLog l : logs) {
            maxId = Math.max(maxId, l.getId());
            RiskTicket t = tickets.get(l.getTicketId());
            ContentItem c = t == null ? null : contents.get(t.getContentId());
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("reviewLogId", l.getId());
            m.put("ticketId", l.getTicketId());
            m.put("ticketNo", t == null ? null : t.getTicketNo());
            m.put("riskLevel", t == null ? null : t.getRiskLevel());
            m.put("spotCheck", t != null && t.getSpotCheck() != null && t.getSpotCheck() == 1);
            m.put("engineLabel", c == null ? null : c.getEngineLabel());
            m.put("engineRoute", c == null ? null : c.getEngineRoute());
            m.put("text", c == null ? null : c.getText());
            m.put("source", c == null ? null : c.getSource());
            m.put("tenantCode", c == null ? null : c.getTenantCode());
            m.put("action", l.getAction());
            m.put("trueLabel", l.getTrueLabel());
            m.put("expectedLabel", expectedLabel(l, t, c));
            m.put("comment", l.getComment());
            m.put("reviewer", l.getReviewer());
            m.put("reviewedAt", String.valueOf(l.getCreatedAt()));
            items.add(m);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("sinceId", sinceId);
        out.put("maxId", maxId);
        out.put("count", items.size());
        out.put("hasMore", items.size() >= n);
        out.put("items", items);
        return out;
    }

    /** 金标推导（纯函数，可单测）：显式标签 > 误报→normal > 确认且非抽检→引擎标签 > null。 */
    static String expectedLabel(ReviewLog l, RiskTicket t, ContentItem c) {
        String tl = normalizeLabel(l.getTrueLabel());
        if (tl != null) {
            return tl;
        }
        if ("FALSE_ALARM".equals(l.getAction())) {
            return "normal";
        }
        boolean spot = t != null && t.getSpotCheck() != null && t.getSpotCheck() == 1;
        if ("CONFIRM".equals(l.getAction()) && !spot && c != null && c.getEngineLabel() != null) {
            return c.getEngineLabel();
        }
        return null;
    }

    /** 标签白名单归一：非法/空白一律视为未提供。 */
    static String normalizeLabel(String raw) {
        if (raw == null) {
            return null;
        }
        String s = raw.trim().toLowerCase(Locale.ROOT);
        return s.matches("[a-z_]{2,32}") ? s : null;
    }

    private String genTicketNo() {
        return "YQ" + DateTimeFormatter.ofPattern("yyyyMMddHHmmss").format(LocalDateTime.now())
                + String.format("%03d", ThreadLocalRandom.current().nextInt(1000));
    }
}
