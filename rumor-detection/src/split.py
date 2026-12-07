# -*- coding: utf-8 -*-
"""统一切分（数据纪律的唯一出口）：seed=42 / test_size=0.2 / 分层 —— 一行不改。

为什么要单独成模块：14 号清单要求「切分纪律一行不改」，而消费切分的脚本有四个
（train_screen.py / eval_rag.py / eval_v2.py / 扩容建议生成）。各写一份 train_test_split
早晚会漂——漂一次就是一次隐蔽泄漏。所有脚本一律从这里拿 train/test 下标。

分块切分（v2 起）：
  - v1 块（batch=P1/P2，541 条）：按原纪律单独切 —— 输入与参数同 v1 时代完全一致，
    所以**逐位复现旧的 430/108 切分**，回归门禁的 108 条用例继续是留出集；
  - 扩编块（batch=P4-expansion）：同参数（seed=42 / 0.2 / 分层）单独切；
  - 训练 = v1 训练 ∪ 扩编训练，测试 = v1 测试 ∪ 扩编测试。
  如果对 v1+扩编整体重新分层，v1 的测试样本会被洗进训练侧：门禁用例不再是留出集，
  「同一批 108 条 61.1% → ?」的纵向对比也失效——这是本模块存在的第二个理由。

输入约定：rows = 只含「真实标注」的行（合成样本永远不进这里），每行至少有 text / motive。
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED = 42
TEST_SIZE = 0.2
MIN_LEN = 4   # 与 train_screen.py / eval_rag.py 的历史过滤一致：少于 4 字的文本不参与训练与评测
V1_BATCHES = ("P1", "P2")


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def usable(row) -> bool:
    return len((row.get("text") or "").strip()) >= MIN_LEN and bool(row.get("motive"))


def block_of(row) -> str:
    return "v1" if row.get("batch") in V1_BATCHES else "exp"


def _split_block(idx: list, rows: list) -> tuple:
    from sklearn.model_selection import train_test_split

    y = [rows[i]["motive"] for i in idx]
    if len(set(y)) < 2 or len(idx) < 5:
        cut = max(1, int(round(len(idx) * (1 - TEST_SIZE))))
        return idx[:cut], idx[cut:]
    tr, te, _, _ = train_test_split(idx, y, test_size=TEST_SIZE, stratify=y, random_state=SEED)
    return sorted(tr), sorted(te)


def split_rows(rows):
    """返回 (train_idx, test_idx)，均为升序下标。按块分层（见模块说明）。"""
    v1 = [i for i, r in enumerate(rows) if block_of(r) == "v1"]
    exp = [i for i, r in enumerate(rows) if block_of(r) != "v1"]
    tr_v1, te_v1 = _split_block(v1, rows) if v1 else ([], [])
    tr_exp, te_exp = _split_block(exp, rows) if exp else ([], [])
    return sorted(tr_v1 + tr_exp), sorted(te_v1 + te_exp)


def split_dataset(path):
    """一步到位：读数据集（只取可用真实行）→ (rows, train_idx, test_idx)。"""
    rows = [r for r in load_jsonl(path) if usable(r)]
    tr, te = split_rows(rows)
    return rows, tr, te
