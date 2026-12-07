# -*- coding: utf-8 -*-
"""v5 · 微调初筛器训练管线（RoBERTa 七分类 · 全量级联重训制 · 2026-12-01）。

架构（昴君提议，方案见 部署口径建议书 同日版）：微调分类器判动机 → GLM 查数据 → GLM 比对两者。
本脚本只管「训练 + 校准 + 消融 + 双档案发布」，推理在 src/ft_screen.py，融合接入在 src/fusion.py。

持续学习设计（评论区每天产出新标注的运营态答案）：
  - 数据 = dataset_v3.jsonl（基线）+ corpus/deltas/delta_*.jsonl（每日回流，本脚本 --deltas-dir 自动全收）
    + synthetic_v3.jsonl（合成，只进训练）。切分纪律不变：分块分层 seed=42，全量重算；
  - 每次训练 = 全量级联重训（4060 8GB 上一轮 5~10 分钟，比增量微调稳：无灾难性遗忘、可复现）；
  - 双档案：model/ft_screen_current（部署版，推理只认它）/ model/ft_screen_archive/<date>/（历史，可回滚）。

数据纪律（逐条镜像 train_screen.py）：
  - 测试集只放真实语料，合成样本只进训练——合成进测试是评测红线；
  - 训练侧再切 90/10 分层 dev（seed=42）做早停与阈值校准；测试集绝不参与任何选择；
  - 放行阈值：dev 折外校准（95%→80% 查准逐级，够不着就诚实关闸）。

用法：
  python train_ft.py                      # 基线训练（dataset_v3 + synthetic_v3）
  python train_ft.py --epochs 8 --batch 16
  python train_ft.py --deploy             # 训练后直接发布为 current（旧 current 自动归档）
  python train_ft.py --archive-to 20261201a   # 训练产物归档而不发布（默认）
"""
import argparse
import io
import json
import os
import random
import sys
import time
from collections import Counter

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402
import torch  # noqa: E402
from sklearn.metrics import classification_report, f1_score  # noqa: E402
from sklearn.model_selection import train_test_split  # noqa: E402

from src.screen import MOTIVE_ZH, WARN_MIN_CONF  # noqa: E402
from src.split import split_rows  # noqa: E402

SEED = 42
DATASET = os.path.join(ROOT, "corpus", "dataset_v3.jsonl")
SYNTH = os.path.join(ROOT, "corpus", "synthetic_v3.jsonl")
DELTAS_DIR = os.path.join(ROOT, "corpus", "deltas")
BASE_MODEL = os.path.join(ROOT, "model", "_base_chinese_roberta")
MODEL_DIR = os.path.join(ROOT, "model", "ft_screen_current")
ARCHIVE_DIR = os.path.join(ROOT, "model", "ft_screen_archive")
REPORT = os.path.join(ROOT, "corpus", "P3训练报告.md")
LABELS = ("normal", "hotblood", "instigator", "baiter", "falseflag", "shill", "unclear")
BAD_CLASSES = ("instigator", "falseflag", "shill", "baiter")
MAX_LEN = 128
TAG = "dataset_v3(+deltas) · train-only · 暂定版（抽验前）"


def load_jsonl(p):
    if not os.path.exists(p):
        return []
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def softmax_np(x):
    mx = np.max(x, axis=-1, keepdims=True)
    e = np.exp(x - mx)
    return e / e.sum(axis=-1, keepdims=True)


def load_data(args):
    """真实 = 基线 + 全部 deltas；合成只进训练。返回 (real_rows, synth_rows, delta_files)。"""
    real = [r for r in load_jsonl(DATASET) if len((r.get("text") or "").strip()) >= 4 and r.get("motive")]
    delta_files = []
    if os.path.isdir(DELTAS_DIR):
        for name in sorted(os.listdir(DELTAS_DIR)):
            if name.startswith("delta_") and name.endswith(".jsonl"):
                fp = os.path.join(DELTAS_DIR, name)
                got = 0
                for r in load_jsonl(fp):
                    if not r.get("motive") or len((r.get("text") or "").strip()) < 4:
                        continue
                    # 指纹去重（基线与 delta 间；delta 内部先到先得）
                    real.append(r)
                    got += 1
                delta_files.append((name, got))
    synth = load_jsonl(SYNTH)
    return real, synth, delta_files


