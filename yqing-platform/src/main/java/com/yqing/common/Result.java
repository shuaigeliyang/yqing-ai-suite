package com.yqing.common;

/** 统一响应体 */
public record Result<T>(int code, String msg, T data) {
    public static <T> Result<T> ok(T data) { return new Result<>(0, "ok", data); }
    public static Result<Void> ok() { return new Result<>(0, "ok", null); }
    public static <T> Result<T> fail(String msg) { return new Result<>(1, msg, null); }
}
