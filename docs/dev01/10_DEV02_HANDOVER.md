# DEV-02 / DEV-03 交接说明

## 1. DEV-01 交付边界回顾

- 已交付：企业级平台壳层、41 个结构化模型、主数据 CRUD、13 张合成模板导入/导出闭环、规则配置与确认状态、场景版本隔离、快照/过期保护、原有 A/B 演示链路回归。
- 未交付：任何新的排产、供需平衡、保供或调拨优化算法；旧引擎（`poc.engine`，`DEMO-0.1`）仍只读取 `poc.Scenario.inputs` JSON，**未接入结构化数据**。
- 界面明确区分：场景页/历史/对比/异常页显示“旧演示计算 DEMO-0.1 · 演示假设规则”；结构化页面为“数据管理”属性；高级功能页面显示“待开发 · 未实现”。

## 2. DEV-02 接入结构化数据的建议接口

### 2.1 输入适配器（建议新增 `platform_core/services/plan_inputs.py`）

```python
def load_scenario_inputs(scenario, data_version=None):
    """仅从场景专属数据版本或显式指定的版本读取结构化输入。
    明确排除 is_reference=True 的历史参考版本。"""
    version = data_version or get_or_create_version(scenario)
    return {
        'demand_versions': DemandVersion.objects.filter(data_version=version, status='已发布'),
        'demand_lines': DemandLine.objects.filter(demand_version__data_version=version),
        'inventory': FinishedInventorySupply.objects.filter(data_version=version),
        'qualifications': LineSkuQualification.objects.filter(data_version=version),
        'capacities': LineCapacity.objects.filter(data_version=version),
        'min_batch': MinBatchRule.objects.filter(data_version=version),
        'calendars': ProductionCalendar.objects.filter(data_version=version),
        'changeover': ChangeoverRule.objects.filter(data_version=version),
        'frozen': FrozenProductionPlan.objects.filter(data_version=version),
        'material_usage': KeyMaterialUsage.objects.filter(data_version=version),
        'material_inventory': MaterialInventory.objects.filter(data_version=version),
        'release_params': ReleaseParameter.objects.filter(data_version=version),
        'rules': BusinessRule.objects.filter(enabled=True, confirmation_status__in=['已确认', '演示假设']),
    }
```

要求：
1. **不得使用 `is_reference=True` 的版本参与计算**；参考数据仅供对照展示。
2. 规则读取必须带 `confirmation_status`；对“演示假设”产出需在结果中带假设标识，对“待确认”规则不得当作硬约束使用。
3. 仅当规则 `rule_version` 与计算的 `RULE_VERSION` 匹配时使用；新算法应定义新规则版本（如 `DEV02-1.0`），不要复用 `DEMO-0.1` 造成口径混淆。

### 2.2 输出写入

- 排产/供需结果写入 `PlanResult` + `SupplyGap`，按 `data_version` 归属场景；建议同时写入 `rule_version`、生成时间、输入快照哈希（可在 `PlanResult` 增加 `input_hash` 字段或新增运行表）。
- 调拨建议写入 `TransferSuggestion`，异常写入 `TransferException`（关联建议/车次）。
- 输出写完后，再由独立的 Run 确认机制冻结；不要让输出直接覆盖输入表。
- 建议为每个 `PlanResult` 批次保留输入快照 JSON（可复用与 `Run` 相同的“相同场景+修订+规则版本只生成一次”幂等思路）。

### 2.3 与 v0.1 Run/Scenario 的衔接选项（两种，建议先 B）
- **A（保留旧引擎）**：新算法独立为 `platform_core.services.mps_engine`，页面显示新结果区，旧 Run 仅作历史演示；两者互不覆盖。
- **B（渐进替换）**：先在结构化页面新增“生成计划”按钮，调用新服务写 `PlanResult`；待业务签认规则与数据后，再把 `poc.Scenario` 流程迁移到结构化版本。本轮不要求改动 `poc`。

## 3. 数据准备与待确认项

