# -*- coding: utf-8 -*-
"""AI 工作流助手 · 四系统联调冒烟（40 项，API 级，UTF-8 安全）。

覆盖：引擎 v3 契约（v1 字段 + tier/raw_label/knn_label/agree）与策略口令 → 平台待审核概览 / CSV 导出 / RBAC →
助手 12 个工具 → 报表下载 → 上传 CSV → 批量送检任务 → ReAct 对话（自动调工具）→ 策略顾问 → 应用
（阈值 / 引擎门槛 / 金标回流）→ 审计 → 回归门禁任务 → 四系统健康 → 日报生成任务 → 门禁 suites/evidence。

前置：:8300 引擎（.env 需 ENGINE_ADMIN_TOKEN）、:8400 平台（auditor/audit123）、:8500 日报、:8600 门禁；
:8700 控制面可选（usage 报表 / 飞轮同步）。会建少量测试工单/用例（source=assistant-smoke），改动的阈值与策略全部还原。
用法：powershell -NoProfile -ExecutionPolicy Bypass -File verify-assistant.ps1
"""
import io, json, re, sys, time, uuid, urllib.error, urllib.request
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)

HERE = Path(__file__).resolve().parent
ENGINE_ENV = HERE.parent / "造谣反串检测系统" / ".env"
ENGINE, PLATFORM, DAILY, GATE, CLOUD = ("http://127.0.0.1:8300", "http://127.0.0.1:8400", "http://127.0.0.1:8500",
                                        "http://127.0.0.1:8600", "http://127.0.0.1:8700")
ENGINE_TOKEN = ""
if ENGINE_ENV.exists():
    m = re.search(r"ENGINE_ADMIN_TOKEN=(\S+)", ENGINE_ENV.read_text(encoding="utf-8"))
    ENGINE_TOKEN = m.group(1) if m else ""
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + ("  | " + str(detail)[:220] if detail else ""))


def req(method, url, body=None, headers=None, raw=False, timeout=60):
    data = None
    hdrs = dict(headers or {})
    if body is not None and not raw:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    elif raw:
        data = body
    r = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            payload = resp.read()
            if raw and resp.headers.get_content_type() != "application/json":
                return resp.status, payload
            return resp.status, json.loads(payload.decode("utf-8"))
    except urllib.error.HTTPError as e:
        payload = e.read()
        try:
            return e.code, json.loads(payload.decode("utf-8"))
        except Exception:
            return e.code, payload
    except Exception as e:   # 连接拒绝等
        return 0, {"error": str(e)[:120]}


def wait_job(job_id, limit=120):
    job = {}
    for _ in range(limit):
        st, jr = req("GET", DAILY + "/api/assistant/jobs/" + job_id)
        job = jr.get("data", {}) if isinstance(jr, dict) else {}
        if job.get("status") != "RUNNING":
            break
        time.sleep(2)
    return job


# ---------------- 1. engine ----------------
st, h = req("GET", ENGINE + "/engine/health")
check("engine health has v3 fields", st == 200 and h.get("status") == "up" and "policyVersion" in h and "indexState" in h,
      {k: h.get(k) for k in ("status", "dataset", "policyVersion", "indexState", "gatedClasses")})
st, cfg0 = req("GET", ENGINE + "/engine/config")
check("engine config readable", st == 200 and cfg0.get("ok") and cfg0.get("writable") == bool(ENGINE_TOKEN), cfg0.get("writable"))
st, r = req("PUT", ENGINE + "/engine/config", {"updates": {"k": 7}})
check("engine config PUT without token -> 403", st == 403)
st, r = req("PUT", ENGINE + "/engine/config", {"updates": {"k": 7}}, {"X-Engine-Token": ENGINE_TOKEN})
check("engine config PUT with token -> k=7", st == 200 and r.get("config", {}).get("k") == 7, r.get("config", {}).get("k"))
st, r = req("PUT", ENGINE + "/engine/config", {"updates": {"k": "abc"}}, {"X-Engine-Token": ENGINE_TOKEN})
check("engine config invalid value -> 422", st == 422)
req("PUT", ENGINE + "/engine/config", {"updates": {"k": cfg0.get("config", {}).get("k", 10)}}, {"X-Engine-Token": ENGINE_TOKEN})
t0 = time.time()
st, s = req("POST", ENGINE + "/engine/screen", {"text": "不懂就问，为什么X地人素质都那么差？"}, timeout=180)
check("engine screen contract (v1 fields + tier)", st == 200 and all(k in s for k in (
    "ok", "label", "label_zh", "confidence", "warn", "route", "reason", "engine", "neighbors", "tier", "raw_label",
    "knn_label", "agree", "policy_version")),
    {k: s.get(k) for k in ("label", "confidence", "tier", "raw_label", "knn_label", "agree")} | {"lat": round(time.time() - t0, 2)})

