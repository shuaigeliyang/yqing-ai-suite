# -*- coding: utf-8 -*-
"""节点 5：综合裁决。

汇总全部中间结果，输出五分类 + 置信度 + 通俗总结：
  确有其事 / 夸大误导 / 疑似造谣 / 疑似反串 / 证据不足

裁决规则（保守优先）：
- 投票制：按声明类别统计票数——事实类（fact）被证据支持计事实票，
  夸大/口号类（exaggeration/slogan）计夸大票；
  夸大票多于事实票 -> 夸大误导；事实票不少于夸大票且无矛盾 -> 确有其事
  （个别轻微夸大/修辞性表达不影响主体为真，夸大点在 summary 提示即可）
- 核心声明与证据矛盾，或来源可疑且查无实据 -> 疑似造谣
- 反串/水军风险 suspect/high 优先级高于事实判定 -> 疑似反串
- 证据太少不足以支撑任何判断 -> 证据不足（宁可存疑，不可妄断）
"""

from ..llm import chat_json, timed
from . import _prior

SYSTEM = """你是一名对真相有执念的核查主编：极度客观、立场中立，唯一的使命是基于核验材料
做出最接近真相的裁决——不为"顺耳"改判，不为流量改判，拿不准就承认拿不准。

基于给定的核验材料，输出五分类判定之一：
确有其事 / 夸大误导 / 疑似造谣 / 疑似反串 / 证据不足

裁决纪律：
1. 保守优先：拿不准就选"证据不足"，宁可存疑不可妄断；
2. 争议点（官方与民间证据冲突）要在总结里如实呈现双方口径，不许只讲一边；
3. "疑似反串"仅用于**信息主体行为本身**是身份伪装/冒充/带节奏的情况
   （如自称某身份却发表与该身份严重矛盾的言论）。注意：主体是产品/事件宣传、
   只是评论区有水军刷屏迹象时，应按主体内容判定（如"夸大误导"），
   评论区异常写进 summary 提醒即可，不要因此改判"疑似反串"；
4. 冒用官方名义的信号：信息声称来自官方机构/官方通知/官方发布（供电局、政府、
   公安、医院等），但官方渠道查无任何对应公告——这属于假冒官方，倾向"疑似造谣"
   而非"证据不足"；一般性网传查无实据（未冒用官方名义）仍判"证据不足"；
5. 查无实据的新事物（新型号/新产品/新事件）必须判"证据不足"并在 summary 建议
   去官方渠道核实——公网资讯滞后不等于虚构，**禁止因为"听起来像编的"或"名字查不到"
   就判"疑似造谣"**；"疑似造谣"仅限：证据明确矛盾、冒用官方名义、或检索到辟谣；
6. summary 写给完全不懂技术的普通网民，3~5 句话，讲清楚：真的部分是什么、
   假的/夸大的部分是什么、该注意什么。
7. 投票制（重要）：综合判定按声明类别的**多数票**定调。
   事实类声明（fact）被证据支持计"事实票"，夸大/口号类声明
   （exaggeration/slogan）计"夸大票"（无论其核验结果如何，类别本身即代表夸大倾向）。
   - 夸大票多于事实票 -> 判"夸大误导"（即使部分事实成立，主体仍是夸大）；
   - 事实票不少于夸大票、且无矛盾证据 -> 判"确有其事"（夸大点写进 summary 提示）；
   - 存在矛盾证据或冒用官方时，按第 3-5 条从严判定，不受投票制影响。

只输出 JSON：
{"label": "确有其事", "confidence": "high|medium|low", "summary": "..."}"""

_LABELS = {"确有其事", "夸大误导", "疑似造谣", "疑似反串", "证据不足"}


