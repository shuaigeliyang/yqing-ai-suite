# -*- coding: utf-8 -*-
"""谣言与反串检测系统 — Web 前端（Streamlit）。

启动方式（三选一，效果相同）：
  1. 双击 启动前端.bat
  2. python -m streamlit run webui.py
  3. 直接 python webui.py（下方引导代码会自动切换为 streamlit run）
"""

import os
import sys


def _in_streamlit_runtime() -> bool:
    """判断当前是否已被 streamlit 服务执行（而不是被 python 直接运行）。"""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        return get_script_run_ctx() is not None
    except Exception:
        return False


# 直接用 python 运行时（IDE 运行按钮 / 命令行 python webui.py），
# 用子进程切换为 streamlit run 启动（同进程重启会报 Runtime instance already exists）
if __name__ == "__main__" and not _in_streamlit_runtime():
    import subprocess

    sys.exit(
        subprocess.call(
            [sys.executable, "-m", "streamlit", "run", os.path.abspath(__file__)] + sys.argv[1:]
        )
    )

import time

import streamlit as st

from src.graph import run_analysis
from src.llm import set_step_hook

# ---------- 页面配置 ----------
st.set_page_config(page_title="谣言与反串检测系统", page_icon="🛡️", layout="wide")

# 判定 -> 展示样式（颜色 / 图标）
VERDICT_STYLE = {
    "确有其事": ("✅", "success"),
    "夸大误导": ("⚠️", "warning"),
    "疑似造谣": ("🔴", "error"),
    "疑似反串": ("🎭", "error"),
    "证据不足": ("❓", "info"),
}
CLAIM_TYPE_ZH = {"fact": "事实", "exaggeration": "夸大", "slogan": "口号"}
VERDICT_ZH = {
    "support": "✔ 证据支持", "contradict": "✘ 与证据矛盾",
    "no_evidence": "∅ 查无实据", "exaggeration": "△ 评价-夸大",
}
SOURCE_ZH = {"official": "🏛 官方", "media": "📰 媒体", "civil": "💬 民间"}


# ---------- 侧边栏 ----------
with st.sidebar:
    st.title("🛡️ 信息核查")
    st.caption("谣言 / 反串 / 夸大误导 — 五节点流水线")
    st.markdown(
        "**工作流程**\n"
        "1️⃣ 声明抽取（事实/夸大/口号三分法）\n"
        "2️⃣ 证据检索（官方/民间双视角）\n"
        "3️⃣ 逐条核验（争议点标注）\n"
        "4️⃣ 反串/水军分析\n"
        "5️⃣ 综合裁决（五分类）"
    )
    st.divider()

    # 历史记录（本次会话内）
    if st.session_state.get("history"):
        st.subheader("🕘 本次会话历史")
        names = [h["name"] for h in st.session_state["history"]]
        pick = st.selectbox("选择一次历史分析", names)
        if st.button("查看该历史报告"):
            st.session_state["viewing"] = pick

    st.divider()
    st.caption("⚠️ 免责声明：本系统由 AI 辅助生成分析，仅供参考，不构成任何定论。")


def render_report_block(state: dict) -> None:
    """渲染一份完整分析报告。"""
    # ---- 动机初筛（P3 第一层：判动机；与深查的「内容真伪」分层作证）----
    ps = state.get("pre_screen")
    if ps and ps.get("ok"):
        st.subheader("⚡ 动机初筛 · 第一层")
        eng = ps.get("engine") or "本地毫秒级"
        warn = "🔴 **动机预警**（拱火/反串/水军/钓鱼嫌疑）" if ps.get("warn") else "🟢 未触发动机预警"
        st.markdown(f"**{ps.get('label_zh', ps.get('label', '—'))}**"
                    f"（置信 {ps.get('confidence', 0):.2f}）　｜　{warn}　｜　引擎：{eng}")
        if ps.get("reason"):
            st.caption(f"判定依据：{ps['reason']}")
        nb = ps.get("neighbors") or []
        if nb:
            st.caption("近邻证据：" + "；".join(f"[{n.get('label', '')}] {n.get('text', '')}"
                                           for n in nb[:2]))
        st.divider()

    fv = state.get("final_verdict", {})
    label = fv.get("label", "—")
    icon, style = VERDICT_STYLE.get(label, ("❓", "info"))
    conf = {"high": "高", "medium": "中", "low": "低"}.get(fv.get("confidence", "low"), "低")

    box = getattr(st, style)
    box(f"### {icon} {label}　·　置信度：{conf}")
    st.markdown(fv.get("summary", ""))

    st.divider()

    # ---- 声明核验清单 ----
    st.subheader("📋 声明核验清单")
    by_id = {v.get("claim_id"): v for v in state.get("claim_verdicts", [])}
    for c in state.get("claims", []):
        v = by_id.get(c.get("id"), {})
        t = CLAIM_TYPE_ZH.get(c.get("type"), c.get("type"))
        judge = VERDICT_ZH.get(v.get("verdict", ""), v.get("verdict", "未核验"))
        flag = "　⚡**争议点**" if v.get("is_controversial") else ""
        title = f"`{c['id']}`（{t}）{c['text']}"
        with st.expander(f"{judge}　{title}{flag}"):
            if v.get("reason"):
                st.markdown(f"**理由**：{v['reason']}")
            for ref in v.get("evidence_refs", [])[:5]:
                st.markdown(f"- 🔗 {ref}")

    # ---- 反串/水军 ----
    p = state.get("persona_report")
    if p:
        st.subheader("🎭 反串 / 水军分析")
        risk = {"none": "无迹象", "suspect": "可疑", "high": "高度可疑"}.get(p.get("risk_level", "none"), "无迹象")
        st.markdown(f"**风险等级**：{risk}　｜　口号占比：{p.get('slogan_ratio', 0):.0%}")
        st.markdown(p.get("reason", ""))
        for x in p.get("contradictions", []):
            st.markdown(f"- ⚡ {x}")
        if p.get("similarity_note"):
            st.caption(f"雷同度：{p['similarity_note']}")

    # ---- 证据池 ----
    ev = state.get("evidence_pool", [])
    if ev:
        st.subheader(f"📚 证据池（{len(ev)} 条）")
        with st.expander("展开查看全部证据"):
            for e in ev:
                st.markdown(
                    f"`{SOURCE_ZH.get(e.get('source_type'), '?')}` "
                    f"[{e.get('title', '（无标题）')}]({e.get('url', '')})　"
                    f"<small>{e.get('perspective', '')} 视角</small>",
                    unsafe_allow_html=True,
                )
                st.caption(e.get("snippet", "")[:120])

    # ---- 耗时 ----
    timings = state.get("step_timings", {})
    if timings:
        st.caption("⚙️ 流水线耗时：" + " → ".join(f"{k} {v}s" for k, v in timings.items()))


