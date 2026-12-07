# -*- coding: utf-8 -*-
"""初筛 v3 · 检索增强 ICL + 置信分流 + 路由分层（2026-11-25 引擎重塑 · 14 号清单 P-B/P-D）。

思路（v2 起，昴君方案）：标注语料不拿来「训练」，而是向量化外挂成记忆——
查询时取最近邻标注样本拼 few-shot，交给 LLM 判动机；纯 kNN 投票作零 LLM 成本基线。
为什么不训：稀有类真实样本极少（统计模型学不动），且「动机」是语义语用层
特征，TF-IDF 表面 n-gram 够不着——把语义理解交还 LLM，标注语料只当证据用。

v3 在 v2 之上加的三件套（每件都有消融，见 corpus/P3训练报告.md 的 v2 章节）：
  1. prompt 显式化：七类真实定义 + 三对易混淆边界（instigator↔hotblood /
     instigator↔unclear / baiter↔normal）写死进 system prompt；
  2. 置信分流：kNN 加权投票与 LLM 结论不一致 → 置信降档（×factor），进 REVIEW 层；
  3. 路由分层：/engine/screen 新增 tier 字段（只增不改，向后兼容）
       NORMAL_FAST  高置信 normal 直出（route=fast）
       RISK_DIRECT  高置信风险类直出（照常建单）
       REVIEW       其余转人工；低置信且属于 downgrade 名单的风险类 → label 降级 unclear
     上线门槛：某类 F1 < gate.min_f1 且 support ≥ gate.min_support（见 metrics_latest.json）
     → 该类判定一律降级 unclear（转人工）：不自动断言一个自己判不准的类。

检索三件套（与前项目 data-analysis-agent 同款管管，2026-11-23 昴君钦点搬入）：
  1. 双路召回（可选）：Ollama shaw/dmeta-embedding-zh 余弦 top-30 ∪ BM25（char 二元）top-30
  2. 精排（可选）：BAAI/bge-reranker-v2-m3 CrossEncoder 取 top-k 拼 few-shot
  3. 兜底链：Ollama 不在线→本地 bge-small-zh；reranker 缺失→按余弦序取 top-k
  消融实测（v1 数据）：BM25+rerank 负贡献（61.1%→56.5%），默认关闭，留开关。

策略配置：config/screen_policy.json（缺省用 DEFAULT_POLICY）；环境变量 RAG_DATASET /
RAG_BM25 / RAG_RERANK 为部署期覆盖（评测消融用 policy= 参数，不动文件）。
"""

import json
import os

import numpy as np

from .llm import MODEL_NAME, chat_json
from .screen import BAD_CLASSES, MOTIVE_ZH

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POLICY_FILE = os.path.join(_ROOT, "config", "screen_policy.json")
METRICS_FILE = os.path.join(_ROOT, "corpus", "exp_runs", "metrics_latest.json")


def _dataset_path_default() -> str:
    """默认数据集：策略文件说 v2 且文件存在 → v2；否则 v1（回滚只需 RAG_DATASET=v1）。"""
    env = (os.environ.get("RAG_DATASET") or "").strip()
    if env:
        return env if os.path.isabs(env) else os.path.join(_ROOT, env)
    tag = str(load_policy().get("dataset", "v2"))
    if tag != "v1":   # v2 / v3 / ...：文件存在才启用，缺文件回落 v1（回滚只需把 dataset 改回）
        p = os.path.join(_ROOT, "corpus", f"dataset_{tag}.jsonl")
        if os.path.exists(p):
            return p
    return os.path.join(_ROOT, "corpus", "dataset_v1.jsonl")


def dataset_path() -> str:
    return _dataset_path_default()


def dataset_tag(path: str | None = None) -> str:
    """数据集版本标签：v1 的缓存文件名保持 embeddings_<engine>.npz 不变（v1 全家不动）。"""
    stem = os.path.splitext(os.path.basename(path or dataset_path()))[0]
    return stem.replace("dataset_", "") or "v1"


