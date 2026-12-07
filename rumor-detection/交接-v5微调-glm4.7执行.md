# 交接文档 · v5 微调训练收尾（交给 glm4.7 执行 · 2026-12-01 午）

> 接收人：glm4.7（新窗口冷启动也能执行）
> 交接人：蕾姆（GLM-5.2 主会话，上午额度用完光荣退场）
> 给昴君的新窗口引导语（直接粘贴）：
> **「读 E:\蓉华学习资料\ai0622教师机(F46B8C668514)\project\我的简历\造谣反串检测系统\交接-v5微调-glm4.7执行.md，按文档顺序执行，遇到文档没写的情况先汇报再动手。」**

## 〇、项目背景（30 秒版）

「造谣反串检测系统」：中文评论七类发言动机判定（normal/hotblood/instigator/baiter/falseflag/shill/unclear）。
现有架构 = 检索增强 ICL 初筛（Ollama dmeta 嵌入 + GLM 判官）+ LangGraph 深查 + v4 融合裁决层。
数据基座 dataset_v3 = **10080 条精标**（今天上午刚完成五席投票扩编，每一票可溯源）。
**v5 里程碑（昴君提议）**：RoBERTa 微调分类器作为第四路独立信号接入融合层——「微调模型判动机 → GLM 查数据 → GLM 比对两者终判」。

**M1/M2/M3 代码已全部完成且 pytest 68 全绿**。当前卡在 M1 的最后一步：训练本体已跑完，死在产物落盘的 JSON 序列化 bug。你的任务 = 修 bug → 重跑训练 → 评测 → 演练 → 汇报。

## 一、环境速查（全部已验证）

| 项 | 值 |
|---|---|
| Python（唯一正确解释器） | `D:\ano\envs\venv_ml\Scripts\python.exe`（系统 python 没装 numpy，别用） |
| GPU | RTX 4060 Laptop 8GB，torch 2.7.0+cu126 可用（训练日志已确认 device=cuda） |
| 基座模型四件套 | `model/_base_chinese_roberta/`（config/vocab/tokenizer_config/pytorch_model.bin 411MB，已从 ModelScope 下载完毕，**不用再下**） |
| 工作目录 | `E:\蓉华学习资料\ai0622教师机(F46B8C668514)\project\我的简历\造谣反串检测系统`（下文相对路径都基于此） |
| Ollama | http://127.0.0.1:11434（若 `curl /api/tags` 不通：`ollama serve` 后台拉起） |
| PostgreSQL+pgvector | localhost:5433 免密，库 rumor_detect（若连不上：`powershell -NoProfile -File corpus/tools/start_rumor_pg.ps1`） |
| 智谱 API | `.env` 的 ZHIPUAI_API_KEY（**判官用 glm-5.2**；glm-5.3-flash 这两天状态不稳已被昴君禁用） |
| 执行纪律 | Windows 原生 exe 封装进 .ps1 或用 venv 完整路径；Git Bash 禁 `< 文件` 重定向；中文路径一律双引号 |

## 二、立即执行：修 train_ft.py 的 JSON 序列化 bug

**故障定位（已确诊，不用再查）**：训练/评测/校准/保存全部完成（日志尾部有 `Writing model shards: 100%`），死在 `json.dump(meta)` —— `TypeError: Object of type int64 is not JSON serializable`。
根因：`warn_sim()` 里 `sum(f and t for ...)` 的元素是 `numpy.bool_`（`max(row) >= min_conf` 是 numpy 比较），sum 结果是 `np.int64`；另外 `dev_macro_f1`/`macro_f1`/`weighted_f1` 经 `round(f1_score(...))` 保留为 `np.float64`，是同类地雷。

**修法（两处，都在 train_ft.py）**：

1. `warn_sim()` 函数开头三个计数改为显式 int：
```python
    tp = int(sum(1 for f, t in zip(flagged, truth_bad) if f and t))
    fp = int(sum(1 for f, t in zip(flagged, truth_bad) if f and not t))
    fn = int(sum(1 for f, t in zip(flagged, truth_bad) if not f and t))
```

2. `main()` 落盘 meta 前（`with open(os.path.join(out_dir, "meta.json") ...` 之前）加一行兜底：
```python
    meta = json.loads(json.dumps(meta, ensure_ascii=False, default=lambda o: int(o) if isinstance(o, np.integer) else float(o)))
```
同时把 `dev_scores[name] = best_f1` 改为 `dev_scores[name] = float(best_f1)`。

3. 清掉上次失败留下的半成品归档（有模型无 meta，无价值，可安全删除）：
```bash
rm -rf "model/ft_screen_archive/baseline_v3"
```

## 三、重跑训练（预计 1.5~3 小时，放后台 + 监控）

```bash
cd "<工作目录>" && "D:/ano/envs/venv_ml/Scripts/python.exe" train_ft.py --archive-to baseline_v3
```

- 参考：实测 A 案 epoch1 = 653s（含 CUDA 预热），后续 epoch 更快；三案 × ≤5ep，dev macro-F1 两轮无提升自动早停。
- **放后台跑**（run_in_background），用 until 循环监控 epoch 行出现，别傻等。
- 完成标志：日志出现 `[落盘] ...ft_screen_archive\baseline_v3（variant=...）` 和 `[报告] 追加`。
- **训练期间不要闲着**：先做第六节的「不依赖模型的事」。

## 四、训练完成后：发布 + 三口径评测

