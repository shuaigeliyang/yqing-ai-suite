package com.yqing.common;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;
import org.springframework.web.method.HandlerMethod;

import java.io.IOException;
import java.util.Arrays;

/**
 * JWT 认证 + 角色校验过滤器：
 *  - /api/auth/** 放行（登录/注册）；
 *  - 其余 /api/** 要求 Bearer Token；
 *  - 方法标了 @RequireRole 时校验角色，不符返回 403（RBAC 落地点）。
 */
@Component
public class JwtFilter extends OncePerRequestFilter {

    private final JwtUtil jwtUtil;

    public JwtFilter(JwtUtil jwtUtil) { this.jwtUtil = jwtUtil; }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        String p = request.getRequestURI();
        // 仅放行登录/注册；/api/auth/users 等管理接口仍需认证 + ADMIN 角色
        if (!p.startsWith("/api/")) return true;
        return p.equals("/api/auth/login") || p.equals("/api/auth/register");
    }

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse resp, FilterChain chain)
            throws ServletException, IOException {
        String auth = req.getHeader("Authorization");
        if (auth == null || !auth.startsWith("Bearer ")) {
            unauthorized(resp, "缺少 token");
            return;
        }
        Claims claims;
        try {
            claims = jwtUtil.parse(auth.substring(7));
        } catch (JwtException | IllegalArgumentException e) {
            unauthorized(resp, "token 无效或已过期");
            return;
        }
        req.setAttribute("username", claims.getSubject());
        req.setAttribute("role", claims.get("role", String.class));
        // 角色校验已移至 RoleInterceptor（Filter 阶段拿不到 HandlerMethod，注解解析不了）
        chain.doFilter(req, resp);
    }

    private void unauthorized(HttpServletResponse resp, String msg) throws IOException {
        resp.setStatus(401);
        resp.setContentType("application/json;charset=UTF-8");
        resp.getWriter().write("{\"code\":401,\"msg\":\"" + msg + "\",\"data\":null}");
    }

    private void forbidden(HttpServletResponse resp, String msg) throws IOException {
        resp.setStatus(403);
        resp.setContentType("application/json;charset=UTF-8");
        resp.getWriter().write("{\"code\":403,\"msg\":\"" + msg + "\",\"data\":null}");
    }
}
