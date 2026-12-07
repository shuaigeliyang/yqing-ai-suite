# -*- coding: utf-8 -*-
"""组装 LangGraph 流水线。

结构：
    START -> parse -> search -> factcheck -> (条件) persona -> verdict -> END
                                        └------ skip: 直接 verdict -------┘
"""

from langgraph.graph import END, START, StateGraph

from .nodes import (
    factcheck_node,
    parse_node,
    persona_node,
    search_node,
    should_run_persona,
    verdict_node,
)
from .state import AnalysisState


def build_graph():
    """构建并编译流水线图（可重复调用，便于测试）。"""
    g = StateGraph(AnalysisState)

    g.add_node("parse", parse_node)
    g.add_node("search", search_node)
    g.add_node("factcheck", factcheck_node)
    g.add_node("persona", persona_node)
    g.add_node("verdict", verdict_node)

    g.add_edge(START, "parse")
    g.add_edge("parse", "search")
    g.add_edge("search", "factcheck")
    # persona 是条件节点：有声称身份或是评论区样本才执行，否则直达裁决
    g.add_conditional_edges(
        "factcheck",
        should_run_persona,
        {"run": "persona", "skip": "verdict"},
    )
    g.add_edge("persona", "verdict")
    g.add_edge("verdict", END)

    return g.compile()


def run_analysis(text: str, claimed_identity: str = "", is_comment_section: bool = False,
                 prior_label: str = "") -> dict:
    """一键运行完整分析，返回最终 state。

    prior_label（v4 可选）：初筛假设的动机类。传入后深查按类目聚焦取证——
    风险类假设会补「是否已辟谣的传言」定向检索并强制进入反串/水军分析（见 nodes/_prior.py）。
    留空 = v3 原行为：init_state 与提示词逐字节不变（/engine/deep 不传此参数）。
    """
    app = build_graph()
    init_state = {
        "raw_text": text,
        "claimed_identity": claimed_identity,
        "is_comment_section": is_comment_section,
        "error": "",
        "step_timings": {},
    }
    if prior_label:
        init_state["prior_label"] = prior_label
    return app.invoke(init_state)