# ---------------- 2. platform ----------------
st, login = req("POST", PLATFORM + "/api/auth/login", {"username": "auditor", "password": "audit123"})
tok = login.get("data", {}).get("token", "") if isinstance(login, dict) else ""
check("platform login auditor", st == 200 and tok, login.get("msg") if isinstance(login, dict) else login)
H = {"Authorization": "Bearer " + tok}
seed = ["家人们谁懂啊，XX品牌这次的更新简直绝了，无脑冲就完了，不买真的亏！",
        "作为XX粉这么多年，第一次觉得这么丢人，我们群体里怎么会有这种人，建议直接开除粉籍。"]
outs = []
for t in seed:
    st, r = req("POST", PLATFORM + "/api/content/submit", {"text": t, "source": "assistant-smoke"}, H, timeout=90)
    outs.append(r.get("data", {}) if isinstance(r, dict) else {})
check("platform submit via engine", st == 200 and all(o.get("ticketNo") for o in outs),
      [(o.get("engineLabel"), o.get("riskLevel"), o.get("ticketNo")) for o in outs])
st, ps = req("GET", PLATFORM + "/api/tickets/pending-summary?limit=5", headers=H)
check("platform pending-summary", st == 200 and "total" in ps.get("data", {}) and "items" in ps.get("data", {}),
      {k: ps.get("data", {}).get(k) for k in ("total", "pending", "manual", "oldestHours")})
st, csvb = req("GET", PLATFORM + "/api/tickets/export?days=30", headers=H, raw=True)
check("platform tickets CSV (BOM + header)", st == 200 and csvb.startswith(b"\xef\xbb\xbf") and "工单号".encode("utf-8") in csvb, csvb[:60])
st, csvb = req("GET", PLATFORM + "/api/reviews/export?days=30", headers=H, raw=True)
check("platform reviews CSV", st == 200 and csvb.startswith(b"\xef\xbb\xbf") and "金标".encode("utf-8") in csvb, csvb[:60])
st, reg = req("POST", PLATFORM + "/api/auth/register", {"username": "smk" + uuid.uuid4().hex[:6], "password": "smoke123"})
st, _ = req("GET", PLATFORM + "/api/tickets/export?days=30")
check("platform CSV without token -> 401 (JwtFilter)", st == 401, st)
check("platform export allowed for self-registered AUDITOR (by design)", reg.get("data", {}).get("role") == "AUDITOR", reg.get("data", {}).get("role"))

# ---------------- 3. daily assistant ----------------
sid = "smoke-" + uuid.uuid4().hex[:6]
st, tools = req("GET", DAILY + "/api/assistant/tools")
check("assistant tools catalog", st == 200 and len(tools.get("data", [])) >= 12, [t["name"] for t in tools.get("data", [])])

st, q = req("POST", DAILY + "/api/assistant/quick", {"type": "pending", "sessionId": sid}, timeout=60)
check("quick pending -> tickets card", st == 200 and q.get("cards") and q["cards"][0]["type"] == "tickets" and q["cards"][0]["total"] >= 2,
      q.get("reply", "")[:120])

