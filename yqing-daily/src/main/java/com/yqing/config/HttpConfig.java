package com.yqing.config;

import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.client.RestTemplate;
import com.yqing.assistant.AssistantProperties;

/** 两条出站通道分级超时：平台编排要快失败，GLM 生成要给足时长 */
@Configuration
@EnableConfigurationProperties(AssistantProperties.class)
public class HttpConfig {

    /** 调上游平台：连接 2s / 读 10s（服务间调用快速失败，进降级分支） */
    @Bean("platformRest")
    public RestTemplate platformRest() {
        return build(2000, 10000);
    }

    /** 调 GLM 生成日报：连接 5s / 读 60s（生成类任务耗时长） */
    @Bean("glmRest")
    public RestTemplate glmRest() {
        return build(5000, 60000);
    }

    /** 小助手直连检测引擎：连接 2s / 读 8s（健康探针与配置都是毫秒级；历史查询也轻） */
    @Bean("engineRest")
    public RestTemplate engineRest() {
        return build(2000, 8000);
    }

    /** 小助手调回归门禁：连接 2s / 读 30s（任务受理 / 证据查询；长跑走门禁侧异步任务） */
    @Bean("regressRest")
    public RestTemplate regressRest() {
        return build(2000, 30000);
    }

    /** 小助手调清源云控制面（可选）：连接 2s / 读 10s */
    @Bean("cloudRest")
    public RestTemplate cloudRest() {
        return build(2000, 10000);
    }

    private RestTemplate build(int connectMs, int readMs) {
        SimpleClientHttpRequestFactory f = new SimpleClientHttpRequestFactory();
        f.setConnectTimeout(connectMs);
        f.setReadTimeout(readMs);
        return new RestTemplate(f);
    }
}
