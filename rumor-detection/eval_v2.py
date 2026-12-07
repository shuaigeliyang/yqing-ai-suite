# -*- coding: utf-8 -*-
"""P-B / P-C · v2 评测矩阵（用实验说话，别拍脑袋）。

与 eval_rag.py（v1 口径，保留不动）同属一个体系，区别：
  1. 数据源 dataset_v2，切分走 src/split.py（seed=42 / 0.2 / 分层，一行不改）；
  2. 一条命令跑一组实验，每个实验独立落盘、断点续跑（429/超时 → pending 下次接着跑）；
  3. 置信分流 / 路由分层 / 上线门槛用「离线模拟」：LLM 调用存原始标签+置信+kNN 票，
     分层阈值怎么调都不再花一次模型调用（纯函数 simulate，与线上 apply_tier 同一份代码）；
  4. 每轮追加 corpus/P3训练报告.md，行首标注「dataset_v2 · train-only · 暂定版（抽验前）」。

用法：
  python eval_v2.py --list                               # 有哪些实验
  python eval_v2.py --runs knn_k5,knn_k10,knn_k15,knn_k20 # kNN 消融（零 LLM 成本，秒出）
  python eval_v2.py --runs icl_k5,icl_k10,icl_k15,icl_k20 --workers 4
  python eval_v2.py --runs icl_k10_bm25,icl_k10_bm25_rerank,zeroshot --workers 4
  python eval_v2.py --runs icl_k10_explicit --k 10 --explicit   # 自定义实验：按 flag 组装
  python eval_v2.py --runs icl_k10 --summarize           # 只重算汇总（不调模型）
  python eval_v2.py --latency-probe 30 --k 10 --explicit  # 最终配置单线程时延 p50/p95
  python eval_v2.py --deploy icl_k10_explicit --write-policy  # 固化部署策略 + 门槛 + 错误模式报告
"""
import argparse
import io
import json
import os
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)

from sklearn.metrics import classification_report, f1_score  # noqa: E402

import src.screen_rag as sr  # noqa: E402
from src.llm import MODEL_NAME, chat_json  # noqa: E402
from src.screen import MOTIVE_ZH  # noqa: E402
from src.split import split_dataset  # noqa: E402

CORPUS = ROOT / "corpus"
RUNS_DIR = CORPUS / "exp_runs"
REPORT = CORPUS / "P3训练报告.md"
TAG = "dataset_v2 · train-only · 暂定版（抽验前）"
ITEM_TIMEOUT = 75    # 预留：若将来恢复「每条硬性截止」用（当前由 SDK 60s 读超时兜底）
LABELS = ("normal", "hotblood", "instigator", "baiter", "falseflag", "shill", "unclear")
HIGH_CLASSES = ("baiter", "shill", "falseflag")   # 平台侧映射为 HIGH 工单的动机
_N_INDEX = None   # 本次评测实际装入索引的条数（main 里赋值；索引剔除实验时不等于 len(rows)-len(te)）


def run_defs() -> dict:
    defs = {}
    for k in (5, 10, 15, 20):
        defs[f"knn_k{k}"] = dict(name=f"knn_k{k}", kind="knn", k=k)
    for k in (5, 10, 15, 20):
        defs[f"icl_k{k}"] = dict(name=f"icl_k{k}", kind="icl", k=k, explicit=False)
    defs["icl_k10_bm25"] = dict(name="icl_k10_bm25", kind="icl", k=10, explicit=False, bm25=True)
    defs["icl_k10_bm25_rerank"] = dict(name="icl_k10_bm25_rerank", kind="icl", k=10, explicit=False,
                                       bm25=True, rerank=True)
    defs["zeroshot"] = dict(name="zeroshot", kind="zeroshot")
    return defs


