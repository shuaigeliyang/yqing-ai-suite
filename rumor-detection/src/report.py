# -*- coding: utf-8 -*-
"""终端报告渲染：把最终 state 打印成人类可读的结构化报告。"""

_VERDICT_STYLE = {
    "确有其事": ("✅", "绿色"),
    "夸大误导": ("⚠️", "黄色"),
    "疑似造谣": ("🔴", "红色"),
    "疑似反串": ("🎭", "紫色"),
    "证据不足": ("❓", "灰色"),
}
_CLAIM_TYPE_ZH = {"fact": "事实", "exaggeration": "夸大", "slogan": "口号"}
_VERDICT_ZH = {
    "support": "✔ 证据支持", "contradict": "✘ 与证据矛盾",
    "no_evidence": "∅ 查无实据", "exaggeration": "△ 评价-夸大",
}
_RISK_ZH = {"none": "无迹象", "suspect": "可疑", "high": "高度可疑"}
_SOURCE_ZH = {"official": "官方", "media": "媒体", "civil": "民间"}

W = 62  # 报告宽度


def render_report(state: dict) -> str:
    """渲染完整分析报告（纯文本，终端友好）。"""
    lines = []
    lines.append("═" * W)
    lines.append("          谣言 / 反串 / 夸大误导 — 信息核查报告")
    lines.append("═" * W)

    # ---- 原文 ----
    lines.append("【原始信息】")
    lines.append(_wrap(state.get("raw_text", "")))
    lines.append("─" * W)

    # ---- 动机初筛（P3 第一层：判动机，与下方深查的「内容真伪」分层作证）----
    ps = state.get("pre_screen")
    if ps and ps.get("ok"):
        eng = ps.get("engine") or "本地 TF-IDF+SVC"
        warn = "🔴 动机预警（拱火/反串/水军/钓鱼嫌疑）" if ps.get("warn") else "🟢 未触发动机预警"
        lines.append("【动机初筛 · 第一层】")
        lines.append(f"  判定：{ps.get('label_zh', ps.get('label', '—'))}"
                     f"（置信 {ps.get('confidence', 0):.2f}）　{warn}")
        lines.append(f"  引擎：{eng}")
        if ps.get("reason"):
            lines.append(f"  依据：{ps['reason']}")
        for n in (ps.get("neighbors") or [])[:2]:
            lines.append(f"  近邻证据：[{n.get('label', '')}] {str(n.get('text', ''))[:40]}")
        lines.append("─" * W)

    # ---- 总判定 ----
    fv = state.get("final_verdict", {})
    icon, _ = _VERDICT_STYLE.get(fv.get("label", ""), ("❓", ""))
    conf = {"high": "高", "medium": "中", "low": "低"}.get(fv.get("confidence", "low"), "低")
    lines.append(f"【综合判定】{icon} {fv.get('label', '—')}    （置信度：{conf}）")
    lines.append("")
    lines.append(_wrap(fv.get("summary", "")))
    lines.append("─" * W)

    # ---- 声明核验清单 ----
    lines.append("【声明核验清单】")
    by_id = {v.get("claim_id"): v for v in state.get("claim_verdicts", [])}
    for c in state.get("claims", []):
        v = by_id.get(c.get("id"), {})
        t = _CLAIM_TYPE_ZH.get(c.get("type"), c.get("type"))
        judge = _VERDICT_ZH.get(v.get("verdict", ""), v.get("verdict", "未核验"))
        flag = " ⚡争议点" if v.get("is_controversial") else ""
        lines.append(f"  [{c['id']}]（{t}）{c['text']}")
        lines.append(f"       → {judge}{flag}")
        if v.get("reason"):
            lines.append(f"       理由：{v['reason']}")
        for ref in v.get("evidence_refs", [])[:3]:
            lines.append(f"       证据：{str(ref)[:56]}")
    lines.append("─" * W)

    # ---- 反串/水军 ----
    p = state.get("persona_report")
    if p:
        lines.append("【反串 / 水军分析】")
        lines.append(f"  风险等级：{_RISK_ZH.get(p.get('risk_level', 'none'), '无迹象')}")
        lines.append(f"  {p.get('reason', '')}")
        for x in p.get("contradictions", []):
            lines.append(f"    - {x}")
        if p.get("similarity_note"):
            lines.append(f"  雷同度：{p['similarity_note']}")
        lines.append("─" * W)

    # ---- 证据池统计 ----
    ev = state.get("evidence_pool", [])
    if ev:
        counts = {}
        for e in ev:
            counts[e.get("source_type", "civil")] = counts.get(e.get("source_type", "civil"), 0) + 1
        stat = "，".join(f"{_SOURCE_ZH.get(k, k)} {v} 条" for k, v in counts.items())
        lines.append(f"【证据池】共 {len(ev)} 条（{stat}）")
        for e in ev[:6]:
            lines.append(f"  · ({_SOURCE_ZH.get(e.get('source_type'), '?')}) {e.get('title', '')[:40]}")
            lines.append(f"        {e.get('url', '')[:56]}")
        if len(ev) > 6:
            lines.append(f"  …… 其余 {len(ev) - 6} 条略")
        lines.append("─" * W)

    # ---- 耗时 ----
    timings = state.get("step_timings", {})
    if timings:
        t = " → ".join(f"{k} {v}s" for k, v in timings.items())
        lines.append(f"【流水线耗时】{t}")

    lines.append("─" * W)
    lines.append("⚠ 免责声明：本报告由 AI 辅助生成，仅供参考，不构成任何定论。")
    lines.append("═" * W)
    return "\n".join(lines)


def _wrap(text: str, width: int = W - 4, indent: str = "  ") -> str:
    """中文友好的简单折行。"""
    out = []
    for para in (text or "").splitlines() or [""]:
        line = ""
        for ch in para:
            line += ch
            if len(line) >= width:
                out.append(indent + line)
                line = ""
        out.append(indent + line)
    return "\n".join(out)
