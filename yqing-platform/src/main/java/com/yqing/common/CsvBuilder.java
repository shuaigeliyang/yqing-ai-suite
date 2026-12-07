package com.yqing.common;

import java.nio.charset.StandardCharsets;
import java.util.List;

/**
 * CSV 构建（UTF-8 BOM，Excel 双击直接打开不乱码）。
 * 转义规则按 RFC 4180：含逗号 / 引号 / 换行 的字段加双引号，内部引号翻倍。
 */
public final class CsvBuilder {

    public static final String BOM = "\uFEFF";

    private CsvBuilder() {}

    public static String build(List<String> header, List<List<Object>> rows) {
        StringBuilder sb = new StringBuilder(BOM);
        sb.append(line(header.stream().map(String::valueOf).toList())).append("\r\n");
        for (List<Object> row : rows) {
            sb.append(line(row.stream().map(CsvBuilder::cell).toList())).append("\r\n");
        }
        return sb.toString();
    }

    public static byte[] bytes(String csv) {
        return csv.getBytes(StandardCharsets.UTF_8);
    }

    private static String line(List<String> cells) {
        return String.join(",", cells);
    }

    private static String cell(Object v) {
        return v == null ? "" : escape(String.valueOf(v));
    }

    static String escape(String s) {
        if (s.indexOf(',') < 0 && s.indexOf('"') < 0 && s.indexOf('\n') < 0 && s.indexOf('\r') < 0) {
            return s;
        }
        return '"' + s.replace("\"", "\"\"") + '"';
    }
}
