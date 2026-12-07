# -*- coding: utf-8 -*-
"""稀有类合成增强（补给线）。

v1 口径（2026-11-23，P3 前置）：反串黑 4 条 / 水军刷评 5 条 / 钓鱼提问 11 条——直接训练必被大类淹没。
本脚本用 glm-5.3-flash 以真实样本为种子批量合成，附两道质检：
  1. 模型复判（自校验）：合成完再把样本喂回去做七分类，判不回目标类的丢弃；
  2. 近重复过滤：与已有语料（含合成内部）字符 3-gram Jaccard > 0.75 的丢弃。

v2 口径（2026-11-25，14 号清单 P-A.2 类别失衡治理）：
  python augment.py --dataset v2 --targets falseflag=80,baiter=80,instigator=80
  按训练侧真实计数「补到每类 ≥ 目标值」：need = 目标 − 训练侧真实 − 既有合成（synthetic.jsonl 复用）。
  种子只取训练侧真实样本（测试集文本不给合成器看）；测试侧保持纯真实，**禁止合成进测试**。
  产出 corpus/synthetic_v2.jsonl（旧合成原样并入 + 新合成 batch=P4syn），只进训练。

用法：
  python augment.py                                  # v1：每类合成 40 条 → corpus/synthetic.jsonl
  python augment.py --per-class 20
  python augment.py --dataset v2 --targets falseflag=80,baiter=80,instigator=80
"""

import argparse
import json
import os
import re
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from src.llm import chat_json, MODEL_NAME  # noqa: E402
from src.split import load_jsonl, split_rows  # noqa: E402

DATASET_V1 = os.path.join(ROOT, "corpus", "dataset_v1.jsonl")
DATASET_V2 = os.path.join(ROOT, "corpus", "dataset_v2.jsonl")
DATASET_V3 = os.path.join(ROOT, "corpus", "dataset_v3.jsonl")
SYNTH_V1 = os.path.join(ROOT, "corpus", "synthetic.jsonl")
SYNTH_V2 = os.path.join(ROOT, "corpus", "synthetic_v2.jsonl")

# 合成规格：类别 → (中文名, 语义要点)。口径与 P2 报告一致，面试时讲得出「为什么这么定义」
LABEL_SPEC = {
    "falseflag": ("反串黑", "伪装成某群体一员发表极端/丢人的言论，目的是让路人对该群体产生恶感。"
                  "要点：口吻像真成员、观点极端但裹一层『我只是实话实说』的包装、常自我暴露夸张身份"),
    "shill": ("水军刷评", "有组织的刷评口吻：模板化吹捧或抹黑、无信息量的口号复读、多家联动的话术感。"
              "要点：句式重复、情感极端但论据空洞、常带号召转发或带节奏指令"),
    "baiter": ("钓鱼提问", "以天真提问为钩子引战：预设错误前提、『不懂就问』式拱火、钓对立群体上头。"
               "要点：问句外壳+内嵌偏见、装无辜、容易诱发两边吵起来"),
    "instigator": ("拱火引战", "有意挑动群体对立、把水搅浑：给群体贴标签、煽动他人攻击、反问激将、"
                   "制造『我们 vs 他们』框架。要点：针对的是人群而非事件，有明确对立对象"),
}
THEMES = ["游戏圈争执", "粉丝圈互撕", "地域话题", "足球篮球", "科技品牌论战",
          "社会民生政策", "影视综艺", "历史人物评价", "职场学历", "汽车手机品牌"]
OTHER_DEFS = {"normal": ("正常发言", "普通观点表达"), "hotblood": ("过激但真诚", "情绪冲但真心"),
              "unclear": ("无法判断", "看不出动机")}


def trigrams(s: str) -> set:
    return {s[i:i + 3] for i in range(len(s) - 2)} if len(s) >= 3 else {s}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def near_dup(text: str, pool: list) -> bool:
    t = trigrams(text)
    return any(jaccard(t, trigrams(p)) > 0.75 for p in pool)


