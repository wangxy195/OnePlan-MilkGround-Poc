# DEV-01 自动化测试与 UAT 方案

## 1. 测试策略

- 框架：Django `TestCase` / `SimpleTestCase`（Python 3.12、Django 6.0.11、SQLite、openpyxl 3.1.5）。
- 测试数据库：Django 自动创建的独立内存 SQLite 数据库（与 `poc.sqlite3` 完全隔离）；迁移测试在 `tempfile.TemporaryDirectory()` 中通过子进程执行，不触碰演示数据库。
- 测试样例：全部为合成数据，Mark 为“合成数据/演示假设”。
- 回归原则：原有 `poc/tests.py` 6 项测试**未做任何修改**；不降低业务规则、不修改预期结果（30 箱 / 70 箱）。

## 2. 自动化测试用例映射（22 项：原有 6 + DEV-01 16）

命令：

```bash
.venv/bin/python manage.py check
.venv/bin/python manage.py test --verbosity 2
```

| 任务书要求 | 测试类 / 方法 | 验证要点 |
|---|---|---|
| 1 Django 系统检查 | `PageAndExportTests.test_dashboard_menu_all_sections_and_pages` 内 `call_command('check')`；证据 `01_system_check.txt` | 无系统检查问题 |
| 2 空数据库初始化及迁移 | `MigrationTests.test_empty_database_migrate` | 临时空 SQLite 执行 migrate：poc 表、41 张 platform_core 表、session 表创建成功；证据 `05_migration_empty_db.txt` |
| 3 v0.1 数据库副本升级 | `MigrationTests.test_v01_database_copy_upgrade_preserves_data` | 复制 `backups/poc_v0.1_20261224_145210.sqlite3` 到临时目录执行 migrate；升级后 4 场景/4 Run 保留；证据 `04_migration_isolated_copy.txt` |
| 4 原有 6 项回归 | `poc.tests.POC` 全部 6 项（test_cases / test_capacity_freeze / test_dedup_and_transport / test_home_and_seed_idempotent / test_baseline_csrf_and_invalid / test_workflow） | A/B 30/70 箱、冻结 60、去重、首页种子幂等、CSRF/只读基准/非法输入、复制-重算-过期-确认-导出对账 |
| 5 主数据新增/修改/查询/引用保护 | `MasterDataTests.test_master_crud_search_filter_pagination_and_reference_protection`；`test_rule_confirmation_status_distinct` | 新增产品族/SKU、关键字查询、外键筛选、分页、编辑、被引用删除拒绝（ProtectedError 提示）、未引用可删、无效表单不落库、规则确认状态筛选 |
| 6 Excel 正常导入 | `ImportTests.test_normal_import_all_templates_preview_then_confirm_and_duplicate_guard` | 13 张模板一次性合成工作簿：预览通过 → 确认导入；逐模型断言条数/净可分 80/剩余载重 400/路线分段等 |
| 7 Excel 异常字段及关联校验 | `ImportTests.test_invalid_cells_blank_not_zero_and_foreign_key_errors`；`test_b04_cross_leg_and_window_validation` | 必填空白（不当 0）、非法日期、非法类型、非法枚举、SKU 不存在、场景编码未定义、收货时窗越界、超载重；错误含工作表/行/列 |
| 8 导入预览不写业务数据 | `ImportTests.test_normal_import_all_templates_preview_then_confirm_and_duplicate_guard`（预览后断言业务表为 0，预览页含数据） | 仅 ImportJob 暂存 |
| 9 导入失败事务回滚 | `ImportTests.test_transaction_rollback_on_failure` | mock 在 A01 写入时抛错：C02/C01 已写入部分全部回滚，记录 failed 且含“整体回滚” |
| 10 重复导入防护 | `test_normal_import_all_templates_preview_then_confirm_and_duplicate_guard` 后半段 | 同一文件再次上传 → invalid 且“重复导入”；已导入记录再次 confirm 抛 ValueError 不重复写入 |
| 11 场景数据隔离 | `ScenarioAndVersionTests.test_scenario_data_isolation_clone_and_reference_exclusion` | 两个场景独立数据版本；修改/克隆互不影响；界面复制触发克隆；参考版本禁止导入 |
| 12 历史结果快照一致性 | `ScenarioAndVersionTests.test_snapshot_immutability_stale_control_and_export_consistency` | 修改主数据/规则后 Run.snapshot/result 不变；同修订重算不生成新 Run；导出仍为原 30 箱 |
| 13 旧计算结果过期控制 | 同上测试后半段 + 原有 `poc.tests.POC.test_workflow` | 输入变更修订+1；旧 Run 导出/确认 409；页面显示“历史结果” |
| 14 页面与 Excel 导出一致性 | `PageAndExportTests.test_page_table_and_excel_export_consistency`；`test_export_all_datasets_and_import_records_pages` | SKU/规则列表与导出逐行逐列一致；全部 CRUD + DATASETS 导出 200 可读 |
| 15 八大菜单及已实现页面访问 | `PageAndExportTests.test_dashboard_menu_all_sections_and_pages`；`test_structured_data_pages_show_imported_rows_and_filter_by_version` | 首页含 8 组全部菜单项；所有已实现菜单 GET 200；所有待开发页显示“待开发”；v0.1 页面 200 且含 datetime-local、旧演示计算标识；导入后结构化页面展示数据与数据版本筛选 |
| 补充：模板下载表头 | `ImportTests.test_template_download_headers_match` | 13 张模板下载 200，首行表头与定义完全一致 |
| 补充：旧 B 链路公式不被破坏 | `ScenarioAndVersionTests.test_long_text_not_broken_and_legacy_formula_unchanged` | B 链 V1 缺口仍为 70 箱；页面标注旧演示计算 |
| 补充：实际数据库页面冒烟 | 非自动化命令（证据 `06_actual_db_page_smoke.txt`） | 实际 poc.sqlite3 上 13 个页面 GET 200 |

