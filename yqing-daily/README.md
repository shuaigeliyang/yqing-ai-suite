# 舆情日报/预警服务（yqing-daily）

同源四件套之四：**AI 增值的运维闭环**。定时从业务平台（yqing-platform :8400）拉取数据，
24h 窗口聚合 → 预警规则评估 → **GLM 撰写 Markdown 日报**（失败规则模板兜底）→ 落库 + 落盘 + 前端呈现。
**SpringBoot 3.2 + JDK 17**，每日 08:00 定时生成，亦可手动触发。

```
@Scheduled 每日 08:00 / POST /api/report/trigger
   └─ ReportService.generate()
        ├─ PlatformClient ──HTTP :8400──> 业务平台（服务账号 auditor 最小权限登录）
        │      拉取 /api/stats/overview + /api/tickets（分级超时 2s/10s，失败 → 降级报告）
        ├─ 24h 窗口聚合（新增工单/HIGH/MID/LOW/转人工积压/引擎健康/误报数）
        ├─ AlertService 预警规则引擎
        │      R0 PLATFORM_DOWN  CRITICAL  平台不可达
        │      R1 ENGINE_DOWN    CRITICAL  检测引擎离线（联动平台探针）
        │      R2 HIGH_SPIKE     WARN      24h HIGH 工单 ≥ 阈值（突增）
        │      R3 MANUAL_BACKLOG WARN      转人工积压 ≥ 阈值
        │      R4 MISJUDGE_BURST INFO      误报标记累积 → 触发语料回流提醒
        ├─ GlmClient ──HTTPS──> GLM API（低温度+关思考，3 次重试，失败 → 规则模板兜底）
        └─ 落库 daily_report（按天幂等覆盖）+ alert_record + 落盘 reports/daily-yyyy-MM-dd.md
```

## 快速开始

```powershell
# 0. 建库（mysql.exe 用绝对路径 + source，Git Bash 重定向静默空跑教训）
mysql.exe -uroot -p*******(脱敏) -e "source sql/init.sql"

# 1. 前置：引擎 :8300 + 平台 :8400 在线；GLM Key 从环境变量 ZHIPUAI_API_KEY 读
$env:ZHIPUAI_API_KEY = '<your-key>'
java -jar target\yqing-daily-1.0.0.jar   # :8500

# 2. 冒烟（含杀引擎 → CRITICAL 预警的跨服务降级链实测；注意：会 kill 8300 进程）
powershell -NoProfile -ExecutionPolicy Bypass -File smoke.ps1

# 3. 浏览器打开 http://127.0.0.1:8500  （日报渲染 / 预警表 / 历史列表 / 一键生成）
```

## 冒烟记录（2026-11-23 实测）

| 链路 | 结果 |
|---|---|
| 服务账号登录平台（auditor） | ✅ role=AUDITOR |
| 种子高危内容 ×4 → 平台建单 | ✅ 3 条 HIGH（钓鱼/水军/反串 0.8~0.85）+ 1 条转人工 |
| 触发日报（引擎在线） | ✅ mode=AI，13 条新工单 7 HIGH，3 条告警（HIGH_SPIKE/MANUAL_BACKLOG/MISJUDGE_BURST） |
| **杀引擎 → 再触发** | ✅ **[CRITICAL] ENGINE_DOWN**，日报仍 AI 生成（数据来自平台侧缓存事实），告警 4 条 |
| 引擎恢复 → 再触发 | ✅ engineUp=true，日报回到在线版（按天幂等覆盖） |
| AI 日报质量 | ✅ 引用真实工单号、识别「脉冲式集中投放」、四段结构、告警段程序拼装保真 |

### 降级路径补测（2026-11-24 实测 · smoke-degrade.ps1 一键含自动恢复）

| 降级路径 | 结果 |
|---|---|
| GLM Key 改坏 → 触发日报 | ✅ `genMode=RULE_FALLBACK`，报告标题「（规则模板兜底版）」，数字全来自系统统计（证据 `reports/evidence-testA-rulefallback.md`） |
| 停平台 :8400 → 触发日报 | ✅ `[CRITICAL] PLATFORM_DOWN`「业务平台不可达，今日日报为降级报告」；GLM 仍在线（mode=AI）但只按降级事实写研判、不编数据（证据 `reports/evidence-testB-platformdown.md`） |
| 服务恢复后再触发 | ✅ mode=AI 回到在线版，3 条 WARN/INFO 照常（按天幂等覆盖） |

> 踩坑补记：①PS 5.1 下 `taskkill` stderr + `$ErrorActionPreference=Stop` 会把双监听 PID 的第二次击杀变成终止错误——杀端口函数要「PID 去重 + cmd /c 吞 stderr」；②PowerShell 函数内 `Write-Output` 会混进返回值管道污染断言——函数内打印一律 `Write-Host`；③PS 5.1 对单元素结果 `.Count` 可能为 null——包一层 `@(...)` 再数。

## AI 工作流助手（assistant 模块 · 2026-11-25）

> 定位：**为工作流而生**——把「查待审核 / 下载报表 / 批量送检 / 跑门禁 / 问策略并应用」这些每天要点十几下的操作，
> 收口成一句自然语言或一个按钮；四个系统（引擎 :8300 / 平台 :8400 / 门禁 :8600 / 日报 :8500，控制面 :8700 可选）在这里联动。

