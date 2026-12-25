# DEV-01 集中集成测试报告

**执行日期**：2026-12-24
**环境**：macOS Darwin 25.6.0，Python 3.12.16，Django 6.0.11，openpyxl 3.1.5，SQLite（工作目录位于 OneDrive 同步目录）
**命令解释器**：`OnePlan-MilkGround-Poc/.venv/bin/python`

## 1. 执行命令与结果汇总

| # | 命令 | 实际结果 | 证据 |
|---|---|---|---|
| 1 | `.venv/bin/python manage.py check` | 退出码 0；`System check identified no issues (0 silenced).` | `evidence/01_system_check.txt` |
| 2 | `.venv/bin/python -u manage.py test --verbosity 2 > /tmp/dev01_full_tests.log`（复制至 evidence） | 退出码 0；`Found 22 test(s)`；`Ran 22 tests in 1.623s`；`OK`；22 个 `... ok` | `evidence/02_full_tests_verbosity2.txt` |
| 3 | 隔离副本：`cp backup -> tmp/verify_iso.sqlite3`; `POC_DB_PATH=... manage.py migrate`; `seed_dev01` | 退出码 0；升级前 4 场景/4 Run/0 平台表；升级后 4 场景/4 Run/41 平台表/10 规则；`integrity ok` | `evidence/04_migration_isolated_copy.txt` |
| 4 | 空库：`POC_DB_PATH=... manage.py migrate --noinput`（临时空文件） | 退出码 0；46 张表（poc 2 + platform_core 41 + session 1 + sqlite 内部/迁移表）；`integrity ok` | `evidence/05_migration_empty_db.txt` |
| 5 | 实际库迁移后状态查询（只读 sqlite 连接） | 4 场景、4 Run 保留；`platform_core.0001_initial`、`sessions.0001_initial` 已应用；41 平台表；10 规则（9 演示假设 + 1 待确认）；`integrity ok` | `evidence/03_actual_db_state.txt` |
| 6 | 实际库页面冒烟（Django Client GET 13 个 URL） | 全部 HTTP 200 | `evidence/06_actual_db_page_smoke.txt` |

## 2. 任务书第十条 15 项必测覆盖明细

| 序号 | 必测项 | 对应用例 | 结果 |
|---|---|---|---|
| 1 | Django 系统检查 | `call_command('check')` + 命令实测 | 通过 |
| 2 | 空数据库初始化及迁移测试 | `MigrationTests.test_empty_database_migrate` + 实测 | 通过 |
| 3 | 现有 v0.1 数据库副本升级测试 | `MigrationTests.test_v01_database_copy_upgrade_preserves_data` + `evidence/04` | 通过 |
| 4 | 原有 6 项自动化测试回归 | `poc.tests.POC` 6 项（原文件未修改） | 6/6 通过 |
| 5 | 主数据新增、修改、查询与引用保护 | `MasterDataTests.test_master_crud_search_filter_pagination_and_reference_protection` | 通过 |
| 6 | Excel 正常导入 | `ImportTests.test_normal_import_all_templates_preview_then_confirm_and_duplicate_guard`（13 模板） | 通过 |
| 7 | Excel 异常字段及关联校验 | `test_invalid_cells_blank_not_zero_and_foreign_key_errors`、`test_b04_cross_leg_and_window_validation` | 通过 |
| 8 | 导入预览不写入业务数据 | 正常导入用例预览阶段断言 + 预览页检查 | 通过 |
| 9 | 导入失败后的事务回滚 | `test_transaction_rollback_on_failure` | 通过 |
| 10 | 重复导入防护 | 正常导入用例后半段（hash 重复 + 二次确认阻止） | 通过 |
| 11 | 场景数据隔离 | `test_scenario_data_isolation_clone_and_reference_exclusion` | 通过 |
| 12 | 历史结果快照一致性 | `test_snapshot_immutability_stale_control_and_export_consistency` | 通过 |
| 13 | 旧计算结果过期控制 | 同上后半段 + `poc.tests.POC.test_workflow` | 通过 |
| 14 | 页面数据与 Excel 导出一致性 | `test_page_table_and_excel_export_consistency`、`test_export_all_datasets_and_import_records_pages` | 通过 |
| 15 | 八大菜单及已实现页面访问测试 | `test_dashboard_menu_all_sections_and_pages`、`test_structured_data_pages_show_imported_rows_and_filter_by_version` | 通过 |

