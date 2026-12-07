package com.yqing.controller;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.yqing.common.RequireRole;
import com.yqing.common.Result;
import com.yqing.engine.EngineClient;
import com.yqing.entity.ReviewLog;
import com.yqing.mapper.ReviewLogMapper;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.client.RestTemplate;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 系统底座：服务健康聚合 + 审计日志查询。
 *
 * 服务健康：平台自探 + 编排的三个子系统（引擎/日报/门禁）逐个探活并计时——
 * 管理后台的「一键看全景」，排障时不用挨个开四个页面。
 * 审计日志：复核留痕（review_log）的查询视图，仅 ADMIN（RBAC）。
 */
@RestController
@RequestMapping("/api/system")
public class SystemController {

    private final EngineClient engineClient;
    private final ReviewLogMapper reviewLogMapper;
    private final RestTemplate probe;

    public SystemController(EngineClient engineClient, ReviewLogMapper reviewLogMapper) {
        this.engineClient = engineClient;
        this.reviewLogMapper = reviewLogMapper;
        SimpleClientHttpRequestFactory f = new SimpleClientHttpRequestFactory();
        f.setConnectTimeout(1500);
        f.setReadTimeout(3000);
        this.probe = new RestTemplate(f);
    }

    @GetMapping("/health")
    public Result<List<Map<String, Object>>> health() {
        List<Map<String, Object>> out = new ArrayList<>();
        out.add(service("清源社区平台", "http://127.0.0.1:8400/", true, 0));
        out.add(probeOne("AI 检测引擎", "http://127.0.0.1:8300/engine/health"));
        out.add(probeOne("AI 日报服务", "http://127.0.0.1:8500/api/reports"));
        out.add(probeOne("AI 门禁大盘", "http://127.0.0.1:8600/api/reports"));
        return Result.ok(out);
    }

    private Map<String, Object> service(String name, String url, boolean up, long latencyMs) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("name", name);
        m.put("url", url);
        m.put("up", up);
        m.put("latencyMs", latencyMs);
        return m;
    }

    private Map<String, Object> probeOne(String name, String url) {
        long t0 = System.currentTimeMillis();
        boolean up = false;
        try {
            probe.getForObject(url, String.class);
            up = true;
        } catch (Exception ignored) {
            // 探活失败 = 服务不可达，前端红点呈现
        }
        return service(name, url, up, up ? System.currentTimeMillis() - t0 : -1);
    }

    @GetMapping("/audit-logs")
    @RequireRole("ADMIN")
    public Result<Map<String, Object>> auditLogs(@RequestParam(defaultValue = "1") long page,
                                                 @RequestParam(defaultValue = "15") long size) {
        Page<ReviewLog> p = reviewLogMapper.selectPage(new Page<>(page, size),
                new LambdaQueryWrapper<ReviewLog>().orderByDesc(ReviewLog::getId));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("total", p.getTotal());
        out.put("rows", p.getRecords());
        return Result.ok(out);
    }
}
