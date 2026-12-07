package com.yqing.assistant;

import java.nio.charset.StandardCharsets;
import java.util.List;

/** CSV 构建（UTF-8 BOM，Excel 双击直接打开）；转义按 RFC 4180。 */
public final class CsvBuilder {

    public static final String BOM = "\uFEFF";

    private CsvBuilder() {}

    public static String build(List<String> header, List<List<Object>> rows) {
        StringBuilder sb = new StringBuilder(BOM);
        sb.append(String.join(",", header)).append("\r\n");
        for (List<Object> row : rows) {
            StringBuilder line = new StringBuilder();
            for (int i = 0; i < row.size(); i++) {
                if (i > 0) {
                    line.append(',');
                }
                line.append(escape(row.get(i) == null ? "" : String.valueOf(row.get(i))));
            }
            sb.append(line).append("\r\n");
        }
        return sb.toString();
    }

    public static byte[] bytes(String csv) {
        return csv.getBytes(StandardCharsets.UTF_8);
    }

    static String escape(String s) {
        if (s.indexOf(',') < 0 && s.indexOf('"') < 0 && s.indexOf('\n') < 0 && s.indexOf('\r') < 0) {
            return s;
        }
        return '"' + s.replace("\"", "\"\"") + '"';
    }
}
