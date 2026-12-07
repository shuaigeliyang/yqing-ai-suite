package com.yqing.common;

import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;

/**
 * 接口角色校验注解：标注在 Controller 方法上，限定可访问角色。
 *
 * JwtFilter 解析 JWT 后读取本注解，当前用户角色不在 allowed 内则返回 403。
 * 未标注的接口沿用旧行为（登录即可访问）。
 */
@Target(ElementType.METHOD)
@Retention(RetentionPolicy.RUNTIME)
public @interface RequireRole {
    String[] value();
}
