# -*- coding: utf-8 -*-
"""信息核查系统 CLI 入口。

用法（在项目根目录）：
  # 交互式粘贴文本
  python main.py

  # 直接分析一段文本
  python main.py --text "要分析的信息"

  # 指定发布者声称身份（启用反串分析）
  python main.py --text "..." --identity "自称资深医生"

  # 评论区样本模式（水军分析）
  python main.py --text "评论1
评论2" --comments

  # 跑三个黄金测试用例（需要已配置 API Key）
  python main.py --golden

  # 无 Key 时预览报告样式（假数据干跑，不调用任何模型）
  python main.py --demo
"""

import argparse
import sys

from src.graph import run_analysis
from src.report import render_report


def cmd_demo() -> None:
    """干跑：用假数据渲染一份报告，展示最终样式（不调用模型、不需要 Key）。"""
    fake_state = {
        "raw_text": "DeepSeek 10.17 发布，全面超越 Claude，价格便宜，国产 AI 世界第一梯队！"
                    "评论区：梁圣！国模有救了！",
        "final_verdict": {
            "label": "夸大误导",
            "confidence": "medium",
            "summary": "模型确实于近期发布（事实为真）；但「全面超越 Claude」缺少公开基准测试支持，"
                       "属于夸大表述；「价格便宜」与部分用户实测费用（约 30 元/天）存在出入，"
                       "已标注为争议点。评论区口号式刷评占比高。建议以官方定价页与第三方评测为准。",
        },
        "claims": [
            {"id": "C1", "type": "fact", "text": "DeepSeek 发布了 10.17 模型", "entities": ["DeepSeek", "10.17"]},
            {"id": "C2", "type": "exaggeration", "text": "全面超越 Claude", "missing_basis": "缺少基准测试数据"},
            {"id": "C3", "type": "fact", "text": "价格便宜", "entities": ["价格"]},
            {"id": "C4", "type": "slogan", "text": "梁圣！国模有救了！"},
        ],
        "claim_verdicts": [
            {"claim_id": "C1", "verdict": "support", "reason": "多家媒体报道了发布消息",
             "evidence_refs": ["36kr 报道"], "is_controversial": False},
            {"claim_id": "C2", "verdict": "exaggeration", "reason": "无公开横向基准测试支持",
             "evidence_refs": [], "is_controversial": False},
            {"claim_id": "C3", "verdict": "contradict", "reason": "官方口径便宜，民间实测单日费用高（争议点）",
             "evidence_refs": ["用户实测帖"], "is_controversial": True},
            {"claim_id": "C4", "verdict": "no_evidence", "reason": "情绪口号，无实质内容",
             "evidence_refs": [], "is_controversial": False},
        ],
        "persona_report": {
            "risk_level": "suspect", "reason": "评论区高度口号化，缺乏具体使用细节，疑似刷评",
            "contradictions": ["口号雷同度极高", "无一条涉及真实使用体验"],
            "slogan_ratio": 0.9, "similarity_note": "多平台评论高度雷同",
        },
        "evidence_pool": [
            {"claim_id": "C1", "perspective": "official", "source_type": "media", "title": "DeepSeek 发布新模型（媒体报道）",
             "url": "https://example.com/news/1", "snippet": "……"},
            {"claim_id": "C3", "perspective": "civil", "source_type": "civil", "title": "一天用了我30块（用户实测）",
             "url": "https://example.com/t/30", "snippet": "……"},
        ],
        "step_timings": {"1-声明抽取": 2.1, "2-证据检索": 8.4, "3-逐条核验": 6.0,
                         "4-反串水军分析": 2.3, "5-综合裁决": 3.2},
    }
    print(render_report(fake_state))


def cmd_fast(args) -> None:
    """P3 初筛：本地毫秒级（默认）或检索增强 ICL（--rag，约 3 秒/条、更准）。只判动机，不核事实。"""
    from time import perf_counter

    from src.screen import screen

    text = args.text
    if not text:
        print("请粘贴要初筛的文本（回车提交）：")
        text = input().strip()
    if not text:
        print("（未输入内容，退出）")
        return
    t0 = perf_counter()
    r = None
    if getattr(args, "rag", False):
        try:
            from src.screen_rag import rag_screen
            r = rag_screen(text)
            print(f"↳ 检索证据（top-3 已标注近邻）：")
            for n in r.get("neighbors", []):
                print(f"   [{n['label']}] {n['text']}…")
        except Exception as e:
            print(f"（检索增强不可用：{str(e)[:80]}，退回本地模型）")
            r = None
    if r is None:
        r = screen(text)
    ms = (perf_counter() - t0) * 1000
    if not r.get("ok"):
        print(f"（{r.get('reason')}）")
        return
    bar = "🔴" if r["warn"] else ("🟢" if r["label"] == "normal" else "🟡")
    engine = r.get("engine") or "本地TF-IDF"
    print(f"\n{bar} 动机初筛（{engine}）：{r['label_zh']}（置信 {r['confidence']:.2f}）")
    if r.get("reason") and r.get("neighbors"):
        print(f"   ↳ 判定依据：{r['reason']}")
    if r["warn"]:
        print("   ↳ 预警：动机嫌疑较大（拱火/反串/水军/钓鱼），建议交给五节点流水线深查。")
    else:
        print("   ↳ 未触发预警；事实真伪仍建议走深查（初筛只看动机，不核事实）。")
    if r.get("engine"):
        print(f"   ↳ 耗时 {ms / 1000:.1f} 秒（dmeta 检索 + GLM 判定，走 flash 套餐）。")
    else:
        print(f"   ↳ 本地耗时 {ms:.1f} ms，零 API 成本。")


