# DEV-02 数据模型设计（增量）

迁移：`platform_core/migrations/0002_dev02_plan_run_adjustment.py`（纯增量，不改写既有数据）。

## 1. 新增模型

### 1.1 PlanRun（计划运行，`platform_core_planrun`）
| 字段 | 类型 | 说明 |
|---|---|---|
| data_version | FK DataVersion (PROTECT) | 归属场景数据版本；参考版本被引擎拒绝 |
| run_type | CharField(10) | `S&OP` / `MPS` / `日计划` |
| rule_version | CharField(30) | 规则版本，DEV-02 为 `DEV02-1.0` |
| input_hash | CharField(64) | 输入快照 SHA-256；用于幂等与过期判定 |
| snapshot | JSONField | 输入快照（数据版本、需求、供给、产能、日历、换线、冻结、物料、放行参数、规则） |
| result | JSONField | 计算结果（指标、明细、分配、剩余缺口、班次校验等） |
| assumptions | JSONField | 已使用规则列表：编号、名称、参数值、单位、约束类型、确认状态、`is_assumption` |
| warnings | JSONField | 待确认规则隔离、跳过原因、数据缺失提示等 |
| status | CharField(10) | `草稿` / `已确认` |
| source_run | FK self (PROTECT, 可空) | 日计划的上游 MPS 运行 |
| created_at / confirmed_at | DateTimeField | 生成时间 / 确认时间 |
| 唯一约束 | `uniq_plan_run_input` | (data_version, run_type, rule_version, input_hash) |

### 1.2 PlanAdjustment（计划调整记录，`platform_core_planadjustment`）
| 字段 | 类型 | 说明 |
|---|---|---|
| plan_run | FK PlanRun (PROTECT) | 所属日计划运行 |
| plan_result | FK PlanResult (PROTECT) | 被调整的计划行 |
| action | CharField(10) | `调整数量` / `取消计划` / `恢复建议` |
| before_qty / after_qty | Decimal(14,2) | 调整前后数量 |
| reason | CharField(300) | 调整原因（必填） |
| rule_version | CharField(30) | `DEV02-1.0` |
| created_by | CharField(60) | 操作人（默认“计划员（本地演示）”） |
| created_at | DateTimeField | 调整时间 |

## 2. 既有模型扩展

### 2.1 PlanResult
新增：
- `plan_run` FK PlanRun (PROTECT, 可空) —— 归属计划运行；
- `shift_code` CharField(20, 默认 '') —— 班次编码；
- `note` CharField(300, 默认 '') —— 规则说明/换线/调整留痕。

排序调整为 `plan_date, line__code, shift_code, sku__code`。

### 2.2 SupplyGap
- `plan_result` 改为可空（S&OP 缺口无对应计划行；MPS 剩余缺口也无对应计划行）；
- 新增 `plan_run` FK PlanRun (PROTECT, 可空) —— S&OP / MPS 运行直接归属；
- 既有字段（sku、node、gap_date、gap_qty、uom、reason）保持不变。

## 3. 关系总览（DEV-02 部分）

```
DataVersion (非参考) 1──* PlanRun 1──* PlanResult
                         │           └─* PlanAdjustment (plan_result)
                         ├──* SupplyGap
                         └──1──* PlanRun (source_run: 日计划 → MPS)

PlanRun.snapshot = 结构化输入 + DEV02-1.0 规则 的 JSON 快照
PlanRun.result   = 计算结果 JSON（指标/明细/分配/剩余缺口/班次校验）
```

## 4. 数据字典（DEV-02 规则 DEV02-1.0）

| 规则编号 | 名称 | 业务域 | 参数值 | 单位 | 确认状态 | 用途 |
|---|---|---|---|---|---|---|
| R-S-001 | 现货优先抵扣 | S&OP | 现货优先 | — | 演示假设 | 同可用范围先扣现货 |
| R-S-002 | 确认供给按可用日期纳入 | S&OP | 可用日期≤需求日期 | — | 演示假设 | 供给可用日期过滤 |
| R-S-003 | 供需缺口公式 | S&OP | max(0,需求-可用供给) | — | 演示假设 | 缺口计算 |
| R-S-004 | 计算需求版本口径 | S&OP | 最新已发布 | — | 演示假设 | 需求版本选择 |
| R-M-001 | 产能取整口径 | MPS | 向下取整 | — | 演示假设 | 班次可用量取整 |
| R-M-002 | 最小起做量处理 | MPS | 低于起做量提升至起做量 | — | 演示假设 | 组批/连续生产 |
| R-M-003 | 共享产线换线规则 | MPS | 同班次跨SKU扣减清洗+换线分钟 | — | 演示假设 | 换线扣减 |
| R-M-004 | 冻结排产资源占用 | MPS | 先占用产线与包材 | — | 演示假设 | 冻结优先占用 |
| R-M-005 | 跨厂分配优先级 | MPS | 资格→最早可交付班次→工厂编码 | — | 演示假设 | 候选排序 |
| R-M-006 | 默认清洗换线分钟 | MPS | 30 | 分钟 | 演示假设 | 无 ChangeoverRule 时回退 |
| R-D-001 | 冻结计划锁定 | 工厂日计划 | 锁定不可调整 | — | 演示假设 | 冻结行保护 |
| R-D-002 | 日计划产能校验 | 工厂日计划 | 班次产能上限 | — | 演示假设 | 调整上限校验 |
| R-D-003 | 质量放行参数适用口径 | 工厂日计划 | 仅已确认参数可作硬约束 | — | 演示假设 | ReleaseParameter 过滤 |
| R-D-004 | 最小连续生产组批比例 | 工厂日计划 | 1.0 | — | 待确认 | 仅记入提示，不作硬约束 |

