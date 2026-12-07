# -*- coding: utf-8 -*-
"""轻量 GLM 客户端（LLM-judge 用）。

设计复用项目① chat_json 的实测经验：低温度 + 强制 JSON + 三层容错 + 有限重试；
Key 只从本目录 .env 读（与项目① 同一智谱账号，flash 套餐内零现金成本）。
"""
import json
import os
import re
import time

from dotenv import load_dotenv

_ROOT = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(_ROOT, ".env"))
MODEL_NAME = os.environ.get("ZHIPUAI_MODEL", "glm-5.3-flash")  # 与项目①同名同默认


def _extract_json(text: str):
    """三层容错：直接解析 -> 剥 markdown 代码块 -> 正则截取最外层 {}。"""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r"```(?:json)?\s*(.+?)\s*```", text, re.S)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass
    raise ValueError(f"模型未返回合法 JSON：{text[:120]}...")


def chat_json(system: str, user: str, temperature: float = 0.1) -> dict:
    from zhipuai import ZhipuAI

    api_key = os.environ.get("ZHIPUAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("未配置 ZHIPUAI_API_KEY（llm-regress/.env）")
    client = ZhipuAI(api_key=api_key)
    last_err = None
    for attempt in range(3):
        try:
            resp = client.chat.completions.create(
                model=MODEL_NAME,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}],
                temperature=temperature,
                response_format={"type": "json_object"},
                extra_body={"thinking": {"type": "disabled"}},  # 判官不需要长思考（实测提速 ~7x）
            )
            return _extract_json(resp.choices[0].message.content)
        except Exception as e:
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"GLM 调用连续失败：{last_err}")
