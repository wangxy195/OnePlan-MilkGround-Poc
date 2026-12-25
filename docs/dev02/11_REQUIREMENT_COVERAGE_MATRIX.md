# DEV-02-GAP 需求覆盖矩阵

> 审查基线：本轮补充任务书第二至第九节。状态口径：**已完整实现** / **部分实现** / **未实现** / **已实现但存在逻辑问题**（本轮发现的逻辑问题已修复的，注明修复前问题与修复后证据）。

## 一、数据架构审查与补齐（任务书第三节）

| 编号 | 需求 | 状态 | 实现文件 | 测试用例 | 说明 / 限制 |
|---|---|---|---|---|---|
| 3.1 | 月/周/日需求粒度与计划周期；不重复累计；显式拆分规则；支持直接日需求；不得默认平均拆分 | 已完整实现（导入界面部分实现） | `models/planning.py`(DemandVersion/DemandLine/DemandSplitProfile/DemandSplitWeight, DataVersion.cycle_start/end)、`services/plan_inputs.py`、`services/plan_engine.py::_expand_line/normalize_demand`、`views/planning.py::sop_diff/demand_copy`、`templates/portal/sop_diff.html` | `test_01_02_month_week_day_no_double_count_and_explicit_split` | 月/周拆分必须绑定显式权重 Profile（无 Profile/权重缺失报错）；按天/按权重保留总量；周期重叠判错；日需求直接录入。限制：新字段的 Excel 导入模板尚未扩展（沿用 DEV-01 A01 模板+ORM/种子），页面上仅支持复制版本、查看与差异对比，无在线需求行编辑器 |
| 3.2 | MaterialInventory 支持工厂、节点、物料供应单据行、多批次到货及可用时间；同厂共享余额；禁止跨厂共享 | 已完整实现（导入模板部分实现） | `models/planning.py`(MaterialInventory.factory/node/doc_no/line_no/batch_no/available_at)、`services/plan_engine.py::MaterialLedger`、`views/planning.py::mps_material`、`templates/portal/mps_material.html` | `test_07_08_09_materials_factory_isolation_batches_and_shared_balance`、`test_15_...` | 按 (factory, material) 独立台账；批次按 `available_at/expected_arrival` 时间生效；同厂多 SKU 共享；未指定工厂的行不参与任何工厂共享并告警；不产生负库存。限制：A05 导入模板尚未增加工厂/批次列 |
| 3.3 | SKU 与工厂产线资格；产能支持 kg/h、t/h、箱/h；多 SKU 共享产线按实际单位换算扣减统一剩余工时 | 已完整实现 | `models/planning.py`(LineCapacity.capacity_rate/rate_uom, ProductionCalendar.downtime_minutes)、`services/plan_engine.py::cap_rate_boxes/compute_mps/compute_capacity_load` | `test_05_06_16_...`、`test_07_08_09_...` | kg/h、t/h 经 Uom 换算 + `SKU.net_weight_g` 折算箱/h；未配置净含量直接报错；共享班次统一扣减剩余小时，多 SKU 不超分 |
| 3.4 | 半成品及规格分装：组批范围、起做量、连续生产、收率、分装比例及比例是否可调整 | 已完整实现（核心约束已进入引擎） | `models/master.py`(SemiFinished.min/max_batch_qty/continuous_hours/yield_rate/production_rate/production_line; SkuSemiRelation.split_ratio/ratio_adjustable/min_ratio/max_ratio/batch_planning_enabled)、`models/planning.py::SemiBatchPlan`、`services/plan_engine.py` 半成品组批段、`views/planning.py::daily_semi` | `test_11_12_13_semi_batching_split_ratio_yield_and_conservation`、`test_10_11_17_...` | 固定比例与可调上下限两种模式；超限自动裁剪并保留缺口；半成品组批占用半成品产线工时（与成品共享班次，不重复占用）；投料×收率≈合格产出；支持组批余量。限制：半成品原料未建模独立 BOM/原料库存，不收扣 `KeyMaterialUsage` 之外的半成品原料；半成品产能不足时保守回退相关 SKU 计划为缺口，不做最优拆批；半成品组批不参与 SKU 清洗换线 |
| 3.5 | 成品库存及确认供给：来源单据行、决策截点、可用时间、放行状态及去重关系 | 已完整实现 | `models/planning.py`(FinishedInventorySupply.source_doc_no/source_line_no/batch_no/available_at/decision_cutoff/release_status; FrozenProductionPlan.source_doc_no/completion_time; DataVersion.decision_cutoff)、`plan_engine.compute_sop/compute_daily/compute_fulfillment` | `test_03_...`、`test_04_...`、`test_15_...` | 未放行/待放行供给不进入 S&OP；决策截点晚于场景截点的记录忽略；确认供给与冻结产出按 `source_doc_no` 去重（冻结行标记“已去重”且不参与保供输出） |
| 3.6 | Planning Run 绑定场景、输入修订、选定需求版本、规则版本、主数据快照、输入快照及完整输出 | 已完整实现 | `models/planning.py::PlanRun`(scenario/input_revision/selected_demand_version/master_snapshot/snapshot/result/rule_version)、`plan_inputs.py::master_payload`、`plan_engine.run_plan` | `test_18_19_...`、`test_01_02_...` | 主数据快照包含 Uom/产品族/SKU/半成品/工厂/产线/仓库/战区/节点/供给关系/规格分装/温区兼容；并在数据管理数据集 `plan-runs` 可查 |
| 3.7 | 输入、规则或依赖主数据变化触发过期；历史保持不变；过期不得确认/导出 | 已完整实现 | `plan_inputs.payload_hash/current_payload_hash`、`plan_engine.is_stale/confirm_run/apply_adjustment`、`views/planning.py::run_export` | `test_18_19_...`、原 `test_rules_are_driven_by_business_rule_parameters_not_hardcoded`、`test_snapshot_immutable_confirm_and_page_export_consistency` | 输入、规则、主数据、输入修订、上游 MPS 任一变化均触发过期；过期导出 409、确认/调整拒绝；历史快照/结果不可变 |

