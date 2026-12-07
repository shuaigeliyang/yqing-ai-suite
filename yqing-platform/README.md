# 舆情业务管理平台（yqing-platform）

同源四件套之三：**Java 业务底座**。把「舆情智能分析平台」的检测结果接入真实业务流程——
工单流转、人工复核、数据大屏、误报回流。**SpringBoot 3.2 + JDK 17**，REST 调用 Python 检测引擎。

```
审核员 ──浏览器──> Vue3 工作台/大屏（static/index.html）
                      │ HTTP :8400
                SpringBoot 平台
                ├─ JWT 认证 + 角色拦截（ADMIN/AUDITOR）
                ├─ 内容上报 → 业务规则映射风险等级 → 工单
                ├─ 复核状态机：PENDING/PENDING_MANUAL → CONFIRMED/FALSE_ALARM（审计留痕）
                ├─ 误报回流：misjudge_flag → JSONL 导出 → 接回引擎语料管线（同源闭环）
                └─ EngineClient ──HTTP :8300──> Python 检测引擎（app_api.py）
                       └─ 容错：连接 2s/读 15s 超时、失败转 PENDING_MANUAL 人工队列（降级不丢数据）
```

## 快速开始

```powershell
# 0. 建库（MySQL 8，root 密码在 application.yml）
mysql -uroot -p < sql\init.sql

# 1. 启动 Python 引擎（项目①目录）
D:\ano\envs\venv_ml\Scripts\python.exe -m uvicorn app_api:app --host 127.0.0.1 --port 8300

# 2. 编译打包 + 启动平台（注意：重启前先杀旧进程，Windows 文件锁会让 repackage 失败）
mvn package -DskipTests
java -jar target\yqing-platform-1.0.0.jar   # :8400

# 3. 冒烟（引擎开/关各跑一遍：在线初筛路径 + 降级转人工路径）
powershell -NoProfile -ExecutionPolicy Bypass -File smoke.ps1

# 4. 浏览器打开 http://127.0.0.1:8400  （admin/admin123 或 auditor/audit123）
```

## 冒烟记录（2026-11-23 实测）

| 链路 | 结果 |
|---|---|
| JWT 登录 | ✅ code=0，role=ADMIN |
| 上报→引擎初筛→建单 | ✅ hotblood 0.6→LOW PENDING；normal 0.95→不建单；unclear→转人工 |
| **引擎降级**（杀掉 8300） | ✅ 内容照常落库 + PENDING_MANUAL 工单（大屏 engineUp=False） |
| 复核状态机 | ✅ CONFIRM→CONFIRMED；FALSE_ALARM→误报标记，审计留痕 |
| 误报回流 | ✅ /api/corpus/misjudged 导出 JSONL，可接回项目①语料管线 |
| 大屏统计 | ✅ 分类分布/趋势/风险分布/待办/引擎健康 |

## 风险映射（业务规则）

| 引擎动机 | 平台动作 |
|---|---|
| normal | 只落内容，不建单 |
| hotblood | LOW 工单 |
| instigator | MID 工单 |
| baiter / shill / falseflag | HIGH 工单 |
| unclear / **引擎不可用** | **PENDING_MANUAL 转人工**（宁可人工，不漏风险） |

## 踩坑记录

1. **JDK 25 + Lombok**：SB 3.2.5 默认 Lombok 版本不支持新 JDK，且 JDK 23+ 默认禁用注解处理——
   pom 显式 `lombok.version=1.18.48` + `annotationProcessorPaths` 双修复；
2. **Windows jar 文件锁**：运行中的 fat jar 被锁定，mvn repackage 失败产出 thin jar
   （报「没有主清单属性」）——重启顺序必须 = 杀进程 → package → 启动；
3. **降级路径 NPE**：`Map.of` 不允许 null，降级时引擎字段全空直接 NPE 且事务回滚丢数据——
   所有 Map.of 值必须兜底非空；
4. **Git Bash → PowerShell**：中文 JSON/`$_` 展开/GBK 日志三连坑，统一改 `.ps1` 脚本文件执行
   （中文 body 走 UTF-8 文件 + `[Text.Encoding]::UTF8.GetBytes`）；
5. **前端 CDN 依赖本地化**：Vue/axios/ECharts 原走 jsdelivr CDN，国内网络时通时断导致页面
   全部 `{{ }}` 裸奔（Vue 未挂载）——依赖下载进 `static/vendor/` 打包进 jar，页面改相对路径
   引用，离线/内网均可用（API 冒烟全过 ≠ 前端能渲染，GUI 验收必须单独做）。

## 数据飞轮源头 & SaaS 租户隔离（2026-11-25）

- **复核即标注**：`POST /api/tickets/{id}/review` 新增可选 `trueLabel`（normal/hotblood/instigator/baiter/shill/falseflag）；
  `GET /api/tickets/feedback?sinceId=&limit=` 以 `review_log.id` 为游标增量导出复核结果，并推导金标：
  显式标签 > 误报→normal > 确认且非抽检→引擎标签；抽检单确认风险却未给标签 → `expectedLabel=null`（跳过）。
  规则是纯函数 `TicketService.expectedLabel()`（`FeedbackGoldTest` 10 组表驱动）。
- **租户归属**：`source=saas:<code>[:channel]` 解析为 `tenant_code` 落到 `content_item` 与 `risk_ticket`；工作台 `GET /api/tickets?tenant=` 可按租户过滤，
  前端审核台增加「租户」列与过滤框。验证：`verify-tenant.ps1`（7 项）。
- 单测 45 个：`mvn package` 全绿。

## 待审核概览 & CSV 导出（2026-11-25 · 日报 AI 工作流助手的上游接口）

| 接口 | 鉴权 | 说明 |
|---|---|---|
| `GET /api/tickets/pending-summary?limit=` | 登录 | 待审核概览：分级计数（状态:等级→数量）、最老工单已等待小时数、抽检数、最近 N 条（含内容摘要与引擎判定）——小助手「有哪些待审核」一次请求答完 |
| `GET /api/tickets/export?status=&level=&tenant=&days=` | AUDITOR/ADMIN | 工单台账 CSV（服务端生成，UTF-8 BOM，Excel 直接打开；最多 5000 行） |
| `GET /api/reviews/export?days=` | AUDITOR/ADMIN | 复核台账 CSV（含真实标签与金标推导列，可直接做算法回流清单） |

- 审核工作台新增三个「⬇ 导出」链接（带 token 拉 blob 再触发保存），侧栏新增「AI 工作流助手」入口；
- 转义按 RFC 4180（`CsvBuilder`），BOM 解决 Excel 双击乱码；
- 踩坑：`Map.of(...).getOrDefault(null, …)` 对 null 键直接 NPE——引擎不可用时 `engineLabel=null`，`RiskPolicy.labelZh` 先判空（降级路径的老朋友）。
- 联调：日报小助手 40 项冒烟全过（见 `yqing-daily/README.md`），平台 45 单测全绿。
