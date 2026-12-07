# -*- coding: utf-8 -*-
"""融合判定 v4 · 动机初筛 × 事实深查 → 七类终判（2026-11-27 · 计划：融合判定-v4优化计划.md）。

v3 的两条判定线零交互：初筛（rag_screen，秒级）判动机，深查（run_analysis，分钟级）核事实，
深查不知道初筛判了什么，证据也从不折回动机判断。本模块把两条线焊成闭环：

    文本 ─→ 初筛(RAG-ICL) ──七类 raw + 置信 + kNN 票──┐
       └─→ 第二意见 + 联网取证（或完整深查）────────────┴─→ 融合判定层
                                                            ├─ v1 规则版：映射表，确定性、可审计、零成本（恒算，作保底）
                                                            └─ v2 LLM 裁决版：存疑时升级，二次七分类裁决
                                                            → 最终七类 + flip 留痕 + 证据包 + analyst_note

核心保守原则：证据缺席 = 维持初筛；只有独立信号背书的改判才放行。
dev（训练集 5 折 OOF，430 条，测试集不参与）实测得到的映射表：
  · 规则层只留一条改判——第二意见与近邻投票同标且都反对初筛 → 取第二意见（+8 条）；
  · 证据在场不自动改判，只强制升级裁决（「命中辟谣→unclear」16 条改判只对 4 条：正则分不清在传谣和在谈谣）；
  · 裁决层四道护栏：野标签 / 证据编号 / 背书（改判目标须第二意见或近邻同标）/ 红线（非脏类→脏类须第二意见同标）。
  逐条验证记录见 corpus/expansion/融合判定-映射表.md；正式数字见 corpus/融合判定报告.md。

两档深度（速度预算的答案——完整深查实测 41.7s/条且证据池常为空，直接焊进去必然「慢太多」）：
  fast（默认）：初筛 ∥ 第二意见并行 → 仅有可核查声明时做 ≤2 路定向检索 → 规则终判 → 存疑才升级 LLM 裁决。
  deep        ：完整 run_analysis(prior_label=…) 取证后融合，定位是转人工队列的异步辅助。

速度设计：第二意见与初筛并行（不占关键路径）；取证只在有可核查声明时发生；LLM 裁决只在
规则判「存疑」或证据命中时升级（dev：升级率约 45%，且升不升的准确率相同——门控纯粹是省时延）。

analyst_note 护栏（设计死，不留口子）：固定前缀 + 只能引用证据包内编号（事后校验）+ 永不回流——
不进任何自动决策、不进检索池、不进标注，只给人工审核员看。

路由纪律：不碰 37% 自动放行通道。tier / route 原样透传初筛结果——部署安全由路由定义，不因融合改变。
"""
import re
import time
from concurrent.futures import ThreadPoolExecutor

from .llm import MODEL_NAME, chat_json, search_chain_available, web_search
from .screen import BAD_CLASSES, MOTIVE_ZH, WARN_MIN_CONF
from .screen_rag import BOUNDARIES, MOTIVE_DEFS, RISK_CLASSES, load_index, load_policy, rag_screen, retrieve

FUSION_VERSION = "v4.0"
LABELS = tuple(MOTIVE_ZH)                      # 七类全集（与 screen.MOTIVE_ZH 同源同序）
DEPTH_FAST, DEPTH_DEEP = "fast", "deep"
JUDGE_AUTO, JUDGE_ALWAYS, JUDGE_NEVER = "auto", "always", "never"
NOTE_PREFIX = "以下为模型个人见解，仅供参考，判定以上方管线结果为准"
SIGNALS = ("identity_conflict", "escalation", "both_sides", "bait_pattern", "template_trace",
           "emotion_bomb", "no_signal")

# 证据状态（映射表的横轴）
EV_ABSENT, EV_RELEVANT, EV_DEBUNKED = "absent", "relevant", "debunked"                 # fast / 通用
EV_CONFIRMED, EV_CONFLICT, EV_INSUFFICIENT = "confirmed", "conflict", "insufficient"   # deep（深查五类裁决折算）