def _ollama_url() -> str:
    """OLLAMA_HOST 常被配成绑定地址（0.0.0.0 / 裸 host:port / 不带端口），
    客户端要的是可访问 URL：补协议、换回环地址、缺端口补 11434。"""
    from urllib.parse import urlparse
    raw = (os.environ.get("OLLAMA_HOST") or "").strip() or "127.0.0.1:11434"
    raw = raw.replace("0.0.0.0", "127.0.0.1")
    if not raw.startswith(("http://", "https://")):
        raw = "http://" + raw
    if urlparse(raw).port is None:   # 实测坑：OLLAMA_HOST=0.0.0.0 → 打到 80 端口吃 404
        raw += ":11434"
    return raw.rstrip("/")


OLLAMA_URL = _ollama_url()
OLLAMA_EMBED_MODEL = "shaw/dmeta-embedding-zh"
RERANK_MODEL = os.environ.get("RERANK_MODEL", r"D:/ano/models/bge-reranker-v2-m3")
K_DEFAULT = 10
RECALL_N = 30   # 每路召回条数（双路去重后交精排）
RISK_CLASSES = ("hotblood", "instigator", "baiter", "shill", "falseflag")
TIER_NORMAL_FAST, TIER_RISK_DIRECT, TIER_REVIEW = "NORMAL_FAST", "RISK_DIRECT", "REVIEW"

# ---------- 策略（上线门槛 / 分层阈值 / 检索配置） ----------

DEFAULT_POLICY = {
    "policy_version": "v3.0-provisional",
    "dataset": "v2",
    "k": 10,
    "use_bm25": False,
    "use_rerank": False,
    "explicit_prompt": True,
    "agree_guard": True,
    "disagree_conf_factor": 0.7,
    "normal_min_conf": 0.60,
    "risk_min_conf": 0.60,
    "downgrade_classes": ["instigator", "baiter", "falseflag", "shill"],
    "index_exclude_exp_labels": [],   # 从 few-shot 证据池剔除的扩编块标签（如 ["shill"]）
    "gate": {"min_f1": 0.45, "min_support": 10},
    "svm_model": "v1",
    "retrieval_backend": "numpy",   # v3 企业级改造新增：numpy（npz 内存暴力）| pgvector（PG 余弦检索）
    "ft_screen": "off",             # v5 新增：融合层微调分类器信号 off|on（best-effort，未部署自动跳过）
}
POLICY_EDITABLE = ("k", "use_bm25", "use_rerank", "explicit_prompt", "agree_guard",
                   "disagree_conf_factor", "normal_min_conf", "risk_min_conf",
                   "downgrade_classes", "gate", "policy_version", "svm_model", "dataset", "index_exclude_exp_labels",
                   "retrieval_backend",
                   "ft_screen")

_policy = None
_policy_mtime = None
_metrics = None
_metrics_mtime = None


