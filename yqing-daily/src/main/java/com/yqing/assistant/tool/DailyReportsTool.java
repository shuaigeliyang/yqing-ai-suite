package com.yqing.assistant.tool;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.yqing.assistant.Jsons;
import com.yqing.assistant.Tool;
import com.yqing.assistant.ToolContext;
import com.yqing.assistant.ToolResult;
import com.yqing.entity.AlertRecord;
import com.yqing.entity.DailyReport;
import com.yqing.mapper.AlertRecordMapper;
import com.yqing.mapper.DailyReportMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** 历史日报列表（本地库，只读）。 */
@Component
@RequiredArgsConstructor
public class DailyReportsTool implements Tool {

    private final DailyReportMapper reportMapper;

    @Override
    public String name() {
        return "list_daily_reports";
    }

    @Override
    public String description() {
        return "日报中心的历史日报列表（日期、生成方式、新增工单/HIGH 数、告警数、引擎与平台当时的状态）";
    }

    @Override
    public Map<String, String> params() {
        return Map.of("limit", "int：返回最近几份 1~30（可省，默认 7）");
    }

    @Override
    public ToolResult execute(Map<String, Object> args, ToolContext ctx) {
        int limit = num(args, "limit", 7, 1, 30);
        List<DailyReport> list = reportMapper.selectList(new QueryWrapper<DailyReport>()
                .orderByDesc("report_date").last("limit " + limit));
        List<Map<String, Object>> rows = new ArrayList<>();
        StringBuilder sb = new StringBuilder("最近 ").append(list.size()).append(" 份日报：");
        for (DailyReport r : list) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", r.getId());
            m.put("date", String.valueOf(r.getReportDate()));
            m.put("genMode", r.getGenMode());
            m.put("totalNew", r.getTotalNew());
            m.put("high", r.getHighCount());
            m.put("mid", r.getMidCount());
            m.put("low", r.getLowCount());
            m.put("alerts", r.getAlertCount());
            m.put("manualBacklog", r.getManualBacklog());
            m.put("engineUp", r.getEngineUp());
            m.put("platformUp", r.getPlatformUp());
            rows.add(m);
            sb.append("\n- ").append(r.getReportDate()).append("：").append(r.getGenMode()).append("，新增工单 ")
              .append(r.getTotalNew()).append("（HIGH ").append(r.getHighCount()).append(" / MID ").append(r.getMidCount())
              .append(" / LOW ").append(r.getLowCount()).append("），告警 ").append(r.getAlertCount())
              .append("，转人工积压 ").append(r.getManualBacklog());
        }
        if (list.isEmpty()) {
            sb.append("（尚无日报）");
        }
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("reports", rows);
        return ToolResult.card("reports", "历史日报", data, sb.toString());
    }
}

/** 单份日报详情（按日期或 id，只读）。 */
@Component
@RequiredArgsConstructor
class DailyReportDetailTool implements Tool {

    private final DailyReportMapper reportMapper;
    private final AlertRecordMapper alertMapper;

    @Override
    public String name() {
        return "get_daily_report";
    }

    @Override
    public String description() {
        return "读取某一份日报的正文（总体研判/重点风险/处置建议/告警段）；缺省取最新一份";
    }

    @Override
    public Map<String, String> params() {
        Map<String, String> p = new LinkedHashMap<>();
        p.put("date", "string：yyyy-MM-dd（可省，默认最新）");
        p.put("id", "int：日报 id（可省，优先级低于 date）");
        return p;
    }

    @Override
    public ToolResult execute(Map<String, Object> args, ToolContext ctx) {
        String date = str(args, "date", "");
        DailyReport r;
        if (!date.isBlank()) {
            r = reportMapper.selectOne(new QueryWrapper<DailyReport>().eq("report_date", date).last("limit 1"));
        } else {
            int id = num(args, "id", -1, -1, Integer.MAX_VALUE);
            r = id > 0 ? reportMapper.selectById((long) id)
                    : reportMapper.selectOne(new QueryWrapper<DailyReport>().orderByDesc("report_date").last("limit 1"));
        }
        if (r == null) {
            return ToolResult.fail("没有找到" + (date.isBlank() ? "" : " " + date + " 的") + "日报");
        }
        List<AlertRecord> alerts = alertMapper.selectList(new QueryWrapper<AlertRecord>().eq("report_id", r.getId()));
        StringBuilder sb = new StringBuilder("日报 ").append(r.getReportDate()).append("（").append(r.getGenMode())
                .append("）：新增工单 ").append(r.getTotalNew()).append("（HIGH ").append(r.getHighCount())
                .append("），告警 ").append(alerts.size()).append(" 条：");
        for (AlertRecord a : alerts) {
            sb.append("\n- [").append(a.getLevel()).append("] ").append(a.getRuleCode()).append("：").append(a.getMessage());
        }
        sb.append("\n正文摘要：").append(Jsons.abbreviate(r.getSummaryMd() == null ? "" : r.getSummaryMd(), 1500));
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("id", r.getId());
        data.put("date", String.valueOf(r.getReportDate()));
        data.put("genMode", r.getGenMode());
        data.put("totalNew", r.getTotalNew());
        data.put("high", r.getHighCount());
        data.put("alerts", alerts.size());
        data.put("summaryMd", r.getSummaryMd());
        return ToolResult.card("report", r.getReportDate() + " 日报", data, sb.toString());
    }
}
