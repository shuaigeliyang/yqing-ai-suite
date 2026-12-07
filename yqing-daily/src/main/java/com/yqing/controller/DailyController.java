package com.yqing.controller;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.yqing.common.Result;
import com.yqing.entity.AlertRecord;
import com.yqing.entity.DailyReport;
import com.yqing.mapper.AlertRecordMapper;
import com.yqing.mapper.DailyReportMapper;
import com.yqing.service.ReportService;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api")
public class DailyController {

    private final ReportService reportService;
    private final DailyReportMapper reportMapper;
    private final AlertRecordMapper alertMapper;

    public DailyController(ReportService reportService,
                           DailyReportMapper reportMapper,
                           AlertRecordMapper alertMapper) {
        this.reportService = reportService;
        this.reportMapper = reportMapper;
        this.alertMapper = alertMapper;
    }

    /** 手动触发日报生成（定时任务走同一 generate，逻辑不分叉） */
    @PostMapping("/report/trigger")
    public Result<Map<String, Object>> trigger() {
        return Result.ok(reportService.generate());
    }

    /** 日报列表（不含正文，正文按 id 取） */
    @GetMapping("/reports")
    public Result<List<DailyReport>> reports() {
        List<DailyReport> list = reportMapper.selectList(
                new QueryWrapper<DailyReport>().orderByDesc("report_date").last("limit 30"));
        list.forEach(r -> r.setSummaryMd(null));
        return Result.ok(list);
    }

    @GetMapping("/reports/{id}")
    public Result<DailyReport> report(@PathVariable Long id) {
        return Result.ok(reportMapper.selectById(id));
    }

    /** 预警记录（最近 50 条） */
    @GetMapping("/alerts")
    public Result<List<AlertRecord>> alerts() {
        return Result.ok(alertMapper.selectList(
                new QueryWrapper<AlertRecord>().orderByDesc("created_at").last("limit 50")));
    }
}