## 二、完整业务功能（任务书第四节）

| 编号 | 需求 | 状态 | 实现文件 | 测试用例 | 说明 / 限制 |
|---|---|---|---|---|---|
| A01 | 需求版本管理：月/周/日查询、复制、指定版本计算、差异；增加/减少/提前/延期/急单；互斥版本不累加；预测与已包含订单不重复 | 已完整实现（计算/页面/合成数据；录入模板未扩展） | `plan_engine.normalize_demand/resolve_demand_version/diff_demand_versions/copy_demand_version`、`views/planning.py::sop_diff/demand_copy`、`templates/portal/sop_diff.html`、`seed_dev02`/`demo_cases.py`（A01 V0/V1/V2） | `test_01_02_...`、`test_demand_version_diff`、`test_sop_balance_from_structured_data_and_draft_excluded` | 每次计算只选一个版本；同版本周期重叠报错；订单已包含在预测时跳过并告警；V1 含增加/减少/提前/延期/急单行；草稿版本复制为 COPY 独立版本。限制：无在线需求行编辑表单与新增字段的 Excel 模板 |
| A02 | 周度 S&OP 时间序列净算：需求、期初库存、确认供给、计划供给、预计期末库存、净需求、按期满足量、按期缺口、满足率；库存跨周结转；净需求与排产后缺口分开；未放行不得提前抵扣 | 已完整实现 | `plan_engine.compute_sop`（weekly_rows）、`views/planning.py::sop_weekly/sop_balance`、`templates/portal/sop_weekly.html` | `test_03_...`、`test_20_...`、`test_sop_balance_from_structured_data_and_draft_excluded` | 自然周（周一起）；期初=上周期末；计划供给在周度页读取有效 MPS 结果，排产后未满足缺口 = max(0, 按期缺口 − 计划供给)；独立 S&OP 运行时计划供给为 0（尚未排产） |
| A03 | MPS 双厂分配：≥2 SKU、2 工厂、多产线、7-14 天周期；资格/产能/物料/交期/优先级；主厂不足启用备选厂；无合法方案保留缺口 | 已完整实现 | `plan_engine.compute_mps`、`demo_cases.py` CASE-A02（14 天，F01 L01/L02 + F02 L03，SKU-CASE-A/B）、`views/planning.py::mps_plan/mps_matrix/mps_allocation` | `test_05_06_16_...`、`test_07_08_09_...` | 缺口按 priority→日期→SKU 排序；候选按资格→最早可交付班次→工厂/产线编码；无资格/无产能不排产；主厂停机时 F02 补产，恢复后重新计算回到 F01；不冒充全局最优 |
| A04 | 共享产能与物料齐套：区分额定/实际可用产能；冻结、换线、班次有效工时占用；多 SKU 不重复占工时；物料按单耗扣减；同厂共享；多批次按时间；不超分/不负库存；晚到货不支持当前生产 | 已完整实现 | `plan_engine.compute_mps`/`MaterialLedger`/`compute_capacity_load`、`views/planning.py::mps_capacity/mps_material` | `test_05_06_16_...`、`test_07_08_09_...`、`test_15_...`、`test_11_12_13_...`（半成品工时） | 额定工时=日历班次时长；实际可用=额定−计划停机；负荷=冻结+计划+半成品+换线；物料批次按槽位开始时间可用性消耗；冻结优先占用；无负库存 |
| A05 | 乳业特色日计划：工厂/产线/日期/班次/SKU/数量/组批编号/预计放行；冻结保护、起做量、连续生产、半成品组批、多规格分装、分装比例、收率守恒、清洗换线、人工调整全量复校 | 已完整实现（半成品原料 BOM 与组批排程近似见限制） | `plan_engine.compute_daily/validate_daily_run/apply_adjustment`、`models/planning.py::PlanResult/SemiBatchPlan`、`views/planning.py::daily_plan/daily_matrix/daily_semi/plan_adjust`、`demo_cases.py` CASE-A03 | `test_10_11_17_...`、`test_11_12_13_...`、原 `test_daily_plan_frozen_locked_capacity_and_adjustments` | 冻结锁定、成品起做量/连续生产、半成品组批（最小/最大/连续/收率）、固定与可调分装比例、共享产线工时真实进入计算；调整/确认前做冻结、产能、物料批次、比例、组批、起做量全量复校。限制：半成品原料库存/BOM 未建模；半成品组批未按“每批最早可在其依赖成品之前完成”做精细排程 |
| A06 | 质量放行及按期保供：区分生产完成/预计放行/可用供给/需求交期；按期满足、延期可满足、未满足、原因；生产≠交付；冻结与确认供给去重 | 已完整实现 | `plan_engine.compute_daily/compute_fulfillment/_release_lag_hours`、`views/planning.py::quality_fulfillment`、`templates/portal/quality_fulfillment.html` | `test_04_...`、`test_15_...`、原 `test_pending_release_parameter_not_hard_constraint` | 放行参数仅已确认（或演示场景中的演示假设）生效；无生效参数时产出标记未放行，不得按期抵扣；两阶段分配（先按期后延期）；输出缺口原因。限制：保供按 SKU 聚合工厂产出，未按运输路线/节点提前期分摊到需求节点 |
| A07 | 场景模拟及恢复：V0 基准/V1 异常/V2 恢复建议；需求增减/提前/急单、包材延期、主厂产能下降、放行周期延长；V2 重新计算；原厂调整/备选厂补产/延期生产/剩余缺口对比 | 已完整实现 | `demo_cases.py`（CASE-A01~A04 各 V0/V1/V2）、`views/planning.py::simulation_compare/simulation_run`、`templates/portal/simulation_compare.html` | `test_15_...`、`test_05_06_16_...`、`test_11_12_13_...`、`test_20_...` | V2 为独立 DataVersion 与结构化输入，输入哈希与 V0 不同，重新执行 S&OP/MPS/日计划；支持原厂加班恢复（A02 V2）、备选厂补产（A02 V1）、包材拆批加急与延期生产（A04 V0/V1/V2）、需求组合与班次恢复（A03 V2） |