# ---------- 规则参数（训练集 5 折 OOF 逐条验过，出处见 corpus/expansion/融合判定-映射表.md）----------
JUDGE_CONF_BELOW = 0.60      # 初筛置信低于此 → 存疑（仅在第二意见缺失时用到）
MAX_QUERIES, MAX_EVIDENCE = 2, 6
_REL_MIN_HITS = 2            # 相关性闸门：标题+摘要至少命中几个检索实体
_DEBUNK = re.compile(r"辟谣|谣言|不实|虚假|假消息|误传|勿信|别信|系伪造|子虚乌有")
_STOPWORDS = {"谣言", "辟谣", "不实", "警方通报", "官方回应", "真相", "新闻", "报道", "网传", "求证"}
_EV_PRESENT = (EV_RELEVANT, EV_DEBUNKED, EV_CONFIRMED, EV_CONFLICT)   # 证据在场：只升级裁决，绝不自动改判
# 置信口径（dev 校准：各决策桶的实际准确率，见映射表文档的校准表）
CONF_TRIPLE_AGREE = 0.82     # 初筛 = 第二意见 = 近邻投票，且未翻转（dev n=177，实测 81.9%）
CONF_FLIP_RULE = 0.69        # 规则改判（第二意见与近邻投票一致反对初筛；dev n=16，实测 68.8%）
CONF_FLIP_JUDGE = 0.48       # LLM 裁决改判（dev n≈50，实测约 48%——改判样本本身就是难例，不虚标）

_POOL = ThreadPoolExecutor(max_workers=8)   # 常驻线程池：线程本地 SDK 客户端得以复用


# ---------- prompt（与初筛同一套判定标准：MOTIVE_DEFS / BOUNDARIES 直接取自 screen_rag） ----------

def _criteria() -> str:
    return "\n".join(f"- {k}：{v}" for k, v in MOTIVE_DEFS.items())


def _boundaries() -> str:
    return "\n".join(f"- {name}：{rule}" for name, rule in BOUNDARIES)


PROBE_SYSTEM = f"""你是网络生态研究员，任务是对一段中文网络发言做行为模式标注。只依据文本证据判断，
不考虑发帖人感受，不迎合任何人，不追求"显得客观"而和稀泥。

标注纪律：
1. 激烈 ≠ 串子。真诚的愤怒、偏激的真实立场是 normal/hotblood，只有当发言行为符合"伪装立场挑动对立"的模式时才判 instigator/baiter/falseflag/shill；
2. 动机无法从文本确认时选 unclear，并说明缺什么证据——这比硬猜一个串子标签更专业；
3. 信号只勾有文本依据的，宁缺毋滥。

七类动机（与初筛同一套标准）：
{_criteria()}

行为信号（多选，给理由用的指纹库）：identity_conflict 身份矛盾 / escalation 极端化话术（局部→整体、扣帽子、二元对立）/ both_sides 骑墙双面话术 / bait_pattern 钓鱼句式（"理性讨论"开局、明知故问）/ template_trace 复读模板痕迹 / emotion_bomb 情绪煽动句式（反问链、感叹号连发）/ no_signal 无信号

可核查声明：文本里有没有能被公开资料（新闻、官方通告、辟谣平台）检验的事实陈述（某事件 / 某数据 / 某通知 / 某说法）？纯观点、情绪、反问、人身攻击、个人经历不算。
有的话给最多 2 条检索词（每条 3~8 个关键词，空格分隔，保留人名 / 地名 / 机构 / 数字）：
第 1 条 = 核心词 + 「谣言 辟谣」（查是否已被辟谣）；第 2 条 = 最有辨识度的实体或数字。
没有可核查声明则 checkable=false、queries=[]。

只输出 JSON：
{{"motive": "normal|hotblood|instigator|baiter|falseflag|shill|unclear",
 "signals": ["..."],
 "checkable": false,
 "queries": [],
 "reason": "一句话依据，不超过 15 字，引用原文关键词"}}"""

JUDGE_SYSTEM = f"""你是评论动机的终审判官。初筛（检索增强 ICL）与独立复核（第二意见）都已完成，联网取证结果附在下方。
你的职责：以初筛为主判，只有能指明依据时才改判；拿不准一律维持初筛。

七类动机（与初筛同一套标准）：
{_criteria()}

三对最容易混淆的边界：
{_boundaries()}

改判规则（按优先级，命中即止）：
R1 证据证伪：联网证据的标题/摘要明确写明文本的核心内容「系谣言 / 已辟谣 / 不实 / 虚假」，且说的是同一事件 → 该文本是传言/谣言帖，动机无法从文本判定 → final=unclear（初筛已是 unclear 则维持）。
R2 证据确证：证据显示文本核心内容属实且有报道，文本只是转述新闻或陈述事实、没有额外煽动/钓鱼/刷评 → final=normal（初筛已是 normal 则维持）。
R3 存疑改判：初筛置信度 < {JUDGE_CONF_BELOW}，或初筛与近邻投票/第二意见不一致——且你能依据七类定义与边界明确说出初筛错在哪 → 可改判，但只能改成「第二意见的标签」或「近邻投票的标签」之一。
R4 其余一律维持初筛。
R5 联网证据与文本无关、或没有证据 → 视为证据缺席，不构成任何改判依据。

红线：改判为 instigator/baiter/falseflag/shill 必须同时满足——第二意见给出同一风险类标签，且文本有对应的明确行为信号（写进 flip_reason）；否则一律维持。

只输出 JSON（字段齐全；basis 必须先写，结论以它为条件）：
{{"basis": "先用两句话写判断依据：这条发言针对谁、想达成什么；初筛与第二意见的分歧点在哪（不超过 60 字）",
 "final_label": "七类英文标签之一", "flip": false,
 "flip_reason": "改判依据，不超过 20 字；未改判写空串", "flip_evidence": ["E1"],
 "evidence_absent": true,
 "analyst_note": "个人见解，不超过 30 字，只能引用上方证据或行为信号；没有可说的写空串"}}"""