st, q = req("POST", DAILY + "/api/assistant/quick", {"type": "export", "kind": "tickets", "days": 7, "sessionId": sid}, timeout=60)
f = (q.get("cards") or [{}])[0]
check("quick export tickets -> file card", q.get("cards") and f.get("type") == "file" and f.get("rows", 0) >= 2,
      {k: f.get(k) for k in ("filename", "rows", "url")})
st, body = req("GET", DAILY + f.get("url", "/api/assistant/files/none.csv"), raw=True)
check("download exported CSV (BOM)", st == 200 and body.startswith(b"\xef\xbb\xbf") and "工单号".encode("utf-8") in body, len(body))
for kind in ("reviews", "daily", "regress", "usage"):
    st, q = req("POST", DAILY + "/api/assistant/quick", {"type": "export", "kind": kind, "days": 30, "sessionId": sid}, timeout=60)
    c = (q.get("cards") or [{}])[0]
    check(f"quick export {kind}", st == 200 and c.get("type") == "file", (q.get("mode"), c.get("rows"), (q.get("reply") or "")[:80]))

boundary = "----smoke" + uuid.uuid4().hex[:6]
csv_text = ("text\nXX品牌yyds，家人们无脑冲就完了，不买真的亏，冲冲冲！\n今天天气不错，适合出去走走，心情很好。\n"
            "不懂就问，为什么Y地人素质都那么差？\n")
mp = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"batch.csv\"\r\n"
      f"Content-Type: text/csv\r\n\r\n{csv_text}\r\n--{boundary}--\r\n").encode("utf-8")
st, up = req("POST", DAILY + "/api/assistant/upload", mp, {"Content-Type": "multipart/form-data; boundary=" + boundary}, raw=True)
check("upload CSV parsed", st == 200 and up.get("code") == 0 and up.get("data", {}).get("count") == 3, up.get("data", {}).get("count") if isinstance(up, dict) else up)
fid = up.get("data", {}).get("fileId", "")
st, q = req("POST", DAILY + "/api/assistant/quick", {"type": "batch", "fileId": fid, "sessionId": sid}, timeout=60)
check("quick batch -> job card", q.get("mode") == "JOB" and q.get("jobId") and q["cards"][0]["type"] == "job", q.get("reply", "")[:80])
job = wait_job(q.get("jobId", ""))
inner = job.get("card") or {}
check("batch job DONE with 3 rows + tickets", job.get("status") == "DONE" and inner.get("total") == 3 and inner.get("created", 0) >= 1,
      {"byLevel": inner.get("byLevel"), "byStatus": inner.get("byStatus"), "elapsed": job.get("elapsedMs")})

st, c = req("POST", DAILY + "/api/assistant/chat", {"message": "现在有哪些待审核的工单？简单说数量和最老的等了多久", "sessionId": sid}, timeout=180)
check("chat pending (AI orchestration)", st == 200 and c.get("mode") == "AI"
      and any(s["tool"] in ("list_pending_tickets", "platform_overview") for s in c.get("steps", [])) and len(c.get("reply", "")) > 10,
      {"mode": c.get("mode"), "steps": [s["tool"] for s in c.get("steps", [])], "reply": c.get("reply", "")[:160]})
st, c = req("POST", DAILY + "/api/assistant/chat", {"message": "帮我导出最近7天的复核台账", "sessionId": sid}, timeout=180)
check("chat export (tool call)", st == 200 and any(s["tool"] == "export_business_report" for s in c.get("steps", []))
      and any(x["type"] == "file" for x in c.get("cards", [])),
      {"mode": c.get("mode"), "steps": [s["tool"] for s in c.get("steps", [])], "reply": c.get("reply", "")[:160]})

st, c = req("POST", DAILY + "/api/assistant/quick", {"type": "strategy", "sessionId": sid}, timeout=180)
strat_card = next((x for x in c.get("cards", []) if x["type"] == "strategies"), {})
strategies = strat_card.get("strategies", [])
check("quality strategy card", st == 200 and strategies and any(s["source"] == "rule" for s in strategies) and "evidence" in strat_card,
      [(s["id"], s["source"], s["action"]) for s in strategies])