## 三、计算引擎要求（任务书第五节）

| 要求 | 状态 | 实现 / 证据 |
|---|---|---|
| 读取结构化业务数据，不依赖 DEMO-0.1 固定参数 | 已完整实现 | `plan_inputs.load_scenario_inputs`；规则只读 `DEV02-1.0`；`test_rules_are_driven_by_business_rule_parameters_not_hardcoded` |
| 保留旧引擎及历史回归 | 已完整实现 | `poc` 未修改；`poc.tests` 6 项 + DEV-01 16 项回归全部通过 |
| 已确认规则可进入计算；演示假设仅在明确启用的演示场景使用；待确认不得默认作硬约束 | 已完整实现 | `Rules.require` 检查 `DataVersion.demo_rules_enabled`；`R-D-004`/待确认放行参数隔离；`test_18_19_...`、`test_pending_release_parameter_not_hard_constraint` |
| 必需数据缺失提示或阻止计算 | 已完整实现 | 缺规则/缺拆分规则/缺半成品组批参数/缺净含量/非法单位均 `PlanInputError`；缺工厂物料、缺放行参数告警并保守处理 |
| 确定性、规则驱动、可解释的有限产能启发式；不宣称全局最优 | 已完整实现 | 固定排序键与确定性哈希；结果含规则假设/缺口原因/分配说明；文档明确贪心启发式 |

