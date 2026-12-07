# -*- coding: utf-8 -*-
"""v5 · 微调初筛器推理（RoBERTa 七分类 · 2026-12-01）。

接口镜像 src/screen.py 的 screen()：{ok, label, label_zh, confidence, runner_up, runner_up_conf, warn, route}。
部署版只认 model/ft_screen_current/（双档案制，train_ft.py --deploy 发布）；
模型缺失/加载失败 → ok=False，调用方自行降级（融合层 best-effort 纪律）。
支持批量（评测用）与模型热切换（档案替换后 reload() 即生效）。
"""
import json
import os
import threading

import numpy as np

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_DIR = os.path.join(_ROOT, "model", "ft_screen_current")
META_FILE = os.path.join(MODEL_DIR, "meta.json")

from .screen import MOTIVE_ZH, BAD_CLASSES, FAST_THRESHOLD, WARN_MIN_CONF   # noqa: E402  复用同一套语义常量

_lock = threading.Lock()
_bundle = None     # {"model", "tok", "labels", "thr", "device"}


def _load():
    global _bundle
    if _bundle is not None:
        return _bundle
    if not os.path.exists(META_FILE):
        return None
    try:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        with open(META_FILE, encoding="utf-8") as f:
            meta = json.load(f)
        labels = list(meta.get("labels") or [])
        if len(labels) != 7:
            return None
        device = "cuda" if torch.cuda.is_available() else "cpu"
        tok = AutoTokenizer.from_pretrained(MODEL_DIR, local_files_only=True)
        model = AutoModelForSequenceClassification.from_pretrained(MODEL_DIR, local_files_only=True)
        model.to(device).eval()
        _bundle = {"model": model, "tok": tok, "labels": labels,
                   "thr": meta.get("fast_threshold"), "device": device,
                   "variant": meta.get("variant"), "date": meta.get("date")}
    except Exception as e:
        print(f"[ft初筛] 模型加载失败（融合层将走无 ft 信号路径）：{str(e)[:100]}")
        _bundle = None
        return None
    return _bundle


def reload():
    """模型热切换：daily_retrain 发布新档案后调用（下一条请求即用新版）。"""
    global _bundle
    with _lock:
        _bundle = None


def _softmax(x):
    e = np.exp(x - np.max(x))
    return e / e.sum()


def _predict(texts: list) -> list:
    """批量预测 → [{label, label_zh, confidence, runner_up, runner_up_conf, probs}]；输入需非空。"""
    b = _load()
    if b is None or not texts:
        return []
    import torch
    out = []
    bs = 32
    with torch.no_grad():
        for i in range(0, len(texts), bs):
            enc = b["tok"](texts[i:i + bs], truncation=True, max_length=128,
                           padding=True, return_tensors="pt").to(b["device"])
            logits = b["model"](**enc).logits
            for row in logits.detach().cpu().numpy():
                probs = _softmax(row)
                ranked = sorted(zip(b["labels"], probs), key=lambda x: -x[1])
                out.append({"label": ranked[0][0], "label_zh": MOTIVE_ZH.get(ranked[0][0], ranked[0][0]),
                            "confidence": round(float(ranked[0][1]), 3),
                            "runner_up": ranked[1][0], "runner_up_conf": round(float(ranked[1][1]), 3),
                            "probs": probs})
    return out


def ft_screen(text: str) -> dict:
    """单条推理（接口与 screen() 对齐）。模型未部署 → ok=False（调用方降级，不抛异常）。"""
    t = (text or "").strip()
    if not t:
        return {"ok": False, "reason": "文本为空"}
    with _lock:
        res = _predict([t])
    if not res:
        return {"ok": False, "reason": "ft 模型未部署（先 train_ft.py --deploy）"}
    r = res[0]
    b = _bundle
    thr = b.get("thr") if b else None
    label, conf = r["label"], r["confidence"]
    return {"ok": True, "label": label, "label_zh": r["label_zh"], "confidence": conf,
            "runner_up": r["runner_up"], "runner_up_conf": r["runner_up_conf"],
            "warn": label in BAD_CLASSES and conf >= WARN_MIN_CONF,
            "route": "fast" if (thr and label == "normal" and conf >= thr) else "deep",
            "model_version": f"ft::{b.get('variant', '?')}" if b else "ft",
            "fast_threshold": thr}


def ft_screen_batch(texts: list) -> list:
    """批量推理（评测/批量端点用）；空列表或模型未部署 → 全部 ok=False。"""
    texts = [(t or "").strip() for t in texts]
    if not texts:
        return []
    with _lock:
        res = _predict(texts)
    if not res:
        return [{"ok": False, "reason": "ft 模型未部署"} for _ in texts]
    b = _bundle
    thr = b.get("thr") if b else None
    out = []
    for t, r in zip(texts, res):
        if not t:
            out.append({"ok": False, "reason": "文本为空"})
            continue
        label, conf = r["label"], r["confidence"]
        out.append({"ok": True, "label": label, "label_zh": r["label_zh"], "confidence": conf,
                    "runner_up": r["runner_up"], "runner_up_conf": r["runner_up_conf"],
                    "warn": label in BAD_CLASSES and conf >= WARN_MIN_CONF,
                    "route": "fast" if (thr and label == "normal" and conf >= thr) else "deep",
                    "model_version": f"ft::{b.get('variant', '?')}" if b else "ft",
                    "fast_threshold": thr})
    return out


def health() -> dict:
    b = _load()
    if b is None:
        return {"deployed": False, "state": "absent"}
    return {"deployed": True, "state": "warm" if _bundle else "cold", "variant": b.get("variant"),
            "date": b.get("date"), "device": b.get("device"), "fast_threshold": b.get("thr")}