# ---------- 主区：输入 ----------
st.title("🛡️ 谣言与反串检测系统")
st.caption("把一段可疑信息交给 AI 流水线：拆解声明 → 双视角检索证据 → 逐条核验 → 识别反串/水军 → 五分类裁决")

col1, col2 = st.columns([3, 1])
with col1:
    text = st.text_area(
        "待分析信息（支持整段粘贴，含评论区样本）",
        height=160,
        placeholder="例如：DeepSeek 10.17 模型发布了，全面超越 Claude，价格特别便宜，国产 AI 已经世界第一梯队！",
    )
with col2:
    identity = st.text_input("发布者声称身份（选填）", placeholder="如：自称资深医生")
    is_comments = st.checkbox("输入为评论区样本", help="勾选后启用口号刷屏与雷同度分析")
    use_fast = st.checkbox("⚡ 先本地初筛", value=True,
                           help="毫秒级·零成本·不需要 Key：先判「发言动机」并给脏类预警；事实真伪仍以下方深查为准")
    use_rag = st.checkbox("🔍 初筛用检索增强（更准，约 3 秒/条）", value=False,
                          help="dmeta 向量召回相似标注样本拼 few-shot 交 GLM 判定（同切分实测 61.1% vs 本地 45.9%）；失败自动退回毫秒级本地模型")

go = st.button("🚀 开始分析", type="primary", use_container_width=True)

# ---------- 历史查看 ----------
if st.session_state.get("viewing"):
    pick = st.session_state.pop("viewing")
    for h in st.session_state.get("history", []):
        if h["name"] == pick:
            st.divider()
            st.markdown(f"#### 🕘 历史：{pick}")
            render_report_block(h["state"])
            break

# ---------- 执行分析 ----------
if go:
    text = (text or "").strip()
    if not text:
        st.warning("请先粘贴要分析的信息～")
        st.stop()
    pre = None
    if use_fast:   # P3 初筛：检索增强优先（勾选时），失败退本地毫秒级；再失败也不拦深查
        try:
            r = None
            if use_rag:
                try:
                    from src.screen_rag import rag_screen
                    r = rag_screen(text)
                except Exception:
                    r = None
            if r is None or not r.get("ok"):
                from src.screen import screen
                r = screen(text)
            if r.get("ok"):
                pre = r   # 留给报告渲染（state["pre_screen"]）
                engine = r.get("engine") or "本地毫秒级"
                if r["warn"]:
                    st.warning(f"⚡ 初筛（{engine}）：{r['label_zh']}（置信 {r['confidence']:.2f}）"
                               "　🔴 动机预警（拱火/反串/水军/钓鱼嫌疑）——建议优先深查")
                else:
                    st.info(f"⚡ 初筛（{engine}）：{r['label_zh']}（置信 {r['confidence']:.2f}）"
                            "　未触发动机预警；事实真伪以下方深查为准")
                if r.get("reason") and r.get("neighbors"):
                    st.caption(f"判定依据：{r['reason']}")
        except Exception:
            pass
    status = st.empty()
    steps_seen = []

    def on_step(name: str):
        steps_seen.append(name)
        status.markdown(f"⚙️ 流水线运行中…　当前步骤：**{name}**（已完成 {' → '.join(steps_seen[:-1]) or '—'}）")

    set_step_hook(on_step)
    try:
        t0 = time.time()
        state = run_analysis(
            text,
            claimed_identity=(identity or "").strip(),
            is_comment_section=bool(is_comments),
        )
        used = time.time() - t0
    finally:
        set_step_hook(None)
        status.empty()
    st.divider()
    st.caption(f"本次分析总耗时 {used:.0f} 秒")
    if pre is not None:
        state["pre_screen"] = pre   # 初筛结论写进报告：两层判定留痕（历史回看同样可见）
    render_report_block(state)

    # 存入会话历史（最多保留 5 条）
    hist = st.session_state.get("history", [])
    name = f"{time.strftime('%H:%M:%S')} · {state.get('final_verdict', {}).get('label', '—')} · {text[:18]}…"
    hist.insert(0, {"name": name, "state": state})
    st.session_state["history"] = hist[:5]
    st.rerun()
