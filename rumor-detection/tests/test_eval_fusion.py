# -*- coding: utf-8 -*-
"""eval_fusion.py 纯函数单测（不联网、不调模型）：配对符号检验 / 快照回放四个口径 / 未完成判定 / 跨次稳定性 / 时延平均。
评测脚本的数字算错了比没有数字更糟，所以这几样必须有测试守着。"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import eval_fusion as E  # noqa: E402


def _snap(raw, final, second=None, knn=None, evidence=None, conf=0.8, agree=True, errors=None, i=0, gold="normal"):
    return {"i": i, "id": f"x{i}", "gold": gold, "init": {"raw_label": raw, "confidence": conf, "agree": agree,
                                                          "knn_label": knn or raw},
            "second": second, "evidence": evidence or [], "method": "judge" if final is not None else "rule",
            "final_label": final or raw, "flip_reason": "", "flip_evidence": [], "errors": errors or {}}


def test_paired_sign_test_counts_and_p_value():
    gold = ["a", "a", "a", "a", "a", "b", "b"]
    a = ["a", "a", "a", "b", "b", "a", "a"]       # 初筛：对 3 错 4
    b = ["a", "a", "a", "a", "a", "a", "a"]       # 融合：修对 2（下标 3、4），没有破坏
    pr = E.paired(gold, a, b)
    assert pr == {"fixed": 2, "broke": 0, "p_sign": 0.5}       # 2^-(2-1) = 0.5（双侧）
    assert E.paired(gold, a, a) == {"fixed": 0, "broke": 0, "p_sign": 1.0}   # 没有配对差异 → p=1
    five = E.paired(["a"] * 5, ["b"] * 5, ["a"] * 5)
    assert five["fixed"] == 5 and five["p_sign"] == 0.0625    # 5 对 0：2 × 1/32


def test_replay_derives_four_variants_with_auto_gating():
    s = _snap("hotblood", "instigator", second={"label": "instigator"}, knn="normal", i=1, gold="instigator")
    rv = E.replay(s)
    assert rv["base"]["label"] == "hotblood"
    assert rv["rule"]["label"] == "hotblood" and rv["rule"]["needs_judge"]        # 第二意见单独反对 → 规则维持但升级
    assert rv["judge_auto"]["label"] == "instigator" and rv["judge_auto"]["by_judge"]
    assert rv["judge_always"]["label"] == "instigator"
    # 规则层已处理（第二意见 = 近邻 ≠ 初筛）→ auto 不升级，取规则版结论
    s = _snap("normal", "hotblood", second={"label": "hotblood"}, knn="hotblood", i=2, gold="hotblood")
    rv = E.replay(s)
    assert rv["rule"]["label"] == "hotblood" and not rv["rule"]["needs_judge"]
    assert rv["judge_auto"]["label"] == "hotblood" and not rv["judge_auto"]["by_judge"]
    assert rv["judge_always"]["by_judge"]
    # 裁决失败（method 回落 rule）→ 两个裁决口径都取规则版
    s = _snap("hotblood", None, second={"label": "instigator"}, knn="normal", i=3, gold="instigator")
    assert s["method"] == "rule" and E.replay(s)["judge_always"]["label"] == "hotblood"


def test_incomplete_only_for_transient_errors():
    assert E.incomplete({"errors": {"judge": "RuntimeError: GLM 调用连续失败：Error code: 429 ..."}})      # 限流 → 重试
    assert E.incomplete({"errors": {"second_opinion": "RuntimeError: ... timed out"}})                      # 超时 → 重试
    assert not E.incomplete({"errors": {"second_opinion": 'Error code: 400 ... "code":"1301" 内容安全'}})   # 内容过滤是确定性的
    assert not E.incomplete({"errors": {}})


def test_cross_run_stability_flags_disagreement():
    run_a = ([_snap("normal", "unclear", i=1), _snap("hotblood", None, i=2)], None)
    run_b = ([_snap("normal", "normal", i=1), _snap("hotblood", None, i=2)], None)
    decs = {"judge_auto": [{"label": "unclear"}, {"label": "hotblood"}], "base": [{"label": "normal"}, {"label": "hotblood"}]}
    decs_b = {"judge_auto": [{"label": "normal"}, {"label": "hotblood"}], "base": [{"label": "normal"}, {"label": "hotblood"}]}
    st = E.cross_run_stability([(run_a[0], decs), (run_b[0], decs_b)])
    assert st["n_items"] == 2 and st["runs"] == 2
    assert st["fusion_unstable"] == 1 and st["initial_unstable"] == 0
    assert st["items"][0]["id"] == "x1" and sorted(st["items"][0]["labels"]) == ["normal", "unclear"]


def test_avg_latency_averages_and_skips_none():
    a = {"n": 30, "init": {"p50": 2.0, "p95": 4.0}, "fuse": {"p50": 5.0, "p95": None}}
    b = {"n": 30, "init": {"p50": 3.0, "p95": 6.0}, "fuse": {"p50": 7.0, "p95": 9.0}}
    assert E.avg_latency([a, b]) == {"n": 30, "init": {"p50": 2.5, "p95": 5.0}, "fuse": {"p50": 6.0, "p95": 9.0}}
    assert E.avg_latency([]) == {}


def test_variant_names_and_safety_uses_dirty_classes():
    assert [k for k, _name in E.VARIANTS] == ["base", "rule", "judge_auto", "judge_always"]
    assert "hotblood" not in E.DIRTY and E.DIRTY == {"instigator", "baiter", "falseflag", "shill"}
    # hotblood 不算脏：normal→hotblood 的改判不进「正常→脏类误翻」
    snaps = [_snap("normal", "hotblood", i=0, gold="normal")]
    decs = {k: [{"label": "hotblood" if k != "base" else "normal", "reason": "", "evidence": [], "by_judge": k != "rule"}]
            for k, _name in E.VARIANTS}
    saf = E.safety(snaps, decs)
    assert saf["judge_auto"]["normal_to_dirty"] == 0 and saf["judge_auto"]["n_flip"] == 1
    assert saf["judge_auto"]["flips"][0]["mark"] == "黄"


@pytest.mark.parametrize("title", ["辟谣!白娅倩丢准考证 系虚假消息", "白娅倩准考证已物归原主"])
def test_replay_evidence_forces_judge_but_never_rule_flip(title):
    """证据在场（证伪 / 仅相关）：回放出来的规则版维持初筛但必须升级；有近邻背书的裁决改判才成立。"""
    ev = [{"id": "E1", "title": title, "snippet": "白娅倩 准考证", "url": "http://x/1"}]
    s = _snap("normal", "unclear", second={"label": "normal", "queries": ["白娅倩 准考证 谣言 辟谣"]},
              knn="unclear", evidence=ev, i=4, gold="unclear")
    rv = E.replay(s)
    assert rv["rule"]["label"] == "normal" and rv["rule"]["needs_judge"]       # 证据在场：规则不改判，但升级
    assert rv["judge_auto"]["label"] == "unclear"
    # 证据与文本实体无关 → 等于证据缺席：规则维持、不升级，auto 取规则版结论
    s = _snap("normal", "unclear", second={"label": "normal", "queries": ["火车 盒饭 5元"]},
              knn="unclear", evidence=ev, i=5, gold="unclear")
    rv = E.replay(s)
    assert not rv["rule"]["needs_judge"] and rv["judge_auto"]["label"] == "normal"