def synthesize(label: str, need: int, seeds: list, existing: list, seq: int, prefix: str, batch: str):
    """按类合成到 need 条（8 轮内尽量补齐），返回 (新行, seq)。"""
    zh, desc = LABEL_SPEC[label]
    seed_txt = "\n".join(f"- {s}" for s in seeds[:4]) or "（暂无真实种子，按语义要点写）"
    out = []
    tries = 0
    while need > 0 and tries < 12:
        tries += 1
        themes = "、".join(THEMES[tries % len(THEMES):][:3] + THEMES[:3][:3])
        data = chat_json(
            "你是网络评论语料合成器，只输出 JSON 对象，不输出其他文字。",
            f"合成 {min(need, 10)} 条「{zh}」类中文网络评论。语义要点：{desc}\n"
            f"真实种子示例（学口吻与长度，别照抄内容）：\n{seed_txt}\n"
            f"要求：每条 20~120 字；口语化像真人随手打的；主题取材于：{themes}；"
            f"不要出现真实人名全名。输出 {{\"items\":[{{\"text\":\"...\"}}]}}")
        for it in data.get("items", []):
            text = str(it.get("text", "")).strip()
            if not (8 <= len(text) <= 150) or near_dup(text, existing + [o["text"] for o in out]):
                continue
            seq += 1
            out.append({"id": f"{prefix}-{seq:03d}", "text": text, "source": "SYN",
                        "motive": label, "confidence": "synth", "misinfo": "不适用",
                        "human_verified": False, "batch": batch, "note": f"{zh}·合成"})
            existing.append(text)
            need -= 1
    return out, seq, need


def self_check(out: list) -> list:
    """质检 2 · 模型复判：判不回目标类的丢弃（合成器与判官同模型有自我偏好，聊胜于无）。"""
    kept = []
    for i in range(0, len(out), 20):
        chunk = out[i:i + 20]
        defs = "\n".join(f"- {k}（{v[0]}）：{v[1][:40]}…" for k, v in
                         {**LABEL_SPEC, **OTHER_DEFS}.items())
        verdict = chat_json(
            "你是严格的评论动机判官，只输出 JSON 对象。",
            f"七分类定义：\n{defs}\n\n逐条判定下列评论的动机，输出 "
            f"{{\"labels\":[\"label1\",\"label2\",...]}}（顺序对应，只能从七类中选）：\n"
            + "\n".join(f"{j + 1}. {c['text']}" for j, c in enumerate(chunk)))
        labs = verdict.get("labels", [])
        for j, c in enumerate(chunk):
            if j < len(labs) and labs[j] == c["motive"]:
                kept.append(c)
            else:
                print(f"  [复判剔除] {c['motive']} ←「{c['text'][:30]}…」判为 {labs[j] if j < len(labs) else '?'}")
    return kept


def run_v1(args):
    real = load_jsonl(DATASET_V1)
    existing = [r.get("text", "") for r in real]
    out, seq = [], 0
    for label in ("falseflag", "shill", "baiter"):
        seeds = [r["text"] for r in real if r.get("motive") == label]
        got, seq, left = synthesize(label, args.per_class, seeds, existing, seq, "P3syn", "P3syn")
        out += got
        print(f"[合成] {LABEL_SPEC[label][0]}: 目标 {args.per_class}，实得 {args.per_class - left}")
    kept = self_check(out)
    with open(args.out or SYNTH_V1, "w", encoding="utf-8") as f:
        for r in kept:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"[完成] 复判存活 {len(kept)}/{len(out)} 条 → {args.out or SYNTH_V1} "
          f"（{dict(Counter(r['motive'] for r in kept))}；模型 {MODEL_NAME}）")


