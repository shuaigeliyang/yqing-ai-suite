# -*- coding: utf-8 -*-
"""融合判定 v4 · 评测（eval_fusion.py）——用实验说话，别拍脑袋。

一次 fuse(judge="always") 同时产出四个口径（同一次运行、同一批初筛结果，天然同日对照）：
  base          初筛-only：初筛原始标签（=「现在」）
  rule          融合 v1 规则版：映射表，零额外 LLM
  judge_auto    融合 v2 裁决版（线上默认）：规则判存疑才升级，否则取规则版结论
  judge_always  融合 v2 裁决版（恒升级）：每条都交 LLM 裁决

证据快照：联网证据不可复现，先落 corpus/fusion_snapshots/*.jsonl（进 .gitignore），
git 只存 SHA-256 指纹与报告。之后 --replay 用快照确定性回放规则版与全部指标，不联网不调模型
（裁决版的 LLM 输出取自快照，规则版由纯函数重算并与实跑逐条核对）。

用法：
  python eval_fusion.py                        # 正式评测：108 条留出集（train-only 索引 430）+ 单线程时延探测
  python eval_fusion.py --replay [快照路径]     # 只回放：不联网、不调模型
  python eval_fusion.py --dev                  # 设计期协议：训练集 5 折 OOF（映射表定稿用，测试集不参与）
  python eval_fusion.py --deep 12              # 追加：对 12 条 REVIEW 层样本跑 deep 档（完整深查）对照
  python eval_fusion.py --workers 4 --note "备注"
"""
import argparse
import hashlib
import json
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from math import comb
from pathlib import Path

import numpy as np
from sklearn.metrics import f1_score

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
try:   # 强制 UTF-8 + 行缓冲；用 reconfigure 而不是另包一层 TextIOWrapper——后者在 pytest 的输出捕获下会关掉它的临时文件
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
except (AttributeError, ValueError):
    pass

import src.fusion as F  # noqa: E402
import src.screen_rag as sr  # noqa: E402
from src.screen import MOTIVE_ZH  # noqa: E402
from src.split import split_dataset  # noqa: E402

CORPUS = ROOT / "corpus"
SNAP_DIR = CORPUS / "fusion_snapshots"       # 进 .gitignore：git 只存指纹与报告
RUNS_DIR = CORPUS / "exp_runs"
REPORT = CORPUS / "融合判定报告.md"
LABELS = tuple(MOTIVE_ZH)
DIRTY = set(F.BAD_CLASSES)      # 安全指标只盯四个脏类（拱火/钓鱼/反串/水军）；hotblood 是「过激但真诚」，不算脏
VARIANTS = (("base", "初筛-only（现在）"), ("rule", "融合·规则版 v1"),
            ("judge_auto", "融合·裁决版 v2(auto，线上默认)"), ("judge_always", "融合·裁决版 v2(always)"))
KEEP_INIT = ("raw_label", "label", "confidence", "knn_label", "knn_confidence", "agree", "tier", "gated", "reason")
TAG = "暂定版（人工抽验前）"


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def zh(x):
    return MOTIVE_ZH.get(x, x)


# ---------- 单条评测与快照 ----------

def snap_of(i: int, row: dict, r: dict) -> dict:
    """fuse 结果 → 快照记录（评测记录只存 id，不重复存原文）。"""
    return {"i": i, "id": row["id"], "gold": row["motive"], "source": row.get("source"),
            "misinfo": row.get("misinfo"), "text_sha256": hashlib.sha256(row["text"].encode("utf-8")).hexdigest(),
            "init": {k: r["initial"].get(k) for k in KEEP_INIT}, "hist": r.get("knn_hist"),
            "second": r.get("second_opinion"), "evidence": r.get("evidence") or [],
            "evidence_state": r.get("evidence_state"), "rule_label": r.get("rule_label"),
            "method": r.get("method"), "final_label": r.get("final_label"), "flip_reason": r.get("flip_reason"),
            "flip_evidence": r.get("flip_evidence"), "analyst_note": r.get("analyst_note"),
            "note_valid": r.get("note_valid"), "guarded": r.get("guarded"), "confidence": r.get("confidence"),
            "ft_label": r.get("ft_label"), "ft_confidence": r.get("ft_confidence"),   # v5 微调分类器信号（审计回看）
            "timings": r.get("timings"), "errors": r.get("errors") or {}, "fusion_version": r.get("fusion_version"),
            "model": r.get("model"), "ts": time.strftime("%Y-%m-%d %H:%M:%S")}


def eval_one(i: int, row: dict) -> dict:
    t0 = time.time()
    try:
        r = F.fuse(row["text"], judge=F.JUDGE_ALWAYS)     # 恒升级：一次运行覆盖四个口径
        if r.get("ok"):
            rec = snap_of(i, row, r)
            rec["ok"] = True
        else:
            rec = {"i": i, "id": row["id"], "gold": row["motive"], "ok": False, "err": r.get("error", "unknown")}
    except Exception as e:  # noqa: BLE001
        rec = {"i": i, "id": row["id"], "gold": row["motive"], "ok": False,
               "err": f"{type(e).__name__}: {str(e)[:150]}"}
    rec["lat"] = round(time.time() - t0, 2)
    return rec


