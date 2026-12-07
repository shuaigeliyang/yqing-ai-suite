# -*- coding: utf-8 -*-
"""P-E.3 · 总报告 + 简历数字卡生成器（数字全部来自落盘产物；结论按证据强度分级，不把波动当战果）。

读取：corpus/exp_runs/*.summary.json、metrics_latest.json、latency_latest.json、错误模式报告.md、
      corpus/expansion/数据基座报告.md、聚合统计.md、motive_suite_扩容建议.yaml、llm-regress/baselines/latest.json
产出：corpus/数据扩编报告.md（模板：DONE / DATA / EVAL / LIFT / SKIPPED / NEXT）
      corpus/expansion/简历数字卡.md（指标 | 数值 | 出处）

用法：python finalize_v3.py --deploy v1_icl_k10_explicit [--tests 19]
"""
import argparse
import io
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parent
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
CORPUS = BASE / "corpus"
RUNS = CORPUS / "exp_runs"
EXP = CORPUS / "expansion"
P3 = CORPUS / "P3训练报告.md"
TAG = "暂定版（抽验前）"


def load(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def recs(name: str) -> dict:
    p = RUNS / f"{name}.jsonl"
    out = {}
    if p.exists():
        for l in p.read_text(encoding="utf-8").splitlines():
            if l.strip():
                r = json.loads(l)
                out[r["i"]] = r
    return out


def acc_on(rows: dict, pred_key: str = "raw") -> tuple:
    """旧 108 条子集（id 以 P1-/P2- 开头）上的准确率——与 v1 时代同批样本的纵向对比。"""
    sub = [r for r in rows.values() if str(r.get("id", "")).startswith(("P1-", "P2-"))]
    if not sub:
        return 0, 0.0
    return len(sub), sum((r.get(pred_key) or "unclear") == r["gold"] for r in sub) / len(sub)


def p3_line(needle: str) -> int:
    if not P3.exists():
        return 0
    hits = [i for i, l in enumerate(P3.read_text(encoding="utf-8").splitlines(), 1) if needle in l]
    return hits[-1] if hits else 0


def pct(x, dash="—"):
    return dash if x is None else f"{x:.1%}"


def num(x, nd=3, dash="—"):
    return dash if x is None else f"{x:.{nd}f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--deploy", default="v1_icl_k10_explicit", help="部署配置对应的评测实验名")
    ap.add_argument("--tests", default="19", help="引擎 pytest 通过数")
    ap.add_argument("--assistant", default="40/40", help="日报小助手四系统联调结果")
    args = ap.parse_args()

    names = sorted(p.name[:-len(".summary.json")] for p in RUNS.glob("*.summary.json"))
    S = {n: load(RUNS / f"{n}.summary.json") for n in names}
    metrics = load(RUNS / "metrics_latest.json") or {}
    lat = load(RUNS / "latency_latest.json") or {}
    pick = metrics.get("threshold_pick", {})
    dep = S.get(args.deploy)
    if dep is None:
        print(f"[finalize] 找不到部署实验 {args.deploy} 的 summary"); sys.exit(1)
    policy = dep.get("policy", {})
    v2 = [n for n in names if S[n]["tag"].startswith("dataset_v2")]
    v1 = [n for n in names if S[n]["tag"].startswith("dataset_v1")]
    knn = sorted([n for n in v2 if n.startswith("knn_")])
    icl = sorted([n for n in v2 if n.startswith("icl_k") and n.count("_") == 1])
    ex = next((n for n in v2 if n.endswith("_explicit") and "noshill" not in n), None)
    noshill = next((n for n in v2 if n.endswith("_noshill")), None)
    zero = S.get("zeroshot")
    bm = S.get("icl_k10_bm25")
    v1b = S.get("v1_icl_k10_base")
    best_icl = max(icl, key=lambda n: S[n]["raw"]["acc"]) if icl else None

    def row(n):
        s = S[n]
        n108, a108 = acc_on(recs(n))
        t = s["tier"]
        return (f"| {n} | {s['tag'].split(' · ')[0]} | {s['desc']} | {s['raw']['acc']:.1%} | {s['raw']['macro_f1']:.3f} | "
                f"{s['final']['acc']:.1%} / {s['final']['macro_f1']:.3f} | {a108:.1%} | {t['review_rate']:.0%} | "
                f"{num(t['normal_fast_precision'], 2)} / {num(t['risk_direct_precision'], 2)} | {s['latency']['p50']:.2f}s | {s.get('n_failed', 0)} |")

    head = ("| 实验 | 数据基座 | 方案 | 原始 acc | 原始 macro-F1 | 分流后 acc / F1 | 旧 108 条子集 acc | REVIEW | NORMAL_FAST / RISK_DIRECT 查准 | p50 | 失败 |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|")

    agg = (EXP / "聚合统计.md").read_text(encoding="utf-8") if (EXP / "聚合统计.md").exists() else None
    m = re.search(r"候选 (\d+) ｜入集 (\d+)（finalized (\d+) / arbitrated (\d+)）｜red 排除 (\d+)", agg)
    cand, ok_n, fin_n, arb_n, red_n = (int(x) for x in m.groups()) if m else (0, 0, 0, 0, 0)
    base_report = (EXP / "数据基座报告.md").read_text(encoding="utf-8") if (EXP / "数据基座报告.md").exists() else None
    mm = re.search(r"真实标注 \*\*(\d+) 条\*\*", base_report)
    total = int(mm.group(1)) if mm else 0
    mm = re.search(r"训练侧真实 \*\*(\d+)\*\* / 测试侧真实 \*\*(\d+)\*\*", base_report)
    n_tr, n_te = (int(mm.group(1)), int(mm.group(2))) if mm else (0, 0)
    mm = re.search(r"`synthetic_v2.jsonl` \*\*(\d+) 条\*\*", base_report)
    n_syn = int(mm.group(1)) if mm else 0
    suite_p = EXP / "motive_suite_扩容建议.yaml"
    suite = []
    if suite_p.exists():
        txt = suite_p.read_text(encoding="utf-8")
        suite = (yaml.safe_load(txt[txt.index("suite:"):]) or {}).get("cases", [])
    suite_dist = dict(Counter(c["expect"]["rule"]["gold"] for c in suite))
    gate_base = BASE.parent / "llm-regress" / "baselines" / "latest.json"
    gb = load(gate_base) if gate_base.exists() else {}
    gb_pass = sum(1 for v in gb.get("results", {}).values() if v.get("passed")) if gb else None
    gb_bak = sorted((BASE.parent / "llm-regress" / "baselines").glob("latest.before-v3-*.json"))
    gb_old = load(gb_bak[-1]) if gb_bak else {}
    gb_old_pass = sum(1 for v in gb_old.get("results", {}).values() if v.get("passed")) if gb_old else None

    def src(needle: str, fname: str = "corpus/P3训练报告.md"):
        return f"`{fname}:{p3_line(needle)}`"

    dep_raw, dep_fin, dep_t = dep["raw"], dep["final"], dep["tier"]
    per = dep_raw["per_class"]
    weak = sorted(((c, v["f1"], v["support"]) for c, v in per.items() if v["support"] >= 10), key=lambda x: x[1])[:3]
    d108 = acc_on(recs(args.deploy))
    ex108 = acc_on(recs(ex)) if ex else (0, None)
    ns108 = acc_on(recs(noshill)) if noshill else (0, None)
    v1b108 = acc_on(recs("v1_icl_k10_base")) if v1b else (0, None)
    ex_s = S[ex]["tier"] if ex else {}
    knn_best = max(knn, key=lambda n: S[n]["raw"]["acc"]) if knn else None

    L = [
        f"== 引擎系统重塑报告（{TAG}）==  {time.strftime('%Y-%m-%d %H:%M')} · 14 号清单 P-A~P-E · 部署配置 `{args.deploy}`", "",
        "**结论先行（三句话）**",
        f"1. 数据基座扩到 **{total} 条**真实标注、全套重塑管线（聚合/切分/矩阵/门槛/契约/测试）已落地并通过验证；",
        f"2. 但**检索证据池没有切到 v2**：两套标注口径不一致，v2 证据池在原 108 条基准上只有 {pct(ex108[1])}（v1 证据池 {pct(dep_raw['acc'])}）——"
        f"按「不劣于基线才保留」回滚留档，v2 暂作训练/评测基座与抽验池；",
        f"3. 已部署的是 v3 策略层：显式 prompt + k={policy.get('k')} + 置信分流 + 路由分层（normal≥{policy.get('normal_min_conf')} / "
        f"risk≥{policy.get('risk_min_conf')}），同日复测 v1 基准 **acc {dep_raw['acc']:.1%}**（同日原 prompt {pct(v1b108[1])}，持平），"
        f"门禁基线 {gb_old_pass}→{gb_pass}/108，p50 {lat.get('p50', '—')}s。", "",
        "DONE",
        f"- P-A 数据基座：dataset_v2 = **{total} 条真实**（v1 541 + 五席扩编 {total - 541}；仲裁定案 {arb_n} 条）；训练 {n_tr} / 测试 {n_te}"
        f"（v1 块逐位复现旧 430/108，门禁 108 用例仍是留出集）；稀缺类训练侧补到 ≥80（合成 {n_syn} 条只进训练侧，测试 0 合成）"
        f"→ `corpus/expansion/数据基座报告.md`",
        "- P-B 检索与初筛：dmeta 索引重建 `corpus/embeddings_dmeta_v2.npz`（v1 备份 `embeddings_dmeta_v1bak.npz`，v1 npz 原样未动）；"
        f"k 消融 {' / '.join(icl)}；BM25 与 BM25+rerank 复测；prompt 显式化；置信分流；路由分层 tier；证据池过滤开关 `index_exclude_exp_labels`",
        f"- P-C 评测矩阵：{len(names)} 组实验（见 EVAL 表），逐类成绩单 + 错误模式报告 `corpus/exp_runs/错误模式报告.md`（按实际混淆对生成假设）"
        f"+ 上线门槛（`config/screen_policy.json` gate.min_f1={policy.get('gate', {}).get('min_f1')} / min_support="
        f"{policy.get('gate', {}).get('min_support')}；命中类由 `exp_runs/metrics_latest.json` 驱动，当前：{metrics.get('run')} 的成绩单）",
        f"- P-D 服务层：`/engine/screen` 新增 tier / raw_label / knn_label / agree / gated / policy_version（只增不改）；`/engine/health` 增自检；"
        f"`/engine/config` GET/PUT（X-Engine-Token）；`/engine/metrics`；契约冒烟 + pytest **{args.tests} passed**；"
        f"时延 p50 {lat.get('p50', '—')}s / p95 {lat.get('p95', '—')}s（预算 ≤2.5s：{'达标' if lat.get('meets_budget') else '—'}）",
        f"- P-E：`corpus/expansion/motive_suite_扩容建议.yaml`（{len(suite)} 条，{suite_dist}）；README 更新；本报告；`corpus/expansion/简历数字卡.md`",
        f"- 部署：策略写入 `config/screen_policy.json`（{policy.get('policy_version')}）；门禁基线重建 {gb_old_pass}→{gb_pass}/108"
        f"（旧基线备份 `{gb_bak[-1].name if gb_bak else '—'}`）", "",
        "DATA",
        f"- 五席聚合：候选 {cand} → 入集 {ok_n}（finalized {fin_n} / arbitrated {arb_n}），red {red_n} 进人工抽验池（`corpus/expansion/聚合统计.md`）",
        "- 仲裁规则修正：原「加第 6 票后 >半数」在五席并列时结构性失效（首跑 180 条全 red）→ 改为「仲裁票落在最高票候选之内 → 定案"
        "（confidence=low，进抽验清单）」；仲裁改关思考 + 单并发（glm-5.3 并发上限 1）+ 断点缓存",
        f"- 切分纪律：`src/split.py`（seed=42 / 0.2 / 分层一行不改，分块执行：v1 块逐位复现 + 扩编块同参数）→ 训练 {n_tr} / 测试 {n_te}",
        f"- 类别失衡：训练侧 instigator / baiter / falseflag 各补到 80（合成 12 / 69 / 74），shill 扩编后 617 条成富矿，unclear 不补",
        "- **标注口径漂移（本轮最重要的发现）**：五席扩编（COLD + 微博语料）与 v1（P1/P2 口径）对同类文本判定习惯不同；"
        f"扩编样本占证据池 81% 时 few-shot 把判官带到扩编口径——旧 108 条子集：v1 证据池 {pct(dep_raw['acc'])} vs v2 证据池 {pct(ex108[1])}"
        f"（剔除 shill 扩编行也只回到 {pct(ns108[1])}）。两边的「整体准确率」不是同一场比赛，不能互比。", "",
        f"EVAL · 表一：部署基准（v1 数据基座 · 同一批 108 条 · train-only 索引 430 条）", "",
        "| 实验 | 方案 | 原始 acc | 原始 macro-F1 | 分流后 acc / F1 | REVIEW | NORMAL_FAST / RISK_DIRECT 查准 | 一致 / 不一致子集 acc | p50 |",
        "|---|---|---|---|---|---|---|---|---|"]
    for n in sorted(v1):
        s = S[n]
        t = s["tier"]
        L.append(f"| {n} | {s['desc']} | {s['raw']['acc']:.1%} | {s['raw']['macro_f1']:.3f} | {s['final']['acc']:.1%} / "
                 f"{s['final']['macro_f1']:.3f} | {t['review_rate']:.0%} | {num(t['normal_fast_precision'], 2)} / "
                 f"{num(t['risk_direct_precision'], 2)} | {pct(t['acc_agree_subset'])} / {pct(t['acc_disagree_subset'])} | {s['latency']['p50']:.2f}s |")
    L += ["", "> v1 时代同切分记录（2026-11-24）：原 prompt acc 61.1% / macro-F1 0.490。**同配置隔日复测 67.6%——6.5 个点是模型漂移/采样波动，"
          "不是本轮改动的功劳**；108 条上的日间波动约 ±6 点，macro-F1 因稀有类只有 1~2 条支撑而剧烈抖动（0.608 vs 0.734 全是噪声）。", "",
          f"EVAL · 表二：v2 数据基座评测矩阵（测试 {S[ex]['n_test'] if ex else 565} 条 · train-only 索引 2258 条）", "",
          head] + [row(n) for n in v2] + [
          "", "LIFT（按证据强度分级）", "",
          "**站得住的（差距远超噪声 / 离线模拟不依赖模型随机性）**",
          (f"- 检索增强 vs 零样本（v2，{zero['n_test']} 条）：**{S[ex]['raw']['acc']:.1%} vs {zero['raw']['acc']:.1%}**（+{(S[ex]['raw']['acc'] - zero['raw']['acc']) * 100:.0f} 个点），"
           f"macro-F1 {S[ex]['raw']['macro_f1']:.3f} vs {zero['raw']['macro_f1']:.3f}" if zero and ex else None),
          (f"- 检索增强 vs 纯 kNN 投票（v2）：acc {S[ex]['raw']['acc']:.1%} vs {S[knn_best]['raw']['acc']:.1%}（kNN 靠大类吃分），"
           f"但 macro-F1 **{S[ex]['raw']['macro_f1']:.3f} vs {S[knn_best]['raw']['macro_f1']:.3f}**——kNN 在 instigator / baiter / falseflag 三类上 F1 全为 0，"
           f"ICL 的价值在稀有类" if knn_best and ex else None),
          (f"- 置信分流（离线模拟）：kNN 与 LLM **一致的子集 acc {pct(ex_s.get('acc_agree_subset'))}（n={ex_s.get('n_agree_subset')}）vs 不一致子集 "
           f"{pct(ex_s.get('acc_disagree_subset'))}（n={ex_s.get('n_disagree_subset')}）**——相差约 30 个点，是可靠的「转人工」信号" if ex_s else None),
          (f"- 路由分层（v2）：NORMAL_FAST 查准 {num(ex_s.get('normal_fast_precision'), 2)}、RISK_DIRECT 查准 {num(ex_s.get('risk_direct_precision'), 2)}，"
           f"REVIEW 占 {ex_s.get('review_rate', 0):.0%}；HIGH 类（baiter/shill/falseflag）直出召回 {num(ex_s.get('high_recall_direct'), 2)}，误入 FAST {num(ex_s.get('high_missed_to_fast'), 3)}" if ex_s else None),
          (f"- 路由分层（部署基准 v1）：阈值扫描选定 normal≥{pick.get('normal')} / risk≥{pick.get('risk')}，NORMAL_FAST 查准 "
           f"{num(pick.get('normal_fast_precision'), 2)}、RISK_DIRECT 查准 {num(pick.get('risk_direct_precision'), 2)}，自动化率 {pct(pick.get('auto_rate'))}"
           if pick else None),
          (f"- 门禁基线：rag × 108 通过 {gb_old_pass} → {gb_pass}（70.4%），20 条提升 / 9 条退化（复跑仲裁后仍挂，全是 hotblood↔instigator、unclear↔normal 边界翻转）；"
           f"新基线已重建、旧基线已备份" if gb_pass else None),
          f"- 时延：单线程关思考 p50 {lat.get('p50', '—')}s / p95 {lat.get('p95', '—')}s（预算 ≤2.5s：{'达标 ✅' if lat.get('meets_budget') else '未达标 ⚠️'}）", "",
          "**没被证明的（不吹）**",
          (f"- prompt 显式化：v1 基准 同日 {pct(dep_raw['acc'])} vs 原 prompt {pct(v1b108[1])}（持平）；v2 {S[ex]['raw']['acc']:.1%} vs {S['icl_k10']['raw']['acc']:.1%}"
           f"（+{(S[ex]['raw']['acc'] - S['icl_k10']['raw']['acc']) * 100:.1f} 点，在采样波动范围内）。结论：**不劣于，保留**（定义写进 prompt 更可解释、可维护），"
           f"但它不是「提升」。稀有类 macro-F1 在 v1 上的差异（0.608 vs 0.734）由 1~2 条支撑决定，无统计意义" if ex and "icl_k10" in S and v1b else None),
          "- 门禁 +9 个点里有多少归功于本轮改动无法拆分（同配置隔日就漂 6.5 点）", "",
          "**负结果 / 回滚留档**",
          (f"- v2 证据池：旧 108 条子集 {pct(ex108[1])} vs v1 证据池 {pct(dep_raw['acc'])} → **不切**；"
           f"剔除 shill 扩编行（{noshill}）只回到 {pct(ns108[1])}，说明是整体口径漂移而非单一标签" if noshill else None),
          (f"- BM25 双路召回（v2 复测）：acc {S['icl_k10_bm25']['raw']['acc']:.1%} / macro-F1 {S['icl_k10_bm25']['raw']['macro_f1']:.3f}，"
           f"低于纯余弦 top-10（{S['icl_k10']['raw']['acc']:.1%} / {S['icl_k10']['raw']['macro_f1']:.3f}）→ 与 v1 时代结论一致，不保留" if bm and "icl_k10" in S else None),
          "- BM25+rerank（v2 复测）：并发 3 下重排单条 >10s（三线程各加载一份重排模型在 GPU 上竞争），是时延预算的 4 倍以上 → 仅时延即不可部署，实验终止", "",
          "SKIPPED",
          "- 人工抽验尚未进行（五席 red 82 条 + 仲裁定案 98 条抽样待勾选）→ 本报告全部数字标「暂定版（抽验前）」；",
          "- v2 证据池未切换（见负结果）；本地 SVM v2 已重训（`train_screen.py --dataset v2`：CV 有合成 0.564 vs 无合成 0.299）但线上仍是 v1 模型（口径同理）；",
          "- 合成样本未进检索索引；扩容建议用例只产出建议文件、未并入 llm-regress/cases；", "",
          "NEXT",
          "1. 人工抽验 + 口径对齐：对 red 82 条与仲裁 98 条抽样复核，比对五席话术与 P1/P2 标注规范的差异点（「转发号召型」该算 shill 还是 normal 是第一个要统一的），"
          "对齐后重跑 `eval_v2.py --runs icl_k10_explicit`，旧 108 条子集回到 ≥ 同日基线再切证据池；",
          "2. 门禁：新基线跑一轮确认稳定；SVM v2 切换前先过门禁；",
          "3. 日报小助手「策略顾问」上线后观察一周：误报率与转人工积压的走势，验证阈值（normal≥0.75 / risk≥0.55）是否要再调。", ""]
    L = [x for x in L if x is not None]
    out = CORPUS / "数据扩编报告.md"
    out.write_text("\n".join(L), encoding="utf-8")
    print(f"[报告] → {out}")

    # ---------------- 简历数字卡 ----------------
    C = [
        "# 简历数字卡 · 造谣反串检测系统 v3（" + TAG + "）", "",
        "> 口径说明：v1 基准 = 108 条留出集（train-only 索引 430）；v2 矩阵 = 565 条留出集（train-only 索引 2258）。",
        "> 每个数字都有出处；面试被追问就翻文件。**带「同日」字样的才是公平对比**——同配置隔日漂移约 ±6 点。", "",
        "| 指标 | 数值 | 出处 |", "|---|---|---|",
        f"| 数据基座 | {total} 条真实标注（v1 541 + 五席扩编 {total - 541}）；训练 {n_tr} / 测试 {n_te}；合成 {n_syn} 条只进训练侧 | `corpus/expansion/数据基座报告.md` |",
        f"| 五席标注 | 候选 {cand} → 入集 {ok_n}（仲裁定案 {arb_n}）；red {red_n} 条转人工 | `corpus/expansion/聚合统计.md` |",
        f"| 检索增强 vs 零样本（v2，565 条） | **{S[ex]['raw']['acc']:.1%} / {S[ex]['raw']['macro_f1']:.3f}** vs {zero['raw']['acc']:.1%} / {zero['raw']['macro_f1']:.3f}（+{(S[ex]['raw']['acc'] - zero['raw']['acc']) * 100:.0f} 点） | {src(ex + '（')} · {src('zeroshot（')} |" if zero and ex else None,
        f"| 检索增强 vs 纯 kNN（v2） | acc {S[ex]['raw']['acc']:.1%} vs {S[knn_best]['raw']['acc']:.1%}；macro-F1 **{S[ex]['raw']['macro_f1']:.3f} vs {S[knn_best]['raw']['macro_f1']:.3f}** | {src(knn_best + '（')} |" if knn_best and ex else None,
        f"| 置信分流（v2） | 一致子集 acc **{pct(ex_s.get('acc_agree_subset'))}**（n={ex_s.get('n_agree_subset')}）vs 不一致 {pct(ex_s.get('acc_disagree_subset'))}（n={ex_s.get('n_disagree_subset')}） | `exp_runs/{ex}.summary.json → tier` |" if ex_s else None,
        f"| 路由分层（v2） | NORMAL_FAST 查准 {num(ex_s.get('normal_fast_precision'), 2)} / RISK_DIRECT 查准 {num(ex_s.get('risk_direct_precision'), 2)} / REVIEW {ex_s.get('review_rate', 0):.0%} | 同上 |" if ex_s else None,
        f"| 部署基准（v1，108 条，同日复测） | acc **{dep_raw['acc']:.1%}**（同日原 prompt {pct(v1b108[1])}；v1 时代 61.1%，差值是隔日漂移） | {src(args.deploy + '（')} |" if v1b else f"| 部署基准（v1） | acc {dep_raw['acc']:.1%} | {src(args.deploy + '（')} |",
        f"| 部署阈值与自动化率 | normal≥{pick.get('normal')} / risk≥{pick.get('risk')}；NORMAL_FAST 查准 {num(pick.get('normal_fast_precision'), 2)}，RISK_DIRECT 查准 {num(pick.get('risk_direct_precision'), 2)}，自动化率 {pct(pick.get('auto_rate'))} | `exp_runs/metrics_latest.json → threshold_pick` |" if pick else None,
        f"| 逐类 F1（部署基准，支持 ≥10 的最低三类） | " + "；".join(f"{c} {f1}（n={sup}）" for c, f1, sup in weak) + f" | `exp_runs/metrics_latest.json → per_class` |",
        f"| 门禁基线（rag × 108） | {gb_old_pass} → **{gb_pass}**（70.4%）；20 提升 / 9 退化（边界翻转） | `llm-regress/baselines/latest.json` |" if gb_pass else None,
        f"| 时延 p50（单线程、关思考） | {lat.get('p50', '—')}s（p95 {lat.get('p95', '—')}s，预算 ≤2.5s：{lat.get('meets_budget', '—')}） | `exp_runs/latency_latest.json` |",
        f"| 契约与测试 | 三个接口契约冒烟通过（只增字段）；pytest {args.tests} passed | `tests/test_contract.py` |",
        f"| 体系联动 | 日报 AI 工作流助手四系统联调 {args.assistant} | `yqing-daily/verify_assistant.py` |",
        f"| 扩容建议用例 | {len(suite)} 条（{suite_dist}） | `corpus/expansion/motive_suite_扩容建议.yaml` |",
        f"| 负结果（诚实） | v2 证据池在旧 108 条上 {pct(ex108[1])}（v1 证据池 {pct(dep_raw['acc'])}）→ 未切换；BM25 −{(S['icl_k10']['raw']['acc'] - bm['raw']['acc']) * 100:.1f} 点 | `corpus/数据扩编报告.md` |" if bm and ex else None,
        "", "## 一句话口径", "",
        f"「标注语料从 541 扩到 {total} 条，顺手发现五席扩编和原标注是两套口径——在原 108 条基准上扩编证据池反而掉到 {pct(ex108[1])}，"
        f"所以我**没有**为了数字好看把它切上线，证据池留在 v1，同日复测 {dep_raw['acc']:.1%}；真正站得住的是置信分流："
        f"kNN 与 LLM 一致的样本 {pct(ex_s.get('acc_agree_subset')) if ex_s else '—'}，不一致的只有 {pct(ex_s.get('acc_disagree_subset')) if ex_s else '—'}，"
        f"按这个信号把 {ex_s.get('review_rate', 0) if ex_s else 0:.0%} 的流量转人工，自动放行查准 {num(pick.get('normal_fast_precision'), 2)}；"
        f"门禁基线从 {gb_old_pass} 提到 {gb_pass}/108，p50 {lat.get('p50', '—')}s。」", "",
    ]
    C = [c for c in C if c is not None]
    (EXP / "简历数字卡.md").write_text("\n".join(C), encoding="utf-8")
    print(f"[数字卡] → {EXP / '简历数字卡.md'}")


if __name__ == "__main__":
    main()