def describe(run: dict) -> str:
    eng = sr.embed_model_name()
    if run["kind"] == "knn":
        return f"{eng} 纯余弦 top-{run['k']} 近邻相似度加权投票（零 LLM 成本）"
    if run["kind"] == "zeroshot":
        return f"{MODEL_NAME} 零样本（只给七类名，不检索）"
    parts = [f"{eng} 纯余弦 top-{run['k']} 近邻拼 few-shot → {MODEL_NAME}"]
    if run.get("bm25"):
        parts.append("+BM25 双路召回")
    if run.get("rerank"):
        parts.append("+bge-reranker 精排")
    parts.append("显式 prompt（七类定义+三对边界）" if run.get("explicit") else "v1 原 prompt")
    return " ".join(parts)


# ---------- 单条评测 ----------

def eval_one(run: dict, i: int, row: dict) -> dict:
    """单条评测（直接在调用线程里跑；线程本地 SDK 客户端 + 60s 读超时兜底）。
    2026-11-25 两次实测教训：① 多线程共用一个 SDK 客户端 → 并发请求「黑洞化」；② 为做硬性截止而每条起一个工作线程，
    每个线程又各自新建客户端 → 跑到 ~400 条后资源耗尽成批失败。结论：客户端按线程本地、不多开线程，靠 SDK 超时兜底。"""
    rec = {"i": i, "id": row["id"], "gold": row["motive"]}
    t0 = time.time()
    try:
        r = _call(run, row)
        rec.update({"raw": r.get("label"), "conf": r.get("confidence"), "knn": r.get("knn_label"),
                    "agree": r.get("agree"), "ok": bool(r.get("ok")),
                    "reason": (r.get("reason") or "")[:60]})
    except Exception as e:   # noqa: BLE001
        rec.update({"raw": None, "conf": None, "ok": False, "err": str(e)[:120]})
        print(f"    [fail] i={i} id={row['id']}: {str(e)[:80]}", flush=True)
    rec["lat"] = round(time.time() - t0, 2)
    return rec


def _call(run: dict, row: dict) -> dict:
    t0 = time.time()
    if run["kind"] == "knn":
        return sr.rag_screen(row["text"], k=run["k"], use_llm=False)
    if run["kind"] == "zeroshot":
        defs = "\n".join(f"- {k_}：{v}" for k_, v in MOTIVE_ZH.items())
        v = chat_json(sr.SYSTEM_BASE,
                      f"七分类定义：\n{defs}\n\n判定这条评论的动机，输出 {{\"label\":\"...\"}}：\n{row['text']}")
        return {"ok": True, "label": v.get("label"), "confidence": v.get("confidence", 0.5)}
    # agree_guard 关掉：存「原始置信」，分流阈值交给离线模拟（同一份 apply_tier）
    return sr.rag_screen(row["text"], k=run["k"], use_bm25=run.get("bm25", False),
                         use_rerank=run.get("rerank", False),
                         policy={"explicit_prompt": run.get("explicit", False), "agree_guard": False})


def load_done(path: Path) -> dict:
    done = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if r.get("ok"):
                    done[r["i"]] = r
    return done


def run_experiment(run: dict, rows: list, te: list, workers: int) -> list:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    path = RUNS_DIR / f"{run['name']}.jsonl"
    done = load_done(path)
    todo = [(i, rows[te[i]]) for i in range(len(te)) if i not in done]
    print(f"[{run['name']}] 测试 {len(te)} 条 ｜ 已完成 {len(done)} ｜ 待跑 {len(todo)} ｜ 并发 {workers}")
    t0 = time.time()
    if todo:
        with ThreadPoolExecutor(max_workers=workers) as pool, open(path, "a", encoding="utf-8") as f:
            for n, rec in enumerate(pool.map(lambda p: eval_one(run, p[0], p[1]), todo), 1):
                if rec.get("ok"):
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    f.flush()
                    done[rec["i"]] = rec          # 刷新 done：否则补试循环会把刚跑完的全部重跑一遍（2026-11-25 踩坑）
                if n % 50 == 0 or n == len(todo):
                    print(f"  …{n}/{len(todo)} ｜ 累计 {time.time() - t0:.0f}s", flush=True)
    recs = []
    retry = []
    for i in range(len(te)):
        if i in done:
            recs.append(done[i])
        else:
            rec = eval_one(run, i, rows[te[i]])   # 失败项当场补试一次（带硬性截止）
            print(f"  [retry] i={i} id={rows[te[i]]['id']} ok={rec.get('ok')} err={rec.get('err', '')}", flush=True)
            recs.append(rec)
            retry.append(rec)
    if retry:
        with open(path, "a", encoding="utf-8") as f:
            for rec in retry:
                if rec.get("ok"):
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return recs


