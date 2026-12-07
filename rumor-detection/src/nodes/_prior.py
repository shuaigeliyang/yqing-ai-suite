# -*- coding: utf-8 -*-
"""深查聚焦（融合判定 v4 · 阶段 B）：初筛假设 prior_label 的只读辅助。

铁律：prior_label 为空时，这里的每个函数都返回空串 / False / 空列表——
老深查路径（/engine/deep）不传 prior_label，行为与 v3 逐字节一致。
"""
from ..screen import MOTIVE_ZH

# 需要聚焦取证的风险类（与 screen_rag.RISK_CLASSES 同源；hotblood 是真诚过激，不聚焦）
PRIOR_RISK = ("instigator", "baiter", "falseflag", "shill")


def prior_risk(state: dict) -> bool:
    """初筛假设是否落在需要聚焦的风险类上。"""
    return state.get("prior_label") in PRIOR_RISK


def prior_name(state: dict) -> str:
    """「反串黑」这样的中文类名（与初筛 label_zh 同源）。"""
    return MOTIVE_ZH.get(state.get("prior_label") or "", "")


def parse_hint(state: dict) -> str:
    """声明抽取的聚焦提示：按类目指明优先抽出哪类声明。"""
    label = state.get("prior_label") or ""
    if label == "falseflag" or label == "shill":
        return ("\n\n初筛假设：该文本可能带有身份伪装或组织化刷评痕迹——"
                "请优先抽出涉及「身份声称 / 群体归属 / 号召转发」的声明。")
    if label == "instigator":
        return ("\n\n初筛假设：该文本可能在挑动群体对立——"
                "请优先抽出其对立框架所依据的事实断言（给群体贴的标签、指控的具体行为）。")
    if label == "baiter":
        return ("\n\n初筛假设：该问句可能内嵌偏见或错误前提——"
                "请把问句背后的预设写成 fact 声明（可核查时）。")
    return ""


def persona_hint(state: dict) -> str:
    """反串/水军分析的聚焦提示（仅在既无声称身份、也非评论区样本时补位）。"""
    if not prior_risk(state) or state.get("claimed_identity") or state.get("is_comment_section"):
        return ""
    return (f"初筛假设：该文本可能属于「{prior_name(state)}」，"
            "请重点核查身份-语言一致性与带节奏话术模式。\n")


def verdict_hint(state: dict) -> str:
    """综合裁决的提示：只告知假设，明令不得因此放宽裁决纪律。"""
    if not (state.get("prior_label") or ""):
        return ""
    return f"\n\n初筛假设（仅供参考，不得因此放宽裁决纪律）：该文本可能属于「{prior_name(state)}」。"


def extra_queries(state: dict, fact_claims: list) -> list:
    """按类目追加的取证任务 [(claim_id, perspective, query, engine)]。
    风险类假设 → 给前两条事实声明各补一条「是否已辟谣的传言」定向检索，走取证通道 so360。"""
    if not prior_risk(state):
        return []
    out = []
    for c in fact_claims[:2]:
        core = " ".join(c["text"][:30].split())
        out.append((c["id"], "rumor", f"{core} 谣言 辟谣", "so360"))
    return out