def load_snaps(path: Path) -> list:
    by_i = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            s = json.loads(line)
            if s.get("ok"):
                by_i[s["i"]] = s          # 历史重复行取最后一条
    return [by_i[i] for i in sorted(by_i)]


def _transient(err) -> bool:
    """限流 / 超时类错误才值得重试；内容过滤（400 / 1301）是确定性的，重试只会白等。"""
    e = str(err)
    return "429" in e or "timeout" in e.lower() or "timed out" in e.lower() or "超时" in e


def incomplete(s: dict) -> bool:
    """该条还没跑完：裁决失败，或有支线撞了限流（429）。这类条目重跑时自动补齐——
    否则限流失败的裁决会被当成「没升级」计入指标，悄悄低估裁决版。"""
    errs = s.get("errors") or {}
    return any(_transient(v) for v in errs.values())


def replay(s: dict) -> dict:
    """从一条快照推四个口径的终判（纯函数回放，不联网不调模型）。
    返回 {口径: {"label", "reason", "evidence", "by_judge"}}。"""
    init = s["init"]
    raw, second = init["raw_label"], s.get("second")
    status, _, _debunk = F.evidence_status(s.get("evidence") or [], (second or {}).get("queries") or [])
    rule = F.rule_fuse(raw, second, status, bool(init.get("agree")), float(init.get("confidence") or 0),
                       init.get("knn_label"))
    rule_d = {"label": rule["label"], "reason": rule["flip_reason"], "evidence": rule["flip_evidence"], "by_judge": False,
              "needs_judge": rule["needs_judge"]}
    judge_d = {"label": s["final_label"], "reason": s.get("flip_reason") or "", "evidence": s.get("flip_evidence") or [],
               "by_judge": True}
    base_d = {"label": raw, "reason": "", "evidence": [], "by_judge": False}
    judged = s.get("method") == "judge"                  # 裁决成功过（失败会落回规则版）
    return {"base": base_d, "rule": rule_d,
            "judge_auto": judge_d if (judged and rule["needs_judge"]) else rule_d,
            "judge_always": judge_d if judged else rule_d}


# ---------- 指标 ----------

def scores(gold: list, pred: list) -> dict:
    acc = sum(g == p for g, p in zip(gold, pred)) / len(gold)
    present = [c for c in LABELS if c in set(gold) | set(pred)]     # 缺席类不计入 macro（避免 0 充数）
    macro = f1_score(gold, pred, average="macro", zero_division=0, labels=present)
    per = f1_score(gold, pred, average=None, zero_division=0, labels=LABELS)
    return {"acc": round(acc, 4), "n_ok": sum(g == p for g, p in zip(gold, pred)), "macro_f1": round(macro, 4),
            "per_class": dict(zip(LABELS, (round(float(x), 3) for x in per)))}


def paired(gold: list, a: list, b: list) -> dict:
    """配对符号检验：a→b 修对几条 / 破坏几条，双侧精确 p 值（样本小，别只看点数）。"""
    fixed = sum(1 for g, x, y in zip(gold, a, b) if x != g and y == g)
    broke = sum(1 for g, x, y in zip(gold, a, b) if x == g and y != g)
    n, k = fixed + broke, min(fixed, broke)
    p = min(1.0, 2 * sum(comb(n, j) for j in range(k + 1)) / 2 ** n) if n else 1.0
    return {"fixed": fixed, "broke": broke, "p_sign": round(p, 4)}


def flip_matrix(dec: list, snaps: list) -> list:
    """7×7 迁移表（行=初筛，列=终判，顺序同 LABELS）。"""
    m = {a: {b: 0 for b in LABELS} for a in LABELS}
    for s, d in zip(snaps, dec):
        m[s["init"]["raw_label"]][d["label"]] += 1
    return [[m[a][b] for b in LABELS] for a in LABELS]


def safety(snaps: list, decs: dict) -> dict:
    """三安全指标：总翻转率 / 正常→脏类误翻数（必须≈0）/ 脏类→正常翻转人核清单（红黄标）。
    红标 = 证据缺席且改判入脏类；黄标 = 其余改判。"""
    out = {}
    for key in ("rule", "judge_auto", "judge_always"):
        flips = []
        for s, d in zip(snaps, decs[key]):
            raw = s["init"]["raw_label"]
            if d["label"] == raw:
                continue
            absent = s.get("evidence_state") in (F.EV_ABSENT, F.EV_INSUFFICIENT)
            flips.append({"id": s["id"], "source": s.get("source"), "misinfo": s.get("misinfo"), "gold": s["gold"],
                          "raw": raw, "final": d["label"], "reason": d["reason"], "evidence": d["evidence"],
                          "state": s.get("evidence_state"), "by_judge": d["by_judge"],
                          "mark": "红" if (absent and d["label"] in DIRTY and raw not in DIRTY) else "黄"})
        n2d = [f for f in flips if f["raw"] == "normal" and f["final"] in DIRTY]
        d2n = [f for f in flips if f["raw"] in DIRTY and f["final"] == "normal"]
        out[key] = {"n_flip": len(flips), "flip_rate": round(len(flips) / len(snaps), 4),
                    "fixed": sum(1 for f in flips if f["final"] == f["gold"]),
                    "broke": sum(1 for f in flips if f["raw"] == f["gold"]),
                    "normal_to_dirty": len(n2d), "normal_to_dirty_wrong": sum(1 for f in n2d if f["gold"] == "normal"),
                    "dirty_to_normal": len(d2n), "dirty_to_normal_right": sum(1 for f in d2n if f["gold"] == "normal"),
                    "red": sum(1 for f in flips if f["mark"] == "红"), "flips": flips}
    return out


