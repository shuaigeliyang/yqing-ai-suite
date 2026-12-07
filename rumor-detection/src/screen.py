# -*- coding: utf-8 -*-
"""本地初筛器（P3）：毫秒级、零成本的「发言动机」七分类。

收尾架构的职责分流：
  - 初筛（本模块）：本地 TF-IDF + LinearSVC，判「这条发言的动机像什么」；
  - 深查（五节点流水线）：LLM 联网核验「这条信息是不是真的」。
两层互补：动机脏的直接预警；动机干净但内容可疑的走深查。
"""

import json
import math
import os

import joblib

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_PATH = os.path.join(_ROOT, "model", "screen_model.joblib")            # v1（逐字节不动）
MODEL_PATH_V2 = os.path.join(_ROOT, "model", "screen_model_v2.joblib")      # v2 重训版
POLICY_FILE = os.path.join(_ROOT, "config", "screen_policy.json")


def _model_path() -> str:
    """部署哪版 SVM：环境变量 SCREEN_MODEL 指定路径 > 策略文件 svm_model=v2 且文件存在 > v1。"""
    env = (os.environ.get("SCREEN_MODEL") or "").strip()
    if env:
        return env
    try:
        with open(POLICY_FILE, encoding="utf-8") as f:
            if json.load(f).get("svm_model") == "v2" and os.path.exists(MODEL_PATH_V2):
                return MODEL_PATH_V2
    except Exception:
        pass
    return MODEL_PATH

MOTIVE_ZH = {"normal": "正常发言", "hotblood": "过激但真诚", "instigator": "拱火引战",
             "baiter": "钓鱼提问", "falseflag": "反串黑", "shill": "水军刷评",
             "unclear": "无法判断"}
FAST_THRESHOLD = 0.60   # 兜底默认（正式阈值由训练脚本折外校准写进模型；None=放行闸门关闭）
WARN_MIN_CONF = 0.45    # 预警置信门槛：预测落在脏类但置信不足时不拉警报（防合成样本带来的误警）
BAD_CLASSES = ("instigator", "falseflag", "shill", "baiter")   # 动机脏类：预警对象

_model = None


def _load():
    global _model
    if _model is None:
        path = _model_path()
        if not os.path.exists(path):
            return None
        _model = joblib.load(path)
        _model["path"] = path
    return _model
    return _model


def screen(text: str) -> dict:
    """初筛一条文本。模型未训练或文本为空时 ok=False（调用方自行降级）。"""
    m = _load()
    if m is None or not (text or "").strip():
        return {"ok": False, "reason": "初筛模型未训练（先跑 train_screen.py）或文本为空"}
    pipe, labels = m["pipeline"], m["labels"]
    thr = m.get("fast_threshold", FAST_THRESHOLD)   # 阈值随训练报告校准，老模型退回默认
    scores = pipe.decision_function([text.strip()])[0]
    mx = max(scores)   # softmax 折置信度（LinearSVC 无 predict_proba，决策分数单调可折）
    exps = [math.exp(s - mx) for s in scores]
    total = sum(exps)
    ranked = sorted(zip(labels, (e / total for e in exps)), key=lambda x: -x[1])
    label, conf = ranked[0]
    return {"ok": True, "label": label, "label_zh": MOTIVE_ZH.get(label, label),
            "confidence": round(conf, 3),
            "model_version": "v2" if str(m.get("path", "")).endswith("_v2.joblib") else "v1",
            "runner_up": ranked[1][0],
            "runner_up_conf": round(ranked[1][1], 3),
            "warn": label in BAD_CLASSES and conf >= WARN_MIN_CONF,   # 高置信脏类才拉警报
            "route": "fast" if thr and label == "normal" and conf >= thr else "deep"}