```bash
# 1. 发布为部署档案（把 baseline_v3 复制为 current；meta.json 必须已存在）
cp -r "model/ft_screen_archive/baseline_v3" "model/ft_screen_current"

# 2. 三口径评测（v3 测试 2016 / 旧 108 哨兵 / 时延）→ 落 corpus/exp_runs/ft_eval_latest.json + 报告追加
"D:/ano/envs/venv_ml/Scripts/python.exe" eval_ft.py
```

- 判读基准：v3 测试 acc 对照 kNN 79.5% / ICL(glm-5.2) 77.5%；旧 108 对照 ICL v1池 64.8%（同日同判官）。
- 时延预算：单条 p50 < 50ms（GPU）达标。
- **如实纪律**：macro-F1 受稀类 support=3 拖累属已知噪声，报告里注明，不许修饰。

## 五、持续学习演练（M4 核心，给「每日回流」叙事以实证）

简化务实版（目的是证明 SOP 管线可运行，不是训练效果）：
1. 从 `corpus/dataset_v3.jsonl` 抽 `batch=P4-expansion` 的行 **300 条**，存 `corpus/deltas/delta_演练20261201.jsonl`（字段同构）；
2. 跑 `python corpus/tools/daily_retrain.py`（dry-run：重训临时档案 → 双基准门禁 → 决定落 `corpus/retrain_log.jsonl`，**不加 --publish 不动 current**）；
3. 检查 retrain_log 一行记录完整（新包清单/双基准数字/决定）；
4. 汇报门禁判定与耗时。这轮演练约 30~60 分钟。

（可选项，时间够再做：跑全量 2285 条 P4 delta 版演练。）

## 六、不依赖训练模型、现在就能做的事

1. **融合 on/off 对照准备**：读 `eval_fusion.py` 的 argparse（`--suite`/回放机制），规划 ft off/on 两轮 108 条对照的命令；ft 信号开关 = `PUT /engine/config {"ft_screen": "on"}`（需 X-Engine-Token，`.env` 的 ENGINE_ADMIN_TOKEN；或直接改 `config/screen_policy.json` 的 `"ft_screen"` 键——策略文件 mtime 热加载）。等 current 发布后执行两轮，产出对照表。
2. **pytest 回归**（每改一次代码必跑）：`python -m pytest tests/ -q` —— 当前 68 passed，**必须保持全绿**（含新 tests/test_ft.py 的 7 个）。
3. 熟悉融合层改动（已完成的 M3，别重复改）：`src/fusion.py` 的 `_first_stage`（ft 进并行池）、`judge_input`（材料新增微调分类器行）、`_assemble`/`history_payload`（ft_label/ft_confidence 字段）；策略键在 `src/screen_rag.py` DEFAULT_POLICY（`ft_screen: off`）。**rule_fuse 与四道护栏零改动是纪律**（新改判规则须 dev 5 折 OOF 准入，本轮不做）。

## 七、已完成成果清单（防重复劳动，都别重做）

| 成果 | 位置 |
|---|---|
| v3 数据基座 10080 条（五席 7500 全票 + 340 仲裁 + red 75 排除） | corpus/dataset_v3.jsonl + corpus/expansion_v3/（votes/聚合统计/人工抽验清单） |
| pgvector 三池入库（541/2826/10080 × 768 维）+ 等价门禁三池 PASS + 引擎双后端 + 降级演练 | 库 rumor_detect；src/vector_store.py；corpus/tools/pg_numpy_equiv.py |
| glm-5.2 评测：v3 内部 ICL 77.5%/0.377；交叉 108 三池 64.8/53.7/38.0 | corpus/exp_runs/v3_icl_k10_explicit.* / cross_icl_108_5.2.json |
| 部署口径建议书（dataset 钉 v1、backend 默认 numpy、待昴君拍板） | corpus/expansion_v3/部署口径建议书.md |
| 数据基座报告 v3（含事故台账） | corpus/expansion_v3/数据基座报告-v3.md |
| 简历口径卡（55 万级真加法话术）+ 豆包修改意见书 | 我的简历/模拟面试带答案版/19-数据规模口径卡.md、我的简历/豆包修改意见-项目一数据口径升级.md |
| 持续学习运维手册 | corpus/持续学习运维手册.md |

## 八、禁区（红线，违反任何一条都要在汇报里说明原因）

1. **不重跑**：五席投票、聚合仲裁、build_dataset_v3、pgvector 同步、glm-5.2 评测——全部已定稿；
2. **不用 glm-5.3-flash 当判官**（这两天状态不稳，昴君已裁决；其历史数字已作废清档）；
3. **测试集纪律**：dataset_v3 测试 2016 条 + 旧 108 条 + dev 807 条绝不参与训练与任何选择；合成只进训练；
4. **rule_fuse/四道护栏零改动**；`/engine/screen` 契约字段只增不改；
5. 简历数字口径红线见《19-数据规模口径卡》第四节（55 万=原始池真加法，标注语料只说 1 万，**禁止说标注 10 万**）；
6. 负结果如实落档（准确率掉了就是掉了，写成「低于基线 X pt，原因假设 Y」），这是本项目的立身纪律。

## 九、汇报格式（做完后给昴君的总结要含）

1. 修复与重训：variant 选择（消融三案 dev macro-F1）+ 耗时；
2. 三口径数字表：v3 测试 acc/macro-F1/预警/放行仿真 + 旧 108 + 时延 p50，并排 kNN/ICL 基线；
3. 持续学习演练：门禁判定 + retrain_log 记录样例；
4. 融合 on/off 对照表 + 是否建议默认开 ft_screen（数字说话）；
5. 遗留与建议（若有）。
