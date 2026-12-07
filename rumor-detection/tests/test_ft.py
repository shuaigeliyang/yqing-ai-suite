# -*- coding: utf-8 -*-
"""v5 · 微调分类器信号（ft_screen）融合层接入测试。

核心纪律：best-effort——ft 信号缺失（未部署/推理失败/策略关）绝不挡主链路；
策略 on 时信号进并行池、进裁决材料、进输出字段（只增不改）。
全部用 monkeypatch 打桩，不依赖真实模型文件，跑得快。
"""
import pytest

from src import fusion
from src.fusion import _ft_signal, judge_input, rule_fuse


def test_ft_signal_returns_label_and_conf(monkeypatch):
    monkeypatch.setattr("src.ft_screen.ft_screen",
                        lambda t: {"ok": True, "label": "instigator", "confidence": 0.88})
    r = _ft_signal("某文本")
    assert r == {"label": "instigator", "confidence": 0.88}


def test_ft_signal_raises_when_not_ok(monkeypatch):
    """未部署 → 抛异常 → _run_stage 兜成 None（best-effort 的另一半）。"""
    monkeypatch.setattr("src.ft_screen.ft_screen",
                        lambda t: {"ok": False, "reason": "ft 模型未部署"})
    with pytest.raises(RuntimeError):
        _ft_signal("某文本")


def test_judge_input_includes_ft_line():
    text = "测试文本"
    joined = judge_input(text, "normal", 0.7, True, "normal", "理由", {"normal": 10},
                        {"label": "shill", "label_zh": "水军刷评", "signals": ["template_trace"],
                         "checkable": False, "queries": [], "reason": "r"},
                        [], "", ft={"label": "shill", "confidence": 0.81})
    assert "微调分类器：shill（水军刷评）；置信 0.81" in joined


def test_judge_input_ft_missing_line_is_honest():
    joined = judge_input("测试文本", "normal", 0.7, True, "normal", "理由", {}, None, [], "", ft=None)
    assert "微调分类器：缺失（未部署或推理未完成）" in joined


def test_ft_signal_gated_by_policy(monkeypatch):
    """策略 ft_screen=off → 不进并行池（futures 只有两条）。"""
    calls = []
    real_submit = fusion._POOL.submit

    def fake_submit(fn, *a, **kw):
        calls.append(a[0])
        return real_submit(fn, *a, **kw)

    import src.screen_rag as sr
    monkeypatch.setattr(fusion, "_POOL", type("P", (), {"submit": staticmethod(fake_submit)}))
    monkeypatch.setattr(sr, "load_policy", lambda force=False: {"k": 10, "ft_screen": "off"})
    monkeypatch.setattr(fusion, "load_policy", lambda: {"k": 10, "ft_screen": "off"})
    monkeypatch.setattr(fusion, "_initial",
                        lambda t: ({"ok": True, "raw_label": "normal", "confidence": 0.8,
                                    "knn_label": "normal", "reason": "r", "tier": "REVIEW", "route": "deep"}, {}))
    monkeypatch.setattr(fusion, "second_opinion", lambda t: None)
    monkeypatch.setattr(fusion, "load_index", lambda: None)
    box, timings = {}, {}
    fusion._first_stage("测试文本", box, timings)
    assert "ft_screen" not in calls


def test_ft_signal_runs_when_policy_on(monkeypatch):
    calls = []
    real_submit = fusion._POOL.submit

    def fake_submit(fn, *a, **kw):
        calls.append(a[0])
        return real_submit(fn, *a, **kw)

    import src.screen_rag as sr
    monkeypatch.setattr(fusion, "_POOL", type("P", (), {"submit": staticmethod(fake_submit)}))
    monkeypatch.setattr(sr, "load_policy", lambda force=False: {"k": 10, "ft_screen": "on"})
    monkeypatch.setattr(fusion, "load_policy", lambda: {"k": 10, "ft_screen": "on"})
    monkeypatch.setattr(fusion, "_initial",
                        lambda t: ({"ok": True, "raw_label": "normal", "confidence": 0.8,
                                    "knn_label": "normal", "reason": "r", "tier": "REVIEW", "route": "deep"}, {}))
    monkeypatch.setattr(fusion, "second_opinion", lambda t: None)
    monkeypatch.setattr(fusion, "load_index", lambda: None)
    monkeypatch.setattr(fusion, "_ft_signal", lambda t: {"label": "hotblood", "confidence": 0.66})
    box, timings = {}, {}
    fusion._first_stage("测试文本", box, timings)
    assert "ft_screen" in calls
    assert box.get("ft_screen") == {"label": "hotblood", "confidence": 0.66}


def test_rule_fuse_unchanged_by_ft():
    """规则层零改动（v5 纪律：新规则须 OOF 准入）——ft 信号不进 rule_fuse 签名。"""
    out = rule_fuse("normal", {"label": "shill", "signals": [], "checkable": False, "queries": []},
                    "absent", True, 0.9, "shill")
    assert out["label"] == "shill" and out["rule"] == "second_knn_agree"
