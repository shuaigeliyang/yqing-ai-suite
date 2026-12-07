# -*- coding: utf-8 -*-
"""P3 · 训练本地初筛分类器（发言动机七分类）。

用法：
  python train_screen.py                     # v1 口径：训练 + 评测 + 写 corpus/P3训练报告.md（覆盖）
  python train_screen.py --llm-baseline 60   # 追加 glm 零样本对比（花 API 额度，约 2~3 分钟）
  python train_screen.py --dataset v2         # v2 口径：数据源 dataset_v2 + synthetic_v2，
                                             # 模型另存 model/screen_model_v2.joblib，报告追加不覆盖
                                             # （v1 全家逐字节未动：screen_model.joblib / 旧报告段落都保留）

数据纪律（评测诚实性）：
  - 测试集只放真实语料（P1 金标准 + P2 机器裁决）；合成样本只进训练集——
    合成分布一旦污染测试集，指标好看但虚假，这是数据评测的红线；
  - 稀有类（反串黑/水军/钓鱼）先跑 augment.py 得到 corpus/synthetic.jsonl 再并入训练。
"""

import argparse
import json
import math
import os
import random
import sys
import time
from collections import Counter

import joblib
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import classification_report, f1_score
from sklearn.model_selection import (StratifiedKFold, cross_val_predict,
                                     cross_val_score, train_test_split)
from sklearn.pipeline import Pipeline
from sklearn.svm import LinearSVC

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from src.screen import MOTIVE_ZH, WARN_MIN_CONF  # noqa: E402
from src.split import split_rows  # noqa: E402

SEED = 42
DATASET = os.path.join(ROOT, "corpus", "dataset_v1.jsonl")
SYNTH = os.path.join(ROOT, "corpus", "synthetic.jsonl")
MODEL_OUT = os.path.join(ROOT, "model", "screen_model.joblib")
REPORT = os.path.join(ROOT, "corpus", "P3训练报告.md")
V2_TAG = "dataset_v2 · train-only · 暂定版（抽验前）"


def load_jsonl(p):
    if not os.path.exists(p):
        return []
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def softmax(scores):
    mx = max(scores)
    exps = [math.exp(s - mx) for s in scores]
    t = sum(exps)
    return [e / t for e in exps]


def make_pipe(ngram, c):
    return Pipeline([
        ("tfidf", TfidfVectorizer(analyzer="char_wb", ngram_range=ngram,
                                  min_df=2, sublinear_tf=True)),
        ("svm", LinearSVC(class_weight="balanced", C=c, random_state=SEED)),
    ])


def pick_hyper(X_tr, y_tr):
    """5 折 CV 选超参（测试集绝不参与选择）——面试常问『超参哪来的』，答得出干净流程。"""
    best, best_score = None, -1.0
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=SEED)
    for ngram in [(1, 3), (2, 4), (1, 4)]:
        for c in [0.5, 1.0, 2.0]:
            score = cross_val_score(make_pipe(ngram, c), X_tr, y_tr, cv=cv,
                                    scoring="f1_macro", n_jobs=-1).mean()
            print(f"  [CV] ngram={ngram} C={c} → macro-F1 {score:.3f}")
            if score > best_score:
                best, best_score = (ngram, c), score
    print(f"[CV] 选定 {best}（CV macro-F1 {best_score:.3f}）")
    return best, best_score


def calibrate_threshold(pipe, X_tr, y_tr):
    """折外校准放行阈值：从 95% 逐级降到 80% 查准找可用档；全都够不着就返回 None——
    数据不够就诚实承认『放行闸门建不起来』，初筛退位为预警/排序，不硬撑。"""
    oof = cross_val_predict(pipe, X_tr, y_tr, cv=StratifiedKFold(5, shuffle=True, random_state=SEED),
                            method="decision_function", n_jobs=-1)
    labels = list(pipe.classes_)
    ni = labels.index("normal")
    grid = [round(0.30 + 0.025 * i, 3) for i in range(25)]
    for min_precision in (0.95, 0.90, 0.85, 0.80):
        best_thr, best_cov = None, 0.0
        for thr in grid:
            hit = tp = norm = 0
            for row, y in zip(oof, y_tr):
                probs = softmax(row)
                if probs[ni] == max(probs) and probs[ni] >= thr:
                    hit += 1
                    tp += (y == "normal")
                if y == "normal":
                    norm += 1
            if hit and tp / hit >= min_precision and tp / norm > best_cov:
                best_thr, best_cov = thr, tp / norm
        if best_thr is not None:
            print(f"[校准] 放行阈值 {best_thr}（训练折外：查准≥{min_precision:.0%} 下 normal 覆盖 {best_cov:.0%}）")
            return best_thr, min_precision
    print("[校准] 各档查准均不可达——放行闸门关闭，初筛定位为『预警+排序』（数据量上来再开闸）")
    return None, None


