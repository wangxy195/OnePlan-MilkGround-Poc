# DEV-01 开发完成报告

**任务**：妙可蓝多独立 POC 平台及数据底座建设（DEV-01）
**完成日期**：2026-12-24
**工作目录**：`OnePlan-MilkGround-Poc`（独立项目，未读取/修改 business-system、ISCP；未读取 `reference/` 客户原始 Excel；未 Push、未配置远程仓库）

## 1. 交付结论

DEV-01 范围内全部要求已实现并通过集中测试：

- 平台公共框架：企业级蓝/白/浅灰界面、左侧可折叠 8 组菜单、顶部场景/规则版本/数据状态、面包屑、统一业务表格/表单/消息/空态/未计算态、搜索/筛选/分页，全部资源本地内联，无 CDN。
- 结构化数据模型：41 个平台模型（主数据、业务规则、S&OP/MPS/日计划、低温调拨、数据版本、导入记录），迁移 `platform_core.0001_initial`。
- 主数据管理：11 类主数据的增删改查、搜索、筛选、分页与引用保护（外键 PROTECT）。
- Excel 数据管理：13 张合成模板（C01–C04、A01–A05、B01–B04）模板下载、上传、解析、预校验、错误反馈、预览、确认、事务写入、导入记录、数据导出闭环。
- 业务规则配置：规则编号/名称/业务域/范围/参数值/单位/优先级/硬软约束/启用/版本/来源/确认状态（已确认、演示假设、待确认）。
- 场景与版本管理：保留 v0.1 V0 只读、复制、修订号、Run 去重、快照、过期保护、确认、导出；新增场景专属 DataVersion、克隆隔离、参考版本禁止参与；原有 A/B 链路 30/70 箱案例保持正常。
- 文档：`01`–`10` 设计、字典、测试、报告、迁移指南、DEV-02 交接文档；测试证据在 `docs/dev01/evidence/`。

**集中测试实测：`manage.py check` 0 问题；`manage.py test` 22 项全部通过（原有 6 项 + DEV-01 16 项）。**

## 2. 实际功能清单

### 2.1 已实现
| 模块 | 功能 |
|---|---|
| 公共框架 | 可折叠侧栏、分组折叠、顶部场景下拉与状态标签、面包屑、统一表格/表单/按钮/消息/分页/空态、离线 CSS/JS |
| 01 计划工作台 | 业务概览（主数据/结构化数据统计、最近导入）、场景入口、供需风险摘要（读取现行 Run 真实缺口/覆盖） |
| 02 基础数据 | 产品族、SKU、半成品、规格分装关系、工厂、产线、仓库、战区、节点、供给关系、计量单位及换算、业务规则全部 CRUD + 查询/筛选/分页/删除引用保护 |
| 03 S&OP | 需求版本、需求明细、成品库存及确认供给数据查看/筛选/分页/导出；需求差异、供需平衡、保供分析标注“待开发” |
| 04 MPS | 产线额定产能、生产资格、最小起做量、清洗换线、关键物料用量、物料库存及到货查看/筛选/分页/导出；主生产计划、工厂分配标注“待开发”；计划结果/供需缺口模型与数据页预留 |
| 05 工厂日计划 | 生产日历、冻结排产数据查看/筛选/分页/导出；日计划建议、计划调整标注“待开发” |
| 06 低温调拨 | 战区需求目标、批次库存（净可分数量）、调拨在途与直发、路线/分段/车辆/车次（剩余载重容积、时窗）、货源优先级、温区兼容、调拨建议/异常数据查看/导出；双来源分货、拼车及异常改派标注“待开发” |
| 07 场景模拟 | 场景管理（场景+数据版本）、异常模拟（v0.1 V1 列表）、方案对比（同链路两 Run 指标与明细）、历史计算（过期标记/查看/导出） |
| 08 数据管理 | 数据导入向导、模板下载、预校验/预览/确认、导入记录列表/详情/写入汇总、数据校验页面、全部数据集 Excel 导出 |
| v0.1 保留 | `/s/<pk>/` 场景页、复制（新增结构化版本克隆）、保存输入、重算、确认、导出、对比、CSRF/只读保护、30/70 箱案例 |

### 2.2 明确未实现（显示“待开发 · 未实现”，无虚假计算）
- 03 S&OP：需求差异、供需平衡、保供分析。
- 04 MPS：主生产计划、工厂分配；排产/组批/共享产能算法。
- 05 工厂日计划：日计划建议、计划调整。
- 06 低温调拨：双来源分货优化、拼车配载/多 SKU 配载、动态改派；多战区共享库存算法。
- 真实客户模板字段映射（待获批脱敏模板）；用户账号/权限/审计；生产级部署与并发。

