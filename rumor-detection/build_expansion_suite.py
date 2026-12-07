# -*- coding: utf-8 -*-
"""P-E.1 · 回归用例扩容建议：从 dataset_v2 测试切分里挑「各席一致率高 + 类别均衡」的 100~200 条，
格式对齐 llm-regress 的 cases/motive_suite.yaml，**只输出建议文件，不改 llm-regress 仓库**。

防泄漏纪律（写进文件头）：
  - 样本全部来自 v2 的测试切分：SVM 训练与 train-only 评测索引都不含它们；
  - 部署态检索索引装全量真实语料（含测试切分），检索时剔除与查询完全同文的样本；
  - 所以这套用例只适合做「同一数据基座上的相对门禁」（换模型 / 换 prompt / 换检索配置的退化检测），
    不能当泛化指标；引擎若重新切分或重训，本文件必须重新生成。

挑选规则（确定性，seed=42）：
  一致率：扩编行取五席最高票占比（仲裁定案的 0.8 封顶）；v1 行取 confidence（high=1.0 / medium=0.66 /
  low=0.33，人工金标准 =1.0）。阈值 ≥0.8。
  均衡：稀缺类（测试支持 ≤20）全收；其余按 sqrt(支持数) 分配名额，总数夹在 [100, 200]。

用法：python build_expansion_suite.py [--max 150]
产出：corpus/expansion/motive_suite_扩容建议.yaml
"""
import argparse
import io
import json
import math
import random
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
from src.split import load_jsonl, split_dataset  # noqa: E402

CORPUS = BASE / "corpus"
EXP = CORPUS / "expansion"
OUT = EXP / "motive_suite_扩容建议.yaml"
LABELS = ("normal", "hotblood", "instigator", "baiter", "falseflag", "shill", "unclear")


def agreement(row: dict, votes: dict) -> float:
    if row["id"] in votes:
        v = votes[row["id"]]
        vs = [x for x in v["votes"].values() if x]
        if not vs:
            return 0.0
        top = Counter(vs).most_common(1)[0][1]
        score = top / len(vs)
        return min(score, 0.8) if v["final"].get("arbitrated") else score   # 仲裁定案 = 五席没谈拢，封顶
    if row.get("human_verified"):
        return 1.0
    return {"high": 1.0, "medium": 0.66, "low": 0.33}.get(row.get("confidence"), 0.33)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=150)
    ap.add_argument("--min-agree", type=float, default=0.8)
    args = ap.parse_args()
    rows, tr, te = split_dataset(str(CORPUS / "dataset_v2.jsonl"))
    votes = {r["id"]: r for r in load_jsonl(EXP / "votes.jsonl")}
    scored = [(agreement(rows[i], votes), i) for i in te]
    pool = [(a, i) for a, i in scored if a >= args.min_agree]
    by_cls = defaultdict(list)
    for a, i in pool:
        by_cls[rows[i]["motive"]].append((a, i))
    for c in by_cls:
        random.Random(42).shuffle(by_cls[c])
        by_cls[c].sort(key=lambda p: -p[0])          # 稳定：一致率高者优先，同分按打乱后的顺序
    support = Counter(rows[i]["motive"] for i in te)
    scarce = {c: len(v) for c, v in by_cls.items() if support[c] <= 20}
    rest_n = max(0, args.max - sum(scarce.values()))
    weights = {c: math.sqrt(len(v)) for c, v in by_cls.items() if c not in scarce}
    wsum = sum(weights.values()) or 1
    quota = dict(scarce)
    for c, w in weights.items():
        quota[c] = min(len(by_cls[c]), round(rest_n * w / wsum))
    picked = []
    for c, q in quota.items():
        picked += by_cls[c][:q]
    picked.sort(key=lambda p: p[1])
    dist = Counter(rows[i]["motive"] for _, i in picked)

    header = (
        "# 回归用例扩容建议（由 造谣反串检测系统/build_expansion_suite.py 生成 · "
        f"{time.strftime('%Y-%m-%d')} · 暂定版·抽验前）\n"
        "# 防泄漏纪律：样本全部来自 dataset_v2 的【测试切分】——SVM 训练与 train-only 评测索引都不含它们；\n"
        "# 部署态检索索引装全量真实语料（含测试切分），检索时剔除与查询完全同文的样本。因此本文件只适合做\n"
        "# 「同一数据基座上的相对门禁」（换模型 / 换 prompt / 换检索配置的退化检测），不能当泛化指标；\n"
        "# 引擎若重新切分或重训，必须重新生成本文件。人工并入 llm-regress/cases/ 时请保留本头注释。\n")
    doc = {"suite": "motive_expansion",
           "description": "动机七分类扩容 · 取自 dataset_v2 测试切分（五席一致率≥0.8 + 类别均衡）；见文件头防泄漏纪律",
           "cases": [{"id": f"mvx-{n:03d}", "input": rows[i]["text"],
                      "tags": ["motive", rows[i]["motive"], "expansion"],
                      "expect": {"rule": {"type": "label_equals", "gold": rows[i]["motive"]}}}
                     for n, (_, i) in enumerate(picked, 1)]}
    body = yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=1000)
    OUT.write_text(header + body, encoding="utf-8")
    print(f"[扩容] 测试切分 {len(te)} 条 → 一致率≥{args.min_agree} 候选 {len(pool)} → 选中 {len(picked)} 条")
    print(f"[扩容] 类别分布 {dict(dist)}（测试集支持 {dict(support)}）")
    print(f"[扩容] → {OUT}")


if __name__ == "__main__":
    main()
