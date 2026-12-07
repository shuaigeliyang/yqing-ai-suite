# -*- coding: utf-8 -*-
"""评测：检索增强 ICL 初筛 vs 本地模型 vs LLM 零样本（同一测试切分，成对可比）。

用法：python eval_rag.py            # RAG-ICL（k 近邻 few-shot + LLM）108 条
      python eval_rag.py --knn-only # 只测纯 kNN 投票（零 LLM 成本，秒出）
      python eval_rag.py --bm25 --rerank  # 复现已淘汰的 BM25+bge-rerank 管路（消融对照用）
默认配置与部署一致：dmeta 纯余弦召回（消融实测 BM25+rerank 负贡献 61.1→56.5%）。
切分与 train_screen.py 完全一致（真实语料分层 20%，seed=42），近邻检索自动排除测试样本自身。
"""

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from sklearn.metrics import classification_report, f1_score
from sklearn.model_selection import train_test_split

import src.screen_rag as screen_rag
from src.llm import MODEL_NAME
from src.screen_rag import embed_model_name, load_index, rag_screen

SEED = 42


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--knn-only", action="store_true", help="只测纯检索投票基线")
    ap.add_argument("--icl-only", action="store_true", help="只测 RAG-ICL（跳过投票基线）")
    ap.add_argument("--full-index", action="store_true",
                    help="旧口径对照：索引装全量语料（含测试集兄弟样本）")
    ap.add_argument("--bm25", action="store_true",
                    help="开启 BM25 双路召回（默认关，与部署一致）")
    ap.add_argument("--rerank", action="store_true",
                    help="开启 bge-rerank 精排（默认关：消融实测负贡献）")
    args = ap.parse_args()

    idx = load_index()
    rows = [{"id": i, "text": t, "motive": m}
            for i, t, m in zip(idx["ids"], idx["texts"], idx["motives"])
            if len(t.strip()) >= 4]
    X = [r["text"] for r in rows]
    y = [r["motive"] for r in rows]
    pos = list(range(len(rows)))
    tr_pos, te_pos, _, y_te = train_test_split(pos, y, test_size=0.2, stratify=y,
                                               random_state=SEED)
    X_te = [X[p] for p in te_pos]
    if args.full_index:
        print(f"[评测] 测试集 {len(y_te)} 条 · 索引装全量 {len(rows)} 条（旧口径，对照用）")
    else:
        # train-only 口径：向量索引只装训练集——测试集样本一律不进索引，
        # 杜绝「同轮测试兄弟样本混进 few-shot」的口径差（2026-11-24 清单②修正）。
        screen_rag._index = {"ids": [idx["ids"][p] for p in tr_pos],
                             "texts": [idx["texts"][p] for p in tr_pos],
                             "motives": [idx["motives"][p] for p in tr_pos],
                             "mat": idx["mat"][tr_pos]}
        print(f"[评测] 测试集 {len(y_te)} 条 · 索引只装训练集 {len(tr_pos)} 条（train-only 口径）")

    for tag, use_llm in (("纯kNN投票", False), (f"RAG-ICL(k={args.k})", True)):
        if args.knn_only and use_llm:
            continue
        if args.icl_only and not use_llm:
            continue
        preds, lat = [], []
        t_all = time.time()
        for i, (text, gold) in enumerate(zip(X_te, y_te)):
            t0 = time.time()
            r = rag_screen(text, k=args.k, use_llm=use_llm,
                           use_bm25=args.bm25, use_rerank=args.rerank)
            lat.append(time.time() - t0)
            preds.append(r.get("label", "unclear"))
            if (i + 1) % 20 == 0:
                print(f"  …{i + 1}/{len(y_te)} 平均 {sum(lat) / len(lat):.1f}s/条")
        acc = sum(p == g for p, g in zip(preds, y_te)) / len(y_te)
        macro = f1_score(y_te, preds, average="macro", zero_division=0)
        print(f"[结果] {tag}: acc={acc:.1%} macro-F1={macro:.3f} "
              f"平均时延={sum(lat) / len(lat):.2f}s 总耗时={time.time() - t_all:.0f}s")
        rep = classification_report(y_te, preds, zero_division=0)
        # 追加进 P3 报告
        with open(os.path.join(ROOT, "corpus", "P3训练报告.md"), "a", encoding="utf-8") as f:
                f.write(f"\n## 初筛 v2 · 检索增强评测（{time.strftime('%Y-%m-%d %H:%M:%S')}）\n\n"
                    f"- 方案：{embed_model_name()} 向量化"
                    f"{'全量 ' + str(len(rows)) + ' 条（旧口径对照）' if args.full_index else f'训练集 {len(tr_pos)} 条（train-only 口径，测试集不进索引）'}"
                    f"外挂 → top-{args.k} 近邻"
                    f"{'拼 few-shot 交 ' + MODEL_NAME if use_llm else '相似度加权投票（零 LLM 成本）'}\n"
                    f"- 同一测试切分（真实样本 {len(y_te)} 条，检索已排除测试样本自身）："
                    f"**acc {acc:.1%}，macro-F1 {macro:.3f}**，"
                    f"平均时延 {sum(lat) / len(lat):.2f}s/条\n\n"
                    f"```\n{rep}\n```\n")
        print(f"[报告] 已追加 → corpus/P3训练报告.md")


if __name__ == "__main__":
    main()