```
昴君的一句话 ──▶ AssistantOrchestrator（ReAct 循环 · JSON 动作协议 · 模型无关）
                    │  system = 人设 + 输出协议 + 纪律 + 工具目录 + 当前上下文（日期/最新日报/平台三个数）
                    │  每步只做一件事：{"type":"tool",...} → 执行 → 观察回灌 → {"type":"final",...}
                    ├─ 读类工具（12 个）：platform_overview / list_pending_tickets / list_daily_reports / get_daily_report /
                    │   recent_screenings / system_health / get_alert_thresholds / quality_strategy
                    ├─ 写·同步：export_business_report（tickets/reviews/daily/regress/usage → CSV，UTF-8 BOM）
                    ├─ 写·异步（任务中心 JobManager，前端轮询进度）：batch_screen / generate_daily_report / run_regression
                    └─ 任意一级失败 → IntentRouter 关键词兜底（待审核/导出/策略/健康/门禁/日报）→ 回答永远有产出

策略顾问（「如何检验得更准」）：证据包 = 平台复核台账（金标 vs 引擎标签混淆对、误报率）+ 门禁失败用例
  + 引擎逐类 F1/当前策略/数据基座 → 规则建议（确定性）+ AI 建议（白名单动作）→ 卡片【应用】
  → POST /api/assistant/apply：set_alert_threshold / set_engine_thresholds / set_engine_gate / add_feedback_case /
    rerun_regression / sync_feedback（控制面）→ 每次写操作落 assistant_action_log 审计
```

| 接口 | 作用 |
|---|---|
| `POST /api/assistant/chat` | 对话编排（返回 reply / mode / steps / cards / jobId） |
| `POST /api/assistant/quick` | 快捷动作（不经模型）：pending / export / batch / strategy / health / generate-report / regression… |
| `POST /api/assistant/upload` | 上传 TXT/CSV（每行一条或含 text 列）→ fileId，供 batch_screen 引用 |
| `GET /api/assistant/jobs[/{id}]` | 任务中心（批量送检 / 生成日报 / 跑门禁的进度与结果） |
| `POST /api/assistant/apply` | 应用策略（写操作唯一入口，落审计） |
| `GET /api/assistant/actions` `/tools` `/thresholds` `/files/{name}.csv` | 审计 / 能力清单 / 当前阈值 / 下载导出报表 |

**工程纪律**（与日报生成同一套）：数字只来自工具结果（模型只做解读与编排）；写操作只在明确要求时执行；
配置变更必须由人点「应用」；GLM/平台/门禁任一不可达都降级到规则应答，不空转不编造。

**联调冒烟（2026-11-25 实测，API 级）**：40/40 通过——引擎契约（v1 字段 + tier/raw_label/knn_label/agree）、平台待审核概览与 CSV 导出
（BOM）、助手 12 个工具、文件上传→批量送检任务（3 条→建单）、ReAct 对话（自动调用 list_pending_tickets / export_business_report）、
策略顾问（规则 3 条 + AI 3 条）→ 应用阈值/引擎门槛/金标回流（门禁 feedback suite +1）、回归门禁任务、四系统健康、日报生成任务。

## 设计要点

1. **日报永远有产出**：平台挂 → 降级报告；GLM 挂 → 规则模板；任何一级失败都落到下一级；
2. **告警段程序拼装**：AI 只写研判，告警列表由代码拼进 Markdown——数字永远准确，模型只负责解读；
3. **按天幂等**：同日重触发生成 = 覆盖更新（日报表 unique(report_date)，告警先清后插）；
4. **服务账号最小权限**：用 auditor 角色而非 admin 拉数据——服务间认证的权限纪律；
5. **预警阈值可配**（application.yml 缺省 → `AlertThresholds` 运行时可调、落盘 `data/alert-thresholds.json`；小助手「应用」改的就是它）；
6. **小助手配置**：`engine.admin-token`（与引擎 `.env` 的 `ENGINE_ADMIN_TOKEN` 一致才可下发策略）、`cloud.admin-token`（可选，用量报表/飞轮同步）；都从 `secrets.local.bat` 注入。

## 踩坑记录（2026-11-23）

1. **Git Bash `< sql/init.sql` 静默空跑**：exit 0 但什么都没执行——改用
   `mysql.exe 绝对路径 -e "source sql/init.sql"` + `show tables` 回读验证；
2. **管道吃掉退出码**：`winget install ... | tail` 的 exit 0 是 tail 的，winget 根本没跑成
   （`command not found` 被管道吞了）——判断成败看第一个命令或用 PIPESTATUS；
3. **降级报告的数据新鲜度**：引擎挂掉后日报的统计数据仍来自平台（引擎探针翻 false），
   日报侧无需直连引擎——单上游编排，降级路径天然简单；
4. **前端 CDN 依赖本地化**：Vue/axios/marked 原走 jsdelivr，国内网络断连时页面 `{{ }}` 裸奔
   （Vue 未挂载）——依赖进 `static/vendor/` 打包进 jar，改相对路径引用；跨项目复制 vendor 时
   要逐文件核对（曾漏拷 echarts 致平台图表静默白屏）。
