# DEV-02 自动化测试清单

运行方式：

```bash
.venv/bin/python manage.py check
.venv/bin/python manage.py test --verbosity 2
```

使用 Django 独立测试数据库（SQLite 内存库）。原有 22 项回归测试全部保留未改写；首轮 DEV-02 新增 14 项；GAP 补齐新增 10 项集中业务测试（`test_dev02_gap.py`）；FINAL 收口新增 8 项业务测试（`test_dev02_final.py`），共 **54 项**，全部通过（详见 `evidence/02_full_tests_verbosity2.txt`）。

## 1. 既有 22 项回归测试（未修改）

| 模块 | 数量 | 用例 |
|---|---|---|
| `poc.tests.POC` | 6 | v0.1 演示链路：cases / capacity_freeze / dedup_and_transport / home_and_seed_idempotent / baseline_csrf_and_invalid / workflow（含 30/70 箱业务约束） |
| `platform_core.tests.test_dev01` | 16 | 主数据 CRUD、规则确认状态、13 模板导入预校验/事务回滚/空白≠0/重复保护、B04 分段校验、模板下载、场景隔离与克隆、快照不可变与过期控制、长文本、菜单/页面、页面与导出一致性、全部数据集导出、结构化数据页面筛选、空库迁移、v0.1 备份升级保留数据 |

## 2. DEV-02 新增 14 项（`platform_core/tests/test_dev02.py`）

### RuleAndInputTests（规则与输入隔离）
| 用例 | 覆盖点 |
|---|---|
| `test_seed_dev02_idempotent_and_rules_versioned_with_assumptions` | seed 幂等；规则版本 DEV02-1.0；待确认规则 R-D-004 被排除；DEMO-0.1 规则不混入 |
| `test_reference_version_is_rejected_and_not_read` | REF-BASE 被 `load_scenario_inputs`/`run_plan` 拒绝；参考需求不进入场景计算 |
| `test_missing_required_rule_fails_instead_of_hidden_default` | 删除必需规则 R-S-003 后抛 `PlanInputError`，不产生运行（无隐藏默认值） |
| `test_rules_are_driven_by_business_rule_parameters_not_hardcoded` | 删除 L01 换线约束回退 R-M-006=30 分钟；改规则为 45 后哈希变化、生成新运行、旧运行过期、换线按 45 分钟计算 |
| `test_pending_release_parameter_not_hard_constraint` | 待确认放行参数不作硬约束；改为已确认后旧运行全部过期，重算后标记为硬约束 |

### SopEngineTests（S&OP 计算）
| 用例 | 覆盖点 |
|---|---|
| `test_sop_balance_from_structured_data_and_draft_excluded` | 精确缺口 480/220/200/200/200/70/60；总量 1780/覆盖 350/缺口 1430；确认供给按可用日纳入；草稿 V2 不参与；全部规则带假设标识；写入 SupplyGap |
| `test_demand_version_diff` | V1 1780 vs V2 1860，差异 +80；增加/减少/新增 4 行变化 |
| `test_sop_result_changes_with_structured_input_not_fixed` | 修改现货 120→20 后结果变化为覆盖 250/缺口 1530；旧运行过期且不可确认；旧快照保留 |

### MpsDailyTests（MPS/日计划/端到端/隔离）
| 用例 | 覆盖点 |
|---|---|
| `test_mps_allocation_capacity_material_changeover_frozen_and_idempotent` | 缺口 1430 安排 1300 剩 130；换线扣减 35 分钟；无资格产线不排产；跨线分配；冻结先占产能与包材；MAT-PACK-125 冻结 60/计划 840/结余 0；450g 双包材限制；PlanResult/SupplyGap 持久化；重复运行幂等 |
| `test_daily_plan_frozen_locked_capacity_and_adjustments` | 冻结 2 行 80 箱锁定；建议 5 行 1300；L01 12-09 高负荷 99.9%；L02 12-12 维护；冻结行/无原因/超产能/过期/已确认均拒绝；合法调整留痕；取消与恢复；输入变化过期且上游过期拒绝生成 |
| `test_snapshot_immutable_confirm_and_page_export_consistency` | 页面与“计划结果”工作表逐行一致；调整记录工作表行数一致；确认冻结；快照/结果不可变；过期导出 409 |
| `test_pages_work_with_dev02_data_and_post_flows` | 全部已实现菜单 GET 200；S&OP→MPS→日计划→调整→确认 POST 流程；需求差异页面 |
| `test_scenario_clone_isolation` | 克隆场景复制结构化输入并独立计算；修改克隆数据仅使克隆运行过期，源场景运行仍有效 |
| `test_reference_demand_cannot_influence_scenario_plan` | 空场景版本只含自身数据，需求 0、缺口为空；参考版本 100 箱不影响 |

## 3. 覆盖矩阵（对照交接要求）