def _read_json(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[RAG初筛] 读取 {os.path.basename(path)} 失败，沿用默认：{str(e)[:80]}")
        return None


def load_policy(force: bool = False) -> dict:
    """策略热加载：文件 mtime 变了才重读（/engine/config PUT 后立即生效，无需重启）。"""
    global _policy, _policy_mtime
    mt = os.path.getmtime(POLICY_FILE) if os.path.exists(POLICY_FILE) else 0.0
    if _policy is not None and not force and mt == _policy_mtime:
        return _policy
    pol = json.loads(json.dumps(DEFAULT_POLICY))
    user = _read_json(POLICY_FILE) if mt else None
    if isinstance(user, dict):
        for key, val in user.items():
            if isinstance(val, dict) and isinstance(pol.get(key), dict):
                pol[key].update(val)
            else:
                pol[key] = val
    _policy, _policy_mtime = pol, mt
    return pol


def save_policy(updates: dict) -> dict:
    """更新策略文件（只收白名单键，类型校验），返回生效后的策略。"""
    pol = load_policy(force=True)
    changed = {}
    for key, val in (updates or {}).items():
        if key not in POLICY_EDITABLE:
            raise ValueError(f"不可修改的配置项: {key}")
        old = pol[key]
        if isinstance(old, bool):
            val = val if isinstance(val, bool) else str(val).lower() in ("1", "true", "yes", "on")
        elif isinstance(old, int) and not isinstance(old, bool):
            val = int(val)
        elif isinstance(old, float):
            val = float(val)
        elif isinstance(old, list):
            if not isinstance(val, list):
                raise ValueError(f"{key} 需要数组")
        elif isinstance(old, dict):
            if not isinstance(val, dict):
                raise ValueError(f"{key} 需要对象")
            val = {**old, **val}
        else:
            val = str(val)
        if key == "svm_model" and val not in ("v1", "v2"):
            raise ValueError("svm_model 只能是 v1 / v2")
        if key == "dataset" and val not in ("v1", "v2", "v3"):
            raise ValueError("dataset 只能是 v1 / v2 / v3")
        if key == "retrieval_backend" and val not in ("numpy", "pgvector"):
            raise ValueError("retrieval_backend 只能是 numpy / pgvector")
        if key == "ft_screen" and val not in ("off", "on"):
            raise ValueError("ft_screen 只能是 off / on")
        if key == "k" and not (1 <= val <= 30):
            raise ValueError("k 需在 1~30")
        if key in ("normal_min_conf", "risk_min_conf", "disagree_conf_factor") and not (0 < val <= 1):
            raise ValueError(f"{key} 需在 (0,1]")
        pol[key] = val
        changed[key] = val
    pol["gate"] = {**DEFAULT_POLICY["gate"], **(pol.get("gate") or {})}
    os.makedirs(os.path.dirname(POLICY_FILE), exist_ok=True)
    tmp = POLICY_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(pol, f, ensure_ascii=False, indent=2)
    os.replace(tmp, POLICY_FILE)   # 原子替换：并发读不会读到半截文件
    load_policy(force=True)
    return pol


def effective_policy(overrides: dict | None = None) -> dict:
    pol = dict(load_policy())
    if overrides:
        pol.update({k: v for k, v in overrides.items() if v is not None})
    return pol


def gated_classes(pol: dict | None = None) -> set:
    """上线门槛命中的类：最近一次评测里 F1 < min_f1 且 support ≥ min_support。"""
    global _metrics, _metrics_mtime
    mt = os.path.getmtime(METRICS_FILE) if os.path.exists(METRICS_FILE) else 0.0
    if _metrics is None or mt != _metrics_mtime:
        _metrics, _metrics_mtime = (_read_json(METRICS_FILE) if mt else None), mt
    pol = pol or load_policy()
    gate = pol.get("gate") or {}
    out = set()
    per = (_metrics or {}).get("per_class") or {}
    for label, m in per.items():
        try:
            if float(m.get("f1", 1.0)) < float(gate.get("min_f1", 0.45)) \
                    and int(m.get("support", 0)) >= int(gate.get("min_support", 10)):
                out.add(label)
        except (TypeError, ValueError):
            continue
    return out


def apply_tier(label: str, conf: float, agree: bool, pol: dict, gated: bool = False) -> tuple:
    """路由分层（纯函数，评测离线复用）。返回 (tier, final_label)。
    NORMAL_FAST  高置信 normal 直出（route=fast，不建单）
    RISK_DIRECT  高置信风险类直出（照常建单/预警）
    REVIEW       其余转人工：低置信/门槛命中且在 downgrade 名单 → label 降级 unclear
    """
    if label == "normal":
        if conf >= float(pol["normal_min_conf"]) and agree:
            return TIER_NORMAL_FAST, "normal"
        return TIER_REVIEW, "normal"
    if label in RISK_CLASSES:
        if gated or conf < float(pol["risk_min_conf"]):
            if label in (pol.get("downgrade_classes") or []):
                return TIER_REVIEW, "unclear"
            return TIER_REVIEW, label
        return TIER_RISK_DIRECT, label
    return TIER_REVIEW, label


def route_of(tier: str) -> str:
    return "fast" if tier == TIER_NORMAL_FAST else "deep"


def _route(label: str, conf: float) -> str:
    """后续动作路由（与本地初筛 screen.py 同语义）：normal 且置信度过放行闸门 → fast。"""
    return "fast" if label == "normal" and conf >= 0.60 else "deep"


# ---------- prompt（显式化版本；v1 原句保留作消融基线） ----------

MOTIVE_DEFS = {
    "normal": "正常发言：真诚表达观点/情绪/信息，不挑动群体对立、不伪装身份、无组织化刷评痕迹；真诚求知的提问也算。",
    "hotblood": "过激但真诚：情绪很冲（骂人、感叹、激烈表态），但针对的是事件或观点本身，说的是自己的真实立场，不挑动两个群体互斗。",
    "instigator": "拱火引战：有意挑动对立、把水搅浑——给群体贴标签、煽动他人攻击、反问/激将拱火、制造「我们 vs 他们」框架。",
    "baiter": "钓鱼提问：问句外壳 + 内嵌偏见或错误前提，目的是引人上钩吵架；常伪装成「不懂就问」的天真口吻。",
    "falseflag": "反串黑：伪装成某群体一员发表极端/丢人的言论，让路人对该群体产生恶感；口吻像真成员，观点极端且常自我暴露夸张身份。",
    "shill": "水军刷评：有组织的刷评口吻——模板化吹捧或抹黑、口号复读、号召转发带节奏、多家联动的话术感。",
    "unclear": "无法判断：信息不足、语义含糊、纯转发无观点，看不出上述任何动机。",
}
BOUNDARIES = (
    ("instigator↔hotblood", "区别在「针对谁」：hotblood 骂的是事件/观点，instigator 挑动的是人群互斗；"
                            "有明确的对立框架和煽动对象才判 instigator。"),
    ("instigator↔unclear", "有明确挑动对象与对立框架 → instigator；只是语气冲、信息不足、看不出针对谁 → unclear"
                           "（情绪很强则按 hotblood）。"),
    ("baiter↔normal", "baiter 的问句内嵌偏见/错误前提、目的是引人上钩；normal 的提问是真诚求知、无预设立场。"),
)
SYSTEM_BASE = "你是严格的评论动机判官，只输出 JSON 对象。"
SYSTEM_EXPLICIT = (
    "你是严格的评论动机判官，只输出 JSON 对象。\n"
    "七类动机的定义：\n" + "\n".join(f"- {k}：{v}" for k, v in MOTIVE_DEFS.items()) + "\n"
    "三对最容易混淆的边界：\n" + "\n".join(f"- {name}：{rule}" for name, rule in BOUNDARIES) + "\n"
    "判定纪律：先看「针对谁、想达成什么」，再看表面字词；拿不准宁可给 unclear，不要硬猜。"
)

# ---------- 嵌入 ----------

_index = None   # {"ids", "texts", "motives", "mat"}（mat 已 L2 归一）
_index_override = False   # 评测 set_index() 注入 train-only 索引时为 True：PG 后端一律让路（防泄漏）
_st_model = None
_engine = None  # "dmeta"（Ollama 主力）或 "bge"（本地兜底）
_bm25 = None
_reranker = None


def _ollama_embed(texts: list) -> list:
    """Ollama embedding：优先批量端点 /api/embed，404（老版本/冷加载瞬态）退单条 /api/embeddings。"""
    import urllib.error
    import urllib.request

    def _post(path: str, payload: dict):
        req = urllib.request.Request(OLLAMA_URL + path,
                                     data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))

    out = []
    for i in range(0, len(texts), 32):
        batch = texts[i:i + 32]
        try:
            out += _post("/api/embed", {"model": OLLAMA_EMBED_MODEL, "input": batch})["embeddings"]
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            for t in batch:   # 老端点：一次一条
                out.append(_post("/api/embeddings",
                                 {"model": OLLAMA_EMBED_MODEL, "prompt": t})["embedding"])
    return out