# ---------- 指标 ----------

def simulate(recs: list, pol: dict, gate: set) -> list:
    """置信分流 + 路由分层的离线模拟（与线上 rag_screen 同一份 apply_tier）。"""
    out = []
    for r in recs:
        raw = r.get("raw") or "unclear"
        conf = float(r.get("conf") or 0.0)
        agree = r.get("agree")
        agree = True if agree is None else bool(agree)
        if not agree and pol["agree_guard"]:
            conf = round(conf * float(pol["disagree_conf_factor"]), 3)
        tier, final = sr.apply_tier(raw, conf, agree, pol, raw in gate)
        out.append({**r, "raw": raw, "conf_eff": conf, "tier": tier, "final": final})
    return out


def scores(gold: list, pred: list) -> dict:
    acc = sum(g == p for g, p in zip(gold, pred)) / len(gold)
    present = [c for c in LABELS if c in set(gold) | set(pred)]   # 缺席类不计入 macro（避免 0 充数）
    macro = f1_score(gold, pred, average="macro", zero_division=0, labels=present)
    rep = classification_report(gold, pred, output_dict=True, zero_division=0, labels=present)
    zero = {"precision": 0.0, "recall": 0.0, "f1-score": 0.0, "support": 0}
    per = {c: {"precision": round(rep.get(c, zero)["precision"], 3),
               "recall": round(rep.get(c, zero)["recall"], 3),
               "f1": round(rep.get(c, zero)["f1-score"], 3),
               "support": int(rep.get(c, zero)["support"])} for c in LABELS}
    conf_pairs = Counter((g, p) for g, p in zip(gold, pred) if g != p).most_common(6)
    return {"acc": round(acc, 4), "macro_f1": round(macro, 4), "per_class": per,
            "confusion_pairs": [{"gold": g, "pred": p, "n": n} for (g, p), n in conf_pairs]}


def tier_stats(sim: list) -> dict:
    n = len(sim) or 1
    by_tier = Counter(r["tier"] for r in sim)
    agree_sub = [r for r in sim if r.get("agree") is not False]
    direct = [r for r in sim if r["tier"] == "RISK_DIRECT"]
    fast = [r for r in sim if r["tier"] == "NORMAL_FAST"]
    high_gold = [r for r in sim if r["gold"] in HIGH_CLASSES]
    return {
        "tier_dist": dict(by_tier),
        "review_rate": round(by_tier.get("REVIEW", 0) / n, 4),
        "downgraded": sum(1 for r in sim if r["raw"] != r["final"]),
        "acc_agree_subset": round(sum(r["raw"] == r["gold"] for r in agree_sub) / len(agree_sub), 4) if agree_sub else None,
        "n_agree_subset": len(agree_sub),
        "acc_disagree_subset": round(sum(r["raw"] == r["gold"] for r in sim if r.get("agree") is False)
                                     / max(1, sum(1 for r in sim if r.get("agree") is False)), 4),
        "n_disagree_subset": sum(1 for r in sim if r.get("agree") is False),
        "risk_direct_precision": round(sum(r["final"] == r["gold"] for r in direct) / len(direct), 4) if direct else None,
        "normal_fast_precision": round(sum(r["gold"] == "normal" for r in fast) / len(fast), 4) if fast else None,
        "high_recall_direct": round(sum(r["tier"] == "RISK_DIRECT" and r["final"] == r["gold"] for r in high_gold)
                                    / len(high_gold), 4) if high_gold else None,
        "high_missed_to_fast": round(sum(r["tier"] == "NORMAL_FAST" for r in high_gold) / len(high_gold), 4) if high_gold else None,
    }