## 四、业务演示数据（任务书第六节）

| 要求 | 状态 | 证据 |
|---|---|---|
| 完整可手算合成数据贯通月周日、2 SKU、2 工厂、共享产能、包材到货、冻结、半成品组批、分装、质量放行 | 已完整实现 | `seed_dev02` + `services/demo_cases.py`；主演示场景 + CASE-A01~A04×V0/V1/V2；`docs/dev02/13_MANUAL_CASES.md` |
| 至少四个可运行场景 CASE-A01~A04，含输入/规则/人工预期/输出/差异原因 | 已完整实现 | `13_MANUAL_CASES.md`、`evidence/06_plan_run_snapshot.txt` |
| 全部标记合成/演示假设；禁止读取未授权客户资料 | 已完整实现 | 数据性质/来源字段、规则确认状态、页面标签；未访问外部目录 |

## 五、业务页面（任务书第七节）

| 页面 | 状态 | 路由 / 视图 | 证据 |
|---|---|---|---|
| 需求版本差异 | 已完整实现 | `/plan/sop/diff/` `sop_diff` | 页面 200，读取实际版本/差异 |
| S&OP 周度供需平衡 | 已完整实现 | `/plan/sop/weekly/` `sop_weekly` | `test_20_...`、页面 200 |
| MPS 工厂 SKU 计划矩阵 | 已完整实现 | `/plan/mps/matrix/` `mps_matrix` | `test_20_...` |
| 产能负荷 | 已完整实现 | `/plan/mps/capacity/` `mps_capacity` | 额定/实际产能、停机、半成品工时 |
| 物料齐套 | 已完整实现 | `/plan/mps/material/` `mps_material` | 工厂/批次/可用时间/占用/结余 |
| 产线日期排产矩阵 | 已完整实现 | `/plan/daily/matrix/` `daily_matrix` | 冻结/建议/调整/半成品 |
| 组批与分装明细 | 已完整实现 | `/plan/daily/semi/` `daily_semi` | SemiBatchPlan + 比例校验 |
| 质量放行及保供明细 | 已完整实现 | `/plan/quality/` `quality_fulfillment` | 完成/放行/可用/交期 + 保供 |
| V0/V1/V2 方案对比及结果导出 | 已完整实现 | `/plan/simulation/` `simulation_compare` + `/plan/runs/<pk>/export.xlsx` | `test_20_...`、Excel 新增 4 个工作表 |
| 沿用 DEV-01 平台风格 | 已完整实现 | 复用 `portal/base.html` 与既有 CSS | 冒烟 200 |