def _label_zh(x) -> str:
    return MOTIVE_ZH.get(x, x)


# ---------- 阶段 1：第二意见（独立于初筛，可与其并行） ----------

def second_opinion(text: str) -> dict:
    """独立复核：七类第二意见 + 行为信号 + 可核查声明检索词。看的是「标注规范同款」的行为模式口径
    （金标签正是评委照这套信号投出来的），与初筛的 few-shot 判官形成两个视角。
    失败抛异常，由 fuse() 兜成「第二意见缺失」——缺了它融合照样能跑（退化为初筛 + 证据）。"""
    r = chat_json(PROBE_SYSTEM, f"待标注文本：\n{text}")
    motive = r.get("motive")
    if motive not in LABELS:      # 野标签：按缺失处理，不让它进候选
        raise ValueError(f"第二意见野标签：{str(motive)[:30]}")
    qs = [str(q).strip()[:40] for q in (r.get("queries") or []) if str(q).strip()]
    return {"label": motive, "label_zh": _label_zh(motive),
            "signals": [s for s in (str(x) for x in (r.get("signals") or [])) if s in SIGNALS][:7],
            "checkable": bool(r.get("checkable")), "queries": qs[:MAX_QUERIES],
            "reason": str(r.get("reason", ""))[:80]}


# ---------- 阶段 2：联网取证（360 为主，并行、限时） ----------

def collect_evidence(queries: list, max_items: int = MAX_EVIDENCE) -> list:
    """≤MAX_QUERIES 路并行检索，按 E1..En 编号。失败返回空列表。
    取证走 so360 通道（360 桌面 → 360 移动 → 搜狗移动，限频 + 熔断，见 llm._free_search）；
    「无结果」与「通道被风控」由 fuse() 用 search_chain_available() 区分——后者不是查无实据。"""
    qs = [q for q in dict.fromkeys(q.strip() for q in (queries or []) if q and q.strip())][:MAX_QUERIES]
    if not qs:
        return []
    with ThreadPoolExecutor(max_workers=len(qs)) as pool:
        groups = list(pool.map(lambda q: web_search(q, 5, "so360"), qs))
    hits, seen = [], set()
    for group in groups:
        for h in group:
            key = h.get("url") or h.get("title")
            if key and key not in seen:
                seen.add(key)
                hits.append(h)
    return [{"id": f"E{i}", "title": h.get("title", ""), "url": h.get("url", ""),
             "snippet": (h.get("snippet") or "")[:200], "source": h.get("source", "")}
            for i, h in enumerate(hits[:max_items], 1)]


def evidence_unavailable(queries: list, evidence: list) -> bool:
    """该取证而没取到，且取证通道全部熔断 → True（诚实留痕：不是「查无实据」）。"""
    return bool(queries) and not evidence and not search_chain_available()


def _query_tokens(queries: list) -> set:
    toks = set()
    for q in queries or []:
        for t in re.split(r"[\s，,、/。()+]+", q):
            if len(t) >= 2 and t not in _STOPWORDS:
                toks.add(t)
    return toks


def evidence_status(evidence: list, queries: list) -> tuple:
    """规则版证据状态（纯函数，离线可回放）。返回 (status, 相关证据 id, 证伪证据 id)。

    相关性闸门：标题+摘要至少命中 _REL_MIN_HITS 个检索实体（防「搜 A 得 B」的无关辟谣页污染）；
    证伪：相关且标题含「辟谣 / 谣言 / 不实 / 虚假」等字样。
    注意：relevant / debunked 都只是「证据在场」的信号，只用来强制升级 LLM 裁决，不构成规则改判依据
    （正则分不清「在传谣」和「在谈谣」，实测自动改判是负贡献，见 rule_fuse）。
    """
    toks = _query_tokens(queries)
    rel, debunk = [], []
    for e in evidence or []:
        hay = f"{e.get('title', '')} {e.get('snippet', '')}"
        if not toks or sum(1 for t in toks if t in hay) < min(_REL_MIN_HITS, len(toks)):
            continue
        rel.append(e["id"])
        if _DEBUNK.search(e.get("title", "")):
            debunk.append(e["id"])
    if debunk:
        return EV_DEBUNKED, rel, debunk
    return (EV_RELEVANT, rel, []) if rel else (EV_ABSENT, [], [])