1. 客户正式模板字段映射（`R-P-002`）：获得获批脱敏模板后，只调整 `platform_core/services/importer.py` 中 `TEMPLATES` 列定义与映射函数；校验/预校验/事务机制无需重写。
2. 规则参数待客户确认：10kg/箱、1065kg/小时、冻结 60、第二SKU 25、保质期 7 天、3kg/箱、0.01612m³/箱、战区B 20、中转 2 小时、日期窗口。
3. 车辆上限与车次容量口径、收货时窗硬校验、差异公式等当前为演示假设（数据字典第 4 节）。
4. 业务确认状态流转（待确认→已确认）需要客户签认流程；当前仅表单维护字段，无审批流。

## 4. DEV-02（S&OP/MPS/日计划）建议开发顺序

1. **规则驱动参数化**：将 `DEMO-0.1` 中硬编码常量迁移为读取 `BusinessRule`（保留旧引擎常量作为回退，先写对照测试）。
2. **需求与供给净算**：需求版本×SKU×节点×日期 减去 成品库存/确认供给、冻结/在制（后续），生成 `SupplyGap`；需求差异页做版本对比。
3. **产能负荷**：基于 `LineCapacity`、`LineSkuQualification`、`ProductionCalendar`（班次有效时间）、`ChangeoverRule`、`MinBatchRule` 计算负荷与可行产能；先只读展示负荷表。
4. **MPS/日计划**：共享产能、组批、多规格分装（`SkuSemiRelation`）、跨厂分配、包材齐套（`KeyMaterialUsage`/`MaterialInventory`）逐项迭代，每步保持旧 30/70 回归不变。
5. **质量放行**：使用 `ReleaseParameter`（确认状态为已确认后才可作硬约束）。

## 5. DEV-03（低温调拨）建议开发顺序

1. 战区需求/目标与阶段保供（`ZoneDemandTarget`）→ 净需求计算（扣除端口现货、在途/直发，注意 `SupplyShipment.is_in_stock` 不重复扣减）。
2. 批次库存分配：`WarehouseBatchInventory` 有效期、放行时间、预占/净可分，到仓剩余保质期校验（`R-B-001` 参数来自规则表）。
3. 货源优先级（`SourcePriority`）与路线分段/车次（`TransportRoute`/`RouteLeg`/`Vehicle`/`TransportTrip`）可行性过滤：载重/容积剩余、发车/收货时窗、中转时长、温区兼容（`TempZoneCompatibility`）。
4. 双来源分货与多 SKU 配载、拼车、中心仓中转、动态改派；输出 `TransferSuggestion`/`TransferException`。
5. 与 DEV-01 的"待开发"页面替换：在 `navigation.py` 将对应 pending 路由改为实现页面，删除页面中的"待开发"文案。

## 6. 代码扩展点速查

| 需求 | 位置 |
|---|---|
| 新增字段/模型 | `platform_core/models/*.py`，`makemigrations platform_core`，先在隔离副本验证迁移 |
| 新增菜单/页面 | `navigation.py` 增加菜单项，`views/` 增加视图，`urls.py` 注册 |
| 新增主数据 CRUD | `forms.py` + `registry.py::CRUD` + 模板无需改动 |
| 新增只读数据集 | `registry.py::DATASETS`（自动获得列表、筛选、分页、导出） |
| 调整模板列/校验 | `services/importer.py` 的 `TEMPLATES`/`VAL_*`/`apply_*`；保持"空白≠0"与事务边界 |
| 新增导出 | `services/exports.py` 基于 registry 自动生效 |
| 种子数据 | `management/commands/seed_dev01.py`（保持幂等、合成标记） |
| 规则确认状态 | `BusinessRule.confirmation_status`；计算前必须显式过滤或标注 |

## 7. 测试约定（DEV-02 起沿用）

- 保持原有 `poc/tests.py` 6 项测试通过；新功能测试使用独立测试数据库。
- 不得改写预期结果（30/70 箱）或写死结果通过测试；规则变化必须有业务确认记录。
- 新算法需覆盖：隔离（不读参考版本）、快照不可变、过期控制、页面与导出一致性、导入校验与回滚、场景版本隔离。
- 所有未确认业务规则在规则表和报告中标“演示假设/待确认”。