## 3. 逐项测试结果（22 项）

### 原有 v0.1 回归（6 项，全部 ok）
- `poc.tests.POC.test_baseline_csrf_and_invalid` — 只读基准 403、CSRF 403、非法输入不落库
- `poc.tests.POC.test_capacity_freeze` — 线时为 0 时缺口 30、冻结 60 不变
- `poc.tests.POC.test_cases` — A 基准缺口 0/异常 30；B 基准缺口 0/异常 70
- `poc.tests.POC.test_dedup_and_transport` — 在途已计入现货去重、P-M 停用、P-B 分配 33、缺口 77、P-C 中转不足
- `poc.tests.POC.test_home_and_seed_idempotent` — 首页含“V1 包材延期”、种子幂等 4 场景/4 Run
- `poc.tests.POC.test_workflow` — 复制、预览、重算、过期导出 409、历史查看、重复重算去重、确认、Excel 对账

### DEV-01 新增（16 项，全部 ok）
- `ImportTests.test_normal_import_all_templates_preview_then_confirm_and_duplicate_guard`
- `ImportTests.test_invalid_cells_blank_not_zero_and_foreign_key_errors`
- `ImportTests.test_transaction_rollback_on_failure`
- `ImportTests.test_b04_cross_leg_and_window_validation`
- `ImportTests.test_template_download_headers_match`
- `MasterDataTests.test_master_crud_search_filter_pagination_and_reference_protection`
- `MasterDataTests.test_rule_confirmation_status_distinct`
- `PageAndExportTests.test_dashboard_menu_all_sections_and_pages`
- `PageAndExportTests.test_page_table_and_excel_export_consistency`
- `PageAndExportTests.test_export_all_datasets_and_import_records_pages`
- `PageAndExportTests.test_structured_data_pages_show_imported_rows_and_filter_by_version`
- `ScenarioAndVersionTests.test_scenario_data_isolation_clone_and_reference_exclusion`
- `ScenarioAndVersionTests.test_snapshot_immutability_stale_control_and_export_consistency`
- `ScenarioAndVersionTests.test_long_text_not_broken_and_legacy_formula_unchanged`
- `MigrationTests.test_empty_database_migrate`
- `MigrationTests.test_v01_database_copy_upgrade_preserves_data`

## 4. 问题发现与修复记录

开发过程中测试发现的实现问题均在任务范围内修复并回归通过：

| # | 发现问题 | 修复 | 回归结果 |
|---|---|---|---|
| 1 | 有解析错误的文件中，语义校验（主外键等）因提前短路未执行，错误反馈不完整 | `preview_upload` 对已解析行始终执行语义校验并合并错误 | 通过 |
| 2 | 可空外键（如产线为空时的 `factory.code`）在页面/导出路径解析时抛 `AttributeError` | `registry.resolve` 对中途 `None` 返回空值 | 通过 |
| 3 | 导入日期时间保存时区告警（naive datetime）且展示可能偏移 | `decode` 对日期时间执行 `timezone.make_aware`；`pretty` 对 aware 时间做本地时区转换 | 通过，无 RuntimeWarning |
| 4 | 测试样例中筛选参数与创建归属不一致导致断言失败 | 修正测试数据归属（不改业务规则与预期结果） | 通过 |
| 5 | 实际库首次迁移出现 OneDrive 目录瞬时 `disk I/O error`（事务回滚完好） | 确认 0 张平台表、4/4 数据完整后重试，迁移成功；写入迁移指南 | 通过 |

未发现需要降低业务规则或修改预期结果才能通过的缺陷；30/70 箱预期值未改动。

## 5. 未覆盖/不适用范围

- 未在 Windows 环境执行启动脚本；macOS 启动命令已提供。
- 未使用真实客户数据、未做正式业务签认、未做生产并发/安全渗透测试。
- 待开发业务算法（DEV-02/DEV-03）不做功能正确性测试，仅验证其数据模型、页面、导出与待开发状态展示。
- 浏览器人工视觉体验（响应式细节）未做自动化截图测试，页面 HTML/状态码与离线资源由测试覆盖。