def _bge_embed(texts: list) -> list:
    global _st_model
    if _st_model is None:
        from sentence_transformers import SentenceTransformer
        try:
            _st_model = SentenceTransformer("BAAI/bge-small-zh-v1.5", local_files_only=True)
        except Exception:
            _st_model = SentenceTransformer("BAAI/bge-small-zh-v1.5")
    out = []
    for i in range(0, len(texts), 64):
        out += _st_model.encode(texts[i:i + 64], normalize_embeddings=True).tolist()
    return out


def embed_engine() -> str:
    """探测可用嵌入引擎（一次探测定终身，Ollama 优先）。"""
    global _engine
    if _engine:
        return _engine
    for attempt in range(2):   # Ollama 冷加载偶发 404：隔 3 秒再试一次
        try:
            _ollama_embed(["探测"])
            _engine = "dmeta"
            print(f"[RAG初筛] 嵌入引擎：{OLLAMA_EMBED_MODEL} @ {OLLAMA_URL}")
            return _engine
        except Exception as e:
            detail = ""
            if hasattr(e, "read"):
                try:
                    detail = " 响应体:" + e.read()[:150].decode("utf-8", "replace")
                except Exception:
                    pass
            print(f"[RAG初筛] Ollama 探测失败({OLLAMA_URL}/api/embed)：{str(e)[:80]}{detail}")
            if attempt == 0:
                import time as _t
                _t.sleep(3)
    _engine = "bge"
    print("[RAG初筛] 退回本地 bge-small-zh")
    return _engine


