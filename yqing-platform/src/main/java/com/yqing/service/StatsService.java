package com.yqing.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.yqing.engine.EngineClient;
import com.yqing.entity.ContentItem;
import com.yqing.entity.RiskTicket;
import com.yqing.mapper.ContentMapper;
import com.yqing.mapper.TicketMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.*;
import java.util.stream.Collectors;

/** 大屏统计：分类分布 / 近 7 日趋势 / 风险等级分布 / 待办数 / 引擎健康 */
@Service
@RequiredArgsConstructor
public class StatsService {

    private final ContentMapper contentMapper;
    private final TicketMapper ticketMapper;
    private final EngineClient engine;

    public Map<String, Object> overview() {
        LocalDateTime since = LocalDate.now().minusDays(6).atStartOfDay();

        // 动机标签分布（近 7 天）
        Map<String, Long> labelDist = contentMapper.selectList(
                        new QueryWrapper<ContentItem>().ge("created_at", since))
                .stream()
                .collect(Collectors.groupingBy(
                        c -> c.getEngineLabelZh() == null ? "转人工" : c.getEngineLabelZh(),
                        Collectors.counting()));

        // 近 7 日检测量趋势
        Map<LocalDate, Long> trend = contentMapper.selectList(
                        new QueryWrapper<ContentItem>().ge("created_at", since))
                .stream()
                .collect(Collectors.groupingBy(c -> c.getCreatedAt().toLocalDate(),
                        TreeMap::new, Collectors.counting()));

        // 风险等级分布（未复核工单）
        Map<String, Long> riskDist = ticketMapper.selectList(
                        new QueryWrapper<RiskTicket>().in("status", List.of("PENDING", "PENDING_MANUAL")))
                .stream()
                .collect(Collectors.groupingBy(RiskTicket::getRiskLevel, Collectors.counting()));

        Long pending = ticketMapper.selectCount(
                new QueryWrapper<RiskTicket>().eq("status", "PENDING"));
        Long manual = ticketMapper.selectCount(
                new QueryWrapper<RiskTicket>().eq("status", "PENDING_MANUAL"));
        // 抽检待办：引擎判 normal 但 route=deep 的 LOW 单（漏判管理，不放行只分流）
        Long spotCheck = ticketMapper.selectCount(
                new QueryWrapper<RiskTicket>().eq("spot_check", 1).eq("status", "PENDING"));
        Long misjudge = contentMapper.selectCount(
                new QueryWrapper<ContentItem>().eq("misjudge_flag", 1));

        Map<String, Object> m = new LinkedHashMap<>();
        m.put("labelDist", labelDist);
        m.put("trendDates", trend.keySet().stream().map(LocalDate::toString).toList());
        m.put("trendCounts", trend.values());
        m.put("riskDist", riskDist);
        m.put("pending", pending);
        m.put("manual", manual);
        m.put("spotCheck", spotCheck);
        m.put("misjudge", misjudge);
        m.put("engineUp", engine.healthy());
        return m;
    }
}
