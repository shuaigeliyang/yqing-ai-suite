# -*- coding: utf-8 -*-
"""企业级向量库后端：PostgreSQL + pgvector（v3 改造 · 2026-11-30）。

职责：screen_rag.retrieve() 的 PG 镜像——同一套证据池语义：
  余弦 top-k [(motive, text, score)]；排除与查询同文的语料（防泄漏）；
  index_exclude_exp_labels 证据池过滤与 numpy 路径共用同一份策略。

启用条件（screen_rag 侧保证）：策略 retrieval_backend == "pgvector" 且内存索引未被
  评测 set_index() 替换（评测永远走内存 numpy——测试集不进 PG 检索路径，防泄漏纪律）。
降级纪律：连接失败/表缺失/维度不符 → 异常上抛，screen_rag 捕获后本次降级 numpy
  （npz 缓存兜底，服务不断流）。
检索形态：pgvector 0.4.4 无 HNSW；万行级 `ORDER BY embedding <=> q LIMIT k` 全表精确扫
  （本地毫秒级）。不建 IVFFlat——等价性优先，延迟真超标再上近似索引。
凭证：.env 的 PG_DSN；缺省 host=localhost port=5433 dbname=rumor_detect user=postgres
  （conda PostgreSQL 15.3 免密 trust，vector 0.4.4 已验收 2026-11-30）。
"""
import os
import re

import numpy as np

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DSN = "host=localhost port=5433 dbname=rumor_detect user=postgres connect_timeout=3"
_conn = None
_dsn_used = None

# 与 Python str.strip() 的常见命中对齐（含全角空格 \u3000；\x1c-\x1f 等控制符语料中不存在，不追）
TRIM_CHARS = " \t\n\r\f\v\u3000"


def dsn() -> str:
    """PG_DSN：环境变量优先（load_dotenv 之后即在 os.environ），否则直读项目 .env，最后落缺省。"""
    env = (os.environ.get("PG_DSN") or "").strip()
    if env:
        return env
    p = os.path.join(_ROOT, ".env")
    if os.path.exists(p):
        try:
            m = re.search(r"^\s*PG_DSN\s*=\s*(.+?)\s*$", open(p, encoding="utf-8").read(), re.M)
        except Exception:
            m = None
        if m:
            v = m.group(1).strip().strip('"').strip("'")
            if v and not v.startswith("#"):
                return v
    return DEFAULT_DSN


def _connect():
    global _conn, _dsn_used
    d = dsn()
    if _conn is not None and _dsn_used == d:
        return _conn
    if _conn is not None:
        try:
            _conn.close()
        except Exception:
            pass
        _conn = None
    import psycopg
    _conn = psycopg.connect(d, autocommit=True)
    _conn.execute("SET statement_timeout = 8000")   # 本地毫秒级；8s 只兜异常场景（如表锁）
    _dsn_used = d
    return _conn


def pg_retrieve(qvec, k, dataset, exclude_text="", excl_labels=None,
                excl_batches=("P4-expansion", "P5-expansion")):
    """余弦 top-k [(motive, text, score)]，与 numpy 路径同构（score 保留 3 位）。
    qvec 需 L2 归一（screen_rag 传入前已做）；dataset 为 v1/v2/v3 证据池标签。"""
    vec = "[" + ",".join(f"{x:.9g}" for x in np.asarray(qvec, dtype=np.float32).tolist()) + "]"
    excl = sorted(set(excl_labels or []))
    # 确定性双键序（与 numpy 路径逐位一致——等价性门禁契约，2026-12-01 实测踩坑后定型）：
    #   主键 trunc(score*1000) DESC：dmeta 量化嵌入存在大量并列簇（0.744×3 之类），0.001 粒度
    #     分桶是实证过跨引擎全等的粒度（pg_numpy_equiv 400 查询零分歧）；簇内差异属量化噪声；
    #   次键 id ASC（COLLATE "C" = ASCII 字节序 = numpy 字符串序）：并列簇内定序，
    #     否则两引擎在簇内各挑各的 → kNN 投票权重漂移（knn_confidence 实测 0.452→0.441）。
    # 严格镜像 numpy 生产语义：先按双键取 top-k（子查询 LIMIT），再剔除与查询同文的行，不回填
    # （自查询时返回 k-1 条，与 screen_rag.retrieve 的先选后滤行为逐位一致）。
    key = "trunc((1 - (embedding <=> %(v)s::vector)) * 1000)"
    sql = ("SELECT motive, text, 1 - (embedding <=> %(v)s::vector) AS score FROM ( "
           "SELECT id, text, motive, embedding FROM corpus_entries "
           "WHERE dataset = %(ds)s AND motive IS NOT NULL ")
    params = {"v": vec, "ds": dataset, "tc": TRIM_CHARS, "ex": exclude_text or ""}
    if excl:
        sql += "AND NOT (batch = ANY(%(eb)s) AND motive = ANY(%(el)s)) "
        params["eb"] = list(excl_batches)
        params["el"] = excl
    sql += (" ORDER BY " + key + ' DESC, id COLLATE "C" LIMIT %(k)s ) t '
            "WHERE btrim(text, %(tc)s) <> btrim(%(ex)s, %(tc)s) "
            "ORDER BY " + key + ' DESC, id COLLATE "C"')
    params["k"] = int(k)
    global _conn
    try:
        conn = _connect()
        rows = conn.execute(sql, params).fetchall()
    except Exception:
        try:
            if _conn is not None:
                _conn.close()
        except Exception:
            pass
        _conn = None
        raise
    return [(m, t, round(float(s), 3)) for m, t, s in rows]


def pg_health() -> dict:
    """快检：各数据集行数 + 维度一致性（供同步/等价性脚本与人工诊断；
    /engine/health 探针保持零 IO 纪律，不调用这里）。"""
    conn = _connect()
    out = {}
    for ds, n, dmin, dmax in conn.execute(
            "SELECT dataset, count(*), min(vector_dims(embedding)), max(vector_dims(embedding)) "
            "FROM corpus_entries WHERE motive IS NOT NULL GROUP BY dataset").fetchall():
        out[ds] = {"rows": n, "dims_ok": bool(dmin == dmax == 768)}
    return out