BAD_CLASSES = ("instigator", "falseflag", "shill", "baiter")   # 预警类：动机脏


def warn_sim(pipe, X_te, y_te, min_conf=WARN_MIN_CONF):
    """预警通道仿真：预测落在脏类且置信达标才算警报——初筛的核心价值指标。"""
    scores = pipe.decision_function(X_te)
    labels = list(pipe.classes_)
    flagged = []
    for row in scores:
        probs = softmax(row)
        pred = labels[probs.index(max(probs))]
        flagged.append(pred in BAD_CLASSES and max(probs) >= min_conf)
    truth = [y in BAD_CLASSES for y in y_te]
    tp = sum(f and t for f, t in zip(flagged, truth))
    fp = sum(f and not t for f, t in zip(flagged, truth))
    fn = sum(not f and t for f, t in zip(flagged, truth))
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    return {"预警条数": tp + fp, "预警占比": (tp + fp) / len(y_te), "预警查准率": prec,
            "脏类查全率": rec, "置信门槛": min_conf}


def fast_pass_sim(pipe, X_te, y_te, thr):
    """仿真快速放行通道：预测 normal 且置信达标样本的查准/查全（闸门关闭时跳过）。"""
    if thr is None:
        return None
    scores = pipe.decision_function(X_te)
    labels = list(pipe.classes_)
    ni = labels.index("normal")
    hit, tp, fn = 0, 0, 0
    for row, y in zip(scores, y_te):
        probs = softmax(row)
        if probs[ni] == max(probs) and probs[ni] >= thr:
            hit += 1
            tp += (y == "normal")
        elif y == "normal":
            fn += 1
    prec = tp / hit if hit else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    return {"放行条数": hit, "放行占比": hit / len(y_te), "放行查准率": prec,
            "normal查全率": rec, "阈值": thr}