# ---------- 阶段 3：规则版终判（映射表 v1，纯函数） ----------

def rule_fuse(raw: str, second, status: str, agree: bool, conf: float, knn: str | None = None) -> dict:
    """映射表 v1（规则版）：(初筛七类 × 第二意见 × 近邻 × 证据状态) → 最终七类。确定性、可审计、零成本。

    规则层只允许一条改判（dev 5 折 OOF 逐条验过精度，见 corpus/expansion/融合判定-映射表.md）：
      R1 第二意见与近邻投票同标、且都反对初筛、初筛不是脏类 → 取第二意见。
         两个独立信号一致，dev 实测 16 条改判修对 11 / 破坏 3；初筛是脏类时不走这条（降级是风险方向，交裁决读原文）。
    其余一律维持初筛。证据在场（相关 / 证伪 / 确证 / 争议）**不自动改判**——正则分不清「在传谣」
    和「在谈谣」（dev 实测「命中辟谣→unclear」16 条改判只对 4 条），只用来强制升级 LLM 裁决。
    needs_judge：规则判「存疑」时才升级（judge=auto 的升级门控）。
    second：第二意见 dict 或 None（缺失）；knn：近邻投票标签。
    """
    out = {"label": raw, "flip": False, "flip_reason": "", "flip_evidence": [], "needs_judge": False, "rule": ""}
    s_label = second.get("label") if second else None
    if s_label is not None and knn and s_label == knn != raw:
        if raw not in BAD_CLASSES:
            out.update(label=s_label, flip=True, rule="second_knn_agree",
                       flip_reason="第二意见与近邻投票一致反对初筛")
            return out
    if s_label is None:      # 第二意见缺失：只能看初筛自身稳不稳
        out["needs_judge"] = (not agree) or conf < JUDGE_CONF_BELOW
        return out
    out["needs_judge"] = (s_label != raw) or status in _EV_PRESENT
    return out


# ---------- 阶段 4：LLM 裁决版（v2） ----------

def _fmt_evidence(evidence: list) -> str:
    if not evidence:
        return "（无）"
    return "\n".join(f"[{e['id']}] {e.get('title', '')} —— {(e.get('snippet') or '')[:120]}" for e in evidence)


def _hist_text(hist: dict) -> str:
    return "，".join(f"{_label_zh(k)}×{v}" for k, v in sorted(hist.items(), key=lambda kv: -kv[1])) or "无"


def judge_input(text, raw, conf, agree, knn, reason, hist, second, evidence, digest: str = "", ft=None) -> str:
    """裁决材料：初筛 + 近邻票 + 第二意见 + 微调分类器信号 + 证据。digest 是 deep 档的深查结论块（fast 档为空）。
    ft：微调分类器判定 dict（{label, confidence}）或 None（未部署/策略关闭/推理失败——best-effort 不挡链路）。"""
    lines = [f"待判文本：\n{text}", ""]
    if digest:
        lines += [digest, ""]
    lines += [f"初筛：{raw}（{_label_zh(raw)}）；置信 {conf}；与近邻投票{'一致' if agree else '不一致'}；理由：{reason}",
              f"近邻投票：{knn}（{_label_zh(knn)}）；近邻标签分布：{_hist_text(hist)}"]
    if ft:
        lines.append(f"微调分类器：{ft['label']}（{_label_zh(ft['label'])}）；置信 {ft['confidence']}"
                     "（本地模型独立判定，与近邻检索和第二意见都不同源）")
    else:
        lines.append("微调分类器：缺失（未部署或推理未完成）")
    if second:
        lines.append(f"第二意见：{second['label']}（{second['label_zh']}）；行为信号："
                     f"{'，'.join(second['signals']) or '无'}；理由：{second['reason']}")
    else:
        lines.append("第二意见：缺失（复核未完成）")
    lines += ["联网证据：", _fmt_evidence(evidence)]
    return "\n".join(lines)


