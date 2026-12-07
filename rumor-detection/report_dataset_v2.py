# -*- coding: utf-8 -*-
"""P-A.3 · 数据基座报告：总量 / 七类计数（训练、测试分开）/ 来源分布 / 合成占比声明。

用法：python report_dataset_v2.py   （在 build_dataset_v2.py 与 augment.py --dataset v2 之后跑）
产出：corpus/expansion/数据基座报告.md
"""
import io
import json
import sys
import time
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
from src.split import load_jsonl, split_dataset  # noqa: E402

CORPUS = BASE / "corpus"
EXP = CORPUS / "expansion"
OUT = EXP / "数据基座报告.md"
LABELS = ("normal", "hotblood", "instigator", "baiter", "falseflag", "shill", "unclear")
ZH = {"normal": "正常发言", "hotblood": "过激但真诚", "instigator": "拱火引战", "baiter": "钓鱼提问",
      "falseflag": "反串黑", "shill": "水军刷评", "unclear": "无法判断"}


def main():
    all_rows = load_jsonl(CORPUS / "dataset_v2.jsonl")
    rows, tr, te = split_dataset(str(CORPUS / "dataset_v2.jsonl"))
    v1_all = sum(1 for r in all_rows if r.get("batch") in ("P1", "P2"))
    exp_all = len(all_rows) - v1_all
    synth = load_jsonl(CORPUS / "synthetic_v2.jsonl")
    votes = {r["id"]: r for r in load_jsonl(EXP / "votes.jsonl")}
    c_tr = Counter(rows[i]["motive"] for i in tr)
    c_te = Counter(rows[i]["motive"] for i in te)
    c_syn = Counter(r["motive"] for r in synth)
    src = Counter(rows[i].get("source") for i in tr)
    src_te = Counter(rows[i].get("source") for i in te)
    v1_n = sum(1 for r in rows if r.get("batch") in ("P1", "P2"))
    exp_n = len(rows) - v1_n
    arb = sum(1 for r in rows if r.get("status") == "arbitrated")
    red = sum(1 for r in votes.values() if r["final"]["status"] == "red")
    agree = Counter()
    for r in votes.values():
        vs = [x for x in r["votes"].values() if x]
        if vs:
            c = Counter(vs)
            t, n = c.most_common(1)[0]
            agree[f"{n}/{len(vs)}" + ("" if list(c.values()).count(n) == 1 else "*")] += 1
    n_tr, n_te = len(tr) + len(synth), len(te)
    lines = [
        "# 数据基座报告 · dataset_v2（暂定版 · 抽验前）", "",
        f"> 生成：{time.strftime('%Y-%m-%d %H:%M:%S')} · `report_dataset_v2.py` · **五席人工抽验尚未完成，"
        f"所有数字为暂定版，抽验改判后增量重测不阻塞**", "",
        "## 1. 总量", "",
        f"- `dataset_v2.jsonl` 真实标注 **{len(all_rows)} 条** = v1 块 {v1_all}（P1 金标准 + P2 多方投票，字段原样）"
        f" + 五席扩编 {exp_all}（batch=P4-expansion；其中仲裁席定案 {arb} 条）；{len(all_rows) - len(rows)} 条过短（<4 字）不参与训练与评测",
        f"- 五席扩编候选 2400 条 → 直接过半 / 仲裁入集 {exp_all} 条，red 排除 {red} 条（进人工抽验池，不入集）",
        f"- 切分（src/split.py · seed=42 / 0.2 / 分块分层）：训练侧真实 **{len(tr)}** / 测试侧真实 **{len(te)}**"
        f"（v1 块逐位复现旧 430/108，门禁 108 用例仍是留出集）",
        f"- 合成补充 `synthetic_v2.jsonl` **{len(synth)} 条**，只进训练侧 → 训练侧合计 **{n_tr}**，"
        f"合成占训练侧 **{len(synth) / n_tr:.1%}**；测试侧纯真实 **{n_te}** 条，0 合成", "",
        "## 2. 七类计数（训练 / 测试分开）", "",
        "| 类别 | 训练·真实 | 训练·合成 | 训练·合计 | 测试·真实 | 是否稀缺 |", "|---|---|---|---|---|---|",
    ]
    for c in LABELS:
        total_tr = c_tr[c] + c_syn[c]
        lines.append(f"| {c}（{ZH[c]}） | {c_tr[c]} | {c_syn[c]} | {total_tr} | {c_te[c]} | "
                     f"{'✅ 已补到 ≥80' if c_tr[c] < 80 and total_tr >= 80 else ('—' if c_tr[c] >= 80 else '⚠️ 未达标')} |")
    lines += ["", "失衡治理口径：真实样本 <80 的稀缺类（instigator / baiter / falseflag）在训练侧用合成补到 ≥80；"
              "shill 在扩编里是富矿（五席把大量「转发号召型」判为水军），无需合成；unclear 是残差类，"
              "合成「歧义」只会加噪声，不补。**合成一条都不进测试**。", "",
              "## 3. 来源分布", "",
              f"- 训练侧：{dict(src)}", f"- 测试侧：{dict(src_te)}", "",
              "## 4. 五席一致率（扩编块，最高票数/有效票数；* = 并列）", "",
              f"- {dict(sorted(agree.items()))}", "",
              "## 5. 合成占比声明", "",
              f"- 合成样本占训练侧 {len(synth) / n_tr:.1%}（{len(synth)}/{n_tr}），分布 {dict(c_syn)}；"
              "全部经「模型复判 + 近重复过滤」，`human_verified=false`，batch=P3syn/P4syn 可追溯可剔除；",
              "- 合成只用于 SVM 训练侧（`train_screen.py --dataset v2` 由 CV 决定是否采用）；"
              "**检索索引与测试集均不含合成样本**——RAG 的 few-shot 证据只用真实标注；",
              "- 已知风险：合成器与判官同源（glm-5.3-flash）存在自我偏好，合成口吻与真实分布有偏；"
              "上线后以人工复核回流（数据飞轮）逐步替换。", ""]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"[报告] → {OUT}")


if __name__ == "__main__":
    main()
