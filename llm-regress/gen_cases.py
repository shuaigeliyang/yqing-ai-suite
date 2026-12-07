# -*- coding: utf-8 -*-
"""用例冷启动：从项目① dataset_v1.jsonl 复刻官方切分生成动机七分类回归用例。

切分代码与 train_screen.py / eval_rag.py 完全一致（过滤 len>=4 + 分层 20% + seed=42）——
评测平台的用例集就是项目①的测试集，指标可与 P3 报告直接对齐。
数据纪律同源：这 108 条是纯真实样本（合成语料从未进入切分池）。
"""
import json
import os
import sys

import yaml
from sklearn.model_selection import train_test_split

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from adapters.rumor_screen import RUMOR_ROOT  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases", "motive_suite.yaml")


def main():
    path = os.path.join(RUMOR_ROOT, "corpus", "dataset_v1.jsonl")
    rows = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
    rows = [r for r in rows if len((r.get("text") or "").strip()) >= 4]
    X = [r["text"] for r in rows]
    y = [r["motive"] for r in rows]
    _, X_te, _, y_te = train_test_split(X, y, test_size=0.2, stratify=y, random_state=42)

    cases = [{"id": f"mv-{i:03d}", "input": t, "tags": ["motive", g],
              "expect": {"rule": {"type": "label_equals", "gold": g}}}
             for i, (t, g) in enumerate(zip(X_te, y_te), 1)]
    doc = {"suite": "motive",
           "description": "动机七分类 · 与项目① train_screen/eval_rag 同切分"
                          "（seed=42，测试集纯真实样本）",
           "cases": cases}
    with open(OUT, "w", encoding="utf-8") as f:
        yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False, width=120)
    from collections import Counter
    print(f"[cases] {len(cases)} 条 → {OUT}")
    print(f"[分布] {dict(Counter(y_te))}")


if __name__ == "__main__":
    main()
