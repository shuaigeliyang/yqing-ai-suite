package com.yqing.assistant.tool;

import com.yqing.assistant.ExportService;
import com.yqing.assistant.Tool;
import com.yqing.assistant.ToolContext;
import com.yqing.assistant.ToolResult;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;

/** 报表下载（写文件，同步）：把别的业务的台账导成 CSV，返回下载链接。 */
@Component
@RequiredArgsConstructor
public class ExportReportTool implements Tool {

    private final ExportService exportService;

    @Override
    public String name() {
        return "export_business_report";
    }

    @Override
    public String description() {
        return "下载其他业务的报表为 CSV：tickets=工单台账，reviews=复核台账（含金标列），daily=日报汇总，"
                + "regress=门禁报告台账，usage=清源云租户用量（需管理令牌）；返回下载链接与行数";
    }

    @Override
    public Map<String, String> params() {
        Map<String, String> p = new LinkedHashMap<>();
        p.put("kind", "string：tickets / reviews / daily / regress / usage（必填）");
        p.put("days", "int：最近几天 1~3650（可省，默认 30）");
        p.put("status", "string：tickets 专用，PENDING / PENDING_MANUAL / CONFIRMED / FALSE_ALARM（可省）");
        p.put("level", "string：tickets 专用，HIGH / MID / LOW（可省）");
        return p;
    }

    @Override
    public boolean write() {
        return true;   // 产生文件（无业务副作用，但 prompt 里让模型先确认报表类型）
    }

    @Override
    public ToolResult execute(Map<String, Object> args, ToolContext ctx) throws Exception {
        String kind = str(args, "kind", "");
        int days = num(args, "days", 30, 1, 3650);
        Map<String, Object> r = exportService.export(kind, days, str(args, "status", ""), str(args, "level", ""));
        String summary = "已导出「" + r.get("kindName") + "」：" + r.get("rows") + " 行（最近 " + days + " 天），文件 "
                + r.get("filename") + "，下载链接 " + r.get("url");
        return ToolResult.card("file", "报表已导出：" + r.get("kindName"), r, summary);
    }
}
