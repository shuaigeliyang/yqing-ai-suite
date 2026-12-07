package com.yqing.assistant;

/** 工具执行上下文：会话 / 操作人 / 进度回调（同步执行时 progress 为 null）。 */
public record ToolContext(String sessionId, String operator, JobProgress progress) {

    public void progress(int done, int total, String note) {
        if (progress != null) {
            progress.update(done, total, note);
        }
    }
}
