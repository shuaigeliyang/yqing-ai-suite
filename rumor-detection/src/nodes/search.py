# -*- coding: utf-8 -*-
"""节点 2：证据检索（双视角 + 并行加速）。

性能设计：
  - 检索词批量生成：一次 LLM 调用为全部声明出官方/民间两组检索词（原来每条声明一次）；
  - 并行搜索：所有 (声明, 视角) 的搜索任务交给线程池 4 路并发（IO 密集型）。
"""

from concurrent.futures import ThreadPoolExecutor, as_completed

from ..llm import chat_json, timed, web_search
from . import _prior

SYSTEM = """你是检索词生成器。针对给定的每条事实声明，生成两组中文检索词。

关键纪律：检索词必须包含声明的**核心事件词**（政策名/事件名/产品名/动作），
不能只用机构名或年份——只搜"人民日报"只会搜到首页，必须搜到报道本身。

技术型号/产品版本号特殊规则（重要）：纯型号名（如"GLM-5.3""deepseek-flash"）裸搜
几乎必然落空，必须拼上品牌中文全称或类别词再搜：
- 声明"glm-5.3是国产模型" → official："智谱 GLM-5.3 大模型 发布"，而不是"GLM-5.3"
- 声明"deepseek发布了新模型" → official："DeepSeek 深度求索 新模型 发布 评测"

1. official（官方向）：机构名 + 核心事件词 + 文种（公告/通知/报道）。
2. civil（民间向）：核心事件词 + 口语词（实测/体验/解读/怎么看/多少钱）。

示例：
声明「财政部等三部门发布2026年新能源汽车购置税减免公告」
- official："财政部 税务总局 2026 新能源汽车 购置税 公告"
- civil："2026 新能源汽车 购置税 减半 怎么算"

一次为所有声明生成。只输出 JSON：
{"plan": [{"claim_id": "C1", "queries": [
    {"perspective": "official", "query": "..."},
    {"perspective": "civil", "query": "..."},
    {"perspective": "weixin", "query": "..."},
    {"perspective": "tech", "query": "型号名 site:huggingface.co"}]},
  ...]}
每条声明恰好三组基础检索词（official/civil/weixin 各一）；
**若声明涉及具体技术型号/产品版本**（AI 模型名、芯片、软件版本号），
追加第 4 条 tech 查询：`"{品牌+型号}"`（模型类，将走 HuggingFace 模型库核验真实性与热度）或
`"{品牌+型号}" site:github.com`（软件类）；
**若声明是评价/夸大类**（"世界第一""最强""超越XX"等横向比较、绝对化断言），
必须追加 rank 查询：`"{核心对象} 排行榜 评测 对比"`（找客观数据：榜单/跑分/下载量/价格），
以及 wiki 查询：`"{核心对象}"`（百科词条核验地位与事实基础）。
保持简洁。"""

# 域名粗分信源类型（KISS：够用即可，不追求完备）
_OFFICIAL_DOMAINS = ("gov.cn", "court.gov", "12377.cn", ".edu.cn", "piyao.org.cn")
_MEDIA_DOMAINS = ("people.com", "xinhuanet", "cctv", "thepaper", "chinanews", "news.cn",
                  "caixin", "yicai", "bjnews", "36kr", "ifeng", "sina", "163.com", "sohu", "qq.com")
# 其余（zhihu / 贴吧 / 微博 / 论坛 / 个人博客）一律视为民间

_MAX_PARALLEL_SEARCH = 4


def _source_type(url: str, source: str) -> str:
    text = (url or "") + " " + (source or "")
    if any(d in text for d in _OFFICIAL_DOMAINS):
        return "official"
    if any(d in text for d in _MEDIA_DOMAINS):
        return "media"
    return "civil"


def _plan_queries(fact_claims: list) -> dict:
    """一次性为全部声明生成检索词，返回 {claim_id: [query_item, ...]}。"""
    plan = {}
    try:
        listing = "\n".join(f"[{c['id']}] {c['text']}" for c in fact_claims)
        result = chat_json(SYSTEM, f"事实声明清单：\n{listing}")
        for item in result.get("plan", []):
            cid = item.get("claim_id")
            qs = [q for q in item.get("queries", []) if q.get("query")]
            if cid and qs:
                plan[cid] = qs[:4]  # official / civil / weixin / tech 四视角
    except Exception:
        pass
    # 兜底：漏掉的声明退化为原文检索，保证流水线不断
    for c in fact_claims:
        if c["id"] not in plan:
            qs = [
                {"perspective": "official", "query": c["text"]},
                {"perspective": "civil", "query": c["text"] + " 实测 评价"},
            ]
            if c.get("type") == "exaggeration":
                qs.append({"perspective": "rank", "query": c["text"][:40] + " 排行榜 评测 对比"})
                qs.append({"perspective": "wiki", "query": c["text"][:40]})
            plan[c["id"]] = qs
    return plan