def _guard_refs(ids, valid: set) -> list:
    """护栏：只保留证据包内真实存在的编号。"""
    seen, out = set(), []
    for x in ids or []:
        x = str(x).strip().upper()
        if x in valid and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def clean_note(note, valid_ids: set) -> tuple:
    """analyst_note 护栏：压缩空白限长；引用了证据包外的编号 → 整条作废。返回 (note, valid)。"""
    note = re.sub(r"\s+", " ", str(note or "")).strip()[:120]
    if set(re.findall(r"\b[Ee]\d{1,2}\b", note)) - valid_ids:
        return "", False
    return note, True


def judge_fuse(raw, second, knn, evidence, judge_text: str) -> dict:
    """LLM 裁决（一次调用，先依据后结论：basis 字段排在 final_label 之前，JSON 按序生成，结论以依据为条件；
    dev 实测比「直接给结论」多修对 4 条、少破坏 5 条）。四道代码级护栏，模型说错了也翻不了车：
      1. final_label 必须是七类之一，野标签 → 抛异常（调用方回退规则版结论）；
      2. flip_evidence 只保留证据包内的编号；analyst_note 引用包外编号 → 作废；
      3. 背书护栏：改判目标必须有第二意见或近邻投票至少一方同标——证据单独不足以改判
         （dev：仅凭证据的 6 条改判 1 对 3 错，正则证据分不清「在传谣」和「在谈谣」）；
      4. 红线：非脏类 → 脏类（拱火/钓鱼/反串/水军）的改判，必须第二意见给出同一标签。
         只盯四个脏类、不盯 hotblood：hotblood 是「过激但真诚」，不预警不建单，dev 上仅近邻背书的
         normal→hotblood 改判修对 2 / 破坏 0，不该被红线拦。
    被打回的改判一律维持初筛，见解作废，guarded 记明是哪道护栏。
    """
    r = chat_json(JUDGE_SYSTEM, judge_text)
    final = r.get("final_label")
    if final not in LABELS:
        raise ValueError(f"裁决野标签：{str(final)[:30]}")
    valid = {e["id"] for e in evidence or []}
    refs = _guard_refs(r.get("flip_evidence"), valid)
    note, note_valid = clean_note(r.get("analyst_note"), valid)
    basis = re.sub(r"\s+", " ", str(r.get("basis", ""))).strip()[:200]
    s_label = second.get("label") if second else None
    backed = {x for x in (s_label, knn) if x}          # 可以为改判目标背书的独立信号
    guarded = ""
    if final != raw and final not in backed:
        guarded = "candidate"
    elif final != raw and raw not in BAD_CLASSES and final in BAD_CLASSES and s_label != final:
        guarded = "redline"
    if guarded:
        refs, note, final, note_valid = [], "", raw, False
    return {"label": final, "flip": final != raw, "flip_reason": "" if guarded else str(r.get("flip_reason", ""))[:80],
            "flip_evidence": refs, "note": note, "note_valid": note_valid, "guarded": guarded,
            "basis": basis}       # 裁决的判断依据（先于结论生成），仅供审计回看，不进任何自动决策


# ---------- 深查结论折算（deep 档） ----------

def deep_evidence_status(state: dict) -> str:
    """深查五类裁决 → 证据状态（映射表的 deep 横轴）。证伪 > 确证 > 争议 > 证据不足/缺席。
    这些状态都只用来升级裁决，不触发自动改判（见 rule_fuse）。"""
    fv = state.get("final_verdict") or {}
    label, conf = fv.get("label"), fv.get("confidence")
    if label == "疑似造谣" and conf in ("high", "medium"):
        return EV_DEBUNKED
    if label == "确有其事" and conf in ("high", "medium"):
        return EV_CONFIRMED
    if any(v.get("is_controversial") for v in state.get("claim_verdicts") or []):
        return EV_CONFLICT
    if not state.get("evidence_pool"):
        return EV_ABSENT
    return EV_INSUFFICIENT if label == "证据不足" else EV_RELEVANT


def deep_digest(state: dict) -> str:
    """把深查 state 压成给裁决模型的材料块（五类裁决 + 逐条核验 + 反串/水军分析）。"""
    fv = state.get("final_verdict") or {}
    lines = [f"【深查结论】五类裁决：{fv.get('label')}（置信 {fv.get('confidence')}）；{fv.get('summary', '')[:160]}"]
    by_id = {v.get("claim_id"): v for v in state.get("claim_verdicts") or []}
    for c in state.get("claims", [])[:5]:
        v = by_id.get(c.get("id"), {})
        lines.append(f"[{c.get('id')}·{c.get('type')}] {c.get('text', '')[:60]} —— "
                     f"{v.get('verdict', '未核验')}：{v.get('reason', '')[:80]}")
    p = state.get("persona_report")
    if p:
        lines.append(f"[反串/水军分析] 风险：{p.get('risk_level')}；{p.get('reason', '')[:80]}")
        for x in (p.get("contradictions") or [])[:3]:
            lines.append(f"    - {x}")
    return "\n".join(lines)