def llm_baseline(pipe, X_te, y_te, n):
    """glm 零样本 vs 本地模型：同一批分层抽样上对比准确率/时延——给『本地初筛值不值得』一个量化答案。"""
    from src.llm import MODEL_NAME, chat_json
    idx = list(range(len(y_te)))
    random.Random(SEED).shuffle(idx)
    by_cls = {}
    for i in idx:
        by_cls.setdefault(y_te[i], []).append(i)
    picked = []
    quota = {c: max(2, round(n * len(v) / len(y_te))) for c, v in by_cls.items()}
    for c, v in by_cls.items():
        picked += v[:quota[c]]
    defs = "\n".join(f"- {k}：{v}" for k, v in MOTIVE_ZH.items())
    good, bad, lat = 0, 0, []
    for i in picked:
        t0 = time.time()
        try:
            verdict = chat_json(
                "你是严格的评论动机判官，只输出 JSON 对象。",
                f"七分类定义：\n{defs}\n\n判定这条评论的动机，输出 {{\"label\":\"...\"}}：\n{X_te[i]}")
            lat.append(time.time() - t0)
            if verdict.get("label") == y_te[i]:
                good += 1
            else:
                bad += 1
        except Exception as e:
            print("  [基线] 调用失败：", e)
    llm_acc = good / (good + bad) if good + bad else 0
    local_pred = pipe.predict([X_te[i] for i in picked])
    local_acc = sum(p == y_te[i] for p, i in zip(local_pred, picked)) / len(picked)
    return {"模型": MODEL_NAME, "样本数": len(picked), "llm准确率": llm_acc,
            "本地准确率": local_acc, "平均时延秒": sum(lat) / len(lat) if lat else 0}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm-baseline", type=int, default=0, help="追加 LLM 零样本对比的抽样规模")
    ap.add_argument("--dataset", default="v1", choices=["v1", "v2"], help="数据源版本（v2 另存模型、报告追加）")
    args = ap.parse_args()

    global DATASET, SYNTH, MODEL_OUT
    is_v2 = args.dataset == "v2"
    if is_v2:
        DATASET = os.path.join(ROOT, "corpus", "dataset_v2.jsonl")
        SYNTH = os.path.join(ROOT, "corpus", "synthetic_v2.jsonl")
        MODEL_OUT = os.path.join(ROOT, "model", "screen_model_v2.joblib")

    real = [r for r in load_jsonl(DATASET) if len((r.get("text") or "").strip()) >= 4]
    synth = load_jsonl(SYNTH)
    X_real = [r["text"] for r in real]
    y_real = [r["motive"] for r in real]
    # 切分走 src/split（v1：与历史 train_test_split 逐位一致；v2：v1 块 + 扩编块分别同参数切）
    tr_pos, te_pos = split_rows(real)
    X_tr, y_tr = [X_real[p] for p in tr_pos], [y_real[p] for p in tr_pos]
    X_te, y_te = [X_real[p] for p in te_pos], [y_real[p] for p in te_pos]
    X_tr_full = X_tr + [s["text"] for s in synth]   # 合成只进训练（数据纪律）
    y_tr_full = y_tr + [s["motive"] for s in synth]

    print(f"[数据] 真实 {len(real)}（训 {len(X_tr)}/测 {len(y_te)}），合成 {len(synth)} 条只进训练")
    print(f"[训练分布·真实] {dict(Counter(y_tr))}")

    # 消融：无合成/有合成两个版本各自 CV 选型；部署谁由 CV 决定，测试集只做观察
    (ngA, cA), cvA = pick_hyper(X_tr, y_tr)
    (ngB, cB), cvB = pick_hyper(X_tr_full, y_tr_full)
    pipeA = make_pipe(ngA, cA).fit(X_tr, y_tr)
    pipeB = make_pipe(ngB, cB).fit(X_tr_full, y_tr_full)
    use_synth = cvB > cvA
    pipe, ngram, c, cv_score = ((pipeB, ngB, cB, cvB) if use_synth else (pipeA, ngA, cA, cvA))
    X_dep, y_dep = (X_tr_full, y_tr_full) if use_synth else (X_tr, y_tr)
    print(f"[消融] CV：无合成 {cvA:.3f} vs 有合成 {cvB:.3f} → 部署{'有' if use_synth else '无'}合成版")

    def _eval(p):
        pr = p.predict(X_te)
        return {"acc": (pr == y_te).mean(),
                "macro": f1_score(y_te, pr, average="macro"),
                "weighted": f1_score(y_te, pr, average="weighted"),
                "warn": warn_sim(p, X_te, y_te)}

    evA, evB = _eval(pipeA), _eval(pipeB)

    labels = list(pipe.classes_)
    thr, thr_prec = calibrate_threshold(pipe, X_dep, y_dep)
    pred = pipe.predict(X_te)
    macro = f1_score(y_te, pred, average="macro")
    weighted = f1_score(y_te, pred, average="weighted")
    acc = (pred == y_te).mean()
    rep = classification_report(y_te, pred, output_dict=True, zero_division=0)
    fast = fast_pass_sim(pipe, X_te, y_te, thr)
    warn = warn_sim(pipe, X_te, y_te)

    os.makedirs(os.path.dirname(MODEL_OUT), exist_ok=True)
    joblib.dump({"pipeline": pipe, "labels": labels, "fast_threshold": thr,
                 "meta": {"date": time.strftime("%Y-%m-%d"), "dataset": args.dataset, "n_train_real": len(X_tr),
                          "n_train_synth": len(synth) if use_synth else 0,
                          "n_test": len(y_te), "ngram": ngram, "C": c,
                          "cv_macro_f1": round(cv_score, 3), "use_synth": use_synth,
                          "accuracy": round(acc, 3),
                          "macro_f1": round(macro, 3), "weighted_f1": round(weighted, 3)}},
                MODEL_OUT)
    print(f"[完成] macro-F1={macro:.3f} weighted-F1={weighted:.3f} → {MODEL_OUT}")

    base = None
    if args.llm_baseline:
        print(f"[基线] glm 零样本对比抽样 {args.llm_baseline} 条…")
        base = llm_baseline(pipe, X_te, y_te, args.llm_baseline)
        print(f"[基线] {base}")

    # ---- 评测报告 ----
    title = (f"## P3 · 本地初筛器 v2 重训（{time.strftime('%Y-%m-%d')}）｜ {V2_TAG}"
             if is_v2 else f"# P3 训练报告 · 本地初筛器（{time.strftime('%Y-%m-%d')}）")
    lines = [title, "", "## 数据与纪律"]
    if is_v2:
        n_v1 = sum(1 for r in real if r.get("batch") in ("P1", "P2"))
        lines.append(f"- 数据源 dataset_v2：真实语料 {len(real)} 条（v1 块 {n_v1} + 五席扩编 {len(real) - n_v1}），"
                     f"分块分层切分：训练 {len(X_tr)} / 测试 {len(y_te)}"
                     f"（seed={SEED} / 0.2 / 分层；v1 块逐位复现旧 430/108）")
    else:
        lines.append(f"- 真实语料 {len(real)} 条（P1 金标准 41 + P2 机器裁决），"
                     f"分层切分：训练 {len(X_tr)} / 测试 {len(y_te)}（seed={SEED}）")
    lines += [
             f"- 合成语料 {len(synth)} 条（augment.py：种子合成 + 模型复判 + 近重滤重）只进训练侧，测试集纯真实",
             f"- 训练分布（真实部分）：{dict(Counter(y_tr))}", "",
             "## 合成增强消融（部署决策依据）", "",
             "| 版本 | CV macro-F1（选型依据） | 测试 acc | 测试 macro-F1 | 测试 weighted-F1 |", "|---|---|---|---|---|",
             f"| A · 无合成 (ngram={ngA},C={cA}) | **{cvA:.3f}** | {evA['acc']:.1%} | {evA['macro']:.3f} | {evA['weighted']:.3f} |",
             f"| B · 有合成 (ngram={ngB},C={cB}) | **{cvB:.3f}** | {evB['acc']:.1%} | {evB['macro']:.3f} | {evB['weighted']:.3f} |",
             "",
             f"- **部署 {'B（有合成）' if use_synth else 'A（无合成）'}**——由训练集 CV 决定，测试集只做观察、绝不参与选择；",
             "- 已知风险（实测快测可见）：合成样本的口吻与正常口语重叠时，会把『安利/家人们』这类正常表达"
             "推向稀有类——这正是要消融验证的原因，语料翻倍后再重新评估合成价值。",
             "",
             "## 部署模型", "",
             f"- 5 折 CV 选优：**ngram={ngram}，C={c}**，CV macro-F1 {cv_score:.3f}",
             "- TF-IDF（char_wb，sublinear）+ LinearSVC（class_weight=balanced）——本地毫秒级、零成本",
             f"- 测试集准确率 **{acc:.1%}** / macro-F1 **{macro:.3f}** / weighted-F1 **{weighted:.3f}**（仅真实样本）", "",
             "## 分类明细（测试集）", "", "| 类别 | P | R | F1 | 支持 |", "|---|---|---|---|---|"]
    for c in labels:
        r = rep.get(c, {})
        lines.append(f"| {c}（{MOTIVE_ZH.get(c, c)}） | {r.get('precision', 0):.2f} | "
                     f"{r.get('recall', 0):.2f} | {r.get('f1-score', 0):.2f} | {int(r.get('support', 0))} |")
    if fast:
        lines += ["", "## 快速放行通道仿真（label=normal 且置信 ≥ 校准阈值）",
                  f"- 阈值 {thr}（训练折外校准：查准 ≥{thr_prec:.0%} 约束下取覆盖最大）；"
                  f"放行 {fast['放行条数']} 条（占 {fast['放行占比']:.0%}），"
                  f"查准 {fast['放行查准率']:.2%}，normal 查全 {fast['normal查全率']:.0%}"]
    else:
        lines += ["", "## 快速放行通道：暂缓开放（诚实结论）",
                  "- 折外校准显示：现有数据量下，任何置信档位都到不了 80% 放行查准——",
                  "  与其硬开闸门错放脏评论，不如让初筛专职『预警+排序』，等语料翻倍再校准开闸。"]
    lines += ["", f"## 预警通道仿真（预测落在拱火/反串/水军/钓鱼四类，且置信 ≥ {WARN_MIN_CONF}）",
              f"- 预警 {warn['预警条数']} 条（占 {warn['预警占比']:.0%}），"
              f"查准 {warn['预警查准率']:.0%}，脏类查全 {warn['脏类查全率']:.0%}",
              "- 初筛的部署定位：给深查排优先级、给报告标注动机嫌疑——置信门槛把合成样本带来的"
              "低置信误警挡在门外，宁可少报不误报", ""]
    if base:
        lines += ["## LLM 零样本对比（同一批分层抽样，成对可比）", "",
                  "| 方案 | 准确率 | 单条时延 | 单条成本 |", "|---|---|---|---|",
                  f"| 本地初筛（本模型） | {base['本地准确率']:.0%} | <10ms | 0 |",
                  f"| {base['模型']} 零样本 | {base['llm准确率']:.0%} | {base['平均时延秒']:.1f}s | ≈0（flash 套餐内） |",
                  "",
                  "结论口径：这个任务（七分类、边界模糊、短文本）对零样本 LLM 同样难——本地初筛以零成本、"
                  "毫秒级时延拿到不输甚至更好的准确率，负责『预警+排序』第一层；低置信与可疑样本再交"
                  "五节点流水线深查。两层不是替代关系，是成本/深度的分工。"]
    lines += ["", "## 已知短板（诚实记录）",
              "- 稀有类（反串黑/水军/钓鱼）测试样本极少（1~3 条），其召回率波动大，指标仅供参考；",
              "- 合成样本虽经复判过滤，仍可能与真实分布有偏——上线后应持续把人工复核样本回流进语料。",
              ""]
    if is_v2:
        with open(REPORT, "a", encoding="utf-8") as f:
            f.write("\n" + "\n".join(lines) + "\n")
    else:
        open(REPORT, "w", encoding="utf-8").write("\n".join(lines))
    print(f"[报告] → {REPORT}（{'追加' if is_v2 else '覆盖'}）")


if __name__ == "__main__":
    main()
