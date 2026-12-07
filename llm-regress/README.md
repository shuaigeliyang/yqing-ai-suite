# llm-regress · LLM 应用回归评测平台

「企业改一行 prompt / 换一个模型 / 动一个开关，怎么知道 AI 应用没变坏？」
—— 给 LLM 应用做 **CI 式回归门禁**：用例集 → 双引擎判分 → 与基线三色 diff → 报告 + 退出码。
被测对象就是隔壁项目①（造谣反串检测系统），两个项目互相背书。

## 快速开始

```powershell
cd "E:\蓉华学习资料\ai0622教师机(F46B8C668514)\project\llm-regress"
$PY = "D:\ano\envs\venv_ml\Scripts\python.exe"

# 0. 生成用例（已生成过可跳过）：项目① 测试集 108 条 → cases/motive_suite.yaml
$PY gen_cases.py

# 1. 冒烟：本地 SVM 被测零成本秒回（不动基线）
$env:TARGET="svm"; $PY runner.py --suite motive --limit 5 --no-diff

# 2. 固化主力基线（检索增强被测，108 条约 3~5 分钟，flash 套餐内）
$env:TARGET="rag"; $PY runner.py --suite motive --update-baseline

# 3. 回归：改任何配置后再跑，diff 出三色报告；有退化退出码=1（CI 门禁）
$PY runner.py --suite motive

# 4. 门禁大盘（浏览器打开 http://127.0.0.1:8600）
$PY -m uvicorn webapp:app --host 127.0.0.1 --port 8600
```

## 目录

```
runner.py            # 一键：载用例→跑被测→判分→diff 基线→三色报告（退化 exit 1）
gen_cases.py         # 用例冷启动：项目① 测试集（seed=42 同切分）→ YAML 用例
judges/rule.py       # 规则引擎：label_equals / in_set / contains / not_contains / regex（零成本硬指标）
judges/llm_judge.py  # LLM-as-judge：rubric 打分带理由（软质量），判官挂了按 0 分记
adapters/rumor_screen.py  # 被测适配器：TARGET=rag|svm|deep 一行环境变量切被测配置
cases/               # motive_suite.yaml（108 条）+ golden_deep.yaml（3 条双引擎）
baselines/latest.json     # 基线（含配置指纹；--update-baseline 固化）
reports/             # 每轮 md 报告 + json 副产物（指纹盖戳 + 三色明细 + tags 聚合）
webapp.py            # 门禁大盘（FastAPI）：报告列表/详情 API + 一键跑轮（subprocess 调 runner）
static/index.html    # 门禁大盘前端（Vue3+ECharts）：拦截横幅 / 三色 diff 表 / 标签聚合图
```

## 设计要点

- **双引擎判分**：规则管硬指标（确定性、零成本），LLM-judge 管软质量（rubric 打分带理由），
  一个用例可同时挂两判（golden 用例即双判演示）；
- **配置指纹**：TARGET / ZHIPUAI_MODEL / RAG_BM25 / RAG_RERANK / 嵌入引擎写进报告与基线——
  diff 可归因到「改了哪行配置」；
- **基线三色 diff**：按用例 id 对齐，退化/提升/新增三色 + 按 tags 聚合（如「钓鱼类退化 2 例」）；
- **门禁语义**：存在退化 → exit 1，可直接进 CI；
- **复跑仲裁（防 LLM 噪声）**：LLM 被测有采样随机性，同一配置两轮间边缘用例翻转率实测 8~10%。
  默认 `--recheck 2`：对退化用例复跑 2 次多数票仲裁——多数仍挂才算真退化，噪声翻转改判放行
  （成本只 O(退化数×2)，不放大全量开销；初版仲裁票型写反已修复，历史报告中的 78% 数字作废待重跑）；
- **YAGNI 边界修订**：CI 主入口仍是 CLI + 退出码（可脚本化、可审计）；Web 门禁大盘只做
  「呈现与演示」层——报告解析（历史 md 正则 + 新报告 json 副产物）+ 一键跑轮，不掺判分逻辑。
  动机：AI 项目的价值一半在工程、一半在「让不懂代码的人 10 秒看懂」——答辩/面试演示需要。

## 演示剧本（面试）

见 `实验记录-注入退化演示.md`：主力基线 → 注入一个「看起来更高级」的配置退化
（RAG_RERANK=1，项目①消融实测负收益）→ 报告标红具体用例 → 关掉开关 → 报告回绿。

## 数据飞轮：线上复核回流为用例（2026-11-25）

门禁不再只吃「离线写好的 108 条」——业务平台的人工复核会自动变成新用例：

- `POST /api/feedback/cases`（控制面 `FeedbackSyncService` 调用）：按 id 幂等 upsert 到 `cases/feedback_suite.yaml`（文件锁 + 原子替换，runner 并发读不到半截文件）；
- `GET /api/feedback/stats`：用例总数 / 按标签分布 / 最近一轮门禁；`GET /api/suites`：各套件用例数；
- `POST /api/run` 支持 `suite=feedback`（默认仍为 `motive`，看板行为不变）；runner 新增 `new_failed` 统计——
  **新金标里引擎未通过的条数**，这是下一轮迭代最具体的靶子；报告与汇总行同步展示。

语义边界：`regressed>0` 才是「真退化」阻断门禁；`new_failed>0` 是「新用例未通过」的告警（控制面推 `quality.gate` WARNING）。
两者分开，避免把「刚回流的新样本挂了」误报成「模型变坏了」。

闭环演示（需 :8400 :8600 :8700 在线）：平台复核一张工单并标注 → `yqing-cloud/verify-flywheel.ps1` →
看板 `http://127.0.0.1:8600/` 出现 suite=feedback 的新报告 → 控制面「数据飞轮」页出现 WARNING 与回调记录。

## 异步任务 & 质量证据（2026-11-25 · 日报 AI 工作流助手的门禁侧接口）

- `POST /api/jobs {target, suite, limit}` → 立即返回 jobId；`GET /api/jobs/{id}` 轮询状态（RUNNING/DONE/FAILED）、结果摘要、日志尾；
  同一时刻最多 2 轮（被测引擎并发有限，排队不如直接拒），内存态最近 50 条——小助手「跑一轮门禁」不再阻塞对话；
- `GET /api/evidence?suite=feedback&limit=`：最近一轮该 suite 的通过率 + 未通过明细（金标 vs 实判）+ 混淆对计数——
  小助手「如何检验得更准」的证据包原料；
- `GET /api/suites` 动态发现：扫描 `cases/*.yaml` 的 `suite` 字段，新 drop 进来的扩容套件（如项目① P-E 产出的
  `motive_suite_扩容建议.yaml`，改名为 `motive_expansion.yaml` 放进 cases/ 即生效）无需改代码；
- 联调：小助手触发 svm×5 任务 → DONE → 「门禁拦截（存在退化）」如实回传（基线是 rag 被测，svm 被测的退化是既有演示口径）。
