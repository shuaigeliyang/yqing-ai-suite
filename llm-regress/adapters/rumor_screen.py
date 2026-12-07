# -*- coding: utf-8 -*-
"""被测适配器 · 项目① 造谣反串检测系统（同 venv 直调，不启子进程）。

TARGET 环境变量切被测配置（= 一行环境变量注入一次退化，企业「改一行配置上线」的等价物）：
  rag （默认）检索增强 ICL 初筛（主力，61.1%）
  svm         本地 TF-IDF+SVC 毫秒级初筛（50.9%）
  deep        五节点流水线深查（golden 用例用，1~2 分钟/条）

配置指纹从项目① 的开关环境变量读（RAG_BM25 / RAG_RERANK / GLM_MODEL），
报告头部盖戳保证 diff 可归因。
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUMOR_ROOT = os.path.abspath(os.path.join(_ROOT, "..", "造谣反串检测系统"))
if RUMOR_ROOT not in sys.path:
    sys.path.insert(0, RUMOR_ROOT)


def fingerprint() -> dict:
    """被测配置指纹：写进报告与基线，diff 可归因。"""
    target = os.environ.get("TARGET", "rag")
    fp = {"target": target,
          "glm_model": os.environ.get("ZHIPUAI_MODEL", "glm-5.3-flash")}
    if target == "rag":
        fp["rag_bm25"] = os.environ.get("RAG_BM25", "0") == "1"
        fp["rag_rerank"] = os.environ.get("RAG_RERANK", "0") == "1"
        try:
            from src.screen_rag import dataset_tag, embed_engine, load_policy
            fp["embed_engine"] = embed_engine()
            # v3：数据基座与策略版本进指纹——换数据/换阈值都能归因
            pol = load_policy()
            fp["dataset"] = pol.get("dataset") or dataset_tag()
            fp["policy_version"] = pol.get("policy_version")
            fp["k"] = pol.get("k")
            fp["explicit_prompt"] = pol.get("explicit_prompt")
        except Exception as e:
            fp["embed_engine"] = f"探测失败:{str(e)[:60]}"
    return fp


def run(case_input: str, meta: dict | None = None) -> dict:
    """跑一条用例。统一返回 {label, output, ok}；任何异常不外抛（评测器要全量记录）。"""
    target = os.environ.get("TARGET", "rag")
    try:
        if target == "svm":
            from src.screen import screen
            r = screen(case_input)
            return {"label": r.get("label"), "output": r, "ok": bool(r.get("ok"))}
        if target == "deep":
            from src.graph import run_analysis
            meta = meta or {}
            state = run_analysis(case_input,
                                 claimed_identity=meta.get("claimed_identity", ""),
                                 is_comment_section=bool(meta.get("is_comment_section")))
            fv = state.get("final_verdict", {})
            return {"label": fv.get("label"), "output": fv, "ok": bool(fv)}
        from src.screen_rag import rag_screen   # 默认 rag
        r = rag_screen(case_input)
        # 门禁评的是「分类器质量」：报原始标签（raw_label），不把路由分层的降级（低置信风险类 → unclear）
        # 算成判错——那是产品路由决策，不是模型退化；tier 一并带回报告便于排查。
        return {"label": r.get("raw_label") or r.get("label"), "output": r, "ok": bool(r.get("ok"))}
    except Exception as e:
        return {"label": None, "output": {"error": str(e)[:200]}, "ok": False}
