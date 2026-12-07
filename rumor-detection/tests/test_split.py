# -*- coding: utf-8 -*-
"""切分纪律测试：v1 块逐位复现旧切分；v2 不洗牌 v1 测试集；训练/测试零重叠。"""
import os
import sys

import pytest
from sklearn.model_selection import train_test_split

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from src.split import load_jsonl, split_dataset, split_rows  # noqa: E402

V1 = os.path.join(ROOT, "corpus", "dataset_v1.jsonl")
V2 = os.path.join(ROOT, "corpus", "dataset_v2.jsonl")


def test_v1_split_is_bitwise_legacy():
    rows, tr, te = split_dataset(V1)
    X = [r["text"] for r in rows]
    y = [r["motive"] for r in rows]
    tr2, te2, _, _ = train_test_split(list(range(len(rows))), y, test_size=0.2, stratify=y, random_state=42)
    assert sorted(tr2) == tr and sorted(te2) == te
    assert (len(tr), len(te)) == (430, 108)


def test_split_deterministic():
    rows = load_jsonl(V1)
    assert split_rows(rows) == split_rows(rows)


@pytest.mark.skipif(not os.path.exists(V2), reason="dataset_v2 尚未组装")
def test_v2_keeps_v1_test_as_holdout():
    v1_rows, v1_tr, v1_te = split_dataset(V1)
    v1_test_ids = {v1_rows[i]["id"] for i in v1_te}
    v1_train_ids = {v1_rows[i]["id"] for i in v1_tr}
    rows, tr, te = split_dataset(V2)
    tr_ids, te_ids = {rows[i]["id"] for i in tr}, {rows[i]["id"] for i in te}
    assert not (tr_ids & te_ids), "训练/测试重叠 = 泄漏"
    # v1 的测试样本在 v2 里仍然是测试样本（门禁 108 用例继续是留出集）
    assert v1_test_ids <= te_ids
    assert not (v1_train_ids & te_ids), "v1 训练样本不应出现在 v2 测试集"
    # 扩编块约 80/20
    exp_te = sum(1 for i in te if rows[i].get("batch") == "P4-expansion")
    exp_all = sum(1 for r in rows if r.get("batch") == "P4-expansion")
    assert exp_all > 0 and 0.15 < exp_te / exp_all < 0.25


@pytest.mark.skipif(not os.path.exists(V2), reason="dataset_v2 尚未组装")
def test_v2_has_no_synthetic_rows():
    for r in load_jsonl(V2):
        assert r.get("batch") in ("P1", "P2", "P4-expansion"), r.get("batch")
        assert r.get("human_verified") in (True, False)