def embed_model_name() -> str:
    return (f"{OLLAMA_EMBED_MODEL} @ Ollama" if embed_engine() == "dmeta"
            else "BAAI/bge-small-zh-v1.5（本地兜底）")


def embed_texts(texts: list) -> list:
    return _ollama_embed(texts) if embed_engine() == "dmeta" else _bge_embed(texts)


def _normalize(mat: np.ndarray) -> np.ndarray:
    return mat / np.maximum(np.linalg.norm(mat, axis=1, keepdims=True), 1e-9)


def _cache_file(path: str) -> str:
    tag = dataset_tag(path)
    eng = embed_engine()
    return os.path.join(_ROOT, "corpus",
                        f"embeddings_{eng}.npz" if tag == "v1" else f"embeddings_{eng}_{tag}.npz")


def load_index(force: bool = False, path: str | None = None):
    """标注语料的向量索引（懒加载 + 按引擎/数据集分文件落盘缓存；数据集变了自动重建）。"""
    global _index, _bm25
    if _index is not None and not force:
        return _index
    ds = path or dataset_path()
    rows = [json.loads(l) for l in open(ds, encoding="utf-8") if l.strip()]
    # 与 v1 口径一致：只按「有标签」过滤，不做长度过滤——缓存键是 id 列表，多一道过滤就会让
    # 旧缓存失效触发重建（2026-11-25 实测踩坑：重建时 npz 句柄未关，Windows 下 os.replace 被拒）
    rows = [r for r in rows if r.get("motive")]
    ids = [r["id"] for r in rows]
    texts = [r["text"] for r in rows]
    motives = [r["motive"] for r in rows]
    cache = _cache_file(ds)
    if os.path.exists(cache) and not force:
        with np.load(cache, allow_pickle=True) as z:   # with：读完即关句柄，重建时才能替换文件
            same = list(z["ids"]) == ids
            vecs = np.array(z["vecs"]) if same else None
        if same:   # 数据集没变，缓存可用
            _index = _filter_evidence({"ids": ids, "texts": texts, "motives": motives, "mat": _normalize(vecs)}, rows)
            _bm25 = None
            return _index
    print(f"[RAG初筛] 构建/刷新向量索引：{len(texts)} 条 × {embed_model_name()}（{dataset_tag(ds)}）")
    vecs = np.array(embed_texts(texts), dtype=np.float32)
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    tmp = cache + ".tmp.npz"
    np.savez_compressed(tmp, ids=np.array(ids, dtype=object), vecs=vecs)
    os.replace(tmp, cache)
    _index = _filter_evidence({"ids": ids, "texts": texts, "motives": motives, "mat": _normalize(vecs)}, rows)
    _bm25 = None
    return _index


def _filter_evidence(index: dict, rows: list) -> dict:
    """证据池过滤（策略 index_exclude_exp_labels）：把扩编块里指定标签的行从 few-shot 证据池剔除，
    缓存与数据文件都不动（只动内存索引）。动机：2026-11-25 实测扩编块 797 条 shill 标注的转发号召型微博
    会把 v1 风格查询的近邻带偏（旧 108 条子集 61.1% → 48.1%）。"""
    excl = set(load_policy().get("index_exclude_exp_labels") or [])
    if not excl:
        return index
    keep = [i for i, r in enumerate(rows)
            if not (r.get("batch") in ("P4-expansion", "P5-expansion") and r.get("motive") in excl)]
    if len(keep) == len(rows):
        return index
    print(f"[RAG初筛] 证据池剔除扩编块标签 {sorted(excl)}：{len(rows)} → {len(keep)} 条")
    return {"ids": [index["ids"][i] for i in keep], "texts": [index["texts"][i] for i in keep],
            "motives": [index["motives"][i] for i in keep], "mat": index["mat"][keep]}


