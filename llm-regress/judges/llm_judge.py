# -*- coding: utf-8 -*-
"""LLM-as-judge：管「软质量」（语义对不对、讲得好不好），rubric 打分带理由。

纪律：低温度、rubric 是唯一标准、score∈[0,1]、低于 min_score 判不过；
调用失败按 0 分记（评测器不能因为 judge 挂了就放过用例）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from llm_client import MODEL_NAME, chat_json  # noqa: E402

_SYSTEM = ("你是严格的 AI 应用质量评测判官，只输出 JSON 对象。"
           "打分客观中立，rubric 是唯一标准，与结论是否『好听』无关。")


def judge(case_id: str, rubric: str, actual, min_score: float = 0.6) -> dict:
    """对被测输出按 rubric 打分。返回 {score, reason, passed, judge_model}。"""
    payload = (json.dumps(actual, ensure_ascii=False, default=str)[:2000]
               if isinstance(actual, (dict, list)) else str(actual)[:2000])
    user = (f"用例 {case_id} 的被测系统输出：\n{payload}\n\n"
            f"评分标准（rubric）：\n{rubric}\n\n"
            '按 rubric 从 0 到 1 打分，输出 {"score": 0.0, "reason": "一句话扣分/得分点"}')
    try:
        r = chat_json(_SYSTEM, user)
        score = max(0.0, min(1.0, float(r.get("score", 0))))
        return {"score": round(score, 3), "reason": str(r.get("reason", ""))[:200],
                "min_score": min_score, "passed": score >= min_score,
                "judge_model": MODEL_NAME}
    except Exception as e:
        return {"score": 0.0, "reason": f"judge 调用失败：{e}"[:200],
                "min_score": min_score, "passed": False,
                "judge_model": MODEL_NAME, "error": True}
