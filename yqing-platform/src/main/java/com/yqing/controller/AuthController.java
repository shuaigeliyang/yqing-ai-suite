package com.yqing.controller;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.yqing.common.JwtUtil;
import com.yqing.common.PasswordService;
import com.yqing.common.RequireRole;
import com.yqing.common.Result;
import com.yqing.entity.SysUser;
import com.yqing.mapper.UserMapper;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * 认证中心：登录 / 注册 / 用户管理（ADMIN）。
 *
 * RBAC 纪律：用户管理（列表/启停/改角色/删除）仅 ADMIN；
 * 注册默认 AUDITOR，第一个用户由 init.sql 预置（admin）。
 */
@RestController
@RequestMapping("/api/auth")
@Validated
public class AuthController {

    private final UserMapper userMapper;
    private final JwtUtil jwtUtil;
    private final PasswordService passwordService;

    public AuthController(UserMapper userMapper, JwtUtil jwtUtil, PasswordService passwordService) {
        this.userMapper = userMapper;
        this.jwtUtil = jwtUtil;
        this.passwordService = passwordService;
    }

    public record LoginReq(@NotBlank String username, @NotBlank String password) {}

    public record RegisterReq(
            @NotBlank @Pattern(regexp = "^[A-Za-z0-9_\\u4e00-\\u9fa5]{3,32}$", message = "用户名 3~32 位，字母/数字/下划线/中文")
            String username,
            @NotBlank @Size(min = 6, max = 64, message = "密码 6~64 位") String password) {}

    @PostMapping("/login")
    public Result<Map<String, Object>> login(@RequestBody @Validated LoginReq req) {
        SysUser u = userMapper.selectOne(new LambdaQueryWrapper<SysUser>()
                .eq(SysUser::getUsername, req.username()));
        PasswordService.VerifyResult vr = u == null
                ? new PasswordService.VerifyResult(false, false)
                : passwordService.verify(req.password(), u.getPassword());
        if (!vr.matched()) {
            return Result.fail("用户名或密码错误");
        }
        if (u.getEnabled() != null && u.getEnabled() == 0) {
            return Result.fail("账号已被禁用");
        }
        // 惰性迁移：旧 SHA-256 口令校验通过后立刻升级为 BCrypt（一次登录换哈希，存量无感）
        if (vr.needsRehash()) {
            u.setPassword(passwordService.encode(req.password()));
            userMapper.updateById(u);
        }
        return Result.ok(Map.of("token", jwtUtil.issue(u.getUsername(), u.getRole()),
                "username", u.getUsername(), "role", u.getRole()));
    }

    /** 开放注册：默认 AUDITOR 角色（审核员自助开通） */
    @PostMapping("/register")
    public Result<Map<String, Object>> register(@RequestBody @Validated RegisterReq req) {
        Long exists = userMapper.selectCount(new LambdaQueryWrapper<SysUser>()
                .eq(SysUser::getUsername, req.username()));
        if (exists != null && exists > 0) {
            return Result.fail("用户名已存在");
        }
        SysUser u = new SysUser();
        u.setUsername(req.username());
        u.setPassword(passwordService.encode(req.password()));
        u.setRole("AUDITOR");
        u.setEnabled(1);
        userMapper.insert(u);
        return Result.ok(Map.of("username", u.getUsername(), "role", u.getRole(),
                "token", jwtUtil.issue(u.getUsername(), u.getRole())));
    }

    // ---------- 用户管理（仅 ADMIN） ----------

    public record RoleReq(@NotBlank String role) {}
    public record EnabledReq(@NotNull Integer enabled) {}

    @GetMapping("/users")
    @RequireRole("ADMIN")
    public Result<List<Map<String, Object>>> users() {
        return Result.ok(userMapper.selectList(new LambdaQueryWrapper<SysUser>().orderByAsc(SysUser::getId))
                .stream()
                .map(u -> Map.<String, Object>of(
                        "id", u.getId(), "username", u.getUsername(),
                        "role", u.getRole(), "enabled", u.getEnabled() == null ? 1 : u.getEnabled()))
                .toList());
    }

    @PutMapping("/users/{id}/role")
    @RequireRole("ADMIN")
    public Result<Void> changeRole(@PathVariable Long id, @RequestBody @Validated RoleReq req) {
        SysUser u = mustExist(id);
        if (!List.of("ADMIN", "AUDITOR").contains(req.role())) {
            return Result.fail("非法角色: " + req.role());
        }
        if (u.getUsername().equals("admin")) {
            return Result.fail("内置管理员角色不可更改");
        }
        u.setRole(req.role());
        userMapper.updateById(u);
        return Result.ok();
    }

    @PutMapping("/users/{id}/enabled")
    @RequireRole("ADMIN")
    public Result<Void> changeEnabled(@PathVariable Long id, @RequestBody @Validated EnabledReq req) {
        SysUser u = mustExist(id);
        if (u.getUsername().equals("admin")) {
            return Result.fail("内置管理员不可禁用");
        }
        u.setEnabled(req.enabled() == 0 ? 0 : 1);
        userMapper.updateById(u);
        return Result.ok();
    }

    @DeleteMapping("/users/{id}")
    @RequireRole("ADMIN")
    public Result<Void> delete(@PathVariable Long id) {
        SysUser u = mustExist(id);
        if (u.getUsername().equals("admin")) {
            return Result.fail("内置管理员不可删除");
        }
        userMapper.deleteById(id);
        return Result.ok();
    }

    private SysUser mustExist(Long id) {
        SysUser u = userMapper.selectById(id);
        if (u == null) throw new IllegalStateException("用户不存在");
        return u;
    }

}