def fmt_table(per: dict) -> str:
    lines = ["| 类别 | P | R | F1 | 支持 |", "|---|---|---|---|---|"]
    for c in LABELS:
        m = per[c]
        lines.append(f"| {c}（{MOTIVE_ZH.get(c, c)}） | {m['precision']:.2f} | {m['recall']:.2f} | "
                     f"{m['f1']:.2f} | {m['support']} |")
    return "\n".join(lines)


def summarize(run: dict, recs: list, rows: list, te: list, workers: int, append: bool = True) -> dict:
    gold = [r["gold"] for r in recs]
    raw_pred = [r.get("raw") or "unclear" for r in recs]
    sc = scores(gold, raw_pred)
    pol = sr.load_policy()
    gate = sr.gated_classes(pol)
    sim = simulate(recs, pol, gate)
    sc_final = scores(gold, [r["final"] for r in sim])
    ts = tier_stats(sim)
    lat = sorted(r["lat"] for r in recs)
    n_failed = sum(1 for r in recs if not r.get("ok"))
    p50 = lat[len(lat) // 2] if lat else 0
    p95 = lat[int(len(lat) * 0.95) - 1] if lat else 0
    # 错例原文（从数据集取，评测记录只存 id）
    text_of = {rows[te[i]]["id"]: rows[te[i]]["text"] for i in range(len(te))}
    errs = []
    for pair in sc["confusion_pairs"][:3]:
        ex = [r for r in recs if r["gold"] == pair["gold"] and (r.get("raw") or "unclear") == pair["pred"]][:3]
        for r in ex:
            errs.append({"pair": f"{pair['gold']}→{pair['pred']}", "id": r["id"], "conf": r.get("conf"),
                         "knn": r.get("knn"), "text": text_of.get(r["id"], "")[:70]})
    out = {"run": run, "desc": describe(run), "tag": TAG, "n_test": len(recs), "n_train_index": _N_INDEX if _N_INDEX is not None else len(rows) - len(te),
           "workers": workers, "raw": sc, "final": sc_final, "tier": ts, "gated_classes": sorted(gate),
           "policy": pol, "latency": {"p50": p50, "p95": p95, "mean": round(sum(lat) / len(lat), 3) if lat else 0},
           "errors": errs, "model": MODEL_NAME, "embed": sr.embed_model_name(), "n_failed": n_failed,
           "created_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    (RUNS_DIR / f"{run['name']}.summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    if append:
        md = [f"\n## 初筛 v3 · {run['name']}（{out['created_at']}）｜ {TAG}\n",
              f"- 方案：{out['desc']}",
              f"- 测试集 {len(recs)} 条（train-only 索引 {out['n_train_index']} 条，测试集不进索引；超时/失败 {n_failed} 条按错判计）："
              f"**原始 acc {sc['acc']:.1%}，macro-F1 {sc['macro_f1']:.3f}**；"
              f"分流后 acc {sc_final['acc']:.1%}，macro-F1 {sc_final['macro_f1']:.3f}",
              f"- 时延（并发 {workers}）：p50 {p50:.2f}s / p95 {p95:.2f}s / 均值 {out['latency']['mean']:.2f}s",
              f"- 置信分流（离线模拟；kNN 与 LLM 不一致置信 ×{pol['disagree_conf_factor']}；"
              f"normal≥{pol['normal_min_conf']} / risk≥{pol['risk_min_conf']}；门槛命中 {sorted(gate) or '无'}）："
              f"tier {ts['tier_dist']}，REVIEW 占 {ts['review_rate']:.1%}，降级 unclear {ts['downgraded']} 条",
              f"- 一致子集 acc {ts['acc_agree_subset']:.1%}（n={ts['n_agree_subset']}） vs "
              f"不一致子集 {ts['acc_disagree_subset']:.1%}（n={ts['n_disagree_subset']}）；"
              f"NORMAL_FAST 查准 {ts['normal_fast_precision']}，RISK_DIRECT 查准 {ts['risk_direct_precision']}，"
              f"HIGH 类直出召回 {ts['high_recall_direct']}，HIGH 类误入 FAST {ts['high_missed_to_fast']}",
              "", "原始标签逐类：", "", fmt_table(sc["per_class"]), "",
              "Top 混淆对：" + "；".join(f"{p['gold']}→{p['pred']} ×{p['n']}" for p in sc["confusion_pairs"]),
              ""]
        if errs:
            md.append("典型错例：")
            md += [f"- [{e['pair']}] {e['id']}（conf {e['conf']} / kNN {e['knn']}）：{e['text']}" for e in errs]
            md.append("")
        with open(REPORT, "a", encoding="utf-8") as f:
            f.write("\n".join(md) + "\n")
    print(f"[{run['name']}] 原始 acc {sc['acc']:.1%} macro-F1 {sc['macro_f1']:.3f} ｜ 分流后 acc "
          f"{sc_final['acc']:.1%} macro-F1 {sc_final['macro_f1']:.3f} ｜ REVIEW {ts['review_rate']:.1%} ｜ "
          f"一致子集 {ts['acc_agree_subset']} ｜ 失败 {n_failed} ｜ p50 {p50:.2f}s")
    return out


# ---------- 阈值扫描 → 部署策略 ----------

def sweep(recs: list, gate: set) -> list:
    """对最终实验扫 normal/risk 阈值：在查准达标前提下取自动化率最高的档位。"""
    pol = sr.load_policy()
    grid = [0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80]
    out = []
    for nm in grid:
        for rk in grid:
            p = {**pol, "normal_min_conf": nm, "risk_min_conf": rk}
            sim = simulate(recs, p, gate)
            ts = tier_stats(sim)
            auto = 1 - ts["review_rate"]
            out.append({"normal": nm, "risk": rk, "auto_rate": round(auto, 4), **{k: ts[k] for k in (
                "normal_fast_precision", "risk_direct_precision", "high_recall_direct",
                "high_missed_to_fast", "downgraded", "review_rate")}})
    return out


def choose_thresholds(sw: list, normal_target=0.85, risk_target=0.70, leak_target=0.03) -> dict:
    """查准达标（放行 ≥0.85 / 风险直出 ≥0.70）且「HIGH 类误入 FAST」≤3% 的档位里，取自动化率最高的；
    没有零泄漏档就退而求其次只看查准。"""
    ok = [r for r in sw if (r["normal_fast_precision"] or 0) >= normal_target
          and (r["risk_direct_precision"] or 0) >= risk_target]
    safe = [r for r in ok if (r["high_missed_to_fast"] or 0) <= leak_target]
    pool = safe or ok
    if pool:
        best = max(pool, key=lambda r: (r["auto_rate"], -r["normal"], -r["risk"]))
        best["meets_targets"] = True
        best["leak_safe"] = bool(safe)
        return best
    best = max(sw, key=lambda r: ((r["normal_fast_precision"] or 0) + (r["risk_direct_precision"] or 0), -r["review_rate"]))
    best["meets_targets"] = False
    best["leak_safe"] = False
    return best


def deploy(run_name: str, write_policy: bool) -> None:
    path = RUNS_DIR / f"{run_name}.jsonl"
    recs = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    summary = json.loads((RUNS_DIR / f"{run_name}.summary.json").read_text(encoding="utf-8"))
    per = summary["raw"]["per_class"]
    pol = sr.load_policy()
    gate = {c for c, m in per.items() if m["f1"] < pol["gate"]["min_f1"] and m["support"] >= pol["gate"]["min_support"]}
    sw = sweep(recs, gate)
    pick = choose_thresholds(sw)
    run = summary["run"]
    metrics = {"run": run_name, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "tag": TAG,
               "per_class": per, "n_test": summary["n_test"], "acc": summary["raw"]["acc"],
               "macro_f1": summary["raw"]["macro_f1"], "threshold_pick": pick,
               "sweep": sw}
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    (RUNS_DIR / "metrics_latest.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=1), encoding="utf-8")
    # 部署策略：k 与 prompt 取自最终实验；阈值取扫描结果；门槛规则沿用
    new_pol = {"policy_version": f"v3.0-{time.strftime('%Y%m%d')}-provisional",
               "dataset": sr.dataset_tag(sr.dataset_path()),   # 部署哪个数据基座由部署实验决定（回滚：改回 v1 或 RAG_DATASET=v1）
               "k": int(run.get("k") or pol["k"]),
               "explicit_prompt": bool(run.get("explicit", pol["explicit_prompt"])),
               "use_bm25": bool(run.get("bm25", False)), "use_rerank": bool(run.get("rerank", False)),
               "normal_min_conf": pick["normal"], "risk_min_conf": pick["risk"]}
    if write_policy:
        saved = sr.save_policy(new_pol)
        print(f"[部署] 策略已写入 {sr.POLICY_FILE}：k={saved['k']} explicit={saved['explicit_prompt']} "
              f"normal≥{saved['normal_min_conf']} risk≥{saved['risk_min_conf']} 门槛命中 {sorted(gate)}")
    else:
        print(f"[部署·预演] 将写入：{json.dumps(new_pol, ensure_ascii=False)}（加 --write-policy 落盘）")
    # 错误模式报告
    gold = [r["gold"] for r in recs]
    raw = [r.get("raw") or "unclear" for r in recs]
    sc = scores(gold, raw)
    md = [f"# 错误模式报告 · {run_name}（{metrics['created_at']}）｜ {TAG}", "",
          f"- 测试集 {len(recs)} 条 · 原始 acc {sc['acc']:.1%} · macro-F1 {sc['macro_f1']:.3f}",
          f"- 门槛命中（F1<{pol['gate']['min_f1']} 且 support≥{pol['gate']['min_support']}）：{sorted(gate) or '无'}",
          f"- 阈值选定：normal≥{pick['normal']} / risk≥{pick['risk']}（"
          f"{'查准达标' if pick['meets_targets'] else '查准未达标，取最高查准档'}；"
          f"NORMAL_FAST 查准 {pick['normal_fast_precision']}，RISK_DIRECT 查准 {pick['risk_direct_precision']}，"
          f"自动化率 {pick['auto_rate']:.1%}）", "", "## 逐类成绩单", "", fmt_table(sc["per_class"]), "",
          "## Top 混淆对与成因假设", ""]
    for p in sc["confusion_pairs"]:
        ex = [r for r in recs if r["gold"] == p["gold"] and (r.get("raw") or "unclear") == p["pred"]][:3]
        md.append(f"### {p['gold']} → {p['pred']}（{p['n']} 条）")
        for r in ex:
            md.append(f"- {r['id']}（conf {r.get('conf')} / kNN {r.get('knn')}）")
        md.append("")
    md += ["成因假设（按实际混淆对生成）：", ""]
    hyp = {
        ("hotblood", "instigator"): "情绪强度与挑动意图的边界：模型把「骂得凶」当成了「挑动人群互斗」；"
                                       "显式 prompt 的边界条款压住了一部分，但针对事件的激烈表态仍会被过判。",
        ("instigator", "hotblood"): "拱火的隐含性：不点名、不喊口号的挑动在字面上就是激烈表态，单条文本证据不足；"
                                       "需要上下文（回复对象、所属话题）才能区分。",
        ("instigator", "normal"): "「我们 vs 他们」框架藏得深时，判官只看到陈述句；近邻里 normal 占多数会把票带走。",
        ("normal", "instigator"): "涉及地域/群体话题的正常陈述被「话题相似」连坐——近邻里同话题的 instigator 多。",
        ("unclear", "normal"): "信息量少的样本（纯转发、无观点）被强行读出了立场；unclear 作为残差类本就最难判。",
        ("normal", "unclear"): "口语化、反讽、指代不明的正常发言被当成「看不出动机」。",
        ("unclear", "shill"): "扩编块里大量「转发号召型」微博被五席判为 shill，近邻把它们推给了含糊的短文本。",
    }
    for p in sc["confusion_pairs"][:6]:
        text = hyp.get((p["gold"], p["pred"]))
        if text is None and (p["pred"], p["gold"]) in hyp:
            text = "（反向）" + hyp[(p["pred"], p["gold"])]
        md.append(f"- **{p['gold']} → {p['pred']}（{p['n']} 条）**：{text or '暂无专项假设，见错例。'}")
    if sr.dataset_tag(sr.dataset_path()) != "v1":
        md += ["- **标注口径漂移（本轮最重要的发现）**：扩编块（五席口径）与 v1 块（P1/P2 口径）对同类文本的判定习惯不同；"
               "扩编样本占证据池 81% 时，few-shot 把判官带到扩编口径上——实测 v2 证据池在旧 108 条子集上只有 48~51%，"
               "而 v1 证据池有 68%。因此证据池暂不切 v2，待人工抽验 + 口径对齐后再切。"]
    md.append("")
    (RUNS_DIR / "错误模式报告.md").write_text("\n".join(md), encoding="utf-8")
    print(f"[报告] → {RUNS_DIR / '错误模式报告.md'}")


def latency_probe(n: int, k: int, explicit: bool, rows: list, te: list) -> None:
    """单线程时延探测（并发会把时延算高，预算口径按单线程）。"""
    pol = sr.load_policy()
    lat, ok = [], 0
    step = max(1, len(te) // n)
    for i in te[::step][:n]:
        t0 = time.time()
        r = sr.rag_screen(rows[i]["text"], k=k, policy={"explicit_prompt": explicit})
        lat.append(time.time() - t0)
        ok += bool(r.get("ok"))
    lat.sort()
    p50 = lat[len(lat) // 2]
    p95 = lat[max(0, int(len(lat) * 0.95) - 1)]
    verdict = "达标 ✅" if p50 <= 2.5 else "超预算 ⚠️"
    print(f"[时延] 单线程 {len(lat)} 条（k={k} explicit={explicit} 思考关闭）：p50 {p50:.2f}s / p95 {p95:.2f}s "
          f"/ 均值 {sum(lat) / len(lat):.2f}s / 成功 {ok}/{len(lat)} → 预算 p50≤2.5s {verdict}")
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    (RUNS_DIR / "latency_latest.json").write_text(json.dumps({
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "tag": TAG, "n": len(lat), "k": k, "explicit": explicit,
        "p50": round(p50, 2), "p95": round(p95, 2), "mean": round(sum(lat) / len(lat), 2), "ok": ok,
        "budget_p50": 2.5, "meets_budget": p50 <= 2.5, "model": MODEL_NAME, "embed": sr.embed_model_name()},
        ensure_ascii=False, indent=1), encoding="utf-8")
    with open(REPORT, "a", encoding="utf-8") as f:
        f.write(f"\n## 初筛 v3 · 时延预算（{time.strftime('%Y-%m-%d %H:%M:%S')}）｜ {TAG}\n\n"
                f"- 关思考口径 · 单线程 · k={k} · 显式 prompt={explicit} · {len(lat)} 条："
                f"**p50 {p50:.2f}s / p95 {p95:.2f}s / 均值 {sum(lat) / len(lat):.2f}s**"
                f"（成功 {ok}/{len(lat)}）→ 预算 p50 ≤2.5s：{verdict}\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default="", help="逗号分隔的实验名")
    ap.add_argument("--k", type=int, default=None, help="自定义实验的 k")
    ap.add_argument("--explicit", action="store_true", help="自定义实验启用显式 prompt")
    ap.add_argument("--bm25", action="store_true")
    ap.add_argument("--rerank", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--summarize", action="store_true", help="不调模型，只用已落盘记录重算汇总")
    ap.add_argument("--latency-probe", type=int, default=0)
    ap.add_argument("--deploy", default="")
    ap.add_argument("--write-policy", action="store_true")
    ap.add_argument("--dataset", default="", help="覆盖数据集路径（默认 corpus/dataset_v2.jsonl，不跟随策略文件——"
                    "策略文件是部署态，评测必须显式钉死数据基座；2026-11-25 踩坑：预部署策略写了 v1 导致矩阵悄悄换集）")
    ap.add_argument("--exclude-exp-labels", default="",
                    help="实验用：从检索索引里剔除扩编块中带这些标签的行（逗号分隔，如 shill）——验证「扩编标注分布带偏 few-shot」假设")
    args = ap.parse_args()
    if not args.dataset:
        args.dataset = os.path.join(ROOT, "corpus", "dataset_v2.jsonl")

    if args.list:
        for name, d in run_defs().items():
            print(f"  {name:24s} {describe(d)}")
        return

    sr.dataset_path = lambda: args.dataset   # noqa: E731
    global TAG
    TAG = f"dataset_{sr.dataset_tag(args.dataset)} · train-only · 暂定版（抽验前）"   # 标签跟数据集走，不写死
    rows_all = sr.load_index()
    ds_rows, tr, te = split_dataset(sr.dataset_path())
    excl = {x.strip() for x in args.exclude_exp_labels.split(",") if x.strip()}
    if excl:   # 实验用：从「证据池」里剔除扩编块中带这些标签的行（训练/测试切分不变）
        keep = [i for i in tr if not (not str(ds_rows[i]["id"]).startswith(("P1-", "P2-")) and ds_rows[i]["motive"] in excl)]
        print(f"[评测] 索引剔除扩编块标签 {sorted(excl)}：训练集 {len(tr)} → 证据池 {len(keep)} 条")
        tr = keep
    # train-only 索引：测试集样本一律不进索引（防泄漏）
    global _N_INDEX
    _N_INDEX = len(tr)
    sr.set_index({"ids": [rows_all["ids"][i] for i in tr], "texts": [rows_all["texts"][i] for i in tr],
                  "motives": [rows_all["motives"][i] for i in tr], "mat": rows_all["mat"][tr]})
    print(f"[评测] 数据集 {sr.dataset_tag()} {len(ds_rows)} 条 · 索引只装训练集 {len(tr)} 条 · 测试 {len(te)} 条 · {TAG}")

    if args.latency_probe:
        latency_probe(args.latency_probe, args.k or sr.load_policy()["k"], args.explicit, ds_rows, te)
        return
    if args.deploy:
        deploy(args.deploy, args.write_policy)
        return

    defs = run_defs()
    for name in [n.strip() for n in args.runs.split(",") if n.strip()]:
        run = defs.get(name) or dict(name=name, kind="icl", k=args.k or sr.load_policy()["k"],
                                     explicit=args.explicit, bm25=args.bm25, rerank=args.rerank)
        if args.summarize:   # 只重算：从落盘记录按 i 去重（历史重复行取最后一条），绝不调模型
            by_i = {}
            p = RUNS_DIR / f"{name}.jsonl"
            for l in (p.read_text(encoding="utf-8").splitlines() if p.exists() else []):
                if l.strip():
                    r = json.loads(l)
                    by_i[r["i"]] = r
            recs = [by_i[i] for i in sorted(by_i)]
        else:
            recs = run_experiment(run, ds_rows, te, args.workers)
        if len(recs) < len(te):
            print(f"[{name}] 记录不完整（{len(recs)}/{len(te)}），下次续跑补齐")
        summarize(run, recs, ds_rows, te, args.workers)


if __name__ == "__main__":
    main()