### 2.3 旧引擎与新数据底座关系（重要）
- v0.1 计算引擎（`poc/engine.py`，规则版本 `DEMO-0.1`）**未修改**，仍基于 Scenario JSON 输入；A 链 V1 缺口 30 箱、B 链 V1 缺口 70 箱保持。
- DEV-01 结构化数据模型与导入数据**尚未接入旧引擎**；界面在场景页标注“旧演示计算 DEMO-0.1 · 演示假设规则，与结构化数据底座相互独立”，结构化页面标注数据管理属性。
- 下一阶段接入接口与步骤见 `10_DEV02_HANDOVER.md`。

## 3. 新增与修改的代码文件

### 3.1 新增（未删除任何既有文件）
- `platform_core/`：`__init__.py`、`apps.py`、`navigation.py`、`context_processors.py`、`forms.py`、`registry.py`、`urls.py`
- `platform_core/models/`：`__init__.py`、`common.py`、`master.py`、`rules.py`、`planning.py`、`logistics.py`、`exchange.py`
- `platform_core/services/`：`__init__.py`、`versioning.py`、`importer.py`、`exports.py`
- `platform_core/views/`：`__init__.py`、`master.py`、`shell.py`、`data.py`
- `platform_core/templatetags/`：`__init__.py`、`portal.py`
- `platform_core/management/commands/seed_dev01.py`（含 `__init__.py`）
- `platform_core/migrations/0001_initial.py`
- `platform_core/tests/test_dev01.py`
- `templates/portal/`：`base.html`、`dashboard.html`、`crud_list.html`、`dataset_list.html`、`form.html`、`pending.html`、`scenarios.html`、`exceptions.html`、`runs.html`、`compare.html`、`risks.html`、`import_home.html`、`import_preview.html`、`import_records.html`、`import_record.html`、`validation.html`、`export_home.html`
- `docs/dev01/`：`01`–`10` 文档与 `evidence/` 6 份测试证据

### 3.2 修改
| 文件 | 修改内容 |
|---|---|
| `.gitignore` | 扩充排除 `.venv`、SQLite/备份、`.env*`、`reference/`、客户数据、导出、缓存、密钥、`.DS_Store`（已包含在 v0.1 基线提交） |
| `config/settings.py` | 注册 sessions/messages/staticfiles/platform_core；新增中间件、模板上下文处理器、会话消息存储 |
| `config/urls.py` | 挂载 `platform_core.urls`；保留 v0.1 `s/`、`r/` 路由 |
| `poc/views.py` | `copy` 操作调用 `clone_scenario_data` 克隆结构化版本；`page` 传递当前场景 id 给顶栏（计算逻辑/过期/确认/导出未改） |
| `templates/base.html` | 改为继承 `portal/base.html`，v0.1 页面接入新壳层 |
| `templates/home.html`、`templates/page.html` | 接入新样式与“旧演示计算 DEMO-0.1”标识；保留原有字段、按钮、文案与 URL |
| `README.md` | 更新 DEV-01 说明、macOS/Windows 启动、菜单、测试、安全 |
| `start-poc.cmd` | 启动序列增加 `seed_dev01`（幂等） |

`poc/tests.py` **未修改**；`poc/models.py`、`poc/engine.py`、`poc/forms.py`、`poc/management/commands/seed_demo.py`、`poc/migrations/0001_initial.py` **未修改**。

## 4. 数据模型与迁移情况

- 新迁移：`platform_core.0001_initial`（41 个模型及所有唯一约束/索引/外键）。
- 框架迁移：`sessions.0001_initial`（消息/会话依赖）。
- `poc.0001_initial` 保持已应用。
- 隔离验证：空库迁移成功（46 张表）；v0.1 备份副本升级成功（4 场景、4 Run 保留，新增 41 张平台表）。
- 实际库 `poc.sqlite3`：已备份至 `backups/poc_v0.1_20261224_145210.sqlite3` → 迁移成功 → `seed_dev01` 成功；现有 4 个场景（id 1–4）与 4 次历史计算（Run 1–4）完整保留，完整性检查 `ok`。
- 实际库新增合成主数据：6 单位/2 产品族/3 SKU/1 半成品/2 工厂/3 产线/3 仓库/2 战区/6 节点/5 供给关系/10 业务规则/9 温区兼容/1 参考版本（`REF-BASE`）与 1 条参考需求明细。
- 迁移过程记录：首次对 OneDrive 同步目录内的 `poc.sqlite3` 执行迁移时出现瞬时 `sqlite3.OperationalError: disk I/O error`，Django 事务已回滚（0 张平台表、4 场景/4 Run 完好）；随后重试成功。详见 09 号指南。