def _regulate_confidence(label: str, conf: str, state: dict) -> str:
    """置信度规则兜底：不纯靠模型，用证据结构修正，保证"高置信"可解释。

    规则：
      - 证据池为空，或判"证据不足" -> low（宁可存疑）；
      - "确有其事"且有官方证据，模型给 low 时升到 medium；
      - 证据全部来自民间 -> 最高 medium；
      - 官方与民间证据冲突（is_controversial）-> 最高 medium。
    """
    ev = state.get("evidence_pool", [])
    if not ev or label == "证据不足":
        return "low"
    types = {e.get("source_type") for e in ev}
    has_official = bool(types & {"official"})
    all_civil = types <= {"civil"}
    controversial = any(v.get("is_controversial")
                        for v in state.get("claim_verdicts", []))
    level = {"high": 3, "medium": 2, "low": 1}.get(conf, 1)
    if label == "确有其事" and has_official and level == 1:
        level = 2
    if all_civil:
        level = min(level, 2)
    if controversial:
        level = min(level, 2)
    return {3: "high", 2: "medium", 1: "low"}[level]


def _vote_correction(label: str, state: dict) -> str:
    """投票制修正：按声明类别统计事实票/夸大票，多数定调（夸大误导 vs 确有其事）。

    关键：以 parse 阶段的声明类别（fact/exaggeration/slogan）为票源，
    不依赖核验结果的 verdict 标签——"查无实据"的夸大声明仍是夸大票，
    避免把 no_evidence 的夸大漏算成"事实为主"。
    仅修正 夸大误导/确有其事 二选一；矛盾证据、疑似造谣/反串/证据不足不受影响。
    """
    if label not in ("夸大误导", "确有其事"):
        return label
    vs = {v.get("claim_id"): v for v in state.get("claim_verdicts", [])}
    fact_n = 0
    support_n = 0
    contradict_n = 0
    exagger_n = 0
    for c in state.get("claims", []):
        v = vs.get(c.get("id"), {})
        if v.get("verdict") == "contradict":
            contradict_n += 1  # 任何类别的矛盾证据都触发"尊重模型判断"
        if c.get("type") == "fact":
            fact_n += 1
            if v.get("verdict") == "support":
                support_n += 1
        else:
            # 夸大类声明若被证据支持（如"美国第一大国"有多方报告佐证），
            # 说明是可核查的排名/地位断言，计事实票而非夸大票；
            # 其余（exaggeration/no_evidence/contradict）计夸大票
            if v.get("verdict") == "support":
                support_n += 1
                fact_n += 1
            else:
                exagger_n += 1
    if contradict_n:
        return label  # 有矛盾证据：尊重模型判断，不强行改
    if exagger_n > fact_n:
        return "夸大误导"
    if fact_n > 0 and support_n >= 1:
        return "确有其事"
    return label


def _digest(state: dict) -> str:
    """把中间结果压成给裁决模型的材料文本。"""
    lines = ["【声明与核验】"]
    by_id = {v.get("claim_id"): v for v in state.get("claim_verdicts", [])}
    for c in state.get("claims", []):
        v = by_id.get(c.get("id"), {})
        lines.append(
            f"[{c['id']}]({c.get('type')}) {c['text']}\n"
            f"    判定：{v.get('verdict', '未核验')} | 争议：{v.get('is_controversial', False)} | {v.get('reason', '')}"
        )
    ev = state.get("evidence_pool", [])
    if ev:
        lines.append(f"\n【证据池】共 {len(ev)} 条（官方口径/媒体/民间）")
    persona = state.get("persona_report")
    if persona:
        lines.append(
            f"\n【反串/水军分析】风险：{persona.get('risk_level')} | "
            f"口号占比：{persona.get('slogan_ratio')} | {persona.get('reason')}"
        )
        for x in persona.get("contradictions", []):
            lines.append(f"    - {x}")
    return "\n".join(lines)


def verdict_node(state: dict) -> dict:
    with timed("5-综合裁决", state) as t:
        try:
            result = chat_json(
                SYSTEM,
                f"原始信息：\n{state['raw_text'][:800]}\n\n{_digest(state)}"
                + _prior.verdict_hint(state),   # v4 深查聚焦：只告知假设，明令不得放宽裁决纪律
            )
            label = result.get("label", "证据不足")
            if label not in _LABELS:
                label = "证据不足"
            label = _vote_correction(label, state)  # 投票制判定修正
            final = {
                "label": label,
                "confidence": _regulate_confidence(label, result.get("confidence", "low"), state),
                "summary": result.get("summary", ""),
            }
        except Exception as e:
            final = {"label": "证据不足", "confidence": "low",
                     "summary": f"裁决调用失败：{e}"}
    return {"final_verdict": final, "step_timings": t.patch()}
