# -*- coding: utf-8 -*-
"""LangGraph 全局状态定义。

整条流水线共享一个 State：每个节点读取上游产出、写入自己的结果。
数据结构全部使用原生 dict/list，方便打印、存库和 JSON 序列化。
"""

from typing import TypedDict


class ClaimItem(TypedDict, total=False):
    """单条声明（parse 节点产出）。"""
    id: str                # 编号，如 "C1"
    type: str              # fact=可核查事实声明 / exaggeration=评价性夸大声明 / slogan=情绪口号
    text: str              # 声明原文
    entities: list         # 关键实体（人名/机构/时间/数字/价格）
    missing_basis: str     # 夸大声明缺少的依据类型（仅 exaggeration 有值）


class EvidenceItem(TypedDict, total=False):
    """单条证据（search 节点产出）。"""
    claim_id: str          # 归属的声明编号
    query: str             # 使用的检索词
    perspective: str       # official=官方向检索 / civil=民间向检索
    source_type: str       # official=官方 / media=媒体 / civil=民间（按域名粗分）
    title: str
    url: str
    snippet: str           # 摘要


class ClaimVerdict(TypedDict, total=False):
    """单条声明的核验结论（factcheck 节点产出）。"""
    claim_id: str
    verdict: str           # support=支持 / contradict=矛盾 / no_evidence=查无实据 / exaggeration=评价-夸大
    reason: str            # 判定理由（中文，面向普通用户）
    evidence_refs: list    # 引用的证据（claim_id + url 摘要）
    is_controversial: bool # 官方与民间证据是否明显冲突（争议点）


class AnalysisState(TypedDict, total=False):
    """流水线全局状态。"""
    # ---- 输入 ----
    raw_text: str              # 待分析的原始文本
    claimed_identity: str      # 发布者声称的身份（可空，空则跳过反串分析）
    is_comment_section: bool   # 输入是否为评论区样本（多条评论）
    prior_label: str           # 初筛假设的动机类（可空）。融合判定 v4 深查聚焦用；空 = v3 原行为逐字节不变

    # ---- 各节点产出 ----
    claims: list               # list[ClaimItem]
    evidence_pool: list        # list[EvidenceItem]
    claim_verdicts: list       # list[ClaimVerdict]
    persona_report: dict       # 反串/水军分析结果（可为 None）
    final_verdict: dict        # {label, confidence, summary}

    # ---- 运行信息 ----
    error: str                 # 致命错误描述（无则空串）
    step_timings: dict         # {节点名: 耗时秒}
