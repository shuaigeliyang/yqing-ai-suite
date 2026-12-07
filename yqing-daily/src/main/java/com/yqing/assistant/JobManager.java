package com.yqing.assistant;

import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * 任务中心：长耗时工具（批量送检 / 生成日报 / 跑门禁）异步执行，前端按 jobId 轮询进度。
 * 单实例内存态（与 yqing-cloud 的限流器同一取舍：演示/单机口径；多实例部署换 Redis + 任务队列）。
 */
@Slf4j
@Component
public class JobManager {

    public enum Status { RUNNING, DONE, FAILED }

    public static final class Job {
        public final String id = UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        public final String type;
        public final String title;
        public final String operator;
        public final long createdAt = System.currentTimeMillis();
        public volatile Status status = Status.RUNNING;
        public volatile int done;
        public volatile int total;
        public volatile String note = "排队中";
        public volatile ToolResult result;
        public volatile String error;
        public volatile long finishedAt;

        Job(String type, String title, String operator) {
            this.type = type;
            this.title = title;
            this.operator = operator;
        }

        public Map<String, Object> snapshot() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", id);
            m.put("type", type);
            m.put("title", title);
            m.put("operator", operator);
            m.put("status", status.name());
            m.put("done", done);
            m.put("total", total);
            m.put("note", note);
            m.put("createdAt", createdAt);
            m.put("finishedAt", finishedAt == 0 ? null : finishedAt);
            m.put("error", error);
            m.put("elapsedMs", (finishedAt == 0 ? System.currentTimeMillis() : finishedAt) - createdAt);
            m.put("summary", result == null ? null : result.summary());
            m.put("card", result == null ? null : result.card());
            return m;
        }
    }

    private final ExecutorService pool = Executors.newFixedThreadPool(2, r -> {
        Thread t = new Thread(r, "assistant-job");
        t.setDaemon(true);
        return t;
    });
    private final Map<String, Job> jobs = new ConcurrentHashMap<>();

    public Job submit(String type, String title, String operator, JobWork work) {
        Job job = new Job(type, title, operator);
        jobs.put(job.id, job);
        JobProgress progress = (done, total, note) -> {
            job.done = Math.max(0, done);
            job.total = Math.max(0, total);
            if (note != null) {
                job.note = note;
            }
        };
        pool.submit(() -> run(job, new ToolContext(job.id, operator, progress), work));
        trim();
        return job;
    }

    private void run(Job job, ToolContext ctx, JobWork work) {
        try {
            job.note = "执行中";
            job.result = work.run(ctx);
            job.status = Status.DONE;
        } catch (Exception e) {
            log.warn("小助手任务失败 [{}] {}: {}", job.type, job.id, e.toString());
            job.error = e.getMessage() == null ? e.toString() : e.getMessage();
            job.status = Status.FAILED;
        } finally {
            job.finishedAt = System.currentTimeMillis();
            if (job.total == 0) {
                job.total = 1;
                job.done = 1;
            }
        }
    }

    public Job get(String id) {
        return id == null ? null : jobs.get(id);
    }

    public List<Map<String, Object>> recent(int n) {
        return jobs.values().stream()
                .sorted(Comparator.comparingLong((Job j) -> j.createdAt).reversed())
                .limit(Math.max(1, n))
                .map(Job::snapshot).toList();
    }

    public int running() {
        return (int) jobs.values().stream().filter(j -> j.status == Status.RUNNING).count();
    }

    /** 只保留最近 100 个已结束任务（RUNNING 的永不淘汰） */
    private void trim() {
        List<Job> done = jobs.values().stream().filter(j -> j.status != Status.RUNNING)
                .sorted(Comparator.comparingLong((Job j) -> j.createdAt).reversed()).toList();
        for (int i = 100; i < done.size(); i++) {
            jobs.remove(done.get(i).id);
        }
    }
}
