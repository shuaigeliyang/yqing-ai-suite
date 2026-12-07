# -*- coding: utf-8 -*-
"""检测引擎 REST 服务：算法能力 + 检测控制台（SPA）。

架构定位（同源叙事）：Python 算法引擎服务化，Java 业务平台通过 REST 编排调用——
  Java(工单/审核/大屏) --HTTP--> app_api.py(FastAPI) --> screen_rag / graph 五节点 / fusion 融合判定

本服务同时承载「检测控制台」单页应用（static/，Vue3 + ECharts）：
  登录（代理③平台账号，服务间验证）/ 初筛 / 深查 / 批量检测 / 历史记录(SQLite) / 统计页

端点：/engine/screen 初筛 · /engine/batch 批量初筛 · /engine/deep 深查 · /engine/fusion 融合判定（v4）
      /engine/health /engine/config /engine/metrics /engine/history*
/engine/screen 与 /engine/deep 两条老路径的行为不因 v4 改变（108 门禁与平台联调打的是它们）。

启动：D:/ano/envs/venv_ml/Scripts/python.exe -m uvicorn app_api:app --host 127.0.0.1 --port 8300
"""
import json
import os
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, Header, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src import history
from src.fusion import DEPTH_DEEP, DEPTH_FAST, JUDGE_ALWAYS, JUDGE_AUTO, JUDGE_NEVER, fuse, history_payload
from src.graph import run_analysis
from src.screen_rag import (METRICS_FILE, POLICY_EDITABLE, gated_classes, health_info, load_policy,
                            rag_screen, save_policy)

PLATFORM_URL = os.environ.get("PLATFORM_URL", "http://127.0.0.1:8400")
# 配置写入口令：未设置则 PUT /engine/config 一律 403（默认只读，最小权限）
ENGINE_ADMIN_TOKEN = os.environ.get("ENGINE_ADMIN_TOKEN", "").strip()

app = FastAPI(title="舆情检测引擎", version="3.0")

history.init()   # SQLite 建表（幂等）


class ScreenReq(BaseModel):
    text: str = Field(min_length=4, max_length=2000)


class DeepReq(BaseModel):
    text: str = Field(min_length=4, max_length=2000)
    claimed_identity: str = ""
    is_comment_section: bool = False


class FusionReq(BaseModel):
    text: str = Field(min_length=4, max_length=2000)
    depth: str = "fast"          # fast（秒级，默认）| deep（完整深查，分钟级，转人工队列异步用）
    judge: str = "auto"          # auto（规则判存疑才升级）| always（恒升级）| never（纯规则版，零额外 LLM）
    evidence: bool = True        # fast 档是否联网取证
    claimed_identity: str = ""
    is_comment_section: bool = False


class BatchReq(BaseModel):
    texts: list[str] = Field(max_length=50)
    caller: str = "batch"


class LoginReq(BaseModel):
    username: str
    password: str


class ConfigReq(BaseModel):
    updates: dict = Field(default_factory=dict)


# ---------- 控制台门面 ----------

@app.get("/", include_in_schema=False)
def root():
    return FileResponse(os.path.join(os.path.dirname(__file__), "static", "index.html"))


# ---------- 认证（代理③平台账号：引擎不自管密码，账号中心唯一） ----------

@app.post("/api/auth/login", include_in_schema=True)
def login(req: LoginReq):
    """代理到业务平台的账号中心（单点登录的轻量形态）。平台不可达时允许离线体验模式。"""
    body = json.dumps({"username": req.username, "password": req.password}).encode("utf-8")
    r = urllib.request.Request(PLATFORM_URL + "/api/auth/login", data=body,
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"code": 1, "msg": f"平台不可达（{str(e)[:60]}），可使用离线体验模式"}


# ---------- 核心检测能力 ----------

@app.get("/engine/health")
def health():
    """健康探针（③平台 / ④日报 / ②门禁都在消费）。v3 只增字段：索引规模 / 嵌入引擎 / 策略版本。
    纪律：探针必须快——不在这里触发嵌入探测或建索引，未就绪如实报 indexState=cold。"""
    info = {"status": "up", "engine": "rumor-screen"}
    try:
        info.update(health_info())
    except Exception as e:
        info["selfCheck"] = f"unavailable: {str(e)[:80]}"
    return info


@app.get("/engine/config")
def get_config():
    pol = load_policy()
    return {"ok": True, "config": pol, "editable": list(POLICY_EDITABLE),
            "gatedClasses": sorted(gated_classes(pol)), "writable": bool(ENGINE_ADMIN_TOKEN)}


@app.put("/engine/config")
def put_config(req: ConfigReq, x_engine_token: str = Header(default="", alias="X-Engine-Token")):
    """策略热更新（小助手「策略顾问 → 一键调优」的落点）。需 X-Engine-Token，未配置口令则只读。"""
    if not ENGINE_ADMIN_TOKEN or x_engine_token != ENGINE_ADMIN_TOKEN:
        return JSONResponse(status_code=403, content={"ok": False, "error": "需要 X-Engine-Token（引擎 .env 的 ENGINE_ADMIN_TOKEN）"})
    try:
        pol = save_policy(req.updates or {})
    except (ValueError, TypeError) as e:
        return JSONResponse(status_code=422, content={"ok": False, "error": str(e)})
    return {"ok": True, "config": pol, "gatedClasses": sorted(gated_classes(pol))}


