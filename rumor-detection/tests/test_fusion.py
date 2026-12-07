# -*- coding: utf-8 -*-
"""融合判定 v4 单测（全程不联网）：映射表规则 / 三道护栏 / 编排升级门控 / 端点契约 / analyst_note 护栏。"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import src.fusion as F  # noqa: E402


def _init(raw, conf=0.8, agree=True, knn=None, tier="REVIEW", route="deep"):
    knn = knn or raw
    return {"ok": True, "label": raw, "label_zh": F.MOTIVE_ZH[raw], "confidence": conf, "warn": False,
            "route": route, "reason": "测试理由", "engine": "stub", "neighbors": [], "tier": tier,
            "raw_label": raw, "knn_label": knn, "knn_confidence": 0.6, "agree": agree, "gated": False,
            "policy_version": "test"}


def _second(label, queries=None):
    return {"label": label, "label_zh": F.MOTIVE_ZH[label], "signals": ["no_signal"], "checkable": bool(queries),
            "queries": queries or [], "reason": "测试"}


EV_DEBUNK = [{"id": "E1", "title": "高考辟谣: 白娅倩丢准考证 系虚假消息_新浪教育", "snippet": "白娅倩丢准考证的信息为虚假信息"},
             {"id": "E2", "title": "某地高考顺利结束", "snippet": "无关内容"}]


# ---------- 证据状态 ----------

def test_evidence_status_relevance_gate_then_debunk():
    q = ["白娅倩 准考证 谣言 辟谣"]
    assert F.evidence_status(EV_DEBUNK, q) == ("debunked", ["E1"], ["E1"])      # 相关 + 标题定性 → 证伪
    assert F.evidence_status(EV_DEBUNK, ["火车 盒饭 5元"]) == ("absent", [], [])  # 实体对不上 → 不算证据
    assert F.evidence_status(EV_DEBUNK, None) == ("absent", [], [])
    only_rel = [{"id": "E1", "title": "白娅倩准考证已物归原主", "snippet": "白娅倩 准考证"}]
    assert F.evidence_status(only_rel, q) == ("relevant", ["E1"], [])            # 相关但无定性 → 只升级不改判


# ---------- 映射表（规则版 v1） ----------

def test_rule_never_flips_on_evidence_only_escalates():
    """证据在场（相关 / 证伪 / 确证 / 争议）只升级裁决，绝不自动改判——正则分不清「在传谣」和「在谈谣」
    （dev 实测「命中辟谣→unclear」16 条改判只对 4 条）。"""
    for status in ("relevant", "debunked", "confirmed", "conflict"):
        for raw in ("normal", "hotblood", "instigator", "unclear"):
            r = F.rule_fuse(raw, _second(raw), status, True, 0.9, raw)
            assert r["label"] == raw and not r["flip"], (status, raw)
            assert r["needs_judge"], (status, raw)


def test_rule_absent_maintains_and_gates_judge():
    assert F.rule_fuse("hotblood", _second("hotblood"), "absent", True, 0.8, "hotblood") == {
        "label": "hotblood", "flip": False, "flip_reason": "", "flip_evidence": [], "needs_judge": False, "rule": ""}
    assert F.rule_fuse("hotblood", _second("instigator"), "absent", True, 0.8, "normal")["needs_judge"]    # 第二意见分歧
    # 两位 LLM 一致时，近邻不一致 / 低置信不再升级（dev：多升的 6% 没有净增益，只费时延）
    assert not F.rule_fuse("hotblood", _second("hotblood"), "absent", False, 0.5, "instigator")["needs_judge"]
    assert F.rule_fuse("hotblood", None, "absent", False, 0.8)["needs_judge"]      # 缺第二意见 + 近邻不一致
    assert F.rule_fuse("hotblood", None, "absent", True, 0.5)["needs_judge"]       # 缺第二意见 + 低置信
    assert not F.rule_fuse("hotblood", None, "absent", True, 0.8)["needs_judge"]   # 缺第二意见但初筛稳


def test_rule_second_knn_agreement_flips_without_judge():
    """规则层唯一允许的改判：第二意见与近邻投票同标、都反对初筛、初筛不是脏类。"""
    r = F.rule_fuse("normal", _second("hotblood"), "absent", True, 0.9, "hotblood")
    assert r["label"] == "hotblood" and r["flip"] and not r["needs_judge"]
    assert r["rule"] == "second_knn_agree" and "第二意见与近邻投票一致" in r["flip_reason"]
    for dirty in ("instigator", "baiter", "falseflag", "shill"):       # 初筛是脏类：降级是风险方向，交裁决
        r = F.rule_fuse(dirty, _second("normal"), "absent", True, 0.5, "normal")
        assert r["label"] == dirty and not r["flip"] and r["needs_judge"]
    # 近邻与第二意见不一致 → 不改判，升级
    r = F.rule_fuse("normal", _second("hotblood"), "absent", True, 0.9, "unclear")
    assert not r["flip"] and r["needs_judge"]


# ---------- 护栏 ----------

def test_note_guard_rejects_unknown_evidence_ids():
    assert F.clean_note("证据 E1 显示系谣言", {"E1", "E2"}) == ("证据 E1 显示系谣言", True)
    assert F.clean_note("证据 E9 显示系谣言", {"E1", "E2"}) == ("", False)       # 引用包外编号 → 整条作废
    assert F.clean_note("  ", {"E1"}) == ("", True)
    assert F._guard_refs(["E1", "e2", "E7", "E1"], {"E1", "E2"}) == ["E1", "E2"]


def test_judge_backing_guard_blocks_unbacked_flip(monkeypatch):
    """背书护栏：改判目标必须有第二意见或近邻投票至少一方同标——证据单独不足以改判。"""
    monkeypatch.setattr(F, "chat_json", lambda s, u, temperature=0.1: {
        "basis": "在谈一桩案件，不是在传谣", "final_label": "unclear", "flip": True,
        "flip_reason": "E5证伪同案身份传言", "flip_evidence": ["E1"], "evidence_absent": False, "analyst_note": "见 E1"})
    ev = [{"id": "E1", "title": "t", "snippet": "s"}]
    r = F.judge_fuse("normal", _second("normal"), "normal", ev, "材料")       # 两方都说 normal → 打回
    assert r["label"] == "normal" and not r["flip"] and r["guarded"] == "candidate"
    assert r["flip_reason"] == "" and r["flip_evidence"] == [] and r["note"] == "" and not r["note_valid"]
    assert r["basis"] == "在谈一桩案件，不是在传谣"                         # 依据仍留档，供审计回看
    ok = F.judge_fuse("normal", _second("unclear"), "normal", ev, "材料")    # 第二意见背书 → 放行
    assert ok["label"] == "unclear" and ok["flip"] and ok["guarded"] == "" and ok["note"] == "见 E1"
    ok = F.judge_fuse("normal", None, "unclear", ev, "材料")                 # 第二意见缺失：近邻背书即可
    assert ok["label"] == "unclear" and ok["flip"]
    keep = F.judge_fuse("unclear", _second("normal"), "normal", ev, "材料")  # 未改判：护栏不介入
    assert keep["label"] == "unclear" and not keep["flip"] and keep["guarded"] == "" and keep["note"] == "见 E1"


def test_judge_redline_blocks_risk_flip_without_second_opinion(monkeypatch):
    monkeypatch.setattr(F, "chat_json", lambda s, u, temperature=0.1: {
        "final_label": "instigator", "flip": True, "flip_reason": "挑动对立", "flip_evidence": ["E1"],
        "evidence_absent": True, "analyst_note": "见 E1"})
    ev = [{"id": "E1", "title": "t", "snippet": "s"}]
    r = F.judge_fuse("normal", _second("normal"), "normal", ev, "材料")       # 谁都没给 instigator → 背书护栏先打回
    assert r["label"] == "normal" and r["guarded"] == "candidate"
    r = F.judge_fuse("normal", _second("normal"), "instigator", ev, "材料")   # 近邻给了，但第二意见没给 → 红线打回
    assert r["label"] == "normal" and not r["flip"] and r["guarded"] == "redline" and r["note"] == ""
    ok = F.judge_fuse("normal", _second("instigator"), "normal", ev, "材料")  # 第二意见同标 → 放行
    assert ok["label"] == "instigator" and ok["flip"] and ok["guarded"] == "" and ok["note"] == "见 E1"


def test_judge_wild_label_raises(monkeypatch):
    monkeypatch.setattr(F, "chat_json", lambda s, u, temperature=0.1: {"final_label": "hacker"})
    with pytest.raises(ValueError):                          # 野标签不上线：抛异常 → 调用方回退规则版
        F.judge_fuse("normal", _second("normal"), "normal", [], "材料")


# ---------- 编排 ----------

@pytest.fixture
def wired(monkeypatch):
    """把所有外部依赖换成桩：索引 / 初筛 / 第二意见 / 取证 / 裁决。init 传 Exception 表示初筛失败。
    返回 calls，calls["judge"] 是裁决被调用的次数。"""
    calls = {"judge": 0}

    def install(init, second, evidence=None, judge=None):
        def _initial(text):
            if isinstance(init, Exception):
                raise init
            return init, {init["raw_label"]: 7, "unclear": 3}

        def _judge(system, user, temperature=0.1):
            calls["judge"] += 1
            if isinstance(judge, Exception):
                raise judge
            return judge
        monkeypatch.setattr(F, "load_index", lambda *a, **k: None)
        monkeypatch.setattr(F, "_initial", _initial)
        monkeypatch.setattr(F, "second_opinion", second)
        monkeypatch.setattr(F, "collect_evidence", lambda queries, max_items=6: evidence or [])
        monkeypatch.setattr(F, "chat_json", _judge)
        return calls
    return install


def test_fuse_triple_agreement_skips_judge(wired):
    calls = wired(_init("hotblood"), lambda text: _second("hotblood"))
    r = F.fuse("本来就人来人往还臭男人一堆，能好闻么")
    assert r["ok"] and r["final_label"] == "hotblood" and r["method"] == "rule" and not r["escalated"]
    assert calls["judge"] == 0                              # 三方一致：零额外 LLM
    assert r["confidence"] == F.CONF_TRIPLE_AGREE and r["analyst_note"] == ""


def test_fuse_disagreement_escalates_and_adopts_judge(wired):
    judge = {"basis": "针对北京人群体贴标签，属挑动对立", "final_label": "instigator", "flip": True,
             "flip_reason": "给北京人贴标签挑动对立", "flip_evidence": ["E3"], "evidence_absent": True,
             "analyst_note": "信号 escalation 明确"}
    # 近邻 = normal：只有第二意见反对初筛 → 升级裁决（近邻与第二意见同标的情况走规则 R1，见下）
    calls = wired(_init("hotblood", 0.6, agree=False, knn="normal"), lambda text: _second("instigator"), judge=judge)
    r = F.fuse("说实话北京人好欺负。因为不报团。")
    assert calls["judge"] == 1 and r["method"] == "judge" and r["escalated"]
    assert r["final_label"] == "instigator" and r["initial_label"] == "hotblood" and r["flip"]
    assert r["flip_evidence"] == []                         # E3 不在证据包里 → 护栏剔除
    assert r["analyst_note"].startswith(F.NOTE_PREFIX) and "escalation" in r["analyst_note"]
    assert r["confidence"] == F.CONF_FLIP_JUDGE and r["warn"] is True
    assert r["judge_basis"] == "针对北京人群体贴标签，属挑动对立" and r["needs_judge"]   # 先依据后结论，依据可回看
    assert '"basis"' in F.JUDGE_SYSTEM and F.JUDGE_SYSTEM.index('"basis"') < F.JUDGE_SYSTEM.index('"final_label"')


def test_fuse_rule_flip_skips_judge(wired):
    """第二意见与近邻投票一致反对初筛：规则层直接改判，不花裁决调用（dev：该子集规则 11 对 / 裁决 10 对）。"""
    calls = wired(_init("normal", 0.9, agree=False, knn="hotblood"), lambda text: _second("hotblood"))
    r = F.fuse("难道不觉得这个男的又禽兽又猥琐吗")
    assert calls["judge"] == 0 and r["method"] == "rule" and not r["escalated"]
    assert r["final_label"] == "hotblood" and r["flip"] and "第二意见与近邻投票一致" in r["flip_reason"]
    assert r["confidence"] == F.CONF_FLIP_RULE


def test_fuse_judge_failure_falls_back_to_rule(wired):
    calls = wired(_init("hotblood", 0.6, agree=False), lambda text: _second("instigator"),
                  judge=RuntimeError("GLM 调用连续失败"))
    r = F.fuse("随便一条足够长的文本内容")
    assert r["ok"] and r["method"] == "rule" and r["final_label"] == "hotblood" and not r["flip"]
    assert "judge" in r["errors"] and calls["judge"] == 1


def test_fuse_second_opinion_missing_still_works(wired):
    def boom(text):
        raise RuntimeError("content filter")
    calls = wired(_init("normal", 0.9), boom)
    r = F.fuse("随便一条足够长的文本内容")
    assert r["ok"] and r["final_label"] == "normal" and r["second_opinion"] is None
    assert "second_opinion" in r["errors"] and calls["judge"] == 0 and r["evidence_absent"]


def test_fuse_initial_failure_is_ok_false(wired):
    wired(RuntimeError("索引为空"), lambda text: _second("normal"))
    r = F.fuse("随便一条足够长的文本内容")
    assert r == {"ok": False, "error": "初筛失败：RuntimeError: 索引为空"}   # 连初筛都没有 → 如实报错


def test_fuse_judge_never_and_always(wired):
    judge = {"final_label": "hotblood", "flip": False, "flip_reason": "", "flip_evidence": [],
             "evidence_absent": True, "analyst_note": ""}
    calls = wired(_init("hotblood"), lambda text: _second("instigator"), judge=judge)
    r = F.fuse("随便一条足够长的文本内容", judge="never")     # 规则版：分歧也不升级
    assert calls["judge"] == 0 and r["method"] == "rule" and r["final_label"] == "hotblood"
    r = F.fuse("随便一条足够长的文本内容", judge="always")    # 恒升级
    assert calls["judge"] == 1 and r["method"] == "judge"


def test_fuse_evidence_forces_judge_never_rule_flip(wired):
    """命中辟谣的证据：规则不改判，但必须升级裁决；裁决说改才改（且目标须有近邻背书——证据单独不够）。"""
    ev = [{"id": "E1", "title": "辟谣!白娅倩丢准考证 系虚假消息", "url": "http://x", "snippet": "白娅倩 准考证", "source": "360搜索"}]
    q = ["白娅倩 准考证 谣言 辟谣"]
    judge = {"basis": "转发的是年年复发的谣言模板", "final_label": "unclear", "flip": True,
             "flip_reason": "证据证伪：转发的是已辟谣传言", "flip_evidence": ["E1"],
             "evidence_absent": False, "analyst_note": "E1 系北京辟谣平台通告"}
    calls = wired(_init("normal", 0.9, knn="unclear"), lambda text: _second("normal", q), evidence=ev, judge=judge)
    r = F.fuse("朋友捡到一个高考准考证，白娅倩，考点一中，请大家帮忙互相转发")
    assert calls["judge"] == 1 and r["method"] == "judge" and r["rule_label"] == "normal"   # 规则版维持，裁决改判
    assert r["final_label"] == "unclear" and r["flip"] and r["flip_evidence"] == ["E1"] and r["guarded"] == ""
    assert r["evidence_state"] == "debunked" and not r["evidence_absent"] and r["evidence"][0]["relevant"] is True
    assert r["confidence"] == F.CONF_FLIP_JUDGE and r["analyst_note"].endswith("E1 系北京辟谣平台通告")


def test_fuse_unbacked_judge_flip_is_reverted(wired):
    """裁决想改判、但第二意见与近邻都不支持目标 → 打回维持初筛，见解作废，guarded 留痕。"""
    judge = {"basis": "误把谈案当成传谣", "final_label": "unclear", "flip": True, "flip_reason": "证伪同案传言",
             "flip_evidence": [], "evidence_absent": True, "analyst_note": "见 E1"}
    calls = wired(_init("normal", 0.9), lambda text: _second("normal"), judge=judge)
    r = F.fuse("被杀的才是上海人，杀人贩可不是", judge="always")
    assert calls["judge"] == 1 and r["method"] == "judge" and r["final_label"] == "normal" and not r["flip"]
    assert r["guarded"] == "candidate" and r["flip_reason"] == "" and r["analyst_note"] == "" and not r["note_valid"]
    # 打回后按「三方一致」桶给置信（dev 校准口径：该桶含被打回的条目，实测 81.9%）；争议本身由 guarded 字段留痕
    assert r["confidence"] == F.CONF_TRIPLE_AGREE and r["judge_basis"] == "误把谈案当成传谣"


def test_fuse_evidence_unavailable_is_flagged(wired, monkeypatch):
    """取证通道全部熔断：无证据 ≠ 查无实据，必须留痕。"""
    monkeypatch.setattr(F, "search_chain_available", lambda: False)
    wired(_init("normal", 0.9), lambda text: _second("normal", ["白娅倩 准考证 谣言 辟谣"]), evidence=[])
    r = F.fuse("朋友捡到一个高考准考证，白娅倩，考点一中，请大家帮忙互相转发")
    assert r["evidence_absent"] and r["evidence_unavailable"] and "熔断" in r["errors"]["evidence_unavailable"]
    monkeypatch.setattr(F, "search_chain_available", lambda: True)
    r = F.fuse("朋友捡到一个高考准考证，白娅倩，考点一中，请大家帮忙互相转发")
    assert r["evidence_absent"] and not r["evidence_unavailable"]


def test_fuse_short_text():
    assert F.fuse("短") == {"ok": False, "error": "文本为空或过短（至少 4 字）"}


def test_route_passthrough_and_history_payload(wired):
    judge = {"final_label": "normal", "flip": False, "flip_reason": "", "flip_evidence": [],
             "evidence_absent": True, "analyst_note": "无异常"}
    wired(_init("normal", 0.9, tier="NORMAL_FAST", route="fast"),
          lambda text: _second("hotblood"), judge=judge)
    r = F.fuse("随便一条足够长的文本内容")
    assert r["tier"] == "NORMAL_FAST" and r["route"] == "fast"   # 路由不因融合改变
    payload = F.history_payload(r)
    text = json.dumps(payload, ensure_ascii=False)
    assert len(text) < 8000 and json.loads(text)["final_label"] == "normal"
    assert payload["analyst_note"] == r["analyst_note"] and "knn_hist" not in payload


# ---------- 端点契约 ----------

def test_fusion_endpoint_contract(monkeypatch):
    pytest.importorskip("httpx")
    import app_api
    canned = {"ok": True, "final_label": "unclear", "initial_label": "normal", "flip": True, "flip_reason": "证据证伪",
              "flip_evidence": ["E1"], "evidence_absent": False, "analyst_note": F.NOTE_PREFIX + "：测试",
              "evidence": [{"id": "E1", "title": "t", "url": "u", "snippet": "s", "relevant": True}],
              "label": "unclear", "confidence": 0.75, "warn": False, "method": "rule", "tier": "REVIEW",
              "route": "deep", "initial": {"raw_label": "normal", "tier": "REVIEW", "route": "fast"},
              "second_opinion": None, "timings": {"total": 1.0}, "fusion_version": "v4.0"}
    seen = {}

    def fake_fuse(text, **kw):
        seen["kw"] = kw
        return dict(canned)

    def fake_record(*args, **kwargs):
        seen["rec"] = args
    monkeypatch.setattr(app_api, "fuse", fake_fuse)
    monkeypatch.setattr(app_api.history, "record", fake_record)
    from fastapi.testclient import TestClient
    client = TestClient(app_api.app)
    r = client.post("/engine/fusion", json={"text": "随便一条足够长的文本内容", "depth": "fast", "judge": "auto"})
    assert r.status_code == 200 and r.json()["ok"] is True
    for f in ("final_label", "initial_label", "flip", "flip_reason", "flip_evidence", "evidence_absent",
              "analyst_note", "evidence"):
        assert f in r.json(), f"融合输出字段缺失: {f}"
    assert r.json()["tier"] == "REVIEW"                            # 路由透传初筛
    args = seen["rec"]
    assert args[0] == "fusion" and args[2] == "unclear" and args[5]["final_label"] == "unclear"
    assert args[5]["initial"]["tier"] == "REVIEW"                  # 落库用精简 payload
    assert seen["kw"] == {"depth": "fast", "judge": "auto", "evidence": True, "claimed_identity": "",
                          "is_comment_section": False}


def test_fusion_endpoint_rejects_bad_params(monkeypatch):
    pytest.importorskip("httpx")
    import app_api
    monkeypatch.setattr(app_api, "fuse", lambda text, **kw: {"ok": True})
    from fastapi.testclient import TestClient
    client = TestClient(app_api.app)
    assert client.post("/engine/fusion", json={"text": "随便一条足够长的文本内容", "depth": "x"}).status_code == 422
    assert client.post("/engine/fusion", json={"text": "随便一条足够长的文本内容", "judge": "y"}).status_code == 422
    assert client.post("/engine/fusion", json={"text": "短"}).status_code == 422


def test_fusion_endpoint_exception_is_200_ok_false(monkeypatch):
    pytest.importorskip("httpx")
    import app_api

    def boom(text, **kw):
        raise RuntimeError("boom")
    monkeypatch.setattr(app_api, "fuse", boom)
    from fastapi.testclient import TestClient
    r = TestClient(app_api.app).post("/engine/fusion", json={"text": "随便一条足够长的文本内容"})
    assert r.status_code == 200 and r.json()["ok"] is False


def test_old_paths_have_no_prior_label():
    """/engine/deep 的请求模型不带 prior_label：老深查路径不聚焦，行为不变。"""
    import app_api
    assert "prior_label" not in app_api.DeepReq.model_fields
    assert "prior_label" not in app_api.ScreenReq.model_fields
