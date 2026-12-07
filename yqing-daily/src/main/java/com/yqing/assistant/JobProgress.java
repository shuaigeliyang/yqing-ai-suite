package com.yqing.assistant;

/** 长耗时任务的进度回调（任务中心把 done/total/note 暴露给前端轮询）。 */
@FunctionalInterface
public interface JobProgress {
    void update(int done, int total, String note);
}

/** 任务体：允许抛受检异常（工具的 execute 声明 throws Exception），由 JobManager 统一转 FAILED。 */
@FunctionalInterface
interface JobWork {
    ToolResult run(ToolContext ctx) throws Exception;
}
