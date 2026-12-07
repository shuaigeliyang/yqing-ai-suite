# 谣言与反串检测系统（V0.1）

把一段网络信息交给五节点 LLM 流水线，得到一份「事实核验 + 反串/水军分析 + 五分类裁决」的结构化报告。

> AI 分析仅供参考，不构成任何定论。

## 五节点流水线

```
parse(声明抽取·三分法) → search(证据检索·官方/民间双视角)
  → factcheck(逐条核验·争议点标注) → persona(反串/水军·条件节点) → verdict(五分类裁决)
```

最终判定：**确有其事 / 夸大误导 / 疑似造谣 / 疑似反串 / 证据不足**（保守优先，拿不准就存疑）。

## 环境准备

```powershell
# 依赖安装（建议在 venv_ml 环境中）
D:\ano\envs\venv_ml\Scripts\python.exe -m pip install -r requirements.txt

# 配置 Key：复制 .env.example 为 .env，填入你的智谱 API Key
copy .env.example .env
```

## 运行

### Web 界面（推荐）

```powershell
cd "E:\蓉华学习资料\ai0622教师机(F46B8C668514)\project\造谣反串检测系统"
D:\ano\envs\venv_ml\Scripts\python.exe -m streamlit run webui.py
```

浏览器会自动打开（默认 http://localhost:8501）：粘贴信息 → 可选填声称身份 / 勾选评论区样本 → 点「🚀 开始分析」。侧边栏可回看本次会话的最近 5 次历史报告。

### 命令行

```powershell
PY=D:\ano\envs\venv_ml\Scripts\python.exe

# 0. 不需要 Key 的干跑，先看看报告长什么样
$PY main.py --demo

# 1. 分析一段文本（配置好 Key 之后）
$PY main.py --text "要分析的信息"

# 2. 指定声称身份（启用反串分析）
$PY main.py --text "..." --identity "自称资深医生"

# 3. 评论区样本（启用水军分析）
$PY main.py --text "评论1
评论2" --comments

# 4. 运行三个黄金测试用例（验收）
$PY main.py --golden
$PY main.py --golden --case 用例1

# 5. P3 本地初筛：毫秒级动机七分类（不需要 Key、不核事实）
$PY main.py --fast --text "要初筛的评论"

# 5b. P3 检索增强初筛（更准：61.1% vs 本地 50.9%；约 3 秒/条，需 Ollama dmeta + Key）
$PY main.py --fast --rag --text "要初筛的评论"

# 6. 重训初筛器 / 评测检索版（数据更新后）
$PY augment.py --per-class 40
$PY train_screen.py --llm-baseline 60
$PY eval_rag.py
```

## 项目结构

```
├── 需求文档.md          # 需求与设计（先读这个）
├── main.py              # CLI 入口
├── augment.py           # P3 稀有类合成增强（种子合成 + 模型复判 + 近重滤重）
├── train_screen.py      # P3 训练初筛器（CV 选型 + 合成消融 + 阈值校准 + 评测报告）
├── requirements.txt
├── .env.example         # Key 配置模板（.env 不入库）
├── src/
│   ├── state.py         # LangGraph 全局状态
│   ├── screen.py        # P3 本地初筛：毫秒级动机七分类 + 脏类预警
│   ├── llm.py           # GLM 调用封装（Key 只从环境变量读）
│   ├── graph.py         # 流水线组装
│   ├── report.py        # 终端报告渲染
│   ├── fusion.py        # v4 融合判定：规则终判 + LLM 裁决 + 四道护栏（初筛 × 取证 → 七类终判）
│   └── nodes/           # 五个节点
│       ├── _prior.py    #   v4 深查聚焦：初筛假设 prior_label 的只读辅助（为空即原行为）
│       ├── parse.py     #   1 声明抽取（事实/夸大/口号三分法）
│       ├── search.py    #   2 证据检索（官方/民间双视角）
│       ├── factcheck.py #   3 逐条核验（争议点标注）
│       ├── persona.py   #   4 反串/水军分析（条件节点）
│       └── verdict.py   #   5 综合裁决（五分类）
├── app_api.py           # 引擎 REST 服务：/engine/screen · /engine/deep · /engine/fusion · 控制台 SPA
├── eval_fusion.py       # v4 融合判定评测（证据快照 / 同日对照 / 回放 / 多次运行汇总 / 时延探测）
└── tests/
    ├── golden_cases.py  # 三个黄金测试用例
    └── test_fusion.py   # v4 融合判定：映射表 / 护栏 / 升级门控 / 端点契约
```

