# -*- coding: utf-8 -*-
"""规则判分引擎：管「硬指标」（字段/标签/必须含/必须不含/正则）。

零 LLM 成本、毫秒级、完全确定性——能上规则的一律上规则；
语义对不对、讲得好不好交给 llm_judge。
"""
import re


def eval_rule(rule: dict, actual) -> tuple:
    """按规则判定被测输出。返回 (passed, detail)。

    rule: {type: label_equals|in_set|contains|not_contains|regex, ...}
    actual: 被测输出（dict 取 label 字段；字符串取本身）
    """
    t = (rule or {}).get("type")
    got = actual.get("label") if isinstance(actual, dict) else str(actual)
    text = (json.dumps(actual, ensure_ascii=False)
            if isinstance(actual, dict) else str(actual))

    if t == "label_equals":
        gold = rule.get("gold")
        return got == gold, f"label={got} / gold={gold}"
    if t == "in_set":
        values = set(rule.get("values", []))
        return got in values, f"label={got} / 允许={sorted(values)}"
    if t == "contains":
        missing = [kw for kw in rule.get("keywords", []) if kw not in text]
        return (not missing,
                ("全部命中" if not missing else f"缺少关键词 {missing}"))
    if t == "not_contains":
        bad = [w for w in rule.get("keywords", []) if w in text]
        return (not bad, (f"出现禁词 {bad}" if bad else "无禁词"))
    if t == "regex":
        m = re.search(rule.get("pattern", ""), text)
        return bool(m), ("命中" if m else f"未匹配 /{rule.get('pattern')}/")
    return False, f"未知规则类型：{t}"


import json  # noqa: E402  （放底部避免顶部噪音；仅 dumps 用）