def set_index(index: dict | None):
    """评测用：把索引替换成 train-only 子集（测试集一律不进索引）；传 None 恢复懒加载。"""
    global _index, _bm25, _index_override
    _index, _bm25 = index, None
    _index_override = index is not None


def _tokens(s: str) -> list:
    """中文 BM25 切词：字符二元（短文本足够稳，免 jieba 依赖）。"""
    s = s.strip()
    return [s[i:i + 2] for i in range(len(s) - 1)] or [s]


def _bm25_search(idx, text: str, n: int = RECALL_N) -> list:
    """BM25 召回（返回语料行号；跳过与查询同文的自身）。"""
    global _bm25
    if _bm25 is None:
        from rank_bm25 import BM25Okapi
        _bm25 = BM25Okapi([_tokens(t) for t in idx["texts"]])
    scores = _bm25.get_scores(_tokens(text))
    out = []
    for j in np.argsort(-scores):
        if scores[j] <= 0:
            break
        if idx["texts"][j].strip() == text.strip():
            continue
        out.append(int(j))
        if len(out) >= n:
            break
    return out


def _get_reranker():
    """bge-reranker-v2-m3 CrossEncoder（懒加载；模型目录缺失返回 None 走余弦兜底）。"""
    global _reranker
    if _reranker is None:
        if not os.path.exists(RERANK_MODEL):
            print(f"[RAG初筛] 重排模型不存在（{RERANK_MODEL}），按余弦序取 top-k")
            return None
        try:
            import torch
            from sentence_transformers import CrossEncoder
            device = "cuda" if torch.cuda.is_available() else "cpu"
            _reranker = CrossEncoder(RERANK_MODEL, max_length=512, device=device,
                                     trust_remote_code=True)
            print(f"[RAG初筛] 重排就绪（bge-reranker-v2-m3 @ {device}）")
        except Exception as e:
            print("[RAG初筛] 重排模型加载失败，走余弦兜底：", str(e)[:100])
            return None
    return _reranker


def _dual_order(idx: dict, keys: np.ndarray) -> np.ndarray:
    """确定性双键排序：(keys 降序, id 升序)。dmeta 量化嵌入存在大量同分并列簇，单键排序在簇内
    的顺序是各引擎的实现细节（np.argsort quicksort / PG 物理序），两引擎必须共用同一双键序，
    等价性门禁才有「逐位一致」的契约（2026-12-01 冒烟实测：并列换位使 knn_confidence 漂移）。
    idrank 缓存在索引 dict 里（set_index 注入的索引首次检索时自动补算）。"""
    rank = idx.get("idrank")
    if rank is None or len(rank) != len(keys):
        rank = np.argsort(np.argsort(np.array(idx["ids"])))
        idx["idrank"] = rank
    return np.lexsort((rank, -keys))


