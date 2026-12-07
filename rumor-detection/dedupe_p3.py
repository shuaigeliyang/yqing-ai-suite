# -*- coding: utf-8 -*-
"""P3 报告去重：同名的「## 初筛 v3 · <run>（…）」段只保留最后一次（评测续跑/重算会重复追加）。
v1 时代的段落与其他标题一律不动。用法：python dedupe_p3.py [--dry-run]"""
import argparse
import io
import re
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
P3 = Path(__file__).resolve().parent / "corpus" / "P3训练报告.md"
PAT = re.compile(r"^## (初筛 v3 · \S+（|初筛 v3 · 时延预算（|P3 · 本地初筛器 v2 重训)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    text = P3.read_text(encoding="utf-8")
    lines = text.split("\n")
    # 切段：以任意 "## " / "# " 标题为界
    sections, cur = [], []
    for ln in lines:
        if re.match(r"^#{1,2} ", ln) and cur:
            sections.append(cur)
            cur = [ln]
        else:
            cur.append(ln)
    if cur:
        sections.append(cur)
    keys = []
    for sec in sections:
        m = PAT.match(sec[0])
        keys.append(m.group(1).strip() if m else None)
    last_index = {}
    for i, k in enumerate(keys):
        if k:
            last_index[k] = i
    kept, dropped = [], 0
    for i, sec in enumerate(sections):
        k = keys[i]
        if k and last_index.get(k) != i:
            dropped += 1
            continue
        kept.append(sec)
    out = "\n".join("\n".join(sec).rstrip("\n") for sec in kept)
    if not out.endswith("\n"):
        out += "\n"
    print(f"[dedupe] 段落 {len(sections)} → 保留 {len(kept)}，丢弃重复 {dropped}")
    if args.dry_run:
        return
    P3.write_text(out, encoding="utf-8")
    print(f"[dedupe] 已写回 {P3}")


if __name__ == "__main__":
    main()