## 六、集中业务测试（任务书第八节）

| 序号 | 断言 | 覆盖状态 | 测试位置 |
|---|---|---|---|
| 1 | 月周日需求不重复汇总 | 已覆盖 | `test_01_02_...` |
| 2 | 同一需求版本独立计算 | 已覆盖 | `test_01_02_...`（复制版本+指定版本计算） |
| 3 | 库存跨周期结转不重复使用 | 已覆盖 | `test_03_...` |
| 4 | 冻结产出及确认供给去重 | 已覆盖 | `test_04_...` |
| 5 | 不合资格产线不能排产 | 已覆盖 | `test_05_06_16_...` + 原 `test_mps_allocation_...` |
| 6 | 多 SKU 共享产能不超分 | 已覆盖 | `test_05_06_16_...`、`test_11_12_13_...` |
| 7 | 跨厂物料不错误共享 | 已覆盖 | `test_07_08_09_...` |
| 8 | 同物料多批次到货按时间生效 | 已覆盖 | `test_07_08_09_...`、`test_15_...` |
| 9 | 多 SKU 共享物料不超分 | 已覆盖 | `test_07_08_09_...`（A03 共享 MAT-SPLIT-PACK） |
| 10 | 冻结计划不可被无授权修改 | 已覆盖 | `test_04_...` + 原 `test_daily_plan_...` |
| 11 | 起做量及连续生产约束 | 已覆盖 | `test_10_11_17_...`、原 `test_mps_allocation_...`、`test_11_12_13_...`（半成品连续生产） |
| 12 | 半成品与成品数量守恒 | 已覆盖 | `test_11_12_13_...` |
| 13 | 分装比例与收率约束 | 已覆盖 | `test_11_12_13_...` |
| 14 | 未放行产出不能提前覆盖需求 | 已覆盖 | `test_04_...`（放行参数待确认→按期 0） |
| 15 | 包材延期后重新排产或保留缺口 | 已覆盖 | `test_15_...`、`test_07_08_09_...` |
| 16 | 跨厂恢复方案满足全部适用约束 | 已覆盖 | `test_05_06_16_...`（A02 V2 全量复校通过） |
| 17 | 人工调整违反硬约束时拒绝确认 | 已覆盖 | `test_10_11_17_...`（调整拒绝 + 篡改后确认拒绝） |
| 18 | 规则及依赖主数据变化触发过期保护 | 已覆盖 | `test_18_19_...` + 原规则参数过期测试 |
| 19 | 场景隔离和历史快照不可变 | 已覆盖 | `test_18_19_...` + 原 `test_scenario_clone_isolation` |
| 20 | 页面、Run 及 Excel 输出一致 | 已覆盖 | `test_20_...` + 原 `test_snapshot_immutable_confirm_and_page_export_consistency` |

合计：原有 36 项全部保留并通过，新增 10 项集中业务测试（含多个子断言），**共 46 项全部通过**。

## 七、未完成 / 明确限制

1. 导入模板（A01/A03/A04/A05）未扩展新列（需求粒度/拆分规则/备注、产能单位/停机、工厂/批次/可用时间、半成品组批参数/分装比例）；新字段通过合成种子、ORM 与既有表单（半成品/分装关系表单已扩展）维护。
2. 半成品原料 BOM 与原料库存未单独建模；半成品收率数量守恒已计算，但原料扣减仅限 `KeyMaterialUsage` 中的 SKU 包材。
3. 保供按 SKU 汇总工厂产出匹配需求，不建模节点间运输提前期与在途容量（属 DEV-03 调拨范围）。
4. 算法为确定性贪心启发式，非全局最优；半成品产线不足时按 SKU 保守回退为缺口。
5. 决策截点目前用于过滤成品供给记录（record-level），不改变需求版本选择逻辑。


