package com.yqing.common;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.stereotype.Component;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.HandlerInterceptor;

import java.util.Arrays;

/**
 * 角色授权拦截器（RBAC 落地点）。
 *
 * 为什么不在 JwtFilter 里做：Filter 运行于 DispatcherServlet 之前，
 * 拿不到 HandlerMethod（注解解析不了）；Interceptor.preHandle 时 handler 已就绪。
 * 分层惯例：认证（你是谁）在 Filter，授权（你能干什么）在 Interceptor。
 */
@Component
public class RoleInterceptor implements HandlerInterceptor {

    @Override
    public boolean preHandle(HttpServletRequest req, HttpServletResponse resp, Object handler)
            throws Exception {
        if (!(handler instanceof HandlerMethod hm)) {
            return true;   // 静态资源等非 Controller 方法，交后续流程
        }
        RequireRole rr = hm.getMethodAnnotation(RequireRole.class);
        if (rr == null) {
            return true;   // 未标注 = 登录即可访问（认证由 JwtFilter 保证）
        }
        String role = (String) req.getAttribute("role");
        if (role != null && Arrays.stream(rr.value()).anyMatch(role::equals)) {
            return true;
        }
        resp.setStatus(403);
        resp.setContentType("application/json;charset=UTF-8");
        resp.getWriter().write("{\"code\":403,\"msg\":\"权限不足（需要 "
                + Arrays.toString(rr.value()) + "，当前 " + role + "）\",\"data\":null}");
        return false;
    }
}