## P3 · 初筛（发言动机七分类）

两层分工：**初筛管「动机」，深查管「事实」（五节点流水线联网核验）**。初筛双引擎：

- **本地毫秒级**：TF-IDF + LinearSVC（无需 Key），预警置信门控 0.45——`--fast`
- **检索增强 ICL（推荐）**：Ollama `shaw/dmeta-embedding-zh` 余弦召回 top-10 相似标注样本
  拼 few-shot → glm-5.3-flash 判定，**带判定依据与证据近邻（可解释）**——`--fast --rag` /
  WebUI 勾「🔍 初筛用检索增强」。同切分实测 **61.1% vs 本地 50.9% vs 零样本 44.3%**
- 消融结论（详见 P3 训练报告）：BM25+bge-reranker 重排对本任务负贡献（61.1%→56.5%），
  保留为 `RAG_BM25=1 / RAG_RERANK=1` 开关

- 语料：`corpus/dataset_v1.jsonl` 541 条（P1 金标准 41 + P2 多方投票机器裁决 500）
- 合成增强：`augment.py` 为稀有类补 93 条（模型复判存活 77%），**只进训练集**
- 训练纪律：9 组超参 5 折 CV 选型；「无合成 vs 有合成」消融由 CV 决定部署（当前选有合成——
  稀有类仅 3~5 条时无合成版 CV 崩至 0.24）；放行阈值折外校准，当前数据量下 80% 查准不可达
  → **放行闸门诚实关闭**，初筛专职预警+排序
- 成绩（同切分 108 条）：本地 50.9% vs glm-5.3-flash 零样本 44.3%，
  时延 <10ms（首次调用含模型加载约 1s）vs 2.2s——详见 `corpus/P3训练报告.md`
- 已知短板：短文本 + 动机边界模糊（P2 人工阶段 unclear 就有 25%）——语料翻倍前初筛只做粗筛，
  结论以深查为准；黄金用例1（夸大误导）历来受搜索证据日漂影响（历史 1/3~2/3 抖动）

## 引擎 v3 · 数据扩编与初筛重塑（2026-11-25 · 对应 14 号清单 P-A~P-E）

```
五席投票 2400 ──聚合/仲裁──▶ dataset_v2.jsonl 2826 条真实 ──分块切分──▶ 训练 2258 / 测试 565（v1 块逐位复现 430/108）
                                                        │                + 合成 172 条只进训练侧（稀缺类补到 ≥80）
                                                        ▼
                              dmeta 向量索引（评测=train-only；**部署证据池暂留 v1 541**——v2 与 v1 标注口径不一致，
                                                        v2 证据池在旧 108 条上 48% vs v1 证据池 68%，待人工抽验+口径对齐再切）
                                                        │
查询 ──余弦 top-k few-shot──▶ glm-5.3-flash（显式 prompt：七类定义 + 三对边界）
        │                                        │
        └── kNN 排名加权投票 ◀── 一致？──▶ 置信分流（不一致 ×0.7）
                                                 │
                                   路由分层 tier：NORMAL_FAST / RISK_DIRECT / REVIEW（低置信风险类降级 unclear）
                                                 │
                                   上线门槛：某类 F1 < 0.45 且 support ≥ 10 → 该类一律降级 unclear 转人工
```

- **数据基座**：v1 541（字段原样）+ 五席扩编 2285（直接过半 2220 + 仲裁定案 98；red 82 进人工池）；指纹跨集去重；
  仲裁规则修正（五席并列加一票永远不过半 → 「仲裁票落在最高票候选内即定案」）；详见 `corpus/expansion/数据基座报告.md`。
