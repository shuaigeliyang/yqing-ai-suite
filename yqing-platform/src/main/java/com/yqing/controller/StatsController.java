package com.yqing.controller;

import com.yqing.common.Result;
import com.yqing.service.StatsService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

@RestController
@RequestMapping("/api/stats")
public class StatsController {

    private final StatsService stats;

    public StatsController(StatsService stats) { this.stats = stats; }

    /** 大屏总览：分类分布 / 趋势 / 风险分布 / 待办 / 引擎健康 */
    @GetMapping("/overview")
    public Result<Map<String, Object>> overview() {
        return Result.ok(stats.overview());
    }
}
