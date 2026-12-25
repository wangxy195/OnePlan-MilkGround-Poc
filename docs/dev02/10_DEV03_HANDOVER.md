# DEV-02 → DEV-03 交接说明

## 1. DEV-02 交付边界

已交付：
- 规则驱动的新计算引擎 `platform_core.services.plan_engine`（`DEV02-1.0`），读取场景专属结构化数据；参考版本拒绝；无隐藏默认值；待确认规则隔离。
- 计划运行模型 `PlanRun`（输入快照、输入哈希、规则假设、结果 JSON、警告、确认状态）与幂等运行、实时过期控制；`PlanAdjustment` 调整留痕。
- S&OP：需求版本差异、供需平衡（写入 `SupplyGap`）、保供分析。
- MPS：跨厂/跨线分配（资格、产能、日历、换线、最小起做量/连续生产、冻结占用、包材齐套），写入 `PlanResult` + 剩余 `SupplyGap`。
- 产能负荷只读表、物料齐套分析。
- 工厂日计划：冻结锁定 + 建议行 + 班次校验 + 放行参数提示；计划调整（原因必填、产能上限校验、调整/取消/恢复留痕、确认冻结、过期保护）。
- 计划运行 Excel 导出（6 工作表）与数据集注册（`plan-runs`、`plan-adjustments`、扩展 `plan-results` / `supply-gaps`）。
- 合成演示场景与规则、测试 36 项（原 22 + 新 14）。

GAP 补齐新增（DEV-03 可复用）：
- 需求月/周/日显式拆分与版本管理、PlanRun 主数据快照与输入修订、演示场景显式开关、工厂隔离物料批次台账（MaterialLedger 思路可直接扩展到调拨货源/批次）、产能单位换算与额定/实际产能、半成品组批/收率/分装比例、质量放行与按期/延期/未满足保供、全量复校框架、V0/V1/V2 案例与对比页。

未交付（交接 DEV-03）：
- 低温调拨双来源分货（`dual-source`）与拼车及异常改派（`cold-pooling`）仍为“待开发”。
- 调拨相关引擎（批次库存、在途/直发、路线/车次/时窗、温区兼容、载重容积）未开始。

## 2. 可复用的 DEV-02 基础设施

| 能力 | 位置 | 复用方式 |
|---|---|---|
| 参考版本拒绝与场景输入加载 | `services/plan_inputs.py` | `load_scenario_inputs` 已包含 `release_params` 等；DEV-03 新增读取 `zone_targets`、`batch_inventories`、`shipments`、`trips` 等可直接扩展该函数 |
| 规则访问器 | `plan_engine.Rules` | 新增规则版本（建议 `DEV03-1.0` 或统一升级版本需评估）与规则编号；缺规则报错、待确认隔离、假设标识复用 |
| 快照/哈希/幂等/过期 | `PlanRun`、`payload_hash`、`run_plan`、`is_stale`、`confirm_run` | 调拨运行可新增 `PLAN_RUN_TYPES` 选项（如 `调拨`），沿用同一唯一约束与过期保护 |
| 结果/异常持久化 | `TransferSuggestion` / `TransferException` 已预留 | 写入时关联调拨运行（建议增加 `plan_run` FK，与 `PlanResult` 一致） |
| 调整与导出模式 | `PlanAdjustment`、`plan_export.py` | 可复用调整留痕与 xlsx 工作表结构 |
| 页面骨架 | `templates/portal/_version_bar.html`、`_run_banner.html`、`_assumptions.html` | 新页面直接引用；版本选择只列非参考版本 |
| 平移规则 | `registry.py` DATASETS | 新输出模型注册后自动获得列表/导出 |
| 测试基线 | `test_dev02.py` | 沿用 `Dev02Base` 模式：隔离、规则驱动、过期、页面/导出一致性、场景克隆 |

## 3. DEV-03 建议开发顺序

1. **输入扩展**：`load_scenario_inputs` 增加 `zone_targets`、`batch_inventories`、`shipments`、`trips`、`routes/legs`、`vehicles`、`temp_compat`、`source_priorities`；哈希自动覆盖新增输入。
2. **净需求**：战区目标扣除端口现货/在途/直发（注意 `SupplyShipment.is_in_stock` 已计入现货不得重复扣减），参考规则与 DEV-01 演示规则 R-B-001~R-B-004。
3. **批次分配**：有效期、预占/净可分、到仓剩余保质期、放行时间。
4. **路线/车次可行性**：载重/容积剩余、发车/收货时窗、中转时长、温区兼容；候选按优先级与到达时间排序。
5. **双来源分货/多 SKU 配载/拼车/中转/改派**：写入 `TransferSuggestion` / `TransferException`，保持旧 v0.1 演示链路不变。
6. **页面替换**：`navigation.py` 将 `dual-source`、`cold-pooling` 改为实现路由并移除 PENDING 项；仿照 `views/planning.py` 实现运行、确认、导出与异常页。
7. **测试**：新增 DEV-03 测试并保持当前 36 项全部通过。

## 4. 待客户确认事项（延续 DEV-01）

- 客户正式模板字段映射（R-P-002，待确认）。
- 业务规则与口径签认：订单/确认供给扣减方式、冻结是否冲减节点需求、换线口径、最小起做量/连续生产、包材齐套限制、保供分级阈值、放行参数是否进入排程时间轴。
- 车辆上限、车次容量、收货时窗硬校验、差异公式等演示假设（见 DEV-01 数据字典）。


## 5. DEV-02-GAP 遗留限制（DEV-03 或后续迭代）

1. 导入模板未扩展需求粒度/拆分规则、产能单位/停机、物料工厂/批次、半成品组批/分装比例等新列；当前通过种子/ORM/扩展表单维护。
2. 半成品原料 BOM 与原料库存未建模（收率数量守恒已计算，原料扣减仅限 SKU 包材）。
3. 保供按 SKU 聚合工厂产出，未建模节点间运输提前期、在途与容量（DEV-03 调拨引擎接入后可复用 `compute_fulfillment` 两阶段模式）。
4. 半成品产能不足时保守回退相关 SKU 为缺口，未做最优拆批；半成品组批不参与 SKU 清洗换线。
5. 决策截点当前为成品供给记录级过滤。


## 6. DEV-02-FINAL 收口后交接补充

- 冻结供给：`_frozen_supply_entries` + `dedupe_key` + `FrozenProductionPlan.source_line_no/batch_no/supply_node`；DEV-03 建议沿用“单据行+批次+SKU”去重与供给范围控制。
- 时间排程：半成品→成品最小先后排程与区间不重叠校验可作为调拨“发运-到达-时窗”时间校验的参考实现；生产/放行/可用/交期四时点口径已固化在日计划结果中（`PlanResult.start_time/completion_time/expected_release_time/available_time`）。
- 对账与保供：`reconciliation.demand_scope/net_demand_scope` 与 `gross_fulfillment` 两阶段匹配（按期→延期）可复用于多货源调拨分配。
- 调整版本化：`PlanRun.parent_run` 子版本链与全量复校模式，可复用于调拨建议的人工调整与审批留痕。
- 场景在线调整：`ScenarioRatioOverride` 为场景级主数据覆盖范式，DEV-03 可扩展场景级车辆/路线/温区参数覆盖而不改全局主数据。
- 遗留限制：保供未建模节点运输提前期（DEV-03 核心范围）；半成品排程为启发式；导入模板未扩展新列；半成品原料 BOM 未建模；调整子版本不重写批次消耗明细展示。