- **切分纪律**（`src/split.py`）：seed=42 / 0.2 / 分层一行不改，分块执行——v1 块逐位复现旧切分，门禁 108 用例仍是留出集。
- **策略文件** `config/screen_policy.json`：k / 检索开关 / 显式 prompt / 分流系数 / 分层阈值 / 降级名单 / 门槛，热加载；
  `RAG_DATASET=v1` 可整体回滚到 v1 数据基座。
- **评测矩阵**（`eval_v2.py`，断点续跑 + 离线模拟）：14 组实验。站得住的：检索增强 vs 零样本 **74.3% vs 39.1%**（v2，565 条）；
  vs 纯 kNN macro-F1 **0.486 vs 0.277**；置信分流一致子集 **81.8%** vs 不一致 **51.8%**；NORMAL_FAST 查准 0.86 / RISK_DIRECT 0.80。
  没被证明的：显式 prompt 同日持平（v1 67.6% = 67.6%；v2 +1.2 点在噪声内）。负结果：**v2 证据池在旧 108 条上只有 48.1%（v1 证据池 67.6%）——
  两套标注口径不一致，证据池未切换**；BM25 −1.8 点；rerank 单条 >10s。详见 `corpus/数据扩编报告.md` 与 `corpus/expansion/简历数字卡.md`。
- **部署**：`config/screen_policy.json`（v3.0-20261126-provisional）= v1 证据池 + 显式 prompt + k=10 + 置信分流 + normal≥0.75 / risk≥0.55；
  同日复测 v1 基准 67.6%；门禁基线 65 → 76/108（旧基线已备份）；单线程 p50 1.39s。
- **服务层**：`/engine/screen` 只增字段（tier / raw_label / knn_label / agree / gated / policy_version）；`/engine/health` 增自检
  （数据基座 / 索引规模 / 策略版本 / 门槛命中类，探针不触发建索引）；新增 `GET|PUT /engine/config`（X-Engine-Token）与 `GET /engine/metrics`。
- **本地 SVM v2**：`train_screen.py --dataset v2` 另存 `model/screen_model_v2.joblib`（CV 有合成 0.564 vs 无合成 0.299 → 部署有合成版；v1 模型文件原样未动）。
- **测试**：`python -m pytest tests -q` → 19 passed（切分复现 / 分层与门槛 / 契约冒烟）。

新增脚本：`build_dataset_v2.py` · `report_dataset_v2.py` · `build_expansion_suite.py` · `eval_v2.py` · `finalize_v3.py` · `dedupe_p3.py`。

## 引擎 v4 · 融合判定：初筛 × 取证 → 七类终判（2026-11-27 · 计划：`融合判定-v4优化计划.md`）

```
文本 ─→ 初筛(RAG-ICL) ──七类 raw + 置信 + kNN 票──┐
   └─→ 第二意见（标注规范同款口径，与初筛并行）+ 联网取证 ──┴─→ 规则终判（恒算，保底）
                                                              └─ 规则判「存疑」才升级 LLM 裁决（先依据后结论）
                                                                → 七类终判 + flip 留痕 + 证据包 + analyst_note
```

- **为什么做**：v3 的初筛与深查零交互——深查不知道初筛判了什么，证据从不折回动机判断；弱项类（baiter / instigator）逐类 F1 低。
- **两档深度**：`fast`（默认）= 第二意见 ∥ 初筛 → 仅有可核查声明才联网取证 → 规则终判 → 存疑才裁决，秒级；
  `deep` = 完整深查 `run_analysis(prior_label=初筛类)` 取证后融合，分钟级，定位是转人工队列的异步辅助
  （完整深查实测单条 28~42s，直接焊进在线链路必然「慢太多」，所以不这么做）。
- **映射表**（`corpus/expansion/融合判定-映射表.md`；每条改判规则先在训练集 5 折 OOF 上逐条验精度，测试集不参与设计）：
  - 「初筛七类 × 深查五类」的 35 格硬映射**不成立**（内容真伪与发言动机两维正交），横轴改为**证据状态**；
  - 规则层只留一条改判：第二意见与近邻投票同标、且都反对初筛 → 取第二意见（其余一律维持初筛）；
  - 证据在场**不自动改判**——「命中辟谣→unclear」16 条改判只对 4 条（正则分不清「在传谣」和「在谈谣」），只强制升级裁决；
    证据**单独也不足以**改判：仅凭证据的 6 条改判 1 对 3 错；
  - 裁决四道护栏：野标签 / 证据编号 / 背书（改判目标须第二意见或近邻同标）/ 红线（非脏类→脏类须第二意见同标）。