def run_v2(args):
    real = [r for r in load_jsonl(DATASET_V2) if len((r.get("text") or "").strip()) >= 4]
    tr, _ = split_rows(real)
    train = [real[i] for i in tr]
    real_texts = [r["text"] for r in real]
    fp = lambda t: re.sub(r"[\s\W_]+", "", t).lower()   # noqa: E731
    real_fp = {fp(t) for t in real_texts}
    # 既有合成：优先读上次产出的 synthetic_v2（可续跑，不重复合成），否则读 v1 时代的 synthetic.jsonl；
    # 与 v2 真实撞指纹的剔除，其余原样复用
    out_path = args.out or os.path.join(ROOT, "corpus", "synthetic_v2.jsonl")
    prev = load_jsonl(out_path)
    old = [r for r in (prev or load_jsonl(SYNTH_V1)) if fp(r["text"]) not in real_fp]
    print(f"[v2] 训练侧真实 {len(train)} 条 ｜ 既有合成复用 {len(old)} 条（来源 {'synthetic_v2 续跑' if prev else 'synthetic.jsonl'}）")
    targets = {}
    for part in args.targets.split(","):
        k, v = part.split("=")
        targets[k.strip()] = int(v)
    out = list(old)
    seq = max([int(r["id"].split("-")[-1]) for r in prev if r.get("batch") == "P4syn"] or [0])   # 续跑：id 不重复
    for label, target in targets.items():
        n_real = sum(1 for r in train if r["motive"] == label)
        n_old = sum(1 for r in old if r["motive"] == label)
        need = max(0, target - n_real - n_old)
        seeds = [r["text"] for r in train if r["motive"] == label]
        existing = real_texts + [r["text"] for r in out]
        got, seq, left = synthesize(label, need, seeds, existing, seq, "P4syn", "P4syn")
        out += got
        print(f"[v2] {label}：目标 {target} = 真实 {n_real} + 既有合成 {n_old} + 新合成 {len(got)}"
              f"（未补齐 {left}）")
    new_rows = [r for r in out if r["batch"] == "P4syn" and r["id"] not in {x["id"] for x in prev}]
    kept_new = self_check(new_rows) if new_rows else []
    final = old + kept_new
    with open(out_path, "w", encoding="utf-8") as f:
        for r in final:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"[完成] 复判存活新合成 {len(kept_new)}/{len(new_rows)} → {out_path}（共 {len(final)} 条；"
          f"训练侧合计 {dict(Counter([r['motive'] for r in train] + [r['motive'] for r in final]))}）")


def run_v3(args):
    """v3 口径（2026-12-01 v3 扩编）：与 run_v2 同配方——只换数据基座与产物。
    既有合成优先读 synthetic_v3（续跑不重复），否则复用 v2 时代的 synthetic_v2（172 条仍有效）；
    与 v3 真实撞指纹的剔除；新合成 batch=P5syn；种子只取训练侧真实，测试侧照旧禁合成。"""
    real = [r for r in load_jsonl(DATASET_V3) if len((r.get("text") or "").strip()) >= 4]
    tr, _ = split_rows(real)
    train = [real[i] for i in tr]
    real_texts = [r["text"] for r in real]
    fp = lambda t: re.sub(r"[\s\W_]+", "", t).lower()   # noqa: E731
    real_fp = {fp(t) for t in real_texts}
    out_path = args.out or os.path.join(ROOT, "corpus", "synthetic_v3.jsonl")
    prev = load_jsonl(out_path)
    old = [r for r in (prev or load_jsonl(SYNTH_V2)) if fp(r["text"]) not in real_fp]
    print(f"[v3] 训练侧真实 {len(train)} 条 ｜ 既有合成复用 {len(old)} 条（来源 {'synthetic_v3 续跑' if prev else 'synthetic_v2'}）")
    targets = {}
    for part in args.targets.split(","):
        k, v = part.split("=")
        targets[k.strip()] = int(v)
    out = list(old)
    seq = max([int(r["id"].split("-")[-1]) for r in prev if r.get("batch") == "P5syn"] or [0])
    for label, target in targets.items():
        n_real = sum(1 for r in train if r["motive"] == label)
        n_old = sum(1 for r in old if r["motive"] == label)
        need = max(0, target - n_real - n_old)
        seeds = [r["text"] for r in train if r["motive"] == label]
        existing = real_texts + [r["text"] for r in out]
        got, seq, left = synthesize(label, need, seeds, existing, seq, "P5syn", "P5syn")
        out += got
        print(f"[v3] {label}：目标 {target} = 真实 {n_real} + 既有合成 {n_old} + 新合成 {len(got)}"
              f"（未补齐 {left}）")
    new_rows = [r for r in out if r["batch"] == "P5syn" and r["id"] not in {x["id"] for x in prev}]
    kept_new = self_check(new_rows) if new_rows else []
    final = old + kept_new
    with open(out_path, "w", encoding="utf-8") as f:
        for r in final:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"[完成] 复判存活新合成 {len(kept_new)}/{len(new_rows)} → {out_path}（共 {len(final)} 条；"
          f"训练侧合计 {dict(Counter([r['motive'] for r in train] + [r['motive'] for r in final]))}）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-class", type=int, default=40, help="v1 口径：每类合成条数")
    ap.add_argument("--dataset", default="v1", choices=["v1", "v2", "v3"])
    ap.add_argument("--targets", default="falseflag=80,baiter=80,instigator=80",
                    help="v2/v3 口径：训练侧每类补到的目标值")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    ({"v1": run_v1, "v2": run_v2, "v3": run_v3})[args.dataset](args)


if __name__ == "__main__":
    main()