## 3. 关键测试数据（合成样例，见 `platform_core/tests/test_dev01.py::sample_rows`）

- C01：`IMP-SCN-01` 合成导入案例（链路 计划，基准）。
- C02：产品族 `FAM-IMP`、SKU `SKU-IMP-125`、节点 `N-IMP-DC`。
- C03：规则 `IMP-R01`（版本 `IMP-1.0`，演示假设）。
- A01：`DV-IMP-1`，`SKU-IMP-125` 在 `N-WH03` 2026-12-10 需求 120 箱。
- A02：现货 30 箱；A03：F01/L01 资格+产能+最小起做量 50；A04：生产日历+冻结 60 箱+清洗 15/换线 20 分钟。
- A05：物料 `MAT-IMP-01` 单耗 1、库存 200。
- B01：战区 Z-A 需求 140、目标 100。
- B02：批次 `BATCH-IMP-01` 数量 100 预占 20 → 净可分 80。
- B03：在途 `DOC-IMP-01` 30 箱。
- B04：路线 `R-IMP-01`（N-WH02→N-IMP-DC）+ 车辆 `V-IMP-01` + 车次 `TRIP-IMP-01`（500kg/3m³，已占 100/0.5 → 剩余 400kg/2.5m³；时窗内）。
- C04：人工 30 / 系统 40 / 差异 10。

## 4. UAT 建议（业务方手工验收，不阻塞本轮交付）

1. 启动服务访问 `/`：核对左侧 8 组菜单、顶部状态标签、场景入口与风险摘要（A 链缺口 30、B 链缺口 70）。
2. 基础数据：新增一个 SKU → 编辑 → 尝试删除被引用 SKU-125-A（应拒绝并提示引用保护）→ 删除自建 SKU（应成功）。
3. 数据管理 → 数据导入：下载任一模板核对表头与填写说明；上传含错误文件核对错误行/列；上传合规合成文件核对预览、确认导入、导入记录与写入汇总；再次上传同一文件核对重复阻止。
4. 结构化页面：需求版本/明细、批次库存（净可分数量）、车次（剩余载重/容积）核对与导入一致；按数据版本筛选核对隔离。
5. 场景模拟：复制 V0 生成副本 → 重算 → 修改输入 → 确认旧 Run 不可确认/导出；方案对比选择 V0 与 V1 的 Run 核对指标差值。
6. 未实现菜单（需求差异、供需平衡、主生产计划等）逐一点击，应显示“待开发 · 未实现”，无固定/虚假计算结果。

## 5. 证据保存位置

`docs/dev01/evidence/`：

| 文件 | 内容 |
|---|---|
| `01_system_check.txt` | `manage.py check` 实际输出 |
| `02_full_tests_verbosity2.txt` | 全量 22 项测试实际输出（含逐项 ok 与 Ran 22 tests / OK） |
| `03_actual_db_state.txt` | 实际 `poc.sqlite3` 迁移后状态（4 场景/4 Run、版本、主数据计数、规则状态） |
| `04_migration_isolated_copy.txt` | v0.1 备份隔离副本迁移+种子输出（升级前后 4/4 保留，41 张表） |
| `05_migration_empty_db.txt` | 空数据库迁移输出（46 张表，完整性 ok） |
| `06_actual_db_page_smoke.txt` | 实际数据库页面 GET 冒烟结果（全部 200） |