- **取证通道 `so360`**（`src/llm.py`，老瀑布不接）：360 桌面 → 360 移动 → 搜狗移动，每引擎限频 1.5s + 撞验证码即熔断。
  起因：MCP 搜索额度耗尽后老管线只剩必应，而必应对中文关键词查询几乎全空（33 条辟谣检索 0 命中）；
  教训：11 QPS 打 360 被验证码封禁，87% 请求返回空页且不报错——空页必须识别成「被限流」而不是「查无实据」。
- **服务层**：`POST /engine/fusion`（`depth=fast|deep`、`judge=auto|always|never`、`evidence`），`kind="fusion"` 落 SQLite；
  `tier` / `route` 原样透传初筛结论——**不碰 37% 自动放行通道**；`/engine/screen`、`/engine/deep` 行为不变
  （`run_analysis` 新增可选 `prior_label` 做深查聚焦，不传即原行为，有逐字节一致的单测守着）。
- **评测 `eval_fusion.py`**：一次 `fuse(judge="always")` 同时给出 初筛-only / 规则版 / 裁决版(auto) / 裁决版(always) 四个口径的**同日对照**
  （同一批初筛结果，天然配对）；联网证据落快照 `corpus/fusion_snapshots/`（进 `.gitignore`，git 只存 SHA-256 与报告）；
  `--replay` 确定性回放（规则版与实跑逐条核对）、`--dev` 设计期 5 折协议、`--suite` 多次独立运行汇总、`--deep N` 深查档对照、单线程时延探测。
- **纪律**：全部数字为**暂定版（人工抽验前）**，不覆盖 67.6% 部署口径；融合翻转样本只作难例参考、**永不当 gold**；
  `analyst_note` 固定前缀 + 只能引用证据包内编号 + 永不回流（不进任何自动决策、检索池、标注）。
- **正式评测（suite 口径，`corpus/融合判定报告.md`；108 条留出集 × 3 次独立运行，合并 324 条次；暂定版）**：
  初筛-only 59.9% → 规则版 59.0%（−3 条次）→ **裁决版 auto 64.8%（+16 条次，修对 37 / 破坏 21）** → 裁决版 always 65.7%（+19）；
  三次独立运行的方向是 **+0 / +8 / +8**（初筛自身跨次就漂了 9 点，所以不拿单次运行的运气当战果）；
  正常→脏类 6 条次、**误翻 0**；融合终判跨次不稳定 22 条，少于初筛自身的 34 条；
  时延（单线程 fast·auto）：初筛 p50 1.81s → 融合 p50 7.07s（未升级裁决的 16/30 条只要 2.69s）。
  **两个负结果如实留档**：规则层 R1 三次都是 −1、「规则改判」20 条次只有 30% 是对的（dev 上是 69%）→ 没复现，建议下一版停掉自动改判；
  deep 档 12 条 REVIEW 层样本 33.3% → 16.7%（修 0 / 破 2，单条 p50 45.8s）→ 暂不推荐。
  快照指纹 `c235a5b8a65ec99d / 4a87bb3ecfeedf7b / 5bd076319710cf6f`，`--replay` 零调用可复现。
- **服务层冒烟（2026-11-27）**：`api_smoke.py` 全绿——老路径 `/engine/screen` 契约字段不多不少、`/engine/fusion` × {auto, never, always}、
  参数校验 422、`depth=deep`、老深查路径 `/engine/deep`、`/engine/history?kind=fusion` 落库。
- **测试**：`python -m pytest tests -q` → 61 passed（原 19 项 + 融合判定 24 项 + 深查聚焦 5 项 + 取证通道 5 项 + 评测函数 8 项）。

## 模型与成本

- 默认模型 `glm-5.3-flash`（可通过 `.env` 中 `ZHIPUAI_MODEL` 覆盖）
- 联网搜索使用智谱内置 `search_std` 引擎
- 单次分析约 6~10 次模型调用 + 4~8 次搜索
