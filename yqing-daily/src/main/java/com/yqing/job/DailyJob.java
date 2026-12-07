package com.yqing.job;

import com.yqing.service.ReportService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.Map;

/** 每日定时生成日报（cron 见 application.yml）；手动触发走同一入口，逻辑不分叉 */
@Slf4j
@Component
@RequiredArgsConstructor
public class DailyJob {

    private final ReportService reportService;

    @Scheduled(cron = "${report.cron}")
    public void tick() {
        try {
            Map<String, Object> s = reportService.generate();
            log.info("[定时日报] date={} mode={} alerts={} -> {}",
                    s.get("reportDate"), s.get("genMode"), s.get("alertCount"), s.get("file"));
        } catch (Exception e) {
            log.error("[定时日报] 生成失败", e);
        }
    }
}
