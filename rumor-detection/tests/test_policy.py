# -*- coding: utf-8 -*-
"""策略层单测：路由分层 / 上线门槛 / 配置热更新校验（全程不联网、不碰 Ollama）。"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import src.screen_rag as sr  # noqa: E402


@pytest.fixture
def pol():
    return json.loads(json.dumps(sr.DEFAULT_POLICY))


def test_tier_high_conf_normal(pol):
    assert sr.apply_tier("normal", 0.9, True, pol) == ("NORMAL_FAST", "normal")
    assert sr.route_of("NORMAL_FAST") == "fast"


def test_tier_normal_disagree_goes_review(pol):
    tier, label = sr.apply_tier("normal", 0.9, False, pol)
    assert (tier, label) == ("REVIEW", "normal") and sr.route_of(tier) == "deep"


def test_tier_low_conf_normal_keeps_label(pol):
    assert sr.apply_tier("normal", 0.3, True, pol) == ("REVIEW", "normal")


def test_tier_risk_direct(pol):
    for lab in ("hotblood", "instigator", "baiter", "shill", "falseflag"):
        assert sr.apply_tier(lab, 0.9, True, pol) == ("RISK_DIRECT", lab)


def test_tier_low_conf_risk_downgrades_to_unclear(pol):
    for lab in ("instigator", "baiter", "shill", "falseflag"):
        assert sr.apply_tier(lab, 0.4, True, pol) == ("REVIEW", "unclear")


def test_tier_low_conf_hotblood_not_downgraded(pol):
    assert sr.apply_tier("hotblood", 0.4, True, pol) == ("REVIEW", "hotblood")


def test_tier_gated_class_downgrades_even_at_high_conf(pol):
    assert sr.apply_tier("instigator", 0.95, True, pol, gated=True) == ("REVIEW", "unclear")


def test_tier_unclear_always_review(pol):
    assert sr.apply_tier("unclear", 0.99, True, pol) == ("REVIEW", "unclear")


def test_gated_classes_respects_min_support(tmp_path, monkeypatch, pol):
    metrics = tmp_path / "metrics_latest.json"
    metrics.write_text(json.dumps({"per_class": {
        "instigator": {"f1": 0.30, "support": 15},    # F1 低且样本够 → 门槛命中
        "baiter": {"f1": 0.10, "support": 3},         # F1 低但样本太少（方差大）→ 不命中
        "normal": {"f1": 0.80, "support": 290},
    }}), encoding="utf-8")
    monkeypatch.setattr(sr, "METRICS_FILE", str(metrics))
    monkeypatch.setattr(sr, "_metrics", None)
    monkeypatch.setattr(sr, "_metrics_mtime", None)
    assert sr.gated_classes(pol) == {"instigator"}


def test_save_policy_validates(tmp_path, monkeypatch):
    f = tmp_path / "screen_policy.json"
    monkeypatch.setattr(sr, "POLICY_FILE", str(f))
    monkeypatch.setattr(sr, "_policy", None)
    monkeypatch.setattr(sr, "_policy_mtime", None)
    out = sr.save_policy({"k": "12", "explicit_prompt": "false", "gate": {"min_f1": 0.5}})
    assert out["k"] == 12 and out["explicit_prompt"] is False
    assert out["gate"] == {"min_f1": 0.5, "min_support": 10}    # 字典合并而不是整体覆盖
    assert json.loads(f.read_text(encoding="utf-8"))["k"] == 12
    with pytest.raises(ValueError):
        sr.save_policy({"foo": "bar"})            # 非白名单键
    with pytest.raises(ValueError):
        sr.save_policy({"dataset": "v9"})         # 数据集只能 v1 / v2
    with pytest.raises(ValueError):
        sr.save_policy({"k": 99})
    with pytest.raises(ValueError):
        sr.save_policy({"svm_model": "v3"})
    assert sr.load_policy()["k"] == 12            # 热加载生效
