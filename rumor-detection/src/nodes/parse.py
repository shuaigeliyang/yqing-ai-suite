# -*- coding: utf-8 -*-
"""节点 1：声明抽取（三分法）。

把原文拆成三类独立声明：
  fact         可核查事实声明（实体：人名/机构/时间/数字/价格）
  exaggeration 评价性夸大声明（横向比较、绝对化断言 -> 标注缺什么依据）
  slogan       情绪口号（无实质内容，后续计入刷评信号统计）
"""

from ..llm import chat_json, timed
from . import _prior

SYSTEM = """你是信息核查分析员。任务：把用户给的一段网络信息拆解成独立声明，并分类标注。

分类规则：
- fact（可核查事实声明）：可以被证据检验的陈述，如"X发布了Y""某地发生某事""价格是Z元"。
  **含可核查的排名/地位断言**：如"美国是世界第一大国""某芯片跑分第一"——只要有客观排名、统计数据、权威榜单可检验（GDP/军力/跑分/人口/销量等），就是 fact，
  必须抽出实体与可核验指标。注意："世界第一"不自动等于夸大，先问"有没有客观数据能验证"。
  必须抽出实体：人名/机构/时间/数字/价格。
- exaggeration（评价性夸大声明）：**无客观衡量标准**的横向比较或绝对化断言，
  如"拳打XX脚踩XX""世界最强体验""最值得买"（主观感受/营销话术，无数据可检验），
  或"世界第一/最X"但指向主观质量评价、无法用榜单或数据核验。
  必须说明它缺少什么依据（如：缺少基准测试数据、缺少定价对比）。
- slogan（情绪口号）：无实质论证内容的情绪表达或身份标记，如"XX圣""XX有救了""遥遥领先"。
  必须写出 implicit_claim：这句口号隐含的可检验断言是什么
  （如"遥遥领先"隐含"该产品性能超越全部竞品"；"梁圣"隐含"该人物近乎完美无可指摘"）。

要求：
1. 每条声明保持原文语义，不要扩写；相似声明合并；
2. 数量上限（超了就保留最重要的）：fact 至多 4 条、exaggeration 至多 2 条、
   slogan 合并成 1 条（text 用顿号列举各口号，implicit_claim 逐条对应）；
3. 按原文顺序编号 C1、C2……
4. 只输出 JSON，结构：
{"claims": [{"id": "C1", "type": "fact", "text": "...", "entities": ["..."], "missing_basis": "", "implicit_claim": ""}]}
   （slogan 必须有 implicit_claim；其余类型可省略）"""


def parse_node(state: dict) -> dict:
    with timed("1-声明抽取", state) as t:
        result = chat_json(
            SYSTEM,
            f"待分析信息：\n{state['raw_text']}\n\n"
            + ("注意：这是评论区样本（多条评论），逐条评论都可能含有上述三类内容。"
               if state.get("is_comment_section") else "")
            + _prior.parse_hint(state),   # v4 深查聚焦：prior_label 为空时是空串，提示词不变
        )
        claims = result.get("claims", [])
        # 兜底清洗：缺 id/text 的条目丢弃
        claims = [c for c in claims if c.get("id") and c.get("text")]
    return {"claims": claims, "step_timings": t.patch()}