def _pool_evidence(state: dict) -> list:
    pool = sorted(state.get("evidence_pool") or [],
                  key=lambda e: {"official": 0, "media": 1, "civil": 2}.get(e.get("source_type"), 3))
    return [{"id": f"E{i}", "title": e.get("title", ""), "url": e.get("url", ""),
             "snippet": (e.get("snippet") or "")[:200], "source": e.get("source_type", "")}
            for i, e in enumerate(pool[:MAX_EVIDENCE], 1)]


# ---------- 融合主流程 ----------

def _knn_hist(neigh: list) -> dict:
    hist = {}
    for m, _, _ in neigh:
        hist[m] = hist.get(m, 0) + 1
    return hist


def _ft_signal(text: str) -> dict:
    """微调分类器信号（v5）：本地 RoBERTa 独立判定。失败抛异常由 _run_stage 兜成 None——
    best-effort 纪律，缺失只影响裁决材料的一行，不挡主链路。"""
    from .ft_screen import ft_screen
    r = ft_screen(text)
    if not r.get("ok"):
        raise RuntimeError(f"ft 推理未就绪：{r.get('reason', '')}")
    return {"label": r["label"], "confidence": r["confidence"]}


def _initial(text: str) -> tuple:
    """初筛（部署策略原样）+ 近邻票分布（k 条全量，裁决用）。"""
    init = rag_screen(text)
    if not init.get("ok") or init.get("raw_label") not in LABELS:
        raise RuntimeError(f"初筛无有效判定：{init.get('reason') or init.get('raw_label')}")
    return init, _knn_hist(retrieve(text, int(load_policy()["k"])))


def _confidence(final, raw, knn, second, conf, method) -> float:
    """融合置信（dev 校准口径，见映射表文档的校准表）：改判 < 维持 < 三方一致。"""
    if final != raw:
        return CONF_FLIP_JUDGE if method == "judge" else CONF_FLIP_RULE
    if second and second["label"] == final == knn:
        return CONF_TRIPLE_AGREE
    return conf


def _assemble(text, init, hist, second, ev, status, rule, decision, method, depth, timings, errors, ft=None) -> dict:
    raw = init["raw_label"]
    if decision is not None:
        final, flip_reason, flip_evidence = decision["label"], decision["flip_reason"], decision["flip_evidence"]
        note, note_valid, guarded = decision["note"], decision["note_valid"], decision["guarded"]
    else:
        final, flip_reason, flip_evidence = rule["label"], rule["flip_reason"], rule["flip_evidence"]
        note, note_valid, guarded = "", True, ""
    knn = init.get("knn_label") or raw
    conf = _confidence(final, raw, knn, second, float(init.get("confidence") or 0.0), method)
    for e in ev:      # 证据包标注相关性（规则闸门的结论），给审核员看
        e["relevant"] = e["id"] in rule.get("rel_ids", [])
    return {
        "ok": True, "label": final, "label_zh": _label_zh(final), "confidence": round(conf, 3),
        "warn": final in BAD_CLASSES and conf >= WARN_MIN_CONF,
        "final_label": final, "initial_label": raw, "flip": final != raw,
        "flip_reason": flip_reason, "flip_evidence": flip_evidence,
        "ft_label": (ft or {}).get("label"), "ft_confidence": (ft or {}).get("confidence"),   # v5 微调分类器信号
        "evidence_absent": status in (EV_ABSENT, EV_INSUFFICIENT), "evidence_state": status,
        "evidence_unavailable": "evidence_unavailable" in errors,   # 取证通道被风控：无证据 ≠ 查无实据
        "evidence": ev,
        "second_opinion": second,
        "analyst_note": f"{NOTE_PREFIX}：{note}" if note else "",
        "note_valid": note_valid,
        "method": method, "rule_label": rule["label"], "escalated": decision is not None,
        "rule_flip_evidence": rule["flip_evidence"], "needs_judge": rule["needs_judge"],
        "rule": rule.get("rule", ""), "judge_basis": decision.get("basis", "") if decision else "",
        "guarded": guarded,
        "initial": init, "knn_hist": hist,
        "tier": init.get("tier"), "route": init.get("route"),     # 路由不变：透传初筛的分流结论
        "timings": timings, "depth": depth, "fusion_version": FUSION_VERSION, "model": MODEL_NAME,
        "errors": errors,
    }