## 八、DEV-02-FINAL 补充覆盖（任务书 FINAL P0-01~P0-05 与计算核查）

| 编号 | 要求 | 状态 | 实现 / 修复 | 测试 |
|---|---|---|---|---|
| P0-01 | 冻结生产占用资源并贡献供给；同单去重不误丢；供给范围；CASE-A02 1410 核对 | 已完整实现 | `_frozen_supply_entries`、MPS 冻结抵减与 `reconciliation`、`FrozenProductionPlan.source_line_no/batch_no/supply_node`、`dedupe_key(单据号,行,批次,SKU)` | `test_p0_01_...`（2项） |
| P0-02 | 半成品先完成后成品开始；共享产线不重叠；批次不重复消耗；逐批逐班次时间与人工调整复校 | 已完整实现（确定性启发式排程） | MPS 时间排程器、`SemiBatchPlan` 时间/消耗/剩余字段、`PlanResult.start_time`、`validate_daily_run` 先后与区间重叠校验 | `test_p0_02_...` |
| P0-03 | 排产前净需求/新增/未安排/按期/延期/最终未满足/额外库存统一；周度不得用未放行或晚于交期产出冲减 | 已完整实现 | MPS `reconciliation`、日计划净/全需求保供与对账、周度页改读有效日计划按期可用结果 | `test_p0_03_p0_04_...` |
| P0-04 | CASE-A04 500 与 460 对账；A40 去重；B30 参与；全需求逐 SKU/日期 | 已完整实现 | 去重键补齐、全/净双口径、来源拆分、对账页面与导出 | `test_p0_03_p0_04_...`、`test_04_...`、`test_15_...` |
| P0-05 | 场景在线调整工作区（6类参数）、场景专属表、V0只读、全局主数据不覆盖、保存失效与重算对比 | 已完整实现（限定6类参数，不建全表CRUD） | `views/planning.py::scenario_workspace*`、`templates/portal/scenario_workspace.html`、`ScenarioRatioOverride`、`_effective_target_ratios` | `test_p0_05_...`（2项） |
| 核查1 | kg/h、t/h、箱/h 使用整箱净重 | 已完整实现（字段语义修正） | `SKU.net_weight_g` 改名整箱净重；`cap_rate_boxes` 缺失报错 | `test_calc_box_weight...` |
| 核查2 | 月拆分与生产数量整箱口径、总量守恒 | 已完整实现 | R-S-005 规则；`_expand_line` 整箱最大余数法；生产数量整箱 | `test_calc_box_weight...` |
| 核查3 | 调整不覆盖历史 Run，生成可追溯版本 | 已完整实现 | 子 `PlanRun(parent_run)` 版本链、克隆行/批次/调整历史、旧版本不可确认、失败回滚 | `test_adjustment_creates_traceable...`、更新后的旧测试 |
| 核查4 | 旧测试查询范围未削弱断言 | 已核实 | 仅原2处全局查询限定到主演示版本并显式启用空场景演示规则；原断言与数量保留；预期值修正均记录旧/新/原因/计算 | `15_FINAL_ACCEPTANCE_TEST.md` |

最终测试基线：**54 项全部通过**。第七节限制仍适用（保供未建模运输提前期、半成品排程为启发式、导入模板未扩展、半成品原料 BOM 未建模），另人工调整子版本的半成品批次消耗展示字段保留原值，校验基于批次可用量与时间先后复算。


## 附：DEV-02 固化（F01/F02/F03）
- F01 子版本半成品消耗/剩余与调整结果同步重算并保留原历史Run；F02 A04 确认供给A40可用时间与同单冻结放行统一为12-10 10:00，A04 V0 修正为 MPS新增340/未安排90、全需求310/100/90、净需求270/100/90；F03 文档口径统一，主演示 1430=冻结80+新增1290+未安排60，旧结果标记历史。DEV-02 测试 56 项（54+2）全部通过。