BUCKETS = (("维持·三方一致", F.CONF_TRIPLE_AGREE), ("维持·其余", "沿用初筛置信"),
           ("改判·规则（第二意见=近邻）", F.CONF_FLIP_RULE), ("改判·裁决", F.CONF_FLIP_JUDGE))


def calibration(snaps: list, decs: dict) -> list:
    """校准表：auto 口径各决策桶的实际准确率 vs 融合置信口径。"""
    n, hit = Counter(), Counter()
    for s, d in zip(snaps, decs["judge_auto"]):
        raw, second, knn = s["init"]["raw_label"], s.get("second"), s["init"].get("knn_label")
        if d["label"] != raw:
            b = "改判·裁决" if d["by_judge"] else "改判·规则（第二意见=近邻）"
        elif second and second["label"] == raw == knn:
            b = "维持·三方一致"
        else:
            b = "维持·其余"
        n[b] += 1
        hit[b] += d["label"] == s["gold"]
    return [{"bucket": b, "n": n[b], "acc": round(hit[b] / n[b], 3) if n[b] else None, "conf": conf} for b, conf in BUCKETS]


def evidence_cov(snaps: list, decs: dict) -> dict:
    tot_mis = Counter(str(s.get("misinfo")) for s in snaps)
    deb_mis = Counter(str(s.get("misinfo")) for s in snaps if s.get("evidence_state") == F.EV_DEBUNKED)
    return {"states": dict(Counter(s.get("evidence_state") for s in snaps)),
            "searched": sum(1 for s in snaps if (s.get("second") or {}).get("queries")),
            "debunk_by_misinfo": {m: f"{deb_mis[m]}/{tot_mis[m]}" for m in sorted(tot_mis)},
            "second_agree": sum(1 for s in snaps if (s.get("second") or {}).get("label") == s["init"]["raw_label"]),
            "escalated_auto": sum(1 for d in decs["judge_auto"] if d["by_judge"]),
            "judge_failed": sum(1 for s in snaps if "judge" in (s.get("errors") or {})),
            "second_missing": sum(1 for s in snaps if not s.get("second"))}


# ---------- 时延（单线程，线上默认口径 judge=auto） ----------

