# -*- coding: utf-8 -*-
"""P-A · 数据基座重塑：组装 corpus/dataset_v2.jsonl（真实标注，合成样本不在此文件）。

组成：dataset_v1.jsonl（541，字段原样、顺序原样）
    + corpus/expansion/votes.jsonl 中 status ∈ {finalized, arbitrated} 的扩编行（red 排除）
      扩编行补齐与 v1 对齐的字段：misinfo=null（简化口径未采真伪维）/ batch=P4-expansion /
      status=五席聚合状态 / note=席位票型摘要。

去重双保险（text 指纹跨集）：
  1. 归一化指纹（去空白与标点、英文小写）——v1 内部、扩编内部、v1↔扩编 三组都查；
  2. 与 v1 撞指纹的扩编行一律丢弃（v1 是人工/仲裁过的权威集，扩编让路）。

只读：dataset_v1.jsonl / votes.jsonl / dataset_v2_provisional.jsonl 一个字节不碰。
用法：python build_dataset_v2.py            # 组装 + 落盘 + 控制台摘要
      python build_dataset_v2.py --dry-run  # 只统计不落盘
"""
import argparse
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from src.split import split_rows  # noqa: E402

CORPUS = BASE / "corpus"
V1 = CORPUS / "dataset_v1.jsonl"
VOTES = CORPUS / "expansion" / "votes.jsonl"
PROV = CORPUS / "expansion" / "dataset_v2_provisional.jsonl"
OUT = CORPUS / "dataset_v2.jsonl"
LABELS = ("normal", "hotblood", "falseflag", "instigator", "baiter", "shill", "unclear")


def fp(text: str) -> str:
    """文本指纹：去空白/标点，英文小写——同一句话换个标点空格也算同一条。"""
    return re.sub(r"[\s\W_]+", "", (text or "")).lower()


def load_jsonl(p: Path) -> list:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    v1 = load_jsonl(V1)
    votes = load_jsonl(VOTES)
    ok_votes = [r for r in votes if r["final"]["status"] in ("finalized", "arbitrated")
                and r["final"]["motive"] in LABELS]
    red = [r for r in votes if r["final"]["status"] == "red"]
    # 与 merge_votes.py 的暂定集对账：两边条数必须一致，否则说明聚合产物不同步
    prov_ids = {r["id"] for r in load_jsonl(PROV)} if PROV.exists() else set()
    ok_ids = {r["id"] for r in ok_votes}
    print(f"[对账] votes 入集 {len(ok_ids)} ｜ provisional {len(prov_ids)} ｜ "
          f"{'一致 ✅' if ok_ids == prov_ids else '不一致 ⚠️ 差集 ' + str(len(ok_ids ^ prov_ids))}")

    seen = {fp(r["text"]): r["id"] for r in v1}
    dup_v1 = dup_in = bad_label = 0
    rows = list(v1)
    exp_rows = []
    for r in ok_votes:
        key = fp(r["text"])
        if len((r["text"] or "").strip()) < 4:
            bad_label += 1
            continue
        if key in seen:
            if seen[key].startswith(("P1-", "P2-")):
                dup_v1 += 1          # 撞 v1：扩编让路
            else:
                dup_in += 1          # 扩编内部重复：先到先得
            continue
        seen[key] = r["id"]
        v = r["votes"]
        ticket = " ".join(f"{k}={x}" for k, x in v.items() if x)
        exp_rows.append({
            "id": r["id"], "text": r["text"], "source": r.get("source", ""),
            "motive": r["final"]["motive"], "confidence": r["final"]["confidence"],
            "misinfo": None, "human_verified": False, "batch": "P4-expansion",
            "status": r["final"]["status"],
            "note": ("五席仲裁" if r["final"].get("arbitrated") else "五席多数") + "｜票 " + ticket,
            "context": r.get("context"),
        })
    rows += exp_rows

    dist = Counter(r["motive"] for r in rows)
    print(f"[组装] v1 {len(v1)} + 扩编 {len(exp_rows)} = dataset_v2 {len(rows)} 条")
    print(f"[去重] 撞 v1 丢弃 {dup_v1} ｜ 扩编内部重复丢弃 {dup_in} ｜ 过短丢弃 {bad_label}")
    print(f"[类别] {dict(dist)}")
    print(f"[来源] {dict(Counter(r.get('source') for r in rows))}")

    if not args.dry_run:
        with open(OUT, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"[落盘] {OUT}")

    usable = [r for r in rows if len(r["text"].strip()) >= 4]
    tr, te = split_rows(usable)
    c_tr = Counter(usable[i]["motive"] for i in tr)
    c_te = Counter(usable[i]["motive"] for i in te)
    print(f"[切分] 可用真实 {len(usable)} → 训练 {len(tr)} / 测试 {len(te)}（seed=42 · 0.2 · 分层）")
    print(f"[训练分布] {dict(c_tr)}")
    print(f"[测试分布] {dict(c_te)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