def cmd_run(args) -> None:
    text = args.text
    if not text:
        print("请粘贴要分析的信息（回车提交，限 2000 字）：")
        chunks = []
        while True:
            try:
                line = input()
            except EOFError:
                break
            chunks.append(line)
            if sum(len(c) for c in chunks) > 2000:
                break
        text = "\n".join(chunks).strip()
    if not text:
        print("（未输入内容，退出）")
        return

    print("⏳ 分析中：声明抽取 → 证据检索 → 逐条核验 → 反串分析 → 综合裁决 ……")
    r = None
    try:   # P3 初筛行：能给深查一个动机提示就给（--rag 时走检索增强；模型缺失/出错绝不拦主流程）
        if getattr(args, "rag", False):
            try:
                from src.screen_rag import rag_screen
                r = rag_screen(text)
            except Exception:
                r = None
        if r is None or not r.get("ok"):
            from src.screen import screen
            r = screen(text)
        if r.get("ok"):
            engine = r.get("engine") or "本地TF-IDF"
            tip = f"⚡ 初筛（{engine}）：{r['label_zh']}（置信 {r['confidence']:.2f}）"
            if r.get("warn"):
                tip += " ｜ 🔴 动机预警"
            print(tip)
    except Exception:
        r = None
    state = run_analysis(
        text,
        claimed_identity=args.identity or "",
        is_comment_section=bool(args.comments),
    )
    if r is not None:
        state["pre_screen"] = r   # 初筛结论写进报告：两层判定留痕
    print()
    print(render_report(state))

    # 历史记录（追加式，P1 需求的最简实现）
    if args.save:
        from pathlib import Path
        import time as _t
        out = Path("history")
        out.mkdir(exist_ok=True)
        fp = out / f"report_{_t.strftime('%Y%m%d_%H%M%S')}.txt"
        fp.write_text(render_report(state), encoding="utf-8")
        print(f"已保存到 {fp}")


def cmd_golden(args) -> None:
    from tests.golden_cases import GOLDEN_CASES

    only = args.case
    hits = 0
    for case in GOLDEN_CASES:
        if only and only not in case["name"]:
            continue
        print(f"\n{'█' * 56}\n▶ {case['name']}（期望判定：{case['expect']}）\n{'█' * 56}")
        state = run_analysis(
            case["text"],
            claimed_identity=case.get("claimed_identity", ""),
            is_comment_section=case.get("is_comment_section", False),
        )
        print(render_report(state))
        label = state.get("final_verdict", {}).get("label", "")
        ok = "✔" if label == case["expect"] else "✘"
        hits += 1 if label == case["expect"] else 0
        print(f"\n{ok} 实际判定：{label}  期望：{case['expect']}")
    print(f"\n黄金用例命中：{hits}/{len(GOLDEN_CASES) if not only else '—'}")


def main() -> None:
    parser = argparse.ArgumentParser(description="谣言与反串检测系统 V0.1")
    parser.add_argument("--text", help="要分析的文本")
    parser.add_argument("--identity", default="", help="发布者声称的身份（启用反串分析）")
    parser.add_argument("--comments", action="store_true", help="输入为评论区样本（启用水军分析）")
    parser.add_argument("--golden", action="store_true", help="运行三个黄金测试用例")
    parser.add_argument("--case", default="", help="--golden 时筛选用例（如 '用例1'）")
    parser.add_argument("--save", action="store_true", help="保存报告到 history/ 目录")
    parser.add_argument("--demo", action="store_true", help="无 Key 干跑：预览报告样式")
    parser.add_argument("--fast", action="store_true",
                        help="P3 本地初筛：毫秒级动机七分类（不需要 Key，不核事实）")
    parser.add_argument("--rag", action="store_true",
                        help="--fast 时改用检索增强 ICL（dmeta 召回+GLM，约 3 秒/条，更准）")
    args = parser.parse_args()

    try:
        if args.demo:
            cmd_demo()
        elif args.fast:
            cmd_fast(args)
        elif args.golden:
            cmd_golden(args)
        else:
            cmd_run(args)
    except KeyboardInterrupt:
        print("\n已取消。")
        sys.exit(130)


if __name__ == "__main__":
    main()
