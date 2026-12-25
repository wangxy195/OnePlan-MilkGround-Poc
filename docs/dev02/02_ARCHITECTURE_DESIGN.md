# DEV-02 架构设计

## 1. 分层结构

```
浏览器 (Django Templates, 左侧菜单 03/04/05)
   │  GET 页面 / POST CSRF（生成、确认、调整）
   ▼
platform_core.views.planning
   │  选择非参考 DataVersion；组织页面上下文；错误消息
   ▼
platform_core.services.plan_inputs  ── 仅读取场景专属数据版本 + DEV02-1.0 规则
   │  load_scenario_inputs / snapshot_payload / payload_hash / load_rules
   ▼
platform_core.services.plan_engine  ── 规则驱动计算，无隐藏默认值
   │  compute_sop / compute_mps / compute_capacity_load / compute_daily
   │  run_plan（幂等）/ is_stale / confirm_run / apply_adjustment
   ▼
platform_core.models（PlanRun / PlanResult / SupplyGap / PlanAdjustment + DEV-01 结构化数据）
   ▼
SQLite (poc.sqlite3)
```

辅助：`platform_core.services.plan_export` 负责计划运行 Excel 导出；`platform_core.registry.DATASETS` 新增 `plan-runs` / `plan-adjustments` 并扩展 `plan-results` / `supply-gaps`，使数据管理页面与导出自动覆盖新表。

## 2. 关键模块

| 模块 | 职责 |
|---|---|
| `services/plan_inputs.py` | 输入适配器：拒绝参考版本；只加载 DEV02-1.0 已启用且状态为已确认/演示假设的规则；确定性 JSON 序列化与 SHA-256 哈希 |
| `services/plan_engine.py` | `Rules` 规则访问器（缺规则即报错）、单位换算、S&OP、需求版本差异、MPS、产能负荷、日计划、运行幂等、过期判定、确认与调整 |
| `services/plan_export.py` | 导出一致性：运行摘要、计划结果、供需缺口、规则与假设、提示与跳过、调整记录 |
| `views/planning.py` | 9 个业务页面 + 生成/确认/调整/导出端点，全部 GET/POST 分离并带 CSRF |
| `management/commands/seed_dev02.py` | 幂等创建 DEV02-1.0 规则与合成演示场景数据 |
| `navigation.py` | 原“待开发”菜单 03/04/05 改为已实现路由；仅保留 DEV-03 两项待开发 |
| `models/planning.py` | 新增 `PlanRun`、`PlanAdjustment`；扩展 `PlanResult`/`SupplyGap` |

## 3. 数据流与状态

### 3.1 运行状态
- `PlanRun.status`：`草稿` → `已确认`。
- 过期不是持久化状态，而是每次读取时 `is_stale(run)` 实时计算：重新加载当前场景输入 + 当前规则，重建哈希与 `run.input_hash` 比较；日计划同时检查上游 MPS 是否过期。
- 快照不可变：`PlanRun.snapshot` / `result` / `assumptions` / `warnings` 生成后不再修改；人工调整只修改 `PlanResult` 并追加 `PlanAdjustment`，运行快照保留原始计算口径。

### 3.2 计算与写入
`run_plan(run_type, data_version, source_run=None)`：
1. 加载输入与规则，计算哈希；
2. 命中唯一约束则直接返回既有运行（幂等）；
3. 在 `transaction.atomic` 内创建 `PlanRun` 并写入：
   - S&OP：`SupplyGap`（`plan_run` 关联，`plan_result` 可空）；
   - MPS：`PlanResult`（状态 `MPS建议`，带班次与说明）+ 剩余 `SupplyGap`；
   - 日计划：`PlanResult`（状态 `冻结锁定` / `日计划建议`）。

### 3.3 过期与保护矩阵

| 操作 | 草稿+有效 | 草稿+过期 | 已确认+有效 | 已确认+过期 |
|---|---|---|---|---|
| 页面查看 | 允许 | 允许（标注过期） | 允许 | 允许（标注过期） |
| 导出 Excel | 允许 | 409 | 允许 | 409 |
| 确认 | 允许 | 拒绝 | 幂等 | 拒绝 |
| 日计划调整 | 允许（非冻结行） | 拒绝 | 拒绝 | 拒绝 |

## 4. 架构优化与兼容性

- **无侵入兼容**：未修改 `poc` 应用和旧引擎；新增模型为可空扩展 + 新表，迁移 `0002` 纯增量，不删除/不改写既有数据。
- **单一口径**：页面表格、Excel 导出、数据集导出均直接读取同一 `PlanResult` / `SupplyGap` / `PlanRun`；避免重复计算造成页面与导出一致性偏差。
- **计算与展示分离**：产能负荷为只读即时计算（不计入哈希，不影响计划运行有效性）；S&OP/MPS/日计划为持久化运行，可审计、可对比、可留痕。
- **确定性**：所有排序键显式定义（日期、编码、主键），哈希规范化（`sort_keys=True`、无多余空白），相同输入重复执行结果稳定。
- **缺陷修复**：修复 `services/versioning.clone_scenario_data` 对含外键结构化数据克隆时把整数主键赋给关系描述符导致的 `ValueError`，使场景克隆（含 DEV-02 数据）真正可用。

## 5. 安全与限制

- 本地离线运行，不连接外部系统；表单 POST 全部带 `{% csrf_token %}`。
- 上传限制、导入事务、空白≠0 等 DEV-01 机制保持不变。
- 新引擎为演示级规则算法：不承诺最优解、不做成本最优、不接入客户真实规则；所有参数与假设均以“演示假设/待确认”显式标注。


## 6. GAP 补齐后的架构变化

- 输入适配器新增：拆分规则及权重、半成品主数据与分装关系、物料工厂/批次字段；`master_payload()` 序列化全部依赖主数据（Uom/产品族/SKU/半成品/工厂/产线/仓库/战区/节点/供给关系/规格分装/温区兼容），与输入、规则、选定需求版本、上游运行共同参与 SHA-256 哈希。
- 引擎新增：`cap_rate_boxes`（kg/h、t/h、箱/h 换算）、`MaterialLedger`（工厂隔离批次台账）、`normalize_demand`（显式拆分/重叠/去重）、周度时间序列、半成品组批与分装比例约束、`compute_fulfillment`（两阶段按期/延期/未满足）、`validate_daily_run`（全量复校）、`copy_demand_version`。
- 规则：`Rules` 增加 `demo_enabled` 校验；演示假设规则仅在 `DataVersion.demo_rules_enabled=True` 场景生效；待确认规则隔离。
- 新模型：`DemandSplitProfile`、`DemandSplitWeight`、`SemiBatchPlan`；扩展 `DataVersion/DemandVersion/DemandLine/FinishedInventorySupply/LineCapacity/ProductionCalendar/FrozenProductionPlan/MaterialInventory/SemiFinished/SkuSemiRelation/PlanRun/PlanResult`。
- 页面：新增 `/plan/sop/weekly/`、`/plan/mps/matrix/`、`/plan/daily/matrix/`、`/plan/daily/semi/`、`/plan/quality/`、`/plan/simulation/` 与 `/plan/sop/diff/copy/` 端点。
- 并发与确定性不变：唯一约束 (data_version, run_type, rule_version, input_hash)；所有排序键显式；历史运行仅追加不覆盖。