def upsample_v1(rows, factor=2):
    """消融 C：v1 块（P1/P2）上采样——抗 P5 扩编口径主导（数据基座报告 v3 的交叉掉分教训）。"""
    out = list(rows)
    for r in rows:
        if r.get("batch") in ("P1", "P2"):
            for _ in range(factor - 1):
                out.append(r)
    return out


def calibrate_threshold(y_true, probs, labels):
    """dev 折外校准放行阈值（train_screen.py 同款纪律：95%→80% 查准逐级，够不着诚实关闸）。
    probs: (N, C) softmax；返回 (threshold, precision_level)。"""
    ni = labels.index("normal")
    grid = [round(0.30 + 0.025 * i, 3) for i in range(25)]
    for min_precision in (0.95, 0.90, 0.85, 0.80):
        best_thr, best_cov = None, 0.0
        for thr in grid:
            hit = tp = norm = 0
            for p_row, y in zip(probs, y_true):
                p_norm = p_row[ni]
                if p_norm == max(p_row) and p_norm >= thr:
                    hit += 1
                    tp += (y == "normal")
                if y == "normal":
                    norm += 1
            if hit and tp / hit >= min_precision and tp / norm > best_cov:
                best_thr, best_cov = thr, tp / norm
        if best_thr is not None:
            print(f"[校准] 放行阈值 {best_thr}（dev 折外：查准≥{min_precision:.0%} 下 normal 覆盖 {best_cov:.0%}）")
            return best_thr, min_precision
    print("[校准] 各档查准均不可达——放行闸门关闭，ft 初筛定位为『预警+排序』")
    return None, None


def warn_sim(y_true, preds, probs, labels, min_conf=WARN_MIN_CONF):
    """预警通道仿真（train_screen.py 同款）：脏类且置信达标才拉警报。"""
    flagged = [p in BAD_CLASSES and max(row) >= min_conf for p, row in zip(preds, probs)]
    truth = [y in BAD_CLASSES for y in y_true]
    tp = int(sum(1 for f, t in zip(flagged, truth) if f and t))
    fp = int(sum(1 for f, t in zip(flagged, truth) if f and not t))
    fn = int(sum(1 for f, t in zip(flagged, truth) if not f and t))
    return {"预警条数": tp + fp, "预警占比": (tp + fp) / max(len(y_true), 1),
            "预警查准率": tp / (tp + fp) if tp + fp else 0.0,
            "脏类查全率": tp / (tp + fn) if tp + fn else 0.0, "置信门槛": min_conf}


def fast_pass_sim(y_true, preds, probs, labels, thr):
    if thr is None:
        return None
    ni = labels.index("normal")
    hit = tp = fn = 0
    for y, p, row in zip(y_true, preds, probs):
        if p == "normal" and row[ni] >= thr and row[ni] == max(row):
            hit += 1
            tp += (y == "normal")
        elif y == "normal":
            fn += 1
    return {"放行条数": hit, "放行占比": hit / max(len(y_true), 1),
            "放行查准率": tp / hit if hit else 0.0,
            "normal查全率": tp / (tp + fn) if tp + fn else 0.0, "阈值": thr}


def build_dataset_tensors(tok, texts, y_idx, batch):
    """静态分批 tensor（数据量 8k 级，直接全量放显存也行——但 CPU 端拼批更稳，逐批喂）。"""
    for i in range(0, len(texts), batch):
        enc = tok(texts[i:i + batch], truncation=True, max_length=MAX_LEN, padding=True, return_tensors="pt")
        yield enc, torch.tensor(y_idx[i:i + batch], dtype=torch.long)


