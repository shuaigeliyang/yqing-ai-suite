# -*- coding: utf-8 -*-
"""检测历史持久化（SQLite 单文件库）。

选型理由（面试口径）：引擎是算法服务，历史记录是运维数据不是业务数据——
SQLite 零部署、单文件随项目走，不与③平台的 MySQL 业务库混装（存储按服务职责分层）。
写入失败绝不影响检测主链路（best-effort）。
"""
import json
import os
import sqlite3
import threading

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(_ROOT, "engine_history.db")
_lock = threading.Lock()   # SQLite 文件锁跨线程，应用层串行化写入

_DDL = """
CREATE TABLE IF NOT EXISTS detection_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT DEFAULT (datetime('now','localtime')),
    caller     TEXT DEFAULT 'web',
    kind       TEXT NOT NULL,              -- screen | deep
    text       TEXT,
    label      TEXT,                       -- screen: 动机标签 / deep: 五分类结论
    confidence REAL,
    warn       INTEGER DEFAULT 0,
    result_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_hist_ts ON detection_history(ts);
CREATE INDEX IF NOT EXISTS idx_hist_label ON detection_history(label);
"""


def _conn():
    c = sqlite3.connect(DB_PATH, timeout=5)
    c.row_factory = sqlite3.Row
    return c


def init():
    with _lock, _conn() as c:
        c.executescript(_DDL)


def record(kind: str, text: str, label: str, confidence, warn: bool,
           result: dict, caller: str = "web") -> None:
    """落一条检测记录；任何异常静默（持久化不挡主链路）。"""
    try:
        with _lock, _conn() as c:
            c.execute(
                "INSERT INTO detection_history(kind, text, label, confidence, warn, result_json, caller) "
                "VALUES (?,?,?,?,?,?,?)",
                (kind, (text or "")[:2000], label, confidence, 1 if warn else 0,
                 json.dumps(result, ensure_ascii=False)[:8000], caller))
    except Exception:
        pass


def query(kind: str | None, label: str | None, page: int = 1, size: int = 20) -> dict:
    """分页查询（倒序）。返回 {total, rows:[...]}，result_json 不下发给列表页。"""
    where, args = [], []
    if kind:
        where.append("kind=?"); args.append(kind)
    if label:
        where.append("label=?"); args.append(label)
    w = (" WHERE " + " AND ".join(where)) if where else ""
    with _lock, _conn() as c:
        total = c.execute(f"SELECT COUNT(*) n FROM detection_history{w}", args).fetchone()["n"]
        rows = c.execute(
            f"SELECT id, ts, caller, kind, text, label, confidence, warn "
            f"FROM detection_history{w} ORDER BY id DESC LIMIT ? OFFSET ?",
            args + [size, max(0, (page - 1) * size)]).fetchall()
    return {"total": total, "rows": [dict(r) for r in rows]}


def summary(days: int = 7) -> dict:
    """统计页数据：总量/今日/预警/深查 + 近 N 日趋势 + 动机分布。"""
    with _lock, _conn() as c:
        total = c.execute("SELECT COUNT(*) n FROM detection_history").fetchone()["n"]
        today = c.execute("SELECT COUNT(*) n FROM detection_history WHERE date(ts)=date('now','localtime')").fetchone()["n"]
        warns = c.execute("SELECT COUNT(*) n FROM detection_history WHERE warn=1").fetchone()["n"]
        deeps = c.execute("SELECT COUNT(*) n FROM detection_history WHERE kind='deep'").fetchone()["n"]
        trend = c.execute(
            "SELECT date(ts) d, COUNT(*) n FROM detection_history "
            "WHERE date(ts) >= date('now', ?) GROUP BY date(ts) ORDER BY d",
            (f'-{days - 1} days',)).fetchall()
        by_label = c.execute(
            "SELECT COALESCE(label,'unknown') l, COUNT(*) n FROM detection_history "
            "GROUP BY label ORDER BY n DESC LIMIT 12").fetchall()
    return {"total": total, "today": today, "warns": warns, "deeps": deeps,
            "trend": [{"date": r["d"], "count": r["n"]} for r in trend],
            "byLabel": [{"label": r["l"], "count": r["n"]} for r in by_label]}