def retrieve(text: str, k: int = K_DEFAULT, use_bm25: bool = None, use_rerank: bool = None,
             policy: dict | None = None) -> list:
    """召回→精排→top-k [(motive, text, score)]。开关可配（策略文件 / 环境变量 RAG_BM25 / RAG_RERANK，
    默认纯余弦 top-k）；评测防泄漏：与查询完全同文的语料两路都剔除。
    policy：调用方的 per-call 覆盖直通到这里（rag_screen 的策略必须与分流阈值读同一份——
    否则 per-call 切 retrieval_backend 会静默失效，2026-12-01 冒烟实测踩坑）。"""
    pol = effective_policy(policy)
    if use_bm25 is None:
        use_bm25 = (os.environ.get("RAG_BM25") == "1") if "RAG_BM25" in os.environ else bool(pol["use_bm25"])
    if use_rerank is None:
        use_rerank = (os.environ.get("RAG_RERANK") == "1") if "RAG_RERANK" in os.environ else bool(pol["use_rerank"])
    if pol.get("retrieval_backend") == "pgvector" and not _index_override and not (use_bm25 or use_rerank):
        # v3 企业级改造：PG+pgvector 检索层。三个安全门：
        #  ① 评测 set_index 注入后永远走内存 numpy（防泄漏纪律，_index_override 门）；
        #  ② BM25/rerank 消融开关打开时走 numpy 全管线（PG 路径只服务默认纯余弦口径）；
        #  ③ PG 任何失败（连接/表/维度）→ 本次自动降级 numpy，npz 兜底，服务不断流。
        try:
            from . import vector_store
            q = _normalize(np.array(embed_texts([text]), dtype=np.float32))[0]
            return vector_store.pg_retrieve(q, k, dataset_tag(), exclude_text=text,
                                             excl_labels=pol.get("index_exclude_exp_labels") or [])
        except Exception as e:
            print(f"[RAG初筛] PG 检索失败，本次降级 numpy：{str(e)[:120]}")
    idx = load_index()
    q = _normalize(np.array(embed_texts([text]), dtype=np.float32))[0]
    sims = idx["mat"] @ q
    keys = np.trunc(sims * 1000)          # 确定性主键：0.001 粒度分桶（与 PG 侧 trunc(score*1000) 同一契约）
    cand = {}
    for j in _dual_order(idx, keys)[: (RECALL_N if (use_bm25 or use_rerank) else k)]:
        if idx["texts"][j].strip() != text.strip():
            cand[int(j)] = float(sims[j])
    if use_bm25:
        for j in _bm25_search(idx, text):
            cand.setdefault(int(j), float(sims[int(j)]))
    js = list(cand)
    if not js:
        return []
    rr = _get_reranker() if use_rerank else None
    if rr is not None and len(js) > k:
        pairs = [[text, idx["texts"][j][:512]] for j in js]
        scores = rr.predict(pairs, show_progress_bar=False)
        ranked = sorted(range(len(js)), key=lambda i: -float(scores[i]))[:k]
        return [(idx["motives"][js[i]], idx["texts"][js[i]], round(float(scores[rank_i]), 3))
                for rank_i, i in enumerate(ranked)]
    order = sorted(js, key=lambda j: (-keys[j], idx["ids"][j]))[:k]
    return [(idx["motives"][j], idx["texts"][j], round(cand[j], 3)) for j in order]


def vote(neigh: list) -> tuple:
    """kNN 排名加权投票（精排分与余弦分不同纲，用名次最稳）。返回 (label, conf)。"""
    votes = {}
    for rank, (m, _, _) in enumerate(neigh):
        votes[m] = votes.get(m, 0.0) + 1.0 / (rank + 1)
    label = max(votes, key=votes.get)
    return label, min(votes[label] / (sum(votes.values()) or 1), 0.99)


