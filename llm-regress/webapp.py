# -*- coding: utf-8 -*-
"""llm-regress 门禁可视化大盘：把 CLI 报告变成可交互看板。

启动（llm-regress 目录下，与 runner 同 venv）：
  python -m uvicorn webapp:app --host 127.0.0.1 --port 8600

数据来源：reports/ 下的 .json 副产物（新报告自动生成）与历史 .md（正则解析），
一键运行按钮走 subprocess 调 runner.py（TARGET 可切 rag/svm，做退化注入演示）。
"""
import json
import os
import re
import subprocess
import sys
import threading
import time

import yaml
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = os.path.dirname(os.path.abspath(__file__))
REPORTS = os.path.join(ROOT, "reports")
CASES = os.path.join(ROOT, "cases")
FEEDBACK_FILE = os.path.join(CASES, "feedback_suite.yaml")   # 线上人工复核回流（由控制面写入）
BASE_SUITES = ("motive", "golden", "feedback")
_feedback_lock = threading.Lock()

app = FastAPI(title="LLM 回归评测门禁大盘", version="1.2")

_ICON = {"🔴退化": "regressed", "🟢提升": "improved", "🆕新增": "new",
         "⬜": "still_pass", "⬜挂": "still_fail"}


def _parse_md(path: str) -> dict:
    """解析历史 .md 报告（render_report 的输出格式稳定，正则可靠）。"""
    text = open(path, encoding="utf-8").read()
    out: dict = {"fingerprint": {}, "stats": {}}
    m = re.search(r"# LLM 回归评测报告 · (.+)", text)
    out["created_at"] = m.group(1) if m else "?"
    m = re.search(r"```json\n(\{.*?\})\n```", text, re.S)
    if m:
        try:
            out["fingerprint"] = json.loads(m.group(1))
        except Exception:
            pass
    m = re.search(r"- 通过 \*\*(\d+)/(\d+)\*\*（([\d.]+%)）", text)
    out["stats"].update({"pass": int(m.group(1)), "total": int(m.group(2)),
                         "pass_rate": m.group(3)} if m else {"pass": 0, "total": 0, "pass_rate": "-"})
    for key, word in (("regressed", "退化"), ("improved", "提升"), ("new", "新增"), ("still", "持平")):
        m = re.search(rf"[🔴🟢🆕⬜]\s*{word}\s*\**(\d+)\**", text)
        out["stats"][key] = int(m.group(1)) if m else 0
    rows, in_detail = [], False
    for line in text.splitlines():
        if line.startswith("## 全量明细"):
            in_detail = True
            continue
        if in_detail and line.startswith("| "):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) >= 6 and cells[0] in _ICON:
                rows.append({"status": _ICON[cells[0]], "id": cells[1],
                             "tags": [t for t in cells[2].split(",") if t],
                             "label": cells[4], "dur": cells[5], "input": cells[3]})
    out["rows"] = rows
    return out


def _load(path: str) -> dict:
    if path.endswith(".json"):
        d = json.load(open(path, encoding="utf-8"))
        rate = d.get("stats", {}).get("pass_rate")
        if isinstance(rate, float):
            d["stats"]["pass_rate"] = f"{rate:.1%}"
        d["rows"] = [{"status": r["status"], "id": r["id"],
                      "tags": r.get("tags", []), "label": str(r.get("label")),
                      "dur": str(r.get("dur_s", "")),
                      "input": (r.get("input") or "")[:50]} for r in d.get("results", [])]
    else:
        d = _parse_md(path)
    d["file"] = os.path.basename(path)
    return d


def _suite_names() -> tuple:
    """suite 名动态发现：cases/*.yaml 的 suite 字段（新 drops 进来的扩容套件无需改代码）+ all。"""
    names = set(BASE_SUITES)
    if os.path.isdir(CASES):
        for fn in os.listdir(CASES):
            if fn.endswith((".yaml", ".yml")):
                try:
                    d = yaml.safe_load(open(os.path.join(CASES, fn), encoding="utf-8")) or {}
                except Exception:
                    continue
                if d.get("suite"):
                    names.add(str(d["suite"]))
    return tuple(sorted(names)) + ("all",)