@app.get("/engine/metrics")
def metrics():
    """最近一次评测的成绩单（逐类 F1 / 门槛阈值选定）——小助手做「如何检验得更准」的证据包。"""
    if not os.path.exists(METRICS_FILE):
        return {"ok": False, "error": "尚无评测产物（先跑 eval_v2.py --deploy）"}
    with open(METRICS_FILE, encoding="utf-8") as f:
        return {"ok": True, **json.load(f)}


@app.post("/engine/screen")
def screen(req: ScreenReq):
    """动机初筛（检索增强 ICL，秒级）。任何异常都返回 200+ok=false，由调用方决定降级。"""
    try:
        r = rag_screen(req.text)
        history.record("screen", req.text, r.get("label"), r.get("confidence"),
                       bool(r.get("warn")), r, caller="api")
        return {"ok": True, **r}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}


def _screen_one(text: str, caller: str) -> dict:
    try:
        r = rag_screen(text)
        history.record("screen", text, r.get("label"), r.get("confidence"),
                       bool(r.get("warn")), r, caller=caller)
        return {"text": text, "ok": True, "label": r.get("label"),
                "label_zh": r.get("label_zh"), "confidence": r.get("confidence"),
                "warn": bool(r.get("warn")), "reason": (r.get("reason") or "")[:80],
                "tier": r.get("tier"), "raw_label": r.get("raw_label")}
    except Exception as e:
        return {"text": text, "ok": False, "error": str(e)[:120]}


@app.post("/engine/batch")
def batch(req: BatchReq):
    """批量初筛：多线程并发（IO 密集），逐条落历史，返回明细 + 动机汇总。"""
    texts = [t.strip() for t in req.texts if t and len(t.strip()) >= 4][:50]
    if not texts:
        return {"ok": False, "error": "没有有效文本（每条至少 4 字）"}
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(lambda t: _screen_one(t, req.caller), texts))
    labels = Counter(r.get("label_zh") or r.get("label") or "失败" for r in rows if r.get("ok"))
    return {"ok": True, "rows": rows, "total": len(rows),
            "warnCount": sum(1 for r in rows if r.get("warn")),
            "labelSummary": dict(labels)}


@app.post("/engine/deep")
def deep(req: DeepReq):
    """事实深查（五节点流水线，分钟级）。Java 侧建议异步调用。"""
    try:
        state = run_analysis(req.text, claimed_identity=req.claimed_identity,
                             is_comment_section=req.is_comment_section)
        fv = state.get("final_verdict", {})
        conf = {"high": 0.9, "medium": 0.6, "low": 0.3}.get(str(fv.get("confidence")), 0.3)
        history.record("deep", req.text, fv.get("label"), conf,
                       str(fv.get("label")) in ("疑似造谣", "疑似反串"), fv, caller="api")
        return {"ok": bool(fv), "final_verdict": fv, "summary": state.get("summary", "")}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}


@app.post("/engine/fusion")
def fusion(req: FusionReq):
    """融合判定 v4：初筛 × 取证 → 七类终判 + flip 留痕 + 证据包 + analyst_note。

    /engine/screen、/engine/deep 两条老路径不受影响（本端点独立，不传 prior_label 给老深查）。
    路由纪律：tier / route 原样透传初筛结论——融合武装的是转人工队列，不碰自动放行通道。
    任何异常都返回 200+ok=false，由调用方决定降级。"""
    if req.depth not in (DEPTH_FAST, DEPTH_DEEP) or req.judge not in (JUDGE_AUTO, JUDGE_ALWAYS, JUDGE_NEVER):
        return JSONResponse(status_code=422,
                            content={"ok": False, "error": "depth 只能是 fast / deep，judge 只能是 auto / always / never"})
    try:
        r = fuse(req.text, depth=req.depth, judge=req.judge, evidence=req.evidence,
                 claimed_identity=req.claimed_identity, is_comment_section=req.is_comment_section)
        if r.get("ok"):
            history.record("fusion", req.text, r.get("label"), r.get("confidence"),
                           bool(r.get("warn")), history_payload(r), caller="api")
        return r
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}


# ---------- 历史与统计 ----------

@app.get("/engine/history")
def history_list(kind: str | None = Query(default=None),
                 label: str | None = Query(default=None),
                 page: int = Query(default=1, ge=1),
                 size: int = Query(default=15, ge=1, le=100)):
    return history.query(kind, label, page, size)


@app.get("/engine/history/summary")
def history_summary():
    return history.summary(days=7)


# ---------- 前端静态资源 ----------

_STATIC = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=_STATIC), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8300)