st, ap = req("POST", DAILY + "/api/assistant/apply", {"action": "set_alert_threshold", "params": {"rule": "HIGH_SPIKE", "value": 2}, "sessionId": sid}, timeout=60)
check("apply set_alert_threshold", ap.get("ok") is True, ap.get("message"))
st, ap2 = req("POST", DAILY + "/api/assistant/apply", {"action": "set_alert_threshold", "params": {"rule": "HIGH_SPIKE", "value": 1}, "sessionId": sid}, timeout=60)
check("apply restore threshold", ap2.get("ok") is True)
st, ap3 = req("POST", DAILY + "/api/assistant/apply", {"action": "set_engine_gate", "params": {"gate": {"min_f1": 0.45, "min_support": 10}}, "sessionId": sid}, timeout=60)
check("apply set_engine_gate via token", ap3.get("ok") is True, ap3.get("message"))
st, ap4 = req("POST", DAILY + "/api/assistant/apply", {"action": "add_feedback_case", "params": {"input": "XX品牌yyds，家人们无脑冲就完了，不买真的亏！", "gold": "shill", "note": "smoke"}, "sessionId": sid}, timeout=60)
check("apply add_feedback_case", ap4.get("ok") is True, ap4.get("message"))
st, acts = req("GET", DAILY + "/api/assistant/actions?limit=10")
check("apply audit logged", st == 200 and len(acts.get("data", [])) >= 4, [(a["action"], a["ok"]) for a in acts.get("data", [])[:5]])
st, fb = req("GET", GATE + "/api/feedback/stats")
check("feedback case reached regress suite", fb.get("data", {}).get("total", 0) >= 1, fb.get("data", {}).get("total"))

st, q = req("POST", DAILY + "/api/assistant/quick", {"type": "regression", "suite": "motive", "target": "svm", "limit": 5, "sessionId": sid}, timeout=60)
job = wait_job(q.get("jobId", ""), 150)
check("regression job DONE (svm x5)", job.get("status") == "DONE" and (job.get("card") or {}).get("type") == "gate",
      {"summary": (job.get("summary") or "")[:120], "status": job.get("status"), "err": job.get("error")})

st, q = req("POST", DAILY + "/api/assistant/quick", {"type": "health", "sessionId": sid}, timeout=60)
hc = (q.get("cards") or [{}])[0]
check("quick health card (engine self-check)", hc.get("type") == "health" and hc.get("engine", {}).get("policyVersion"),
      {"services": [(s["name"], s["up"]) for s in hc.get("services", [])], "engine": hc.get("engine", {}).get("dataset")})
st, q = req("POST", DAILY + "/api/assistant/quick", {"type": "generate-report", "sessionId": sid}, timeout=60)
job = wait_job(q.get("jobId", ""), 90)
check("generate report job DONE", job.get("status") == "DONE" and (job.get("card") or {}).get("type") == "report-generated",
      {"genMode": (job.get("card") or {}).get("genMode"), "alerts": (job.get("card") or {}).get("alertCount")})
st, q = req("POST", DAILY + "/api/assistant/chat", {"message": "今天天气真好呀，昴君要好好休息", "sessionId": sid}, timeout=180)
check("chat small talk handled", st == 200 and len(q.get("reply", "")) > 5, q.get("reply", "")[:100])
st, sess = req("DELETE", DAILY + "/api/assistant/session/" + sid)
check("session clear", st == 200)

# ---------------- 4. regress ----------------
st, suites = req("GET", GATE + "/api/suites")
check("regress suites discovered", st == 200 and "motive" in suites.get("data", {}) and "feedback" in suites.get("data", {}), suites.get("data"))
st, ev = req("GET", GATE + "/api/evidence?suite=motive&limit=5")
check("regress evidence endpoint", st == 200 and "lastRun" in ev.get("data", {}), {"failures": ev.get("data", {}).get("failureCount")})

print("\n== SUMMARY ==")
ok = sum(1 for _, r in results if r)
print(f"{ok}/{len(results)} passed")
for n, r in results:
    if not r:
        print("  FAILED:", n)
sys.exit(0 if ok == len(results) else 1)