## 5. 实际执行的命令

```bash
# 环境与基线
.venv/bin/python -c "import sqlite3...; src.backup(dst)"      # 备份备份 API -> backups/poc_v0.1_20261224_145210.sqlite3
git init -b main && git add <白名单文件> && git commit -m "chore: establish v0.1 local baseline (DEMO-0.1)"
git tag -a v0.1 -m "v0.1 baseline before DEV-01"

# 生成迁移与隔离验证
.venv/bin/python manage.py makemigrations platform_core
.venv/bin/python manage.py check
cp backups/poc_v0.1_20261224_145210.sqlite3 tmp/migrate_test.sqlite3
POC_DB_PATH=$PWD/tmp/migrate_test.sqlite3 .venv/bin/python manage.py migrate --noinput
POC_DB_PATH=$PWD/tmp/migrate_test.sqlite3 .venv/bin/python manage.py seed_dev01

# 回归与 DEV-01 测试
.venv/bin/python manage.py test --verbosity 2

# 实际库迁移与种子（备份之后）
.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py seed_dev01
```

## 6. 实际测试结果

| 项目 | 结果 |
|---|---|
| `manage.py check` | System check identified no issues (0 silenced) |
| 全量 `manage.py test --verbosity 2` | **Ran 22 tests … OK**（22 通过 / 0 失败 / 0 错误） |
| 原有 v0.1 回归（`poc.tests` 6 项） | 全部通过（未修改测试与引擎） |
| DEV-01 测试（16 项） | 全部通过（主数据 CRUD/引用保护/规则状态、13 模板导入、校验、预览不写库、回滚、重复导入、B04 时窗/载重、模板表头、隔离/克隆/参考版本、快照/过期、菜单/页面、页面导出一致、空库/v0.1 升级迁移） |
| 实际库页面冒烟 | 13 个关键页面 GET 200（`06_actual_db_page_smoke.txt`） |
| 实际库数据状态 | 4 场景/4 Run 保留；41 张平台表；完整性 ok |

证据位置：`docs/dev01/evidence/`（`01_system_check.txt`、`02_full_tests_verbosity2.txt`、`03_actual_db_state.txt`、`04_migration_isolated_copy.txt`、`05_migration_empty_db.txt`、`06_actual_db_page_smoke.txt`）。

## 7. 客户数据及业务规则待确认项

| 编号 | 事项 | 当前状态 |
|---|---|---|
| 1 | 正式客户 13 张模板精确字段/表头/枚举映射（规则 R-P-002） | 待确认；未读取客户原始 Excel |
| 2 | 所有演示规则参数（10kg/箱、1065kg/h、冻结 60、覆盖 25、保质期 7 天、3kg/箱、0.01612m³/箱、战区B 20、中转 2h） | 演示假设 |
| 3 | 演示日期窗口 2026-12-01 至 2027-01-31 | 演示假设 |
| 4 | 车辆载重/容积上限取自模板车辆列并与车次一致、到达时间须落入收货时窗、发车须落入发车时窗、差异=系统−人工（容差0.01） | 演示校验假设，待业务确认 |
| 5 | 数据性质与规则确认状态的正式审批口径 | 待确认 |
| 6 | v0.1 旧演示规则是否升级为正式规则 | 待确认 |

## 8. 已知限制

- 旧引擎未接入结构化数据（本轮明确边界）；结构化页面仅做数据管理与查询/导出，不提供新算法计算。
- 导入为整文件单事务；不支持跨文件部分成功。
- `SourcePriority`、`ReleaseParameter`、`PlanResult/SupplyGap`、`TransferSuggestion/Exception` 为模型/页面/导出预留，暂无独立导入模板与维护页面。
- 本地单机无账号/权限；不适用于公网或多人并发生产使用。
- 上传文件解析在内存完成，限制 5MB。
- 测试日志直接重定向到 OneDrive 路径时曾出现 Python 退出码 120（文件系统同步/缓冲问题），已改为写临时目录后复制到 `docs/dev01/evidence/`；与平台代码无关。

## 9. Git 基线

- 本地仓库已初始化（默认分支 `main`），无 remote、无 Push。
- 基线提交 `9757638`（tag `v0.1`）仅包含源码/配置/文档/模板/启动脚本；已核对暂存清单不含 `.venv`、SQLite、`reference/`、备份、导出或密钥文件。
- DEV-01 改动已提交到本地 `main`（提交 `d9b3745`，`feat(dev01): enterprise POC platform and structured data foundation`），并打本地 tag `dev-01`；暂存检查确认不含数据库、备份、`reference/`、导出文件、`.venv` 或密钥。未配置远程、未 Push。
