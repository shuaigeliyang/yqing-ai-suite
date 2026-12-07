# -*- coding: utf-8 -*-
"""深查聚焦（融合判定 v4 · 阶段 B）契约测试：prior_label 为空时逐节点行为不变；非空时才聚焦。全程打桩不联网。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from src.nodes import _prior  # noqa: E402
from src.nodes import parse, search  # noqa: E402
from src.nodes.persona import should_run_persona  # noqa: E402

STATE = {"raw_text": "随便一条足够长的文本内容", "claimed_identity": "", "is_comment_section": False,
         "step_timings": {}}


def test_prior_helpers_are_noops_without_prior():
    s = dict(STATE)
    assert not _prior.prior_risk(s)
    assert _prior.parse_hint(s) == _prior.persona_hint(s) == _prior.verdict_hint(s) == ""
    assert _prior.extra_queries(s, [{"id": "C1", "text": "某地停电"}]) == []
    assert _prior.prior_risk({**STATE, "prior_label": "hotblood"}) is False      # 真诚过激：不聚焦
    assert _prior.prior_risk({**STATE, "prior_label": "instigator"}) is True


def test_persona_gate_runs_on_risk_prior_only():
    assert should_run_persona(dict(STATE)) == "skip"
    assert should_run_persona({**STATE, "prior_label": "normal"}) == "skip"
    assert should_run_persona({**STATE, "prior_label": "falseflag"}) == "run"
    assert should_run_persona({**STATE, "claimed_identity": "资深医生"}) == "run"


def test_parse_prompt_is_byte_identical_without_prior(monkeypatch):
    seen = []
    monkeypatch.setattr(parse, "chat_json", lambda system, user, temperature=0.1: seen.append(user) or {"claims": []})
    legacy = f"待分析信息：\n{STATE['raw_text']}\n\n"
    parse.parse_node(dict(STATE))
    assert seen[-1] == legacy                                   # v3 原提示词
    parse.parse_node({**STATE, "is_comment_section": True})
    assert seen[-1] == legacy + "注意：这是评论区样本（多条评论），逐条评论都可能含有上述三类内容。"
    parse.parse_node({**STATE, "prior_label": "falseflag"})
    assert seen[-1].startswith(legacy) and "身份声称" in seen[-1] and len(seen[-1]) > len(legacy)


def test_search_adds_rumor_probe_only_with_prior(monkeypatch):
    plan = {"plan": [{"claim_id": "C1", "queries": [{"perspective": "official", "query": "某地 停电 通知"},
                                                    {"perspective": "civil", "query": "某地 停电 实测"}]}]}
    monkeypatch.setattr(search, "chat_json", lambda system, user, temperature=0.1: plan)
    engines = []

    def fake_web_search(query, count=5, engine="waterfall"):
        engines.append((query, engine))
        return []
    monkeypatch.setattr(search, "web_search", fake_web_search)
    state = {**STATE, "claims": [{"id": "C1", "type": "fact", "text": "某地供电局发布停电通知"}]}
    search.search_node(dict(state))
    legacy = [e for _, e in engines]
    assert "so360" not in legacy and not any("谣言" in q for q, _ in engines)   # 老路径：不碰取证通道、不加辟谣检索
    engines.clear()
    search.search_node({**state, "prior_label": "instigator"})
    assert any(e == "so360" for _, e in engines)                              # 聚焦：取证走 so360 通道
    assert any("谣言 辟谣" in q and e == "so360" for q, e in engines)          # 聚焦：补辟谣定向检索


def test_run_analysis_default_state_has_no_prior(monkeypatch):
    import src.graph as G
    seen = []

    class _App:
        def invoke(self, state):
            seen.append(state)
            return {}
    monkeypatch.setattr(G, "build_graph", lambda: _App())
    G.run_analysis("文本", claimed_identity="", is_comment_section=False)
    assert "prior_label" not in seen[-1] and set(seen[-1]) == {
        "raw_text", "claimed_identity", "is_comment_section", "error", "step_timings"}   # v3 init_state 原样
    G.run_analysis("文本", prior_label="shill")
    assert seen[-1]["prior_label"] == "shill"
