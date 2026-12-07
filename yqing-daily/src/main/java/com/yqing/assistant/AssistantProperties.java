package com.yqing.assistant;

import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * 小助手运行参数（application.yml: assistant.*）。
 * record 构造绑定：缺省值兜底，配置文件只写需要覆盖的项。
 * 不加 @Component——构造绑定由 HttpConfig 的 @EnableConfigurationProperties 注册（加 @Component 会走构造器自动装配而失败）。
 */
@ConfigurationProperties(prefix = "assistant")
public record AssistantProperties(int maxSteps, int historyTurns, String exportDir, int batchMax,
                                  int jobTimeoutSeconds, int uploadMax) {

    public AssistantProperties {
        if (maxSteps <= 0) maxSteps = 5;
        if (historyTurns <= 0) historyTurns = 6;
        if (exportDir == null || exportDir.isBlank()) exportDir = "reports/exports";
        if (batchMax <= 0) batchMax = 50;
        if (jobTimeoutSeconds <= 0) jobTimeoutSeconds = 600;
        if (uploadMax <= 0) uploadMax = 500;
    }
}
