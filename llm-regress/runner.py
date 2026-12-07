# -*- coding: utf-8 -*-
"""LLM 应用回归评测平台 · 一键执行器。

用法：
  python runner.py                      # 跑全部 suite，与最新基线 diff，出三色报告
  python runner.py --suite motive       # 只跑动机 suite（golden 深查较慢，单测可跳过）
  python runner.py --suite feedback     # 只跑线上人工复核回流的用例（控制面 FeedbackSync 写入 cases/feedback_suite.yaml）
  python runner.py --limit 5            # 抽前 N 条冒烟
  python runner.py --update-baseline    # 本轮结果固化为新基线
  python runner.py --no-diff            # 不比基线，只出本轮报告

门禁语义：存在「退化」用例时退出码 = 1 —— CI 里可直接当回归门禁。
配置指纹（TARGET / ZHIPUAI_MODEL / RAG_* 开关 / 嵌入引擎）盖在报告与基线头部，diff 可归因。
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import yaml

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from adapters import rumor_screen  # noqa: E402
from judges.llm_judge import judge as llm_judge  # noqa: E402
from judges.rule import eval_rule  # noqa: E402

BASELINE = os.path.join(ROOT, "baselines", "latest.json")
REPORT_DIR = os.path.join(ROOT, "reports")


def load_cases(suite: str) -> list:
    cases = []
    cdir = os.path.join(ROOT, "cases")
    for fn in sorted(os.listdir(cdir)):
        if not fn.endswith((".yaml", ".yml")):
            continue
        doc = yaml.safe_load(open(os.path.join(cdir, fn), encoding="utf-8")) or {}
        if suite == "all" or doc.get("suite") == suite:
            cases += doc.get("cases", [])
    return cases


def run_one(case: dict) -> dict:
    t0 = time.time()
    out = rumor_screen.run(case.get("input", ""), case.get("meta"))
    dur = round(time.time() - t0, 2)
    exp = case.get("expect") or {}
    checks = {}
    if exp.get("rule"):
        ok, detail = eval_rule(exp["rule"], out)
        checks["rule"] = {"passed": ok, "detail": detail}
    if exp.get("llm_judge"):
        j = exp["llm_judge"]
        checks["judge"] = llm_judge(case["id"], j.get("rubric", ""), out,
                                    float(j.get("min_score", 0.6)))
    passed = all(c.get("passed") for c in checks.values()) if checks else bool(out.get("ok"))
    return {"id": case["id"], "tags": case.get("tags", []),
            "input": (case.get("input", "") or "")[:50],
            "label": out.get("label"), "passed": passed,
            "checks": checks, "dur_s": dur}


def status_of(now: dict, base: dict | None) -> str:
    if base is None:
        return "new"
    bp = base.get("passed")
    if bp and not now["passed"]:
        return "regressed"
    if not bp and now["passed"]:
        return "improved"
    return "still_pass" if now["passed"] else "still_fail"


def render_report(fp: dict, results: list, stats: dict, baseline_fp: dict | None) -> str:
    L = [f"# LLM 回归评测报告 · {time.strftime('%Y-%m-%d %H:%M:%S')}", "",
         "## 被测配置指纹", "```json",
         json.dumps(fp, ensure_ascii=False, indent=2), "```"]
    if baseline_fp:
        L += ["", f"（对比基线：{baseline_fp.get('created_at', '?')}，"
                  f"配置 {json.dumps(baseline_fp.get('fingerprint', {}), ensure_ascii=False)}）"]
    L += ["", "## 汇总",
          f"- 通过 **{stats['pass']}/{stats['total']}**（{stats['pass_rate']:.1%}）",
          f"- 🔴 退化 **{stats['regressed']}**　🟢 提升 **{stats['improved']}**　"
          f"🆕 新增 **{stats['new']}**　⬜ 持平 {stats['still']}",
          f"- 门禁判定：**{'🚫 不通过（存在退化）' if stats['regressed'] else '✅ 通过'}**",
          ""]
    if stats.get("new_failed"):
        L += [f"> ⚠️ 新增用例未通过 **{stats['new_failed']}**（线上复核回流的新金标里，引擎与人工不一致——下一轮迭代的靶子）", ""]
    if stats["regressed"]:
        L += ["## 🔴 退化明细（基线过 → 本轮挂）", "",
              "| 用例 | tags | 输入 | 基线 | 本轮 | 判分 |", "|---|---|---|---|---|---|"]
        for r in results:
            if r["status"] != "regressed":
                continue
            det = "; ".join(f"{k}:{'✓' if v.get('passed') else '✗'} {v.get('detail', v.get('reason', ''))}"
                            for k, v in r["checks"].items())
            L.append(f"| {r['id']} | {','.join(r['tags'])} | {r['input']}… "
                     f"| ✓过 | ✗挂 | {det} {r.get('arbitration', '')} |")
        L.append("")
    L += ["## 按 tags 聚合（退化视角）", ""]
    tag_stat = {}
    for r in results:
        for t in r["tags"]:
            s = tag_stat.setdefault(t, [0, 0])
            s[0] += r["passed"]
            s[1] += 1
    for t, (p, n) in sorted(tag_stat.items(), key=lambda kv: kv[1][0] / kv[1][1]):
        rate = p / n if n else 0
        mark = " 🔴" if rate < 0.5 else ""
        L.append(f"- {t}：{p}/{n}（{rate:.0%}）{mark}")
    L += ["", "## 全量明细", "",
          "| 状态 | 用例 | tags | 输入 | 输出label | 耗时s |", "|---|---|---|---|---|---|"]
    icon = {"regressed": "🔴退化", "improved": "🟢提升", "new": "🆕新增",
            "still_pass": "⬜", "still_fail": "⬜挂"}
    for r in results:
        L.append(f"| {icon.get(r['status'], r['status'])} | {r['id']} | {','.join(r['tags'])} "
                 f"| {r['input']}… | {r['label']} | {r['dur_s']} |")
    return "\n".join(L)


def arbitrate(results: list, cases_by_id: dict, recheck: int) -> None:
    """LLM 被测存在采样随机性：同一配置两轮之间边缘用例会翻转（实测 8~10%）。

    对第一轮判退化的用例复跑 recheck 次取多数票：
    - 多数仍挂 → 维持退化（真退化，门禁拦下）
    - 多数转过 → 改判噪声翻转（不阻断门禁），报告里留痕
    只仲裁退化用例——成本 O(退化数×recheck)，不放大全量开销。
    """
    if recheck <= 0:
        return
    targets = [r for r in results if r["status"] == "regressed"]
    if not targets:
        return
    print(f"[仲裁] {len(targets)} 条退化用例各复跑 {recheck} 次（多数票平滑 LLM 噪声）…")
    for r in targets:
        votes = [r["passed"]]
        for _ in range(recheck):
            votes.append(run_one(cases_by_id[r["id"]])["passed"])
        # votes 里的 True = 本轮通过；票型展示必须与之对应，否则报告会把通过显示成"挂"
        ticket = "".join("过" if v else "挂" for v in votes)
        fails = votes.count(False)
        if fails * 2 > len(votes):                # 多数挂 → 真退化，维持门禁拦截
            r["arbitration"] = f"票型 {ticket} → 维持退化"
        else:                                     # 多数过 → 采样噪声，放行
            r["passed"] = True
            r["status"] = "still_pass"
            r["arbitration"] = f"票型 {ticket} → 判为噪声翻转，不阻断门禁"


def main():
    ap = argparse.ArgumentParser(description="LLM 应用回归评测 runner")
    ap.add_argument("--suite", default="all", help="motive | golden | feedback（线上复核回流） | all")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条（冒烟）")
    ap.add_argument("--workers", type=int, default=4, help="并发数")
    ap.add_argument("--update-baseline", action="store_true", help="固化本轮为新基线")
    ap.add_argument("--no-diff", action="store_true", help="不与基线对比")
    ap.add_argument("--recheck", type=int, default=2,
                    help="退化用例复跑仲裁次数（多数票平滑 LLM 采样噪声；0=关闭）")
    args = ap.parse_args()

    cases = load_cases(args.suite)
    if args.limit:
        cases = cases[:args.limit]
    if not cases:
        print("[runner] 没找到用例，检查 cases/ 目录")
        return

    fp = rumor_screen.fingerprint()
    print(f"[runner] 用例 {len(cases)} 条 ｜ 配置指纹 {json.dumps(fp, ensure_ascii=False)}")

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(run_one, cases))
    print(f"[runner] 执行完成，总耗时 {time.time() - t0:.0f}s")

    base, baseline_fp = None, None
    if not args.no_diff and os.path.exists(BASELINE):
        old = json.load(open(BASELINE, encoding="utf-8"))
        base, baseline_fp = old.get("results"), old

    for r in results:
        r["status"] = status_of(r, (base or {}).get(r["id"]))

    arbitrate(results, {c["id"]: c for c in cases}, args.recheck)

    stats = {
        "total": len(results),
        "pass": sum(r["passed"] for r in results),
        "regressed": sum(r["status"] == "regressed" for r in results),
        "improved": sum(r["status"] == "improved" for r in results),
        "new": sum(r["status"] == "new" for r in results),
        "new_failed": sum(r["status"] == "new" and not r["passed"] for r in results),
        "still": sum(r["status"] in ("still_pass", "still_fail") for r in results),
        "pass_rate": (sum(r["passed"] for r in results) / len(results)) if results else 0,
    }

    os.makedirs(REPORT_DIR, exist_ok=True)
    report = render_report(fp, results, stats, baseline_fp)
    rp = os.path.join(REPORT_DIR, f"report_{time.strftime('%Y%m%d_%H%M%S')}.md")
    open(rp, "w", encoding="utf-8").write(report)
    # JSON 副产物：供门禁大盘（webapp.py）结构化读取，免解析 Markdown
    jp = os.path.splitext(rp)[0] + ".json"
    json.dump({"fingerprint": fp, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
               "suite": args.suite, "stats": stats, "results": results},
              open(jp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print(f"\n[汇总] 通过 {stats['pass']}/{stats['total']}（{stats['pass_rate']:.1%}）｜ "
          f"🔴退化 {stats['regressed']} 🟢提升 {stats['improved']} 🆕新增 {stats['new']}（其中未通过 {stats['new_failed']}）")
    print(f"[报告] → {rp}")

    if args.update_baseline:
        slim = {r["id"]: {"passed": r["passed"], "label": r["label"],
                          "tags": r["tags"]} for r in results}
        payload = {"fingerprint": fp, "created_at": time.strftime('%Y-%m-%d %H:%M:%S'),
                   "suite": args.suite, "results": slim}
        os.makedirs(os.path.dirname(BASELINE), exist_ok=True)
        json.dump(payload, open(BASELINE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"[基线] 已固化 {len(slim)} 条 → {BASELINE}")

    sys.exit(1 if stats["regressed"] else 0)


if __name__ == "__main__":
    main()