@app.get("/api/reports")
def list_reports():
    items = []
    for fn in os.listdir(REPORTS):
        if fn.endswith((".md", ".json")):
            try:
                d = _load(os.path.join(REPORTS, fn))
                d["mtime"] = os.path.getmtime(os.path.join(REPORTS, fn))
                d["n_rows"] = len(d["rows"])
                d.pop("rows", None)
                items.append(d)
            except Exception:
                pass
    items.sort(key=lambda x: -x["mtime"])
    # 同一时间戳的 .md/.json 只留一份（优先 json，排序在前）
    seen, out = set(), []
    for it in items:
        key = os.path.splitext(it["file"])[0]
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return {"code": 0, "data": out}


@app.get("/api/report/{fn}")
def report_detail(fn: str):
    path = os.path.join(REPORTS, os.path.basename(fn))
    if not os.path.exists(path):
        return {"code": 1, "msg": "报告不存在"}
    return {"code": 0, "data": _load(path)}


class RunReq(BaseModel):
    target: str = "svm"
    limit: int = 5
    suite: str = "motive"     # motive(默认，演示退化) | golden | feedback(线上复核回流)


@app.post("/api/run")
def run(req: RunReq):
    """一键跑一轮（subprocess 调 runner；TARGET 注入做退化演示）。"""
    if req.target not in ("rag", "svm"):
        return {"code": 1, "msg": "target 只支持 rag / svm"}
    if req.suite not in _suite_names():
        return {"code": 1, "msg": "suite 只支持 " + " / ".join(_suite_names())}
    limit = str(max(1, min(req.limit, 200))) if req.limit else "0"
    env = {**os.environ, "TARGET": req.target}
    try:
        r = subprocess.run(
            [sys.executable, os.path.join(ROOT, "runner.py"),
             "--suite", req.suite, "--limit", limit],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
        rc, log = r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        rc, log = -1, "运行超时（>600s）"
    return {"code": 0, "data": {"rc": rc, "gate_blocked": rc == 1,
                                "suite": req.suite, "target": req.target,
                                "report": _latest_report(req.suite),
                                "summary": _summary(_latest_report(req.suite)),
                                "log": log[-2000:]}}


def _summary(report: dict | None) -> dict | None:
    if not report:
        return None
    return {k: report.get(k) for k in ("total", "pass", "regressed", "new", "new_failed", "pass_rate")}


def _new_failed_of(report: dict | None) -> int:
    return int((report or {}).get("new_failed") or 0)


# ---------------- 数据飞轮：线上复核 → 回归用例 ----------------

class FeedbackCase(BaseModel):
    id: str = Field(min_length=3, max_length=80)
    input: str = Field(min_length=1, max_length=2000)
    gold: str = Field(min_length=1, max_length=32)
    tags: list[str] = []
    note: str = ""


class FeedbackBatch(BaseModel):
    source: str = "platform"
    cases: list[FeedbackCase]


def _load_feedback() -> dict:
    if not os.path.exists(FEEDBACK_FILE):
        return {"suite": "feedback",
                "description": "线上人工复核回流用例（控制面 FeedbackSync 写入；勿手改，幂等 upsert）",
                "cases": []}
    with open(FEEDBACK_FILE, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    doc.setdefault("suite", "feedback")
    doc.setdefault("cases", [])
    return doc


def _save_feedback(doc: dict) -> None:
    os.makedirs(CASES, exist_ok=True)
    tmp = FEEDBACK_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False, width=1000)
    os.replace(tmp, FEEDBACK_FILE)   # 原子替换：runner 并发读取不会读到半截文件


def _latest_report(suite: str | None = None) -> dict | None:
    best = None
    if os.path.isdir(REPORTS):
        for fn in os.listdir(REPORTS):
            if not fn.endswith(".json"):
                continue
            p = os.path.join(REPORTS, fn)
            try:
                d = json.load(open(p, encoding="utf-8"))
            except Exception:
                continue
            if suite and d.get("suite") != suite:
                continue
            if best is None or os.path.getmtime(p) > best[0]:
                st = d.get("stats", {})
                best = (os.path.getmtime(p), {"file": fn, "created_at": d.get("created_at"),
                                               "suite": d.get("suite"), "fingerprint": d.get("fingerprint"),
                                               **{k: st.get(k) for k in ("total", "pass", "regressed", "improved", "new", "new_failed", "pass_rate")}})
    return best[1] if best else None


# ---------------- 异步任务（小助手 / 控制台不阻塞等待整轮门禁） ----------------

class Job:
    def __init__(self, target: str, suite: str, limit: int):
        self.id = time.strftime("%Y%m%d%H%M%S") + f"-{len(_jobs) % 1000:03d}"
        self.target, self.suite, self.limit = target, suite, limit
        self.status, self.log, self.result = "RUNNING", "", None
        self.created_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.finished_at = None

    def snapshot(self) -> dict:
        return {"id": self.id, "status": self.status, "target": self.target, "suite": self.suite,
                "limit": self.limit, "createdAt": self.created_at, "finishedAt": self.finished_at,
                "result": self.result, "logTail": self.log[-1200:] if self.status != "RUNNING" else self.log[-300:]}


_jobs: dict[str, Job] = {}
_jobs_lock = threading.Lock()


def _run_job(job: Job) -> None:
    env = {**os.environ, "TARGET": job.target}
    try:
        r = subprocess.run(
            [sys.executable, os.path.join(ROOT, "runner.py"),
             "--suite", job.suite, "--limit", str(job.limit)],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=1800)
        rc, job.log = r.returncode, (r.stdout or "") + (r.stderr or "")
        rep = _latest_report(job.suite)
        job.result = {"rc": rc, "gateBlocked": rc == 1, "summary": _summary(rep), "report": rep}
        job.status = "DONE"
    except subprocess.TimeoutExpired:
        job.log, job.result, job.status = "运行超时（>1800s）", None, "FAILED"
    except Exception as e:   # noqa: BLE001
        job.log, job.result, job.status = str(e)[:500], None, "FAILED"
    job.finished_at = time.strftime("%Y-%m-%d %H:%M:%S")
    with _jobs_lock:   # 只留最近 50 个已结束任务
        done = sorted((k for k, v in _jobs.items() if v.status != "RUNNING"), key=lambda k: _jobs[k].created_at)
        for k in done[:-50]:
            _jobs.pop(k, None)


class JobReq(BaseModel):
    target: str = "svm"
    suite: str = "motive"
    limit: int = 5


@app.post("/api/jobs")
def create_job(req: JobReq):
    """异步跑一轮门禁：立即返回 jobId，GET /api/jobs/{id} 轮询状态与结果。"""
    if req.target not in ("rag", "svm"):
        return {"code": 1, "msg": "target 只支持 rag / svm"}
    if req.suite not in _suite_names():
        return {"code": 1, "msg": "suite 只支持 " + " / ".join(_suite_names())}
    job = Job(req.target, req.suite, max(0, min(req.limit, 500)))
    with _jobs_lock:
        running = sum(1 for v in _jobs.values() if v.status == "RUNNING")
        if running >= 2:   # 同一时刻最多两轮（被测引擎并发有限，排队不如直接拒）
            return {"code": 1, "msg": "已有 2 轮门禁在跑，请稍后再试"}
        _jobs[job.id] = job
    threading.Thread(target=_run_job, args=(job,), daemon=True).start()
    return {"code": 0, "data": job.snapshot()}


@app.get("/api/jobs")
def list_jobs():
    with _jobs_lock:
        items = sorted(_jobs.values(), key=lambda j: j.created_at, reverse=True)[:20]
    return {"code": 0, "data": [j.snapshot() for j in items]}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    job = _jobs.get(job_id)
    if not job:
        return {"code": 1, "msg": "任务不存在（服务重启后内存任务清空）"}
    return {"code": 0, "data": job.snapshot()}


@app.get("/api/evidence")
def evidence(suite: str = "feedback", limit: int = 20):
    """质量证据：最近一轮该 suite 的通过率 + 未通过明细（金标 vs 实判）——小助手「如何检验得更准」的原料。"""
    rep = _latest_report(suite)
    if not rep:
        return {"code": 0, "data": {"suite": suite, "lastRun": None, "failures": []}}
    path = os.path.join(REPORTS, rep["file"])
    d = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    failures = []
    for r in d.get("results", []):
        if r.get("passed"):
            continue
        detail = ((r.get("checks") or {}).get("rule") or {}).get("detail", "")
        m = re.search(r"label=(\S+)\s*/\s*gold=(\S+)", detail)
        failures.append({"id": r.get("id"), "input": r.get("input"), "tags": r.get("tags", []),
                         "got": m.group(1) if m else r.get("label"), "gold": m.group(2) if m else None,
                         "status": r.get("status"), "detail": detail})
    by_pair: dict[str, int] = {}
    for f in failures:
        key = f"{f['gold']}→{f['got']}"
        by_pair[key] = by_pair.get(key, 0) + 1
    return {"code": 0, "data": {"suite": suite, "lastRun": rep, "failures": failures[:max(1, min(limit, 100))],
                                "failureCount": len(failures),
                                "confusion": dict(sorted(by_pair.items(), key=lambda kv: -kv[1])[:8])}}


@app.post("/api/feedback/cases")
def ingest_feedback(batch: FeedbackBatch):
    """用例回流（幂等）：同 id 覆盖、新 id 追加；文件级互斥 + 原子替换。"""
    with _feedback_lock:
        doc = _load_feedback()
        by_id = {c["id"]: c for c in doc["cases"]}
        added = updated = 0
        for c in batch.cases:
            tags = [t for t in (list(c.tags) + ["feedback", "src:" + batch.source]) if t]
            row = {"id": c.id, "input": c.input, "tags": tags,
                   "expect": {"rule": {"type": "label_equals", "gold": c.gold}}}
            if c.note:
                row["note"] = c.note
            if c.id in by_id:
                by_id[c.id].update(row)
                updated += 1
            else:
                by_id[c.id] = row
                added += 1
        doc["cases"] = list(by_id.values())
        doc["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _save_feedback(doc)
    return {"code": 0, "data": {"added": added, "updated": updated, "total": len(by_id),
                                "file": os.path.basename(FEEDBACK_FILE)}}


@app.get("/api/feedback/stats")
def feedback_stats():
    with _feedback_lock:
        doc = _load_feedback()
        cases = list(doc["cases"])
        updated_at = doc.get("updated_at")
    by_tag: dict[str, int] = {}
    for c in cases:
        for t in c.get("tags", []):
            if not t.startswith("feedback"):
                by_tag[t] = by_tag.get(t, 0) + 1
    return {"code": 0, "data": {"total": len(cases), "byTag": by_tag, "updatedAt": updated_at,
                                "lastRun": _latest_report("feedback")}}


@app.get("/api/suites")
def suites():
    """各 suite 的用例数（看板/控制面探测用）。"""
    out = {}
    for s in _suite_names():
        if s == "all":
            continue
        n = 0
        for fn in sorted(os.listdir(CASES)) if os.path.isdir(CASES) else []:
            if fn.endswith((".yaml", ".yml")):
                try:
                    d = yaml.safe_load(open(os.path.join(CASES, fn), encoding="utf-8")) or {}
                except Exception:
                    continue
                if d.get("suite") == s:
                    n += len(d.get("cases", []) or [])
        out[s] = n
    return {"code": 0, "data": out}


app.mount("/static", StaticFiles(directory=os.path.join(ROOT, "static")), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(ROOT, "static", "index.html"))