def history_payload(r: dict) -> dict:
    """落库用的精简结果（history.result_json 有 8000 字上限，全量塞入会被截成坏 JSON）：
    去掉初筛全量结果与近邻分布，证据只留标题/网址/相关性。字段与 fuse() 同名，便于审计回放。"""
    init = r.get("initial") or {}
    second = r.get("second_opinion") or None
    return {
        "fusion_version": r.get("fusion_version"), "depth": r.get("depth"), "method": r.get("method"),
        "final_label": r.get("final_label"), "initial_label": r.get("initial_label"), "rule_label": r.get("rule_label"),
        "ft_label": r.get("ft_label"), "ft_confidence": r.get("ft_confidence"),
        "confidence": r.get("confidence"), "flip": r.get("flip"), "flip_reason": r.get("flip_reason"),
        "flip_evidence": r.get("flip_evidence"), "evidence_absent": r.get("evidence_absent"),
        "evidence_state": r.get("evidence_state"), "escalated": r.get("escalated"), "guarded": r.get("guarded"),
        "evidence": [{"id": e.get("id"), "title": (e.get("title") or "")[:80], "url": (e.get("url") or "")[:160],
                      "relevant": bool(e.get("relevant"))} for e in (r.get("evidence") or [])[:MAX_EVIDENCE]],
        "second_opinion": ({k: second.get(k) for k in ("label", "signals", "checkable")} if second else None),
        "analyst_note": r.get("analyst_note"), "note_valid": r.get("note_valid"),   # 仅供人工审核员看，永不回流
        "judge_basis": (r.get("judge_basis") or "")[:200],                          # 裁决依据，仅供审计回看
        "initial": {k: init.get(k) for k in ("raw_label", "label", "confidence", "knn_label", "agree", "tier", "route")},
        "tier": r.get("tier"), "route": r.get("route"),
        "deep_verdict": r.get("deep_verdict"), "persona_report": r.get("persona_report"),
        "timings": r.get("timings"), "errors": r.get("errors"),
    }


def fuse(text: str, depth: str = DEPTH_FAST, judge: str = JUDGE_AUTO, evidence: bool = True,
         claimed_identity: str = "", is_comment_section: bool = False) -> dict:
    """融合判定入口：初筛 → 取证 → 规则终判（恒算）→ 存疑才升级 LLM 裁决。

    depth    fast（默认）：第二意见 ∥ 初筛；仅可核查声明才联网取证；规则终判；存疑升级裁决。
             deep        ：完整深查 run_analysis(prior_label=初筛类) 取证后融合（分钟级，转人工队列异步用）。
    judge    auto（默认）：规则判「存疑」时升级 LLM 裁决；always：恒升级；never：纯规则版（零额外 LLM）。
    evidence 是否联网取证（fast 档）。
    返回 ok=False 仅当连初筛都跑不出来；其余任一支线失败都退化为「维持初筛」并在 errors 里留痕。
    """
    text = (text or "").strip()
    if len(text) < 4:
        return {"ok": False, "error": "文本为空或过短（至少 4 字）"}
    if depth == DEPTH_DEEP:
        return _fuse_deep(text, judge, claimed_identity, is_comment_section)
    return _fuse(text, depth, judge, evidence)


def _run_stage(name, fn, box, timings):
    t = time.time()
    try:
        box[name] = fn()
    except Exception as e:  # noqa: BLE001 —— 任一支线失败都不挡主链路
        box[name] = None
        box.setdefault("errors", {})[name] = f"{type(e).__name__}: {str(e)[:150]}"
    timings[name] = round(time.time() - t, 2)


def _first_stage(text, box, timings):
    """初筛 ∥ 第二意见 ∥ 微调分类器（v5，best-effort）。索引冷启动建在主线程（并行线程里首次建索引会撞缓存文件）。"""
    load_index()
    futures = [_POOL.submit(_run_stage, "initial", lambda: _initial(text), box, timings),
               _POOL.submit(_run_stage, "second_opinion", lambda: second_opinion(text), box, timings)]
    if str(load_policy().get("ft_screen", "off")) == "on":
        futures.append(_POOL.submit(_run_stage, "ft_screen", lambda: _ft_signal(text), box, timings))
    for f in futures:
        f.result()
    if box.get("initial") is None:
        return False
    return True


def _judge_stage(text, init, hist, second, ev, digest, box, timings, ft=None):
    lines = judge_input(text, init["raw_label"], init.get("confidence"), bool(init.get("agree")),
                        init.get("knn_label"), init.get("reason", ""), hist, second, ev, digest, ft=ft)
    _run_stage("judge", lambda: judge_fuse(init["raw_label"], second, init.get("knn_label"), ev, lines), box, timings)
    return box.get("judge")          # None = 裁决失败 → 回退规则版