def latency_probe(rows: list, n: int = 30) -> dict:
    init, fuse, stages, esc = [], [], [], 0
    for row in rows[::max(1, len(rows) // n)][:n]:
        t0 = time.time()
        sr.rag_screen(row["text"])
        init.append(time.time() - t0)
        t0 = time.time()
        r = F.fuse(row["text"])                      # 线上默认：depth=fast, judge=auto
        fuse.append(time.time() - t0)
        stages.append(r.get("timings") or {})
        esc += bool(r.get("escalated"))

    def pct(xs, q):
        xs = sorted(xs)
        return round(xs[min(len(xs) - 1, int(len(xs) * q))], 2)
    keys = ("initial", "second_opinion", "evidence", "judge", "total")
    quiet = [t for t, s in zip(fuse, stages) if "judge" not in s]
    return {"n": len(init),
            "init": {"p50": pct(init, 0.5), "p95": pct(init, 0.95), "mean": round(sum(init) / len(init), 2)},
            "fuse": {"p50": pct(fuse, 0.5), "p95": pct(fuse, 0.95), "mean": round(sum(fuse) / len(fuse), 2)},
            "stages_mean": {k: round(sum(s.get(k, 0) for s in stages) / len(stages), 2) for k in keys},
            "escalated": esc, "not_escalated": {"n": len(quiet), "p50": pct(quiet, 0.5) if quiet else None}}


def avg_latency(lats: list) -> dict:
    """多次运行的时延取平均（None 跳过；非数值原样保留）。"""
    if not lats:
        return {}
    if isinstance(lats[0], dict):
        return {k: avg_latency([x[k] for x in lats if x.get(k) is not None]) for k in lats[0]}
    if isinstance(lats[0], (int, float)):
        mean = sum(lats) / len(lats)
        return int(mean) if float(mean).is_integer() else round(mean, 2)   # 条数别显示成「16.0 条」
    return lats[0]


def cross_run_stability(per_run: list) -> dict:
    """跨次运行稳定性（对应计划「LLM 融合裁判若有翻转噪声：定向复跑 + 仲裁」）：
    同一条样本在多次独立运行里终判不一致的，列为人工抽验的优先清单；同时量初筛自身的不稳定率作对照。"""
    fin, base = {}, {}
    for snaps, decs in per_run:
        for s, d_f, d_b in zip(snaps, decs["judge_auto"], decs["base"]):
            fin.setdefault(s["id"], []).append(d_f["label"])
            base.setdefault(s["id"], []).append(d_b["label"])
    unstable = [{"id": i, "labels": v, "initial": base[i]} for i, v in fin.items() if len(set(v)) > 1]
    return {"n_items": len(fin), "runs": max(len(v) for v in fin.values()),
            "fusion_unstable": len(unstable), "fusion_unstable_rate": round(len(unstable) / len(fin), 4),
            "initial_unstable": sum(1 for v in base.values() if len(set(v)) > 1),
            "items": unstable}


# ---------- 报告 ----------

def build_report(meta: dict, snaps: list, decs: dict, metrics: dict) -> str:
    gold = [s["gold"] for s in snaps]
    sc, saf, cov, cal = metrics["scores"], metrics["safety"], metrics["evidence"], metrics["calibration"]
    support = Counter(gold)
    md = [f"# 融合判定 v4 · {meta['title']}（{meta['created_at']}）｜ {TAG}", "",
          f"- 数据：{meta['data']}；few-shot 索引 train-only {meta['n_index']} 条；快照 `{meta['snapshot_name']}`",
          f"- 快照 SHA-256：`{meta['snapshot_sha256']}`（快照文件不入 git，凭指纹可验报告出处）",
          f"- 模型：{meta['model']}；融合版本 {F.FUSION_VERSION}" + (f"；备注：{meta['note']}" if meta.get("note") else ""),
          ""]
    runs = meta.get("runs") or []
    if runs:
        md += ["## 〇、各次独立运行（同一批样本各自同日对照；下文各表为合并口径）", "",
               "| 运行 | 快照指纹 | 初筛-only | 规则版 | 裁决版 auto | 裁决版 always | auto 升级 | 配对（auto：修对/破坏） |",
               "|---|---|---|---|---|---|---|---|"]
        for r in runs:
            pr = r["paired"]["judge_auto"]
            md.append(f"| {r['snapshot']} | `{r['sha256'][:12]}…` | {r['acc']['base']:.1%} | {r['acc']['rule']:.1%} | "
                      f"**{r['acc']['judge_auto']:.1%}** | {r['acc']['judge_always']:.1%} | {r['escalated']}/{r['n']} | "
                      f"{pr['fixed']}/{pr['broke']} |")
    md += ["", "## 一、同日对照（同一次运行、同一批初筛结果）", "",
          "| 口径 | 准确率 | 对全集 | macro-F1 | 相对初筛 | 配对符号检验 |", "|---|---|---|---|---|---|"]
    for k, name in VARIANTS:
        s, pr = sc[k], metrics["paired_vs_base"].get(k)
        rel = "—" if k == "base" else f"{s['n_ok'] - sc['base']['n_ok']:+d} 条（{(s['acc'] - sc['base']['acc']) * 100:+.1f} 点）"
        test = "—" if pr is None else f"修对 {pr['fixed']} / 破坏 {pr['broke']}，p={pr['p_sign']}"
        md.append(f"| {name} | **{s['acc']:.1%}** | {s['n_ok']}/{len(gold)} | {s['macro_f1']:.3f} | {rel} | {test} |")
    md += ["", "## 二、逐类 F1（裁决版 auto vs 初筛）", "",
           "| 类别 | 初筛 | 规则版 | 裁决版 auto | Δ(裁决−初筛) | 支持 |", "|---|---|---|---|---|---|"]
    for c in LABELS:
        b, r_, j = sc["base"]["per_class"][c], sc["rule"]["per_class"][c], sc["judge_auto"]["per_class"][c]
        md.append(f"| {c}（{zh(c)}） | {b:.2f} | {r_:.2f} | {j:.2f} | {j - b:+.2f} | {support.get(c, 0)} |")
    m = metrics["flip_matrix"]
    md += ["", "## 三、flip 矩阵（行=初筛，列=裁决版终判；对角线=维持）", "",
           "| 初筛＼终判 | " + " | ".join(LABELS) + " |", "|---|" + "---|" * len(LABELS)]
    for ia, a in enumerate(LABELS):
        md.append(f"| {a} | " + " | ".join(str(x) if x else "" for x in m[ia]) + " |")
    md += ["", "## 四、三安全指标（脏类 = 拱火/钓鱼/反串/水军；hotblood 是「过激但真诚」，不计入）", "",
           "| 口径 | 总翻转率 | 修对/破坏 | 正常→脏类 | 其中误翻 | 脏类→正常 | 其中修对 | 红标 |",
           "|---|---|---|---|---|---|---|---|"]
    for k, name in VARIANTS[1:]:
        x = saf[k]
        md.append(f"| {name} | {x['flip_rate']:.1%}（{x['n_flip']}） | {x['fixed']}/{x['broke']} | "
                  f"{x['normal_to_dirty']} | **{x['normal_to_dirty_wrong']}** | {x['dirty_to_normal']} | "
                  f"{x['dirty_to_normal_right']} | {x['red']} |")
    md += ["", "### 改判明细（裁决版 auto；红=证据缺席且改判入脏类，黄=其余改判；全部进人工抽验清单）", ""]
    for f in metrics["flip_detail"]:
        ok = "✅" if f["final"] == f["gold"] else "❌"
        by = "裁决" if f["by_judge"] else "规则"
        md.append(f"- {f['mark']} {ok} {f['id']}（{f['source']}/{f['misinfo']}，{by}）：{f['raw']} → **{f['final']}**"
                  f"（gold {f['gold']}）；{f['reason'] or '—'}；证据 {f['state']}")
    md += ["", "## 五、证据覆盖与升级率", "",
           f"- 证据状态分布：{cov['states']}；触发联网检索 {cov['searched']}/{len(snaps)}",
           f"- 证据证伪命中（按 gold 真伪维）：{cov['debunk_by_misinfo']}",
           f"- 第二意见与初筛一致 {cov['second_agree']}/{len(snaps)}（缺失 {cov['second_missing']}）；"
           f"auto 口径升级率 {cov['escalated_auto'] / len(snaps):.1%}（{cov['escalated_auto']} 条）；裁决失败 {cov['judge_failed']} 条",
           "", "## 六、校准表（auto 口径：决策桶的实际准确率 vs 融合置信口径）", "",
           "| 决策桶 | 条数 | 实际准确率 | 置信口径 |", "|---|---|---|---|"]
    for c in cal:
        acc = "—" if c["acc"] is None else f"{c['acc']:.1%}"
        md.append(f"| {c['bucket']} | {c['n']} | {acc} | {c['conf']} |")
    st = metrics.get("stability")
    if st:
        md += ["", "### 跨次运行稳定性（人工抽验优先清单）", "",
               f"- {st['runs']} 次独立运行 × {st['n_items']} 条：融合终判跨次不一致 **{st['fusion_unstable']} 条**"
               f"（{st['fusion_unstable_rate']:.1%}）；作为对照，初筛自身跨次不一致 {st['initial_unstable']} 条"
               f"（LLM 采样的固有边缘翻转，融合的不稳定大部分继承自这里）",
               "- 不一致样本（各次初筛 → 各次终判）：" + "；".join(
                   f"{x['id']}（{'/'.join(zh(a) for a in x['initial'])} → {'/'.join(zh(b) for b in sorted(set(x['labels'])))}）"
                   for x in st["items"])]
    if metrics.get("latency"):
        L = metrics["latency"]
        md += ["", "## 七、时延（单线程、线上默认口径 fast·auto）", "",
               f"- 初筛-only：p50 {L['init']['p50']}s / p95 {L['init']['p95']}s / 均值 {L['init']['mean']}s",
               f"- 融合：p50 {L['fuse']['p50']}s / p95 {L['fuse']['p95']}s / 均值 {L['fuse']['mean']}s"
               f"（未升级 {L['not_escalated']['n']} 条 p50 {L['not_escalated']['p50']}s）",
               f"- 分阶段均值：{L['stages_mean']}；升级 {L['escalated']}/{L['n']} 条"]
        if metrics.get("latency_runs") and len(metrics["latency_runs"]) > 1:
            md += ["- 各次运行（初筛 p50 → 融合 p50）：" + "；".join(
                f"{x['init']['p50']}s → {x['fuse']['p50']}s" for x in metrics["latency_runs"])]
    if metrics.get("deep"):
        d = metrics["deep"]
        md += ["", "## 八、deep 档（完整深查，转人工队列异步用）", "",
               f"- 样本 {d['n']} 条 REVIEW 层：初筛 acc {d['base_acc']:.1%} → deep 融合 acc {d['fusion_acc']:.1%}；"
               f"改判 {d['n_flip']} 条（修对 {d['fixed']} / 破坏 {d['broke']}）；深查失败 {d['n_failed']} 条",
               f"- 证据状态 {d['states']}；深查五类裁决 {d['verdicts']}；耗时 p50 {d['p50']}s / 均值 {d['mean']}s"]
    md += ["", "## 九、口径声明", "",
           "- 所有数字由 `eval_fusion.py` 生成；`--replay` 可用快照确定性复现规则版与全部指标（裁决版的 LLM 输出取自快照）。",
           "- 准确率是七分类原始口径（初筛 raw_label，未分流）；融合不改路由（tier / route 透传初筛），不碰自动放行通道。",
           "- 融合翻转样本只作训练侧难例参考，永不当 gold；analyst_note 仅供人工参考，不进任何自动决策。",
           "- 同配置隔日漂移约 ±6 点，表内对照全部取自同一次运行；历史参照 67.6%（exp_runs/metrics_latest.json）。",
           "- 合并口径（--suite）下同一批样本被多次运行：配对符号检验把各次运行当独立对处理，显著性偏乐观，仅作参考；"
           "以各次运行的方向是否一致为准。", ""]
    return "\n".join(md)


def metrics_json(meta: dict, snaps: list, decs: dict) -> dict:
    gold = [s["gold"] for s in snaps]
    pred = {k: [d["label"] for d in decs[k]] for k, _ in VARIANTS}
    saf = safety(snaps, decs)
    return {"created_at": meta["created_at"], "mode": meta["mode"], "tag": TAG, "data": meta["data"],
            "n": len(snaps), "n_index": meta["n_index"], "snapshot": meta["snapshot_name"],
            "snapshot_sha256": meta["snapshot_sha256"], "fusion_version": F.FUSION_VERSION, "model": meta["model"],
            "note": meta.get("note", ""),
            "scores": {k: scores(gold, pred[k]) for k, _ in VARIANTS},
            "paired_vs_base": {k: paired(gold, pred["base"], pred[k]) for k, _name in VARIANTS[1:]},
            "safety": {k: {x: y for x, y in v.items() if x != "flips"} for k, v in saf.items()},
            "flip_matrix": flip_matrix(decs["judge_auto"], snaps), "evidence": evidence_cov(snaps, decs),
            "calibration": calibration(snaps, decs), "latency": meta.get("latency"), "deep": meta.get("deep"),
            "flip_detail": saf["judge_auto"]["flips"]}


# ---------- deep 档对照 ----------

def deep_probe(snaps: list, rows: dict, n: int, workers: int) -> dict | None:
    review = [s for s in snaps if s["init"].get("tier") == "REVIEW"][:n]
    if not review:
        return None

    def one(s):
        t0 = time.time()
        try:
            r = F.fuse(rows[s["id"]]["text"], depth=F.DEPTH_DEEP, judge=F.JUDGE_AUTO)
            return {"id": s["id"], "gold": s["gold"], "raw": s["init"]["raw_label"], "ok": bool(r.get("ok")),
                    "final": r.get("final_label") or s["init"]["raw_label"], "state": r.get("evidence_state"),
                    "verdict": (r.get("deep_verdict") or {}).get("label"), "secs": (r.get("timings") or {}).get("total"),
                    "errors": r.get("errors") or {}}
        except Exception as e:  # noqa: BLE001
            return {"id": s["id"], "gold": s["gold"], "raw": s["init"]["raw_label"], "ok": False,
                    "final": s["init"]["raw_label"], "errors": str(e)[:120]}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        out = list(pool.map(one, review))
    secs = sorted(x["secs"] for x in out if x.get("secs"))
    n_ok = len(out)
    return {"n": n_ok, "n_failed": sum(1 for x in out if not x["ok"]),
            "base_acc": round(sum(x["raw"] == x["gold"] for x in out) / n_ok, 4),
            "fusion_acc": round(sum(x["final"] == x["gold"] for x in out) / n_ok, 4),
            "n_flip": sum(1 for x in out if x["final"] != x["raw"]),
            "fixed": sum(1 for x in out if x["final"] != x["raw"] and x["final"] == x["gold"]),
            "broke": sum(1 for x in out if x["final"] != x["raw"] and x["raw"] == x["gold"]),
            "states": dict(Counter(x.get("state") for x in out)),
            "verdicts": dict(Counter(x.get("verdict") for x in out)),
            "p50": round(secs[len(secs) // 2], 1) if secs else None,
            "mean": round(sum(secs) / len(secs), 1) if secs else None, "items": out}


# ---------- 主流程 ----------

def dev_folds(ds, tr) -> dict:
    """训练集 5 折：按 来源×动机 分层；近重复文本同组同折（防 few-shot 泄漏）。"""
    from sklearn.model_selection import StratifiedGroupKFold
    keys = [f"{ds[i].get('source')}|{ds[i]['motive']}" for i in tr]
    cnt = Counter(keys)
    key = [k if cnt[k] >= 5 else k.split("|")[0] + "|rare" for k in keys]
    groups = [re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", ds[i]["text"])[:24] for i in tr]
    fold_of = {}
    skf = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)
    for f, (_, va) in enumerate(skf.split(np.zeros(len(tr)), key, groups)):
        for j in va:
            fold_of[tr[j]] = f
    return fold_of


def _set_index(rows_all, pos, ds, idx):
    js = [pos[ds[i]["id"]] for i in idx if ds[i]["id"] in pos]
    sr.set_index({"ids": [rows_all["ids"][j] for j in js], "texts": [rows_all["texts"][j] for j in js],
                  "motives": [rows_all["motives"][j] for j in js], "mat": rows_all["mat"][js]})


MAX_ROUNDS, ROUND_WAIT = 6, 120   # 限流 / 短时用量窗口（实测 1308「已达…」会持续约 5 分钟）：整批失败就等一会儿再试


def _run_batch(items, snap: Path, workers: int, t0: float):
    """断点续跑 + 失败退避：失败或未完成（裁决/第二意见撞限流）的条目等 ROUND_WAIT 秒后重试，最多 MAX_ROUNDS 轮。
    2026-11-27 实测教训：不加退避时一阵 5 分钟的用量窗口会把整批样本白白记成失败。"""
    pending, done_n = list(items), 0
    for round_no in range(1, MAX_ROUNDS + 1):
        if not pending:
            return
        by_i, retry = {p[0]: p for p in pending}, []
        with ThreadPoolExecutor(max_workers=workers) as pool, open(snap, "a", encoding="utf-8") as f:
            for rec in pool.map(lambda p: eval_one(p[0], p[1]), pending):
                done_n += 1
                if rec.get("ok"):
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")   # 未完成的也先落盘：重试成功后新行覆盖
                    f.flush()
                else:
                    print(f"  [fail] {rec['id']}: {str(rec.get('err', ''))[:260]}", flush=True)
                if not rec.get("ok") or incomplete(rec):
                    retry.append(by_i[rec["i"]])
                if done_n % 20 == 0:
                    print(f"  …已处理 {done_n} ｜ 累计 {time.time() - t0:.0f}s", flush=True)
        if not retry:
            print(f"  …共 {done_n} 条全部完成 ｜ 累计 {time.time() - t0:.0f}s", flush=True)
            return
        pending = retry
        if round_no == MAX_ROUNDS:
            print(f"  仍有 {len(retry)} 条未完成，放弃（重跑同一命令可续）", flush=True)
            return
        print(f"  第 {round_no} 轮 {len(retry)} 条失败/未完成（多为限流或短时用量窗口），等 {ROUND_WAIT}s 后重试", flush=True)
        time.sleep(ROUND_WAIT)


def summarize(metrics) -> None:
    base = metrics["scores"]["base"]
    for k, name in VARIANTS:
        s = metrics["scores"][k]
        print(f"[{k:12s}] {name:26s} acc {s['acc']:.1%} ({s['n_ok']}/{metrics['n']})  macro {s['macro_f1']:.3f}"
              + ("" if k == "base" else f"  Δ {s['n_ok'] - base['n_ok']:+d} 条"))
    cov = metrics["evidence"]
    print(f"[证据] 状态 {cov['states']} ｜ auto 升级 {cov['escalated_auto']}/{metrics['n']} ｜ 裁决失败 {cov['judge_failed']}")
    if metrics.get("latency"):
        L = metrics["latency"]
        print(f"[时延] 初筛 p50 {L['init']['p50']}s ｜ 融合 p50 {L['fuse']['p50']}s / p95 {L['fuse']['p95']}s "
              f"｜ 未升级 {L['not_escalated']['n']} 条 p50 {L['not_escalated']['p50']}s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", action="store_true", help="设计期协议：训练集 5 折 OOF（测试集不参与）")
    ap.add_argument("--replay", nargs="?", const="", default=None, help="只用快照回放，不联网不调模型")
    ap.add_argument("--snapshot", default="", help="指定快照文件名（默认按模式与时间新建）")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--deep", type=int, default=0, help="对 N 条 REVIEW 层样本追加 deep 档对照（仅 test 实跑）")
    ap.add_argument("--latency", type=int, default=30, help="单线程时延探测条数（0 跳过）")
    ap.add_argument("--suite", default="",
                    help="汇总多次独立运行：快照名前缀（如 test_run，匹配 test_run*.jsonl），只回放不实跑；"
                         "报告逐次列出再给合并口径——同配置隔日漂移 ±6 点，不拿单次运行的运气当战果")
    ap.add_argument("--note", default="", help="报告备注")
    ap.add_argument("--limit", type=int, default=0,
                    help="评测脚本自检：只跑前 N 条待测样本（索引 / 折分仍按全量算，产物带 _selfcheck 后缀；0 = 全量）")
    args = ap.parse_args()

    ds, tr, te = split_dataset(str(CORPUS / "dataset_v1.jsonl"))
    mode = "dev" if args.dev else "test"
    SNAP_DIR.mkdir(parents=True, exist_ok=True)

    if args.suite:                                    # ---- 汇总多次独立运行：只回放 ----
        files = sorted(p for p in SNAP_DIR.glob(f"{args.suite}*.jsonl"))
        if not files:
            sys.exit(f"[suite] {SNAP_DIR} 下没有 {args.suite}*.jsonl 快照")
        runs, snaps, per_run = [], [], []
        for f in files:
            one = load_snaps(f)
            if not one:
                continue
            d = {k: [replay(s)[k] for s in one] for k, _name in VARIANTS}
            m = metrics_json({"mode": mode, "created_at": "", "data": "", "n_index": len(tr), "snapshot_name": f.name,
                              "snapshot_sha256": sha256_file(f), "model": F.MODEL_NAME, "note": ""}, one, d)
            runs.append({"snapshot": f.name, "sha256": m["snapshot_sha256"], "n": m["n"],
                         "acc": {k: v["acc"] for k, v in m["scores"].items()},
                         "paired": m["paired_vs_base"], "escalated": m["evidence"]["escalated_auto"]})
            snaps += one
            per_run.append((one, d))
        decs = {k: [replay(s)[k] for s in snaps] for k, _name in VARIANTS}
        stability = cross_run_stability(per_run) if len(per_run) > 1 else None
        what = "训练集 5 折 OOF" if args.dev else "108 条留出集"
        meta = {"mode": mode, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "data": f"{what} × {len(runs)} 次独立运行（合并 {len(snaps)} 条次）",
                "title": f"{what} · {len(runs)} 次独立运行", "n_index": (len(tr) - len(tr) // 5) if args.dev else len(tr),
                "snapshot_name": f"{args.suite}*（{len(runs)} 个快照）",
                "snapshot_sha256": " / ".join(r["sha256"][:16] for r in runs), "model": F.MODEL_NAME,
                "note": args.note, "runs": runs}
        metrics = metrics_json(meta, snaps, decs)
        lats = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(SNAP_DIR.glob(f"{args.suite}*.latency.json"))]
        if lats:
            metrics["latency"], metrics["latency_runs"] = avg_latency(lats), lats
        deeps = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(SNAP_DIR.glob(f"{args.suite}*.deep.json"))]
        if deeps:
            metrics["deep"] = deeps[0]
        metrics["stability"] = stability
        summarize(metrics)
        for r in runs:
            print(f"[run] {r['snapshot']}: " + "  ".join(f"{k} {v:.1%}" for k, v in r["acc"].items()))
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(build_report(meta, snaps, decs, metrics), encoding="utf-8")
        (RUNS_DIR / "fusion_latest.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[报告] → {REPORT}")
        return

    if args.replay is not None:                     # ---- 回放：不联网、不调模型、不建索引 ----
        if args.replay:
            snap = SNAP_DIR / args.replay
        else:
            found = sorted(SNAP_DIR.glob(f"{mode}_*.jsonl"))
            if not found:
                sys.exit(f"[replay] {SNAP_DIR} 下没有 {mode}_*.jsonl 快照，先实跑一次")
            snap = found[-1]
        snaps = load_snaps(snap)
        print(f"[replay] {snap.name}：{len(snaps)} 条")
    else:                                           # ---- 实跑 ----
        rows_all = sr.load_index()                  # v1 证据池（与部署策略 dataset=v1 一致）
        pos = {rid: i for i, rid in enumerate(rows_all["ids"])}
        snap = SNAP_DIR / (args.snapshot or f"{mode}_{time.strftime('%Y%m%d-%H%M')}.jsonl")
        fold_of = dev_folds(ds, tr) if args.dev else {}
        idx = tr if args.dev else te
        done = {s["i"] for s in load_snaps(snap) if not incomplete(s)} if snap.exists() else set()
        items = [(i, ds[i]) for i in idx if i not in done]
        if args.limit:
            items = items[:args.limit]
        print(f"[{mode}] 样本 {len(idx)} 条 ｜ 已完成 {len(done)} ｜ 待跑 {len(items)} ｜ 并发 {args.workers} ｜ 快照 {snap.name}")
        t0 = time.time()
        if args.dev:
            for f in range(5):
                _set_index(rows_all, pos, ds, [i for i in tr if fold_of[i] != f])
                _run_batch([x for x in items if fold_of[x[0]] == f], snap, args.workers, t0)
        else:
            _set_index(rows_all, pos, ds, tr)
            _run_batch(items, snap, args.workers, t0)
        snaps = load_snaps(snap)
        for s in snaps:                              # 回放校验：规则版必须与实跑逐条一致
            assert replay(s)["rule"]["label"] == s["rule_label"], f"规则回放不一致：{s['id']}"
        print(f"[回放校验] 规则版 {len(snaps)} 条与实跑逐条一致")
        if not args.dev:
            _set_index(rows_all, pos, ds, tr)        # 时延 / deep 探测沿用 train-only 索引

    decs = {k: [replay(s)[k] for s in snaps] for k, _name in VARIANTS}
    if not snaps:                                      # 一条都没跑成：如实报错，不产出空报告
        sys.exit("[eval] 没有任何成功的记录（检查 LLM 配额 / 网络），不生成报告")
    live = args.replay is None
    meta = {"mode": mode, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "data": "训练集 5 折 OOF（设计期协议，测试集不参与）" if args.dev else "108 条留出集（v1 块，seed=42 切分一行不改）",
            "title": ("dev 设计期对照" if args.dev else "108 条留出集同日对照") + ("（自检子集）" if args.limit else ""),
            "n_index": (len(tr) - len(tr) // 5) if args.dev else len(tr), "snapshot_name": snap.name,
            "snapshot_sha256": sha256_file(snap), "model": F.MODEL_NAME, "note": args.note}
    if live and not args.dev and not args.limit:
        if args.latency:
            meta["latency"] = latency_probe([ds[i] for i in te], args.latency)
        if args.deep:
            meta["deep"] = deep_probe(snaps, {ds[i]["id"]: ds[i] for i in te}, args.deep, max(1, min(3, args.workers)))
    metrics = metrics_json(meta, snaps, decs)
    summarize(metrics)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    for side in ("latency", "deep"):                 # 旁挂落盘：--suite 汇总时读取
        if metrics.get(side):
            (SNAP_DIR / f"{snap.stem}.{side}.json").write_text(
                json.dumps(metrics[side], ensure_ascii=False, indent=1), encoding="utf-8")
    report = build_report(meta, snaps, decs, metrics)
    sc = "_selfcheck" if args.limit else ""           # 自检产物不覆盖正式报告
    if args.dev:
        (RUNS_DIR / f"fusion_dev_report{sc}.md").write_text(report, encoding="utf-8")
        out = RUNS_DIR / f"fusion_dev{sc}.json"
    else:
        (REPORT.parent / f"融合判定报告{sc}.md").write_text(report, encoding="utf-8")
        out = RUNS_DIR / f"fusion_latest{sc}.json"
    out.write_text(json.dumps(metrics, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[报告] → {out} ｜ 快照 {snap.name} sha256 {meta['snapshot_sha256'][:16]}…")


if __name__ == "__main__":
    main()