## 5. 演示场景合成数据（seed_dev02，可重复执行）

| 数据集 | 行数 | 关键内容 |
|---|---|---|
| DemandVersion | 2 | V1 已发布（计算）、V2 草稿（仅差异对比） |
| DemandLine | 16 | V1 7 行共 1,780；V2 8 行共 1,860 |
| FinishedInventorySupply | 5 | 现货 3 行 + 确认供给 2 行 |
| LineSkuQualification | 6 | 含 L01→450g、L02→125-A 不具备资格负例 |
| LineCapacity | 4 | L01 106.5、L02 120、L03 80 箱/小时，班次 8 小时 |
| MinBatchRule | 3 | 50 / 50 / 40 箱，连续生产 0.5 / 0.25 / 0.25 小时 |
| ProductionCalendar | 12 | 12-09~12-12 每日 D1 08:00–16:00；L02 12-12 维护 |
| ChangeoverRule | 3 | L01 A↔B 清洗 15 + 换线 20 分钟；L03 通用 10+10 |
| FrozenProductionPlan | 2 | L01 12-10 60 箱 125-A；L03 12-10 20 箱 450-A |
| KeyMaterialUsage | 4 | 125-A/B 各 1 包材/箱；450-A 包材 1 + 标签 0.5 |
| MaterialInventory | 4 | 900 / 500 / 80 / 100 SET |
| ReleaseParameter | 2 | 放行检验时长（演示假设）、冷链放行确认（待确认） |
| BusinessRule（DEV02-1.0） | 14 | 13 演示假设 + 1 待确认；不改动既有 DEMO-0.1 10 条 |


## 6. 迁移 0003_dev02_gap_closure（GAP 补齐，纯增量）

- 新增：`DemandSplitProfile`、`DemandSplitWeight`、`SemiBatchPlan`。
- `DataVersion` + `revision/demo_rules_enabled/cycle_start/cycle_end/decision_cutoff/simulation_code/simulation_version`。
- `DemandVersion` + `granularity/demand_type/parent_version/split_profile`；`DemandLine` + `granularity/period_end/demand_kind/order_included_in_forecast/adjust_type/priority/due_time/split_profile`。
- `FinishedInventorySupply` + `available_at/decision_cutoff/release_status/source_doc_no/source_line_no/batch_no`；`FrozenProductionPlan` + `completion_time/source_doc_no`。
- `LineCapacity` + `capacity_rate/rate_uom`；`ProductionCalendar` + `downtime_minutes`。
- `MaterialInventory` + `factory/node/doc_no/line_no/batch_no/available_at`，唯一约束 `(data_version, factory, material_code, doc_no, batch_no)`。
- `SemiFinished` + `min_batch_qty/max_batch_qty/continuous_hours/yield_rate/production_rate/production_line`；`SkuSemiRelation` + `split_ratio/ratio_adjustable/min_ratio/max_ratio/batch_planning_enabled`。
- `PlanRun` + `scenario/input_revision/selected_demand_version/master_snapshot`；`PlanResult` + `batch_code/completion_time/expected_release_time/available_time/release_status`。

新增规则（DEV02-1.0）：
| 规则编号 | 名称 | 参数值 | 确认状态 |
|---|---|---|---|
| R-M-007 | 半成品分装比例约束 | 固定比例或可调上下限 | 演示假设 |
| R-M-008 | 半成品组批与收率守恒 | 起做量/连续生产/收率守恒 | 演示假设 |

案例数据（`services/demo_cases.py`）：CASE-A01~A04 各 V0/V1/V2 独立场景版本，主数据新增 SKU-CASE-A/B、SKU-SPLIT-A/B、SF-SPLIT（半成品）及分装关系；详见 `13_MANUAL_CASES.md`。


## 7. 迁移 0004_final_business_fixes（FINAL 收口，纯增量）

- `FrozenProductionPlan` + `source_line_no/batch_no/supply_node`（去重键与供给范围）。
- `PlanRun` + `parent_run`（人工调整生成的可追溯子版本链）。
- `PlanResult` + `start_time`；`SemiBatchPlan` + `start_time/end_time/available_time/consumed_qty/remaining_qty/dependent_skus`。
- 新增 `ScenarioRatioOverride`（场景级分装比例覆盖，不修改全局主数据）。
- `SKU.net_weight_g` 语义明确为“整箱净重(g)”；DEV02-1.0 新增规则 `R-S-005 需求拆分与生产数量取整口径（整箱最大余数法，总量守恒）`，共 16 条生效演示假设 + 1 条待确认。
