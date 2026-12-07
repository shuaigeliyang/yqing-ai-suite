# -*- coding: utf-8 -*-
"""契约冒烟（P-D.2）：/engine/screen /engine/health 对 v1 响应 schema 逐字段对照——旧字段一个不能少。

不联网：rag_screen / health_info / history.record 全部打桩，只验契约与字段。
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
pytest.importorskip("httpx")

STUB = {"ok": True, "label": "baiter", "label_zh": "钓鱼提问", "confidence": 0.82, "warn": True,
        "route": "deep", "reason": "问句内嵌地域偏见", "engine": "检索ICL(k=10)+glm-5.3-flash",
        "neighbors": [{"label": "baiter", "text": "…", "score": 0.71}],
        "tier": "RISK_DIRECT", "raw_label": "baiter", "knn_label": "baiter", "knn_confidence": 0.6,
        "agree": True, "gated": False, "policy_version": "test"}
V1_SCREEN_FIELDS = ("ok", "label", "label_zh", "confidence", "warn", "route", "reason", "engine", "neighbors")
V1_HEALTH_FIELDS = ("status", "engine")


@pytest.fixture
def client(monkeypatch):
    import app_api
    monkeypatch.setattr(app_api, "rag_screen", lambda text, **kw: dict(STUB))
    monkeypatch.setattr(app_api.history, "record", lambda *a, **k: None)
    from fastapi.testclient import TestClient
    return TestClient(app_api.app)


def test_screen_contract_only_adds_fields(client):
    r = client.post("/engine/screen", json={"text": "不懂就问，为什么X地人素质都那么差？"})
    assert r.status_code == 200
    body = r.json()
    for f in V1_SCREEN_FIELDS:               # 旧字段一个不能少
        assert f in body, f"v1 字段丢失: {f}"
    for f in ("tier", "raw_label", "knn_label", "agree", "gated", "policy_version"):   # 新字段只增
        assert f in body, f"v3 新字段缺失: {f}"
    assert body["tier"] in ("NORMAL_FAST", "RISK_DIRECT", "REVIEW")


def test_screen_failure_is_200_with_ok_false(client, monkeypatch):
    import app_api

    def boom(text, **kw):
        raise RuntimeError("boom")
    monkeypatch.setattr(app_api, "rag_screen", boom)
    r = client.post("/engine/screen", json={"text": "随便一条足够长的文本内容"})
    assert r.status_code == 200 and r.json()["ok"] is False


def test_screen_rejects_short_text(client):
    assert client.post("/engine/screen", json={"text": "短"}).status_code == 422


def test_health_contract(client):
    r = client.get("/engine/health")
    assert r.status_code == 200
    body = r.json()
    for f in V1_HEALTH_FIELDS:
        assert f in body, f"v1 字段丢失: {f}"
    for f in ("dataset", "datasetRows", "indexRows", "indexState", "embedModel", "policyVersion",
              "gatedClasses", "model"):
        assert f in body, f"v3 自检字段缺失: {f}"


def test_config_endpoints(client, monkeypatch):
    import app_api
    g = client.get("/engine/config")
    assert g.status_code == 200 and g.json()["ok"] is True and "config" in g.json()
    monkeypatch.setattr(app_api, "ENGINE_ADMIN_TOKEN", "")
    assert client.put("/engine/config", json={"updates": {"k": 5}}).status_code == 403   # 未配口令 = 只读
    monkeypatch.setattr(app_api, "ENGINE_ADMIN_TOKEN", "secret-token")
    assert client.put("/engine/config", json={"updates": {"k": 5}}).status_code == 403   # 无头
    assert client.put("/engine/config", json={"updates": {"k": 5}},
                      headers={"X-Engine-Token": "wrong"}).status_code == 403
    monkeypatch.setattr(app_api, "save_policy", lambda u: {"k": u["k"], "policy_version": "x"})
    monkeypatch.setattr(app_api, "gated_classes", lambda pol=None: set())
    ok = client.put("/engine/config", json={"updates": {"k": 5}}, headers={"X-Engine-Token": "secret-token"})
    assert ok.status_code == 200 and ok.json()["config"]["k"] == 5
