# -*- coding: utf-8 -*-
"""eval_ft.py — v5 微调初筛器三口径评测 + 基线对照（2026-12-01）。

三口径（与部署口径建议书同一张对照表的口径）：
  1. v3 测试 2016 条（同分布主口径：acc / macro-F1 / 逐类 / 预警仿真 / 放行仿真 / 时延 p50）
  2. 旧 108 条固定基准（口径哨兵：与 kNN/ICL 三池交叉同表可比）
  3. 时延（GPU 单条 + 批量 32）
产物：corpus/exp_runs/ft_eval_latest.json + P3训练报告.md 追加对照表段落。
基线（同日同判官/同引擎）：knn_k10 79.5% ｜ icl_k10_explicit(glm-5.2) 77.5% ｜ 交叉 108：v1池 64.8%。
"""
import io
import json
import sys
import time
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

from sklearn.metrics import classification_report, f1_score   # noqa: E402

from src.ft_screen import ft_screen, ft_screen_batch, health   # noqa: E402
from src.screen import MOTIVE_ZH   # noqa: E402
from src.split import split_dataset   # noqa: E402

RUNS = BASE / "corpus" / "exp_runs"
REPORT = BASE / "corpus" / "P3训练报告.md"
LABELS = ("normal", "hotblood", "instigator", "baiter", "falseflag", "shill", "unclear")
BAD_CLASSES = ("instigator", "falseflag", "shill", "baiter")


def main():
    info = health()
    if not info.get("deployed"):
        print(f"[评测] ft 模型未部署：{info}（先 train_ft.py --deploy 或把归档目录复制为 current）")
        return 1
    print(f"[评测] 模型 {info['variant']} · {info['date']} · device={info['device']} · fast_threshold={info['fast_threshold']}")

    # ---- 口径 1：v3 测试 2016 ----
    rows, tr, te = split_dataset(str(BASE / "corpus" / "dataset_v3.jsonl"))
    X_te = [rows[i]["text"] for i in te]
    y_te = [rows[i]["motive"] for i in te]
    t0 = time.time()
    preds = ft_screen_batch(X_te)
    batch_secs = time.time() - t0
    ok = [p for p in preds if p.get("ok")]
    if len(ok) != len(preds):
        print(f"[评测] ⚠️ {len(preds) - len(ok)} 条推理失败（按错判计）")
    y_hat = [p.get("label") or "unclear" for p in preds]
    confs = [p.get("confidence") or 0.0 for p in preds]
    acc = sum(a == b for a, b in zip(y_hat, y_te)) / len(y_te)
    macro = f1_score(y_te, y_hat, average="macro", zero_division=0)
    weighted = f1_score(y_te, y_hat, average="weighted", zero_division=0)
    rep = classification_report(y_te, y_hat, output_dict=True, zero_division=0)
    # 预警仿真（脏类且置信≥0.45）
    flagged = [h in BAD_CLASSES and c >= 0.45 for h, c in zip(y_hat, confs)]
    truth_bad = [y in BAD_CLASSES for y in y_te]
    tp = sum(f and t for f, t in zip(flagged, truth_bad))
    fp = sum(f and not t for f, t in zip(flagged, truth_bad))
    fn = sum(not f and t for f, t in zip(flagged, truth_bad))
    warn_sim = {"n": tp + fp, "precision": tp / (tp + fp) if tp + fp else 0.0,
                "recall_bad": tp / (tp + fn) if tp + fn else 0.0}
    # 放行仿真
    thr = info.get("fast_threshold")
    fast_sim = None
    if thr:
        hit = tp2 = fn2 = 0
        for y, h, c in zip(y_te, y_hat, confs):
            if h == "normal" and c >= thr:
                hit += 1
                tp2 += (y == "normal")
            elif y == "normal":
                fn2 += 1
        fast_sim = {"n": hit, "precision": tp2 / hit if hit else 0.0,
                    "recall_normal": tp2 / (tp2 + fn2) if tp2 + fn2 else 0.0, "threshold": thr}
    # ---- 口径 2：旧 108 固定基准 ----
    rows_v1, tr_v1, te_v1 = split_dataset(str(BASE / "corpus" / "dataset_v1.jsonl"))
    X108 = [rows_v1[i]["text"] for i in te_v1]
    y108 = [rows_v1[i]["motive"] for i in te_v1]
    p108 = ft_screen_batch(X108)
    h108 = [q.get("label") or "unclear" for q in p108]
    acc108 = sum(a == b for a, b in zip(h108, y108)) / len(y108)
    # ---- 口径 3：时延 ----
    lat = []
    for t in X_te[:40]:
        t0 = time.time()
        ft_screen(t)
        lat.append((time.time() - t0) * 1000)
    lat.sort()
    p50 = lat[len(lat) // 2]

    out = {"created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "model": info,
           "v3_test": {"n": len(y_te), "acc": round(acc, 4), "macro_f1": round(macro, 4),
                       "weighted_f1": round(weighted, 4), "per_class": {c: {
                           "f1": round(rep.get(c, {}).get("f1-score", 0), 3),
                           "support": int(rep.get(c, {}).get("support", 0))} for c in LABELS},
                       "warn_sim": warn_sim, "fast_sim": fast_sim},
           "cross_108": {"n": len(y108), "acc": round(acc108, 4)},
           "latency": {"single_p50_ms": round(p50, 1),
                       "batch32_throughput_per_sec": round(len(preds) / batch_secs, 1)},
           "baselines_same_day": {"knn_k10_v3": 0.795, "icl_glm52_v3": 0.775,
                                  "cross108_v1pool_glm52_icl": 0.648}}
    (RUNS / "ft_eval_latest.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"\n== v3 测试 {len(y_te)} 条 ==")
    print(f"  acc {acc:.1%} ｜ macro-F1 {macro:.3f} ｜ weighted-F1 {weighted:.3f}")
    for c in LABELS:
        r = rep.get(c, {})
        print(f"    {c:12s} F1 {r.get('f1-score', 0):.2f}  support {int(r.get('support', 0))}")
    print(f"  预警仿真：{warn_sim}")
    print(f"  放行仿真：{fast_sim}")
    print(f"\n== 旧 108 固定基准 ==  acc {acc108:.1%}（{round(acc108 * 108)}/108）")
    print(f"  参照：glm-5.2 ICL v1池 64.8% ｜ kNN v1池 44.4%")
    print(f"\n== 时延 ==  单条 p50 {p50:.0f}ms ｜ 批量32 吞吐 {len(preds) / batch_secs:.0f} 条/s")
    print(f"[落盘] {RUNS / 'ft_eval_latest.json'}")

    lines = [f"\n## v5 · ft_screen 评测对照（{out['created_at']}）\n",
             f"- 模型：{info['variant']}（{info['date']}）｜ 单条 p50 {p50:.0f}ms ｜ 批量吞吐 {len(preds) / batch_secs:.0f} 条/s",
             f"- **v3 测试 2016：acc {acc:.1%} / macro-F1 {macro:.3f}**（kNN_k10 79.5% / ICL(glm-5.2) 77.5% 同日对照）",
             f"- **旧 108 固定基准：acc {acc108:.1%}**（glm-5.2 ICL v1池 64.8% 同日对照——ft 的口径哨兵数字）",
             f"- 预警仿真 {json.dumps(warn_sim, ensure_ascii=False)}",
             f"- 放行仿真 {json.dumps(fast_sim, ensure_ascii=False) if fast_sim else '闸门关闭（校准未达标）'}", ""]
    with open(REPORT, "a", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"[报告] 追加 → {REPORT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
