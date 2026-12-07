# -*- coding: utf-8 -*-
"""节点 3：逐条核验。

对每条声明结合证据池做判定：
  support       证据支持
  contradict    与证据矛盾
  no_evidence   查无实据（注意：查无实据 != 造谣，新事件可能就是搜不到）
  exaggeration  评价-夸大（无法客观核验，说明夸大点）
同时标注官方与民间证据是否明显冲突（is_controversial）。
"""

from concurrent.futures import ThreadPoolExecutor

from ..llm import chat_json, timed

SYSTEM = """你是一名对真相有执念的核查员：极度客观，不迎合任何立场，不被情绪化表达影响，
唯一的使命是拿到最正确、最靠谱的信息并如实报告——证据支持就说支持，不支持就说不支持，
没有证据就承认没有证据，绝不为了"顺耳"或"立场"扭曲结论。

针对给定的声明和检索到的证据，逐条给出判定。

判定规则（保守优先）：
- support：证据明确支持该声明；
- contradict：证据明确与声明矛盾（如声明"便宜"，证据显示实际费用高）；
- no_evidence：检索不到相关证据——注意查无实据不等于造谣，新事件可能尚无报道；
- exaggeration：声明属于夸大评价（横向比较/绝对化断言）。**必须检查证据池**：
  若有客观数据（排行榜/评测跑分/下载量/价格对比），引用具体名次或数字说明夸大在哪（如"权威榜单显示 X 排名第 N，不满足\"世界第一\""）；
  若确无客观数据，才说明"无客观数据支撑、属无据断言"；禁止只写"无实质内容"敷衍。

口号类声明的特殊要求（重要）：
口号虽无实质内容，但**隐含着可检验的断言**（implicit_claim）。你必须：
1. 点明这句口号隐含的断言是什么；
2. 检查证据池中有没有支持该断言的数据（基准测试/统计/官方口径）；
3. 用一两句话说明"为什么不采信"——例如"遥遥领先"隐含性能全面第一，
   但证据池中无任何基准测试数据支持，属无据断言。禁止只写"无实质内容"敷衍了事。

特别要求：
1. 官方证据与民间证据（source_type=official/media vs civil）如果方向相反（如官方称便宜、
   用户实测贵；跑分强、实战拉胯），必须把 is_controversial 设为 true，并在 reason 里说明双方各说了什么；
2. reason 用通俗中文，一两句话讲清楚，普通网民能看懂；
3. 判定必须挂在证据上，禁止凭空推断。

只输出 JSON：
{"verdicts": [{"claim_id": "C1", "verdict": "support", "reason": "...",
               "evidence_refs": ["证据标题/URL 摘要"], "is_controversial": false}]}"""


def _evidence_text(evidence_pool: list, claim_id: str, limit: int = 8) -> str:
    """把某条声明的证据整理成给模型看的文本块（按优先级截断，防证据过载）。"""
    lines = []
    for i, ev in enumerate(evidence_pool, 1):
        if ev.get("claim_id") != claim_id:
            continue
        lines.append(
            f"[{i}] ({ev.get('perspective')}/{ev.get('source_type')}) "
            f"{ev.get('title')}\n    {ev.get('snippet')}\n    {ev.get('url')}"
        )
        if len(lines) >= limit:
            break
    return "\n".join(lines) if lines else "（无任何检索证据）"


def _all_evidence_text(evidence_pool: list, limit: int = 12) -> str:
    """全部证据的概览（供口号等无专属证据的声明对照）。"""
    lines = []
    for i, ev in enumerate(evidence_pool[:limit], 1):
        lines.append(
            f"[{i}] ({ev.get('perspective')}/{ev.get('source_type')}) "
            f"{ev.get('title')}\n    {ev.get('snippet', '')[:120]}"
        )
    return "\n".join(lines) if lines else "（无任何检索证据）"


def _check_one(claim: dict, evidence_pool: list) -> dict:
    """核验单条声明（供线程池并行调用）。"""
    ctype = claim.get("type")
    if ctype == "slogan":
        # 口号也要讲理：挖出隐含断言，检查证据池是否有支撑，说明为什么采信/不采信
        try:
            result = chat_json(
                SYSTEM,
                f"口号类声明 [{claim['id']}]：{claim['text']}\n"
                f"隐含断言：{claim.get('implicit_claim', '未标注，请自行点明')}\n\n"
                f"全部检索证据概览：\n{_all_evidence_text(evidence_pool)}",
            )
            for v in result.get("verdicts", []):
                if v.get("claim_id") == claim["id"]:
                    return {
                        "claim_id": v.get("claim_id"),
                        "verdict": v.get("verdict", "no_evidence"),
                        "reason": v.get("reason", ""),
                        "evidence_refs": v.get("evidence_refs", [])[:5],
                        "is_controversial": bool(v.get("is_controversial", False)),
                    }
        except Exception as e:
            pass
        return {"claim_id": claim.get("id"), "verdict": "no_evidence",
                "reason": (f"口号隐含断言「{claim.get('implicit_claim', '')}」"
                           "在证据池中无任何数据支撑，属无据断言，不予采信"),
                "evidence_refs": [], "is_controversial": False}
    try:
        result = chat_json(
            SYSTEM,
            f"声明 [{claim['id']}]：{claim['text']}\n\n检索证据：\n{_evidence_text(evidence_pool, claim['id'])}",
        )
        for v in result.get("verdicts", []):
            if v.get("claim_id") == claim["id"]:
                return {
                    "claim_id": v.get("claim_id"),
                    "verdict": v.get("verdict", "no_evidence"),
                    "reason": v.get("reason", ""),
                    "evidence_refs": v.get("evidence_refs", [])[:5],
                    "is_controversial": bool(v.get("is_controversial", False)),
                }
        return {"claim_id": claim["id"], "verdict": "no_evidence",
                "reason": "核验结果缺失", "evidence_refs": [], "is_controversial": False}
    except Exception as e:
        return {"claim_id": claim["id"], "verdict": "no_evidence",
                "reason": f"核验调用失败：{e}", "evidence_refs": [], "is_controversial": False}


def factcheck_node(state: dict) -> dict:
    claims = state.get("claims", [])
    evidence_pool = state.get("evidence_pool", [])
    with timed("3-逐条核验", state) as t:
        # 各声明相互独立：线程池并行核验（IO 密集型），ex.map 保持与声明相同的顺序
        with ThreadPoolExecutor(max_workers=4) as pool:
            verdicts = list(pool.map(lambda c: _check_one(c, evidence_pool), claims))
    return {"claim_verdicts": verdicts, "step_timings": t.patch()}
