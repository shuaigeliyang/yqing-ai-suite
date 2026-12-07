# -*- coding: utf-8 -*-
"""Rebuild llm-regress baseline from the latest full motive report (no API calls). Backs up the old baseline first.
Usage: python rebuild_baseline.py <report.json> [--apply]"""
import io, json, shutil, sys, time
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
REG = Path(r"E:\蓉华学习资料\ai0622教师机(F46B8C668514)\project\我的简历\llm-regress")
report = Path(sys.argv[1])
apply = "--apply" in sys.argv
d = json.loads(report.read_text(encoding="utf-8"))
assert d.get("suite") == "motive" and d["stats"]["total"] == 108, "only full motive runs may become the baseline"
slim = {r["id"]: {"passed": r["passed"], "label": r["label"], "tags": r["tags"]} for r in d["results"]}
payload = {"fingerprint": d["fingerprint"], "created_at": d["created_at"], "suite": d["suite"], "results": slim}
base = REG / "baselines" / "latest.json"
old = json.loads(base.read_text(encoding="utf-8"))
old_pass = sum(1 for v in old["results"].values() if v["passed"])
print(f"[baseline] old: {old['created_at']} pass={old_pass}/108 fp={old.get('fingerprint')}")
print(f"[baseline] new: {d['created_at']} pass={sum(1 for v in slim.values() if v['passed'])}/108 fp={d['fingerprint']}")
if not apply:
    print("[baseline] dry-run（加 --apply 落盘）"); sys.exit(0)
bak = REG / "baselines" / f"latest.before-v3-{time.strftime('%Y%m%d%H%M%S')}.json"
shutil.copy2(base, bak)
base.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"[baseline] 已备份旧基线 → {bak.name}；新基线 → {base.name}")