def rag_screen(text: str, k: int = None, use_llm: bool = True,
               use_bm25: bool = None, use_rerank: bool = None, policy: dict | None = None) -> dict:
    """检索增强初筛：召回 + 可选精排取 top-k few-shot，交 LLM 判定
    （use_llm=False 时纯检索投票，零 LLM 成本）。返回结构与 screen() 对齐 + v3 新增字段：
    tier / raw_label / knn_label / agree / gated / policy_version（只增不改）。"""
    if not (text or "").strip():
        return {"ok": False, "reason": "文本为空"}
    pol = effective_policy(policy)
    if k is None:
        k = int(pol["k"])
    neigh = retrieve(text, k, use_bm25=use_bm25, use_rerank=use_rerank, policy=pol)
    if not neigh:
        return {"ok": False, "reason": "索引为空"}
    knn_label, knn_conf = vote(neigh)
    nb = [{"label": m, "text": t[:40], "score": s} for m, t, s in neigh[:3]]
    gate = gated_classes(pol)
    if not use_llm:
        tier, final = apply_tier(knn_label, knn_conf, True, pol, knn_label in gate)
        return {"ok": True, "label": final, "label_zh": MOTIVE_ZH.get(final, final),
                "confidence": round(knn_conf, 3), "warn": False,
                "route": route_of(tier), "reason": f"检索 top-{k} 排名加权投票",
                "neighbors": nb, "tier": tier, "raw_label": knn_label, "knn_label": knn_label,
                "knn_confidence": round(knn_conf, 3), "agree": True,
                "gated": knn_label in gate, "policy_version": pol["policy_version"]}
    defs = "\n".join(f"- {k_}：{v}" for k_, v in MOTIVE_ZH.items())
    shots = "\n".join(f"[{MOTIVE_ZH.get(m, m)}] {t[:80]}" for m, t, _ in neigh)
    tail = (f"判定下面这条评论的动机，输出 {{\"label\":\"...\",\"confidence\":0到1,"
            f"\"reason\":\"一句话依据\"}}：\n{text}")
    if pol["explicit_prompt"]:
        system, user = SYSTEM_EXPLICIT, (
            f"参考：与待判评论最相似的 {k} 条已标注样本（格式 [标签] 内容）：\n{shots}\n\n"
            f"参考样本是证据不是答案——语义优先，别被表面字词带偏。{tail}")
    else:   # v1 原句（消融基线，逐字保留）
        system, user = SYSTEM_BASE, (
            f"七分类定义：\n{defs}\n\n参考：与待判评论最相似的 {k} 条已标注样本（格式 [标签] 内容）：\n"
            f"{shots}\n\n参考样本是证据不是答案——语义优先，别被表面字词带偏。{tail}")
    verdict = chat_json(system, user)
    label = verdict.get("label", "")
    if label not in MOTIVE_ZH:   # 模型吐了野标签：退检索投票（检索配置保持一致）
        return rag_screen(text, k, use_llm=False, use_bm25=use_bm25, use_rerank=use_rerank,
                          policy=policy)
    conf = max(0.0, min(1.0, float(verdict.get("confidence", 0.5))))
    raw_label = label
    agree = (knn_label == label)
    if not agree and pol["agree_guard"]:
        conf = round(conf * float(pol["disagree_conf_factor"]), 3)   # 置信分流：两路不一致 → 降档
    is_gated = label in gate
    tier, final = apply_tier(label, conf, agree, pol, is_gated)
    return {"ok": True, "label": final, "label_zh": MOTIVE_ZH.get(final, final),
            "confidence": round(conf, 3),
            "warn": final in BAD_CLASSES and conf >= 0.45,
            "route": route_of(tier), "reason": str(verdict.get("reason", ""))[:120],
            "engine": f"检索ICL(k={k})+{MODEL_NAME}",
            "neighbors": nb, "tier": tier, "raw_label": raw_label, "knn_label": knn_label,
            "knn_confidence": round(knn_conf, 3), "agree": agree, "gated": is_gated,
            "policy_version": pol["policy_version"]}


def health_info() -> dict:
    """/engine/health 的自检信息（只增字段）：索引规模 / 嵌入引擎 / 策略版本 / 门槛命中类。
    纪律：探针必须快——不在这里触发嵌入探测或建索引（冷启动建索引可能要分钟级，
    平台侧健康探针只有 3~15s 超时，慢了会被误判成引擎离线）。未就绪就如实报 cold。"""
    pol = load_policy()
    ds = dataset_path()
    info = {"dataset": dataset_tag(ds), "datasetRows": 0, "indexRows": None, "indexState": "cold",
            "embedModel": "未探测（首次调用时探测）", "policyVersion": pol["policy_version"],
            "k": int(pol["k"]), "explicitPrompt": bool(pol["explicit_prompt"]),
            "agreeGuard": bool(pol["agree_guard"]), "gatedClasses": sorted(gated_classes(pol)),
            "model": MODEL_NAME, "svmModel": pol.get("svm_model", "v1"),
            "retrievalBackend": pol.get("retrieval_backend", "numpy")}
    try:
        with open(ds, encoding="utf-8") as f:
            info["datasetRows"] = sum(1 for l in f if l.strip())
    except Exception:
        pass
    if _engine:
        info["embedModel"] = embed_model_name()
    if _index is not None:
        info["indexRows"], info["indexState"] = len(_index["ids"]), "warm"
    return info