def search_node(state: dict) -> dict:
    evidence_pool = []
    fact_claims = [c for c in state.get("claims", []) if c.get("type") in ("fact", "exaggeration")]
    with timed("2-证据检索", state) as t:
        plan = _plan_queries(fact_claims)

        # 任务清单：
        #   plan 生成的 (official / civil / weixin) 查询——weixin 走搜狗微信通道；
        #   每条 fact 声明追加一条「辟谣平台定向检索」（必应 site: 语法，走官方辟谣数据库）
        tasks = []  # (claim_id, perspective, query, engine)
        focused = bool(state.get("prior_label"))   # v4 深查聚焦：取证改走 so360 通道（必应对中文关键词查询几乎全空）
        for cid, qs in plan.items():
            for q in qs:
                perspective = q.get("perspective", "civil")
                # weixin 走搜狗微信；tech（site: 定向）与默认瀑布里的必应都支持 site 语法
                if perspective == "weixin":
                    engine = "weixin"
                elif perspective == "tech":
                    engine = "hf"
                elif perspective == "wiki":
                    # 维基直连国内网络不可达，改用必应检索百科/权威词条
                    engine = "bing"
                elif "site:" in q.get("query", ""):
                    engine = "bing"
                else:
                    engine = "so360" if focused else "waterfall"
                tasks.append((cid, perspective, q.get("query", ""), engine))
        # v4 深查聚焦：风险类假设 → 追加「是否已辟谣的传言」定向检索（prior_label 为空时不追加）
        tasks += _prior.extra_queries(state, fact_claims)
        for c in fact_claims:
            core = " ".join(c["text"][:40].split())
            tasks.append((c["id"], "official", f"{core} site:piyao.org.cn", "bing"))
        # 保证夸大声明必有客观数据检索（排行榜/评测/百科），LLM 漏了就补
        _by_id = {c["id"]: c for c in fact_claims}
        _have = {(cid, p) for cid, p, _, _ in tasks}
        for cid, c in _by_id.items():
            if c.get("type") != "exaggeration":
                continue
            core = " ".join(c["text"][:50].split())
            if (cid, "rank") not in _have:
                tasks.append((cid, "rank", core + " 排行榜 评测 对比", "waterfall"))
            if (cid, "wiki") not in _have:
                tasks.append((cid, "wiki", c["text"][:40], "wiki"))

        with ThreadPoolExecutor(max_workers=_MAX_PARALLEL_SEARCH) as pool:
            futures = {
                pool.submit(web_search, query, 4, engine): (cid, perspective, query)
                for cid, perspective, query, engine in tasks
            }
            for fut in as_completed(futures):
                cid, perspective, query = futures[fut]
                for hit in fut.result():
                    evidence_pool.append({
                        "claim_id": cid,
                        "query": query,
                        "perspective": perspective,
                        "source_type": _source_type(hit.get("url", ""), hit.get("source", "")),
                        "title": hit.get("title", ""),
                        "url": hit.get("url", ""),
                        "snippet": hit.get("snippet", "")[:300],
                    })

        # 兜底：检索词质量波动时，零证据的声明用声明原文补搜一次
        covered = {e["claim_id"] for e in evidence_pool}
        for c in fact_claims:
            if c["id"] not in covered:
                fallback = c["text"][:60]
                for hit in web_search(fallback, 4):
                    evidence_pool.append({
                        "claim_id": c["id"],
                        "query": f"(补搜) {fallback}",
                        "perspective": "official",
                        "source_type": _source_type(hit.get("url", ""), hit.get("source", "")),
                        "title": hit.get("title", ""),
                        "url": hit.get("url", ""),
                        "snippet": hit.get("snippet", "")[:300],
                    })
        # 证据池质量：按信源分级排序 + URL/标题去重（官方优先）+ 每条声明截断 8 条
        _srank = {"official": 0, "media": 1, "civil": 2}
        _seen, _dedup = set(), []
        for _e in sorted(evidence_pool, key=lambda x: _srank.get(x.get("source_type"), 3)):
            _key = _e.get("url") or _e.get("title")
            if _key in _seen:
                continue
            _seen.add(_key)
            _dedup.append(_e)
        _capped = {}
        for _e in _dedup:
            _capped.setdefault(_e["claim_id"], [])
            if len(_capped[_e["claim_id"]]) < 8:
                _capped[_e["claim_id"]].append(_e)
        evidence_pool = [_e for _cid in _capped for _e in _capped[_cid]]
    return {"evidence_pool": evidence_pool, "step_timings": t.patch()}
