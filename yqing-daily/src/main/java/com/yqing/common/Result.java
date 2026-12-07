package com.yqing.common;

/** 统一响应体（与 yqing-platform 同形） */
public record Result<T>(int code, String msg, T data) {

    public static <T> Result<T> ok(T data) {
        return new Result<>(0, "ok", data);
    }

    public static Result<Void> error(String msg) {
        return new Result<>(1, msg, null);
    }
}