| 要求 | 覆盖用例 |
|---|---|
| 不读参考版本 / 场景隔离 | `test_reference_version_is_rejected_and_not_read`、`test_reference_demand_cannot_influence_scenario_plan`、`test_scenario_clone_isolation` |
| 快照不可变 | `test_snapshot_immutable_confirm_and_page_export_consistency`、`test_sop_result_changes_with_structured_input_not_fixed` |
| 过期控制 | `test_rules_are_driven_by_business_rule_parameters_not_hardcoded`、`test_daily_plan_frozen_locked_capacity_and_adjustments`、`test_snapshot_immutable_confirm_and_page_export_consistency` |
| 页面与导出一致性 | `test_snapshot_immutable_confirm_and_page_export_consistency`、DEV-01 `test_page_table_and_excel_export_consistency`、`test_export_all_datasets_and_import_records_pages` |
| 导入校验与回滚 | DEV-01 回归测试全部保留通过 |
| 场景版本隔离 | `test_scenario_clone_isolation`、`test_reference_demand_cannot_influence_scenario_plan` |
| 无隐藏默认值/固定结果 | `test_missing_required_rule_fails_instead_of_hidden_default`、`test_rules_are_driven_by_business_rule_parameters_not_hardcoded`、`test_sop_result_changes_with_structured_input_not_fixed` |
| 待确认规则不作硬约束 | `test_seed_dev02_idempotent_and_rules_versioned_with_assumptions`、`test_pending_release_parameter_not_hard_constraint` |


## 4. GAP 补齐新增 10 项集中业务测试（`platform_core/tests/test_dev02_gap.py`）

| 用例 | 覆盖断言 |
|---|---|
| `test_01_02_month_week_day_no_double_count_and_explicit_split` | 月/周/日不重复累计、显式拆分规则、无规则报错、周期重叠报错、预测含订单去重、需求版本复制/指定版本计算/差异对比 |
| `test_03_inventory_carryover_no_double_use_and_unreleased_excluded` | 库存跨周结转与不重复使用、未放行供给不抵扣 |
| `test_04_frozen_confirmed_dedupe_and_release_timing` | 冻结与确认供给同单去重、冻结锁定/篡改检测、完成≠放行、未放行不得按期抵扣 |
| `test_05_06_16_qualification_shared_capacity_cross_factory_recovery` | 不合资格产线不排产、共享产能不超分、备选厂补产、V2 恢复重算与全量复校 |
| `test_07_08_09_materials_factory_isolation_batches_and_shared_balance` | 跨厂物料不共享、多批次到货按时间生效、同厂多 SKU 共享物料不超分、无负库存 |
| `test_15_packaging_delay_and_quality_exception_replanned_across_versions` | 包材延期/质量放行异常在 V0/V1/V2 的重新排产与保留缺口、延期/未满足区分 |
| `test_11_12_13_semi_batching_split_ratio_yield_and_conservation` | 半成品组批范围/起做量/连续生产、收率与数量守恒、可调与固定分装比例、共享产线工时、V2 恢复 |
| `test_10_11_17_manual_adjustment_full_revalidation_and_confirm_reject` | 起做量/连续生产、人工调整破坏比例/物料被拒绝、篡改后确认被全量复校拒绝 |
| `test_18_19_rule_master_change_staleness_demo_mode_isolation_and_snapshot` | 主数据与输入修订变化过期、快照不可变、演示规则显式启用、场景隔离、PlanRun 绑定字段 |
| `test_20_pages_simulation_run_and_excel_consistency` | V0/V1/V2 重算与对比页、新页面读取实际结果、页面/Run/Excel（含半成品组批与保供表）一致、全部菜单可访问 |

说明：原有 36 项测试全部保留；其中 `test_dev02.py` 两处全局查询限定到主演示数据版本，以避免新增合成案例数据干扰，未修改任何原预期值。


## 5. FINAL 收口新增 8 项业务测试（`platform_core/tests/test_dev02_final.py`）

| 用例 | 覆盖 |
|---|---|
| `test_p0_01_frozen_netting_and_a02_v1_full_quantity_reconciliation` | 冻结抵减与 CASE-A02 V1 完整对账（1400=60冻结+1340新增，未安排0，额外0） |
| `test_p0_01_dedupe_uses_doc_line_batch_sku_not_doc_only` | 单据号+行+批次+SKU 去重、不同行批次不误丢、供给范围不跨节点 |
| `test_p0_02_semi_batches_schedule_precedence_consumption_and_revalidation` | 半成品/成品时间先后、逐批逐班次时间、批次消耗唯一、共享产线不重叠、调整复校、V2 重新计算真实结果 |
| `test_p0_03_p0_04_gross_and_net_fulfillment_and_weekly_no_unreleased_offset` | 全/净需求保供、A04 逐 SKU/日期与来源对账、冻结去重、周度按按期放行产出冲减 |
| `test_calc_box_weight_kg_t_h_and_integer_monthly_split` | 整箱净重 kg/t/箱换算、缺净重报错、月拆分整箱最大余数守恒、生产整箱、旧小数消除 |
| `test_adjustment_creates_traceable_version_and_history_immutable` | 调整生成子 Run 版本链、历史快照/结果/行不可变、失败回滚、导出调整记录 |
| `test_p0_05_workspace_edits_structured_data_staleness_recompute_and_baseline_readonly` | 工作区 6 类参数编辑、V0 只读、修订递增、旧计算过期、重算生成新 Run |
| `test_p0_05_ratio_edit_scenario_scoped_with_bounds_and_recompute` | 可调分装比例范围校验、场景级覆盖不改全局主数据、重算比例与缺口、固定比例拒绝 |

修正后的原预期值（旧→新及原因）集中记录于 `15_FINAL_ACCEPTANCE_TEST.md` 第 3 节。