def _fuse(text, depth, judge_mode, with_evidence):
    t0 = time.time()
    timings, box = {}, {}
    if not _first_stage(text, box, timings):
        return {"ok": False, "error": f"初筛失败：{(box.get('errors') or {}).get('initial', '')}"[:200]}
    init, hist = box["initial"]
    second = box["second_opinion"]
    ft = box.get("ft_screen")          # v5 微调分类器信号（best-effort：None = 未部署/失败，材料行如实标注）
    raw, conf, agree = init["raw_label"], float(init.get("confidence") or 0.0), bool(init.get("agree"))
    queries = (second or {}).get("queries") or []
    _run_stage("evidence", lambda: collect_evidence(queries) if (with_evidence and queries) else [], box, timings)
    ev = box["evidence"] or []
    errors = dict(box.get("errors") or {})
    if with_evidence and evidence_unavailable(queries, ev):
        errors["evidence_unavailable"] = "取证通道全部熔断（搜索引擎风控）：本次无证据 ≠ 查无实据"
    status, rel_ids, _debunk = evidence_status(ev, queries)
    rule = rule_fuse(raw, second, status, agree, conf, init.get("knn_label"))
    rule["rel_ids"] = rel_ids
    decision, method = None, "rule"
    if judge_mode == JUDGE_ALWAYS or (judge_mode == JUDGE_AUTO and rule["needs_judge"]):
        decision = _judge_stage(text, init, hist, second, ev, "", box, timings, ft=ft)
        if decision is not None:
            method = "judge"
    timings["total"] = round(time.time() - t0, 2)
    errors.update(box.get("errors") or {})
    return _assemble(text, init, hist, second, ev, status, rule, decision, method, depth, timings, errors, ft=ft)


def _fuse_deep(text, judge_mode, claimed_identity, is_comment_section):
    """deep 档：初筛 ∥ 第二意见 → 完整深查（prior_label 聚焦）→ 规则 / 裁决。
    深查失败（如 GLM 内容过滤 1301）→ 证据缺席、维持初筛，errors 留痕。"""
    from .graph import run_analysis    # 延迟导入：LangGraph 较重，fast 档不加载

    t0 = time.time()
    timings, box = {}, {}
    if not _first_stage(text, box, timings):
        return {"ok": False, "error": f"初筛失败：{(box.get('errors') or {}).get('initial', '')}"[:200]}
    init, hist = box["initial"]
    second = box["second_opinion"]
    ft = box.get("ft_screen")          # v5 微调分类器信号（best-effort）
    raw, conf, agree = init["raw_label"], float(init.get("confidence") or 0.0), bool(init.get("agree"))
    _run_stage("deep", lambda: run_analysis(text, claimed_identity=claimed_identity,
                                            is_comment_section=is_comment_section, prior_label=raw), box, timings)
    state = box["deep"]
    if state is None:
        status, ev, digest = EV_ABSENT, [], ""
    else:
        status, ev, digest = deep_evidence_status(state), _pool_evidence(state), deep_digest(state)
    rule = rule_fuse(raw, second, status, agree, conf, init.get("knn_label"))
    rule["rel_ids"] = [e["id"] for e in ev]
    if status in _EV_PRESENT:
        rule["needs_judge"] = True          # 深查取到证据：与 fast 档同一纪律——只升级裁决，不自动改判
    persona = (state or {}).get("persona_report") or {}
    if persona.get("risk_level") == "high" and raw not in RISK_CLASSES:
        rule["needs_judge"] = True          # 反串/水军分析高风险而初筛非风险类：交裁决，不自动改判
    decision, method = None, "rule"
    if judge_mode == JUDGE_ALWAYS or (judge_mode == JUDGE_AUTO and rule["needs_judge"]):
        decision = _judge_stage(text, init, hist, second, ev, digest, box, timings, ft=ft)
        if decision is not None:
            method = "judge"
    timings["total"] = round(time.time() - t0, 2)
    errors = dict(box.get("errors") or {})
    if not ev and not search_chain_available():
        errors["evidence_unavailable"] = "取证通道全部熔断（搜索引擎风控）：深查证据池为空 ≠ 查无实据"
    out = _assemble(text, init, hist, second, ev, status, rule, decision, method, DEPTH_DEEP, timings, errors, ft=ft)
    out["deep_verdict"] = (state or {}).get("final_verdict") or None
    out["persona_report"] = persona or None
    out["step_timings"] = (state or {}).get("step_timings") or {}
    return out
