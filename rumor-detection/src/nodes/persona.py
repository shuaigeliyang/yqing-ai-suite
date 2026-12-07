# -*- coding: utf-8 -*-
"""节点 4：反串 / 水军分析（条件节点，可跳过）。

两种工作模式：
  A. 身份一致性检查：用户填写了 claimed_identity 时，分析语言风格、
     极端化程度、话术模式与该身份画像的矛盾点 -> 反串风险等级。
  B. 评论区样本分析：is_comment_section 时，统计口号式刷评占比与雷同度
     -> 水军信号强度。

诚实边界：输出永远是"矛盾点/风险等级"，不是"此人就是反串"的指控。
"""

from ..llm import chat_json, timed
from . import _prior

SYSTEM = """你是网络行为分析师。分析给定文本的语言行为特征，判断是否存在反串或水军迹象。

分析维度：
1. 身份-语言一致性：文本的语言风格、专业术语使用、关注点是否像其所声称身份的人？
   （如自称"资深医生"却用营销话术；自称某产品用户却只喊口号不谈使用细节）
2. 极端化程度：是否存在过度表演式的极端立场表达？
3. 话术模式：是否含有典型带节奏模式（双标对比、诱导转发、身份绑架、饭圈口号刷屏）？
4. 评论区样本模式：多条评论是否高度雷同、口号化、缺乏具体使用细节？

诚实边界：你无法读心，只能给出"语言行为与声称身份的矛盾程度"。

只输出 JSON：
{"risk_level": "none|suspect|high", "reason": "总评一句话",
 "contradictions": ["矛盾点1", "矛盾点2"],
 "slogan_ratio": 0.0, "similarity_note": "雷同度简评（仅评论区模式）"}
（slogan_ratio = 口号式评论占比 0~1；非评论区模式给 0）"""


def should_run_persona(state: dict) -> str:
    """条件边：有声称身份 或 是评论区样本 才进入本节点（v4：初筛假设落在风险类时也进入）。"""
    if state.get("claimed_identity") or state.get("is_comment_section") or _prior.prior_risk(state):
        return "run"
    return "skip"


def persona_node(state: dict) -> dict:
    with timed("4-反串水军分析", state) as t:
        identity = state.get("claimed_identity", "")
        mode_hint = (
            f"发布者声称身份：{identity}\n" if identity else ""
        ) + (
            "这是一组评论区样本（多条评论），请重点做刷评模式分析。\n"
            if state.get("is_comment_section") else ""
        ) + _prior.persona_hint(state)   # v4 深查聚焦：既无声称身份也非评论区样本时，用初筛假设补位
        try:
            result = chat_json(
                SYSTEM,
                f"{mode_hint}待分析文本：\n{state['raw_text'][:1500]}",
            )
            persona = {
                "risk_level": result.get("risk_level", "none"),
                "reason": result.get("reason", ""),
                "contradictions": result.get("contradictions", [])[:6],
                "slogan_ratio": float(result.get("slogan_ratio", 0) or 0),
                "similarity_note": result.get("similarity_note", ""),
            }
        except Exception as e:
            persona = {"risk_level": "none", "reason": f"分析调用失败：{e}",
                       "contradictions": [], "slogan_ratio": 0.0, "similarity_note": ""}
    return {"persona_report": persona, "step_timings": t.patch()}
