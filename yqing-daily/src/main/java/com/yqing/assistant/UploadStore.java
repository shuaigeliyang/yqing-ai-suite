package com.yqing.assistant;

import org.springframework.stereotype.Component;

import java.io.BufferedReader;
import java.io.StringReader;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/**
 * 上传暂存：小助手面板上传的 TXT/CSV（每行一条待检文本，或 CSV 里 text/内容 列）解析后暂存 30 分钟，
 * 对话里用 fileId 引用——「把这个文件送去检测」不必把几百条文本塞进 prompt。
 */
@Component
public class UploadStore {

    public record Upload(String id, String name, List<String> texts, long createdAt, String note) {}

    private static final long TTL_MS = 30 * 60 * 1000L;

    private final ConcurrentHashMap<String, Upload> store = new ConcurrentHashMap<>();
    private final int maxTexts;

    public UploadStore(AssistantProperties props) {
        this.maxTexts = props.uploadMax();
    }

    public Upload put(String name, byte[] bytes) {
        List<String> texts = parse(bytes);
        String note = texts.size() >= maxTexts ? "条数超过上限，只保留前 " + maxTexts + " 条" : "";
        List<String> kept = texts.size() > maxTexts ? texts.subList(0, maxTexts) : texts;
        Upload u = new Upload(UUID.randomUUID().toString().replace("-", "").substring(0, 12), name, kept,
                System.currentTimeMillis(), note);
        store.put(u.id(), u);
        cleanup();
        return u;
    }

    public Upload get(String id) {
        cleanup();
        return id == null ? null : store.get(id);
    }

    /** 解析规则：UTF-8（剥 BOM）；首行若含 text/内容 列名则按列取，否则 CSV 取首列、TXT 取整行。 */
    static List<String> parse(byte[] bytes) {
        String raw = new String(bytes, StandardCharsets.UTF_8);
        if (raw.startsWith("\uFEFF")) {
            raw = raw.substring(1);
        }
        List<String> out = new ArrayList<>();
        try (BufferedReader br = new BufferedReader(new StringReader(raw))) {
            String first = br.readLine();
            if (first == null) {
                return out;
            }
            List<String> header = splitCsv(first);
            int col = -1;
            for (int i = 0; i < header.size(); i++) {
                String h = header.get(i).trim().toLowerCase();
                if (h.equals("text") || h.equals("内容") || h.equals("评论") || h.equals("正文")) {
                    col = i;
                }
            }
            if (col >= 0) {
                String line;
                while ((line = br.readLine()) != null && out.size() < 5000) {
                    List<String> cells = splitCsv(line);
                    add(out, col < cells.size() ? cells.get(col) : "");
                }
            } else {
                add(out, String.join(",", header));   // 无表头：首行也是数据
                String line;
                while ((line = br.readLine()) != null && out.size() < 5000) {
                    add(out, line);
                }
            }
        } catch (Exception e) {
            throw new IllegalArgumentException("文件解析失败：" + e.getMessage());
        }
        return out;
    }

    private static void add(List<String> out, String s) {
        String t = s == null ? "" : s.trim();
        if (t.length() >= 4) {
            out.add(t.length() > 2000 ? t.substring(0, 2000) : t);
        }
    }

    /** 最小 CSV 切分：支持双引号包裹（内部双写引号），够用且不引依赖。 */
    static List<String> splitCsv(String line) {
        List<String> cells = new ArrayList<>();
        StringBuilder cur = new StringBuilder();
        boolean quoted = false;
        for (int i = 0; i < line.length(); i++) {
            char c = line.charAt(i);
            if (quoted) {
                if (c == '"') {
                    if (i + 1 < line.length() && line.charAt(i + 1) == '"') {
                        cur.append('"');
                        i++;
                    } else {
                        quoted = false;
                    }
                } else {
                    cur.append(c);
                }
            } else if (c == '"') {
                quoted = true;
            } else if (c == ',') {
                cells.add(cur.toString());
                cur.setLength(0);
            } else {
                cur.append(c);
            }
        }
        cells.add(cur.toString());
        return cells;
    }

    private void cleanup() {
        long now = System.currentTimeMillis();
        store.entrySet().removeIf(e -> now - e.getValue().createdAt() > TTL_MS);
    }
}