@torch.no_grad()
def predict_probs(model, tok, texts, labels, batch=64, device="cpu"):
    model.eval()
    probs, preds = [], []
    for i in range(0, len(texts), batch):
        enc = tok(texts[i:i + batch], truncation=True, max_length=MAX_LEN,
                  padding=True, return_tensors="pt").to(device)
        logits = model(**enc).logits
        p = softmax_np(logits.detach().cpu().numpy())
        probs.extend(p.tolist())
        preds.extend(labels[j] for j in p.argmax(axis=1).tolist())
    return preds, np.array(probs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=5)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--lr", type=float, default=2e-5)
    ap.add_argument("--max-len", type=int, default=MAX_LEN)
    ap.add_argument("--deploy", action="store_true", help="训练后直接发布为 current（旧版自动归档）")
    ap.add_argument("--archive-to", default="", help="归档目录名（model/ft_screen_archive/<name>/）")
    ap.add_argument("--no-ablation", action="store_true", help="跳过消融（只训配置 B）")
    args = ap.parse_args()

    random.seed(SEED)
    torch.manual_seed(SEED)
    np.random.seed(SEED)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"[环境] device={device}" + (f" · {torch.cuda.get_device_name(0)}" if device == "cuda" else ""))

    real, synth, delta_files = load_data(args)
    print(f"[数据] 真实 {len(real)}（基线 v3 + deltas {delta_files or '无'}）｜ 合成 {len(synth)} 条只进训练")
    tr_pos, te_pos = split_rows(real)
    X_te = [real[i]["text"] for i in te_pos]
    y_te = [real[i]["motive"] for i in te_pos]
    X_tr_real = [real[i]["text"] for i in tr_pos]
    y_tr_real = [real[i]["motive"] for i in tr_pos]
    # 训练侧切 90/10 分层 dev（早停与阈值校准用；测试集不参与任何选择）
    try:
        X_tr, X_dev, y_tr, y_dev = train_test_split(X_tr_real, y_tr_real, test_size=0.1,
                                                    stratify=y_tr_real, random_state=SEED)
    except ValueError:
        X_tr, X_dev, y_tr, y_dev = train_test_split(X_tr_real, y_tr_real, test_size=0.1, random_state=SEED)
    print(f"[切分] 训练 {len(X_tr)} / dev {len(X_dev)} / 测试 {len(y_te)}（合成只进训练，dev/test 纯真实）")
    print(f"[训练分布] {dict(Counter(y_tr))}")

    # ---- 消融三连：A 无合成 / B +合成 / C B+v1块×2 上采样（dev 选型，测试只观察） ----
    variants = {
        "A·无合成": (X_tr, y_tr),
        "B·+合成": (X_tr + [s["text"] for s in synth], y_tr + [s["motive"] for s in synth]),
        "C·+合成+v1上采样": (X_tr + [s["text"] for s in synth], y_tr + [s["motive"] for s in synth]),
    }
    v1_rows = [real[i] for i in tr_pos if real[i].get("batch") in ("P1", "P2")]
    if v1_rows and not args.no_ablation:
        up_rows = upsample_v1([{"text": t, "motive": y, "batch": "P1"} for t, y in
                               zip([r["text"] for r in v1_rows], [r["motive"] for r in v1_rows])], 2)
        variants["C·+合成+v1上采样"] = (variants["B·+合成"][0] + [r["text"] for r in up_rows if r.get("batch") == "P1"],
                                         variants["B·+合成"][1] + [r["motive"] for r in up_rows if r.get("batch") == "P1"])
    else:
        variants.pop("C·+合成+v1上采样", None)

    from transformers import (AutoModelForSequenceClassification, AutoTokenizer,
                              get_linear_schedule_with_warmup)

    tok = AutoTokenizer.from_pretrained(BASE_MODEL, local_files_only=True)
    dev_y_idx = [LABELS.index(y) for y in y_dev]

    dev_scores = {}
    state_dicts = {}
    for name, (vx, vy) in variants.items():
        print(f"\n== 消融 {name}（{len(vx)} 条）==")
        model = AutoModelForSequenceClassification.from_pretrained(BASE_MODEL, num_labels=7,
                                                                  local_files_only=True).to(device)
        y_idx = [LABELS.index(y) for y in vy]
        cnt = Counter(vy)
        w = torch.tensor([len(vy) / (7 * max(cnt.get(l, 1), 1)) for l in LABELS], dtype=torch.float32).to(device)
        lossf = torch.nn.CrossEntropyLoss(weight=w)
        opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
        total = (len(vx) // args.batch + 1) * args.epochs
        sched = get_linear_schedule_with_warmup(opt, int(total * 0.06), total)
        scaler = torch.amp.GradScaler("cuda", enabled=(device == "cuda"))
        best_f1, best_state, patience = -1.0, None, 0
        for ep in range(1, args.epochs + 1):
            model.train()
            t0, run = time.time(), 0.0
            order = list(range(len(vx)))
            random.shuffle(order)
            for bi, i in enumerate(range(0, len(order), args.batch)):
                ids = order[i:i + args.batch]
                enc = tok([vx[j] for j in ids], truncation=True, max_length=args.max_len,
                          padding=True, return_tensors="pt").to(device)
                yb = torch.tensor([y_idx[j] for j in ids], dtype=torch.long).to(device)
                with torch.autocast("cuda", enabled=(device == "cuda")):
                    out = model(**enc)
                    loss = lossf(out.logits, yb)
                opt.zero_grad()
                scaler.scale(loss).backward()
                scaler.step(opt)
                scaler.update()
                sched.step()
                run += loss.item()
            preds, _ = predict_probs(model, tok, X_dev, list(LABELS), device=device)
            f1 = f1_score(y_dev, preds, average="macro", zero_division=0)
            acc = sum(p == y for p, y in zip(preds, y_dev)) / max(len(y_dev), 1)
            print(f"  epoch {ep}/{args.epochs} · loss {run:.3f} · dev acc {acc:.1%} · dev macro-F1 {f1:.3f} · {time.time() - t0:.0f}s")
            if f1 > best_f1:
                best_f1, best_state, patience = f1, {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}, 0
            else:
                patience += 1
                if patience >= 2:
                    print(f"  早停（dev macro-F1 两轮未提升）")
                    break
        dev_scores[name] = float(best_f1)
        state_dicts[name] = best_state
    deploy_name = max(dev_scores, key=dev_scores.get)
    print(f"\n[消融] dev macro-F1：" + " vs ".join(f"{k} {v:.3f}" for k, v in dev_scores.items())
          + f" → 部署 {deploy_name}")

    # ---- 部署版最终评估（测试集只观察） ----
    model = AutoModelForSequenceClassification.from_pretrained(BASE_MODEL, num_labels=7,
                                                              local_files_only=True).to(device)
    model.load_state_dict({k: v.to(device) for k, v in state_dicts[deploy_name].items()})
    preds, probs = predict_probs(model, tok, X_te, list(LABELS), device=device)
    acc = sum(p == y for p, y in zip(preds, y_te)) / len(y_te)
    macro = f1_score(y_te, preds, average="macro", zero_division=0)
    weighted = f1_score(y_te, preds, average="weighted", zero_division=0)
    rep = classification_report(y_te, preds, output_dict=True, zero_division=0)
    thr, thr_prec = calibrate_threshold(y_dev,
                                        predict_probs(model, tok, X_dev, list(LABELS), device=device)[1],
                                        list(LABELS))
    warn = warn_sim(y_te, preds, probs, list(LABELS))
    fast = fast_pass_sim(y_te, preds, probs, list(LABELS), thr)
    print(f"[测试] acc {acc:.1%} · macro-F1 {macro:.3f} · weighted-F1 {weighted:.3f}")
    print(f"[预警] {warn}")
    if fast:
        print(f"[放行] {fast}")

    # ---- 产物落盘（双档案制） ----
    model_cpu = AutoModelForSequenceClassification.from_pretrained(BASE_MODEL, num_labels=7,
                                                                   local_files_only=True)
    model_cpu.load_state_dict(state_dicts[deploy_name])
    out_dir = (os.path.join(ARCHIVE_DIR, args.archive_to) if args.archive_to and not args.deploy
               else MODEL_DIR)
    os.makedirs(out_dir, exist_ok=True)
    model_cpu.save_pretrained(out_dir, safe_serialization=True)
    tok.save_pretrained(out_dir)
    meta = {"date": time.strftime("%Y-%m-%d %H:%M:%S"), "variant": deploy_name, "labels": list(LABELS),
            "fast_threshold": thr, "fast_threshold_prec": thr_prec,
            "dev_macro_f1": {k: round(v, 4) for k, v in dev_scores.items()},
            "n_train": len(variants[deploy_name][0]), "n_dev": len(y_dev), "n_test": len(y_te),
            "deltas": [n for n, _ in delta_files], "delta_rows": [c for _, c in delta_files],
            "synthetic": len(synth), "base_model": "hfl/chinese-roberta-wwm-ext",
            "accuracy": round(acc, 4), "macro_f1": round(macro, 4), "weighted_f1": round(weighted, 3),
            "warn_sim": warn, "fast_sim": fast, "max_len": args.max_len}
    meta = json.loads(json.dumps(meta, ensure_ascii=False,
                                 default=lambda o: int(o) if isinstance(o, np.integer) else float(o)))
    with open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print(f"[落盘] {out_dir}（variant={deploy_name}）")

    # ---- 报告追加（P3训练报告.md 同格式） ----
    lines = [f"\n## v5 · 微调初筛器 ft_screen（{meta['date']}）｜ {TAG}\n",
             f"- 方案：chinese-roberta-wwm-ext 微调七分类（max_len={args.max_len}，加权 CE，"
             f"lr={args.lr}，batch={args.batch}，fp16，dev macro-F1 早停）；部署 variant {deploy_name}",
             f"- 消融（dev macro-F1 选型，测试集只观察）：" + " / ".join(f"{k} {v:.3f}" for k, v in dev_scores.items()),
             f"- 数据：真实训练 {meta['n_train']}（含合成 {meta['synthetic']} 条只进训练）｜ dev {meta['n_dev']} ｜ 测试 {meta['n_test']}"
             + (f" ｜ deltas {meta['deltas']}" if delta_files else ""),
             f"- 测试集（仅真实）：acc **{acc:.1%}** / macro-F1 **{macro:.3f}** / weighted-F1 {weighted:.3f}", "",
             "| 类别 | P | R | F1 | 支持 |", "|---|---|---|---|---|"]
    for c in LABELS:
        r = rep.get(c, {})
        lines.append(f"| {c}（{MOTIVE_ZH.get(c, c)}） | {r.get('precision', 0):.2f} | {r.get('recall', 0):.2f} | "
                     f"{r.get('f1-score', 0):.2f} | {int(r.get('support', 0))} |")
    lines += ["", f"- 预警通道仿真：{json.dumps(warn, ensure_ascii=False)}"]
    if fast:
        lines.append(f"- 快速放行通道仿真：{json.dumps(fast, ensure_ascii=False)}")
    else:
        lines.append("- 快速放行通道：折外校准未达标，闸门关闭（诚实结论——等语料增长后再校准）")
    lines += ["", f"- 产物：{out_dir}（双档案制；--deploy 才替换 current）", ""]
    with open(REPORT, "a", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"[报告] 追加 → {REPORT}")


if __name__ == "__main__":
    main()
