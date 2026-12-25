# DEV-01 数据模型设计

## 1. 设计约定

- 主键：除特别说明外均为 Django 自增 `BigAutoField`（`id`）。
- 业务编码（SKU/工厂/规则/路线等）设置唯一约束用于导入与主外键匹配。
- 外键默认 `on_delete=PROTECT`，避免误删主数据时级联删除业务数据；删除页面捕获 `ProtectedError`。
- 所有结构化场景数据通过 `data_version` 外键归属 `DataVersion`，实现场景隔离。
- 数值：数量/重量/体积/小时为 `Decimal`（数量 14,2；单耗/换算 14,4；体积 12,3）；日期 `DateField`；时间点 `DateTimeField`（USE_TZ=True，Asia/Shanghai）。
- 计量单位主数据 `Uom` 及换算：`is_base`、`base_uom` 自关联、`factor`。

## 2. 实体关系总览

```
poc.Scenario 1──1 DataVersion 1──* (场景维度业务数据)
                  │  └─* DemandVersion 1──* DemandLine
                  └─ source(自关联，克隆来源)

主数据（全局）
Uom ─┬─< SKU >─ ProductFamily
     ├─< SemiFinished >─< SkuSemiRelation >─ SKU
     ├─< ProductionLine >─ Factory
     └─< Warehouse >─ Factory
Zone ─< SupplyNode >─ Factory / Warehouse / Zone
SupplyNode ─< SupplyRelation >─ SupplyNode
BusinessRule（规则，唯一 code+rule_version）

S&OP / MPS（按 data_version）
FinishedInventorySupply / LineSkuQualification / LineCapacity / MinBatchRule /
ProductionCalendar / ChangeoverRule / FrozenProductionPlan /
KeyMaterialUsage / MaterialInventory / ReleaseParameter /
PlanResult 1──* SupplyGap

低温调拨（按 data_version）
CaseScope / ZoneDemandTarget / WarehouseBatchInventory / SupplyShipment / SourcePriority /
TransportRoute 1──* RouteLeg
Vehicle
TransportTrip（* route, * vehicle）
TempZoneCompatibility（全局）
TransferSuggestion 1──* TransferException
ManualResultComparison
ImportJob ─* DataVersion（目标版本，可空）
```

## 3. 公共主数据实体（`platform_core/models/master.py`）

| 实体 | 表 | 粒度 | 主键/唯一 | 关键外键 | 说明 |
|---|---|---|---|---|---|
| 计量单位 Uom | `platform_core_uom` | 每单位编码一行 | `code` 唯一 | `base_uom`→Uom(PROTECT) | 量纲（数量/重量/体积/时间）、基本单位、换算系数 |
| 产品族 ProductFamily | `platform_core_productfamily` | 每产品族一行 | `code` 唯一 | — | 名称、说明 |
| SKU及规格 SKU | `platform_core_sku` | 每 SKU 一行 | `code` 唯一 | `product_family`→ProductFamily, `base_uom`→Uom | 规格、净含量(g)、保质期(天)、温区、数据性质、来源、启用 |
| 半成品 SemiFinished | `platform_core_semifinished` | 每半成品一行 | `code` 唯一 | `uom`→Uom | 规格、保质期、数据性质 |
| 工厂 Factory | `platform_core_factory` | 每工厂一行 | `code` 唯一 | — | 区域、启用、数据性质 |
| 产线 ProductionLine | `platform_core_productionline` | 每条产线一行 | `code` 唯一 | `factory`→Factory | 类型（灌装/包装/分装/其他）、额定产能(箱/小时)、标准班次小时、温区 |
| 仓库 Warehouse | `platform_core_warehouse` | 每仓库一行 | `code` 唯一 | `factory`→Factory(可空) | 类型（工厂仓/中心仓/区域仓/战区仓）、支持温区 |
| 战区 Zone | `platform_core_zone` | 每战区一行 | `code` 唯一 | — | 区域 |
| 节点 SupplyNode | `platform_core_supplynode` | 每节点一行 | `code` 唯一 | `factory`/`warehouse`/`zone`（可空） | 类型（工厂/仓库/中心仓/战区） |
| 供给关系 SupplyRelation | `platform_core_supplyrelation` | 每(来源,目标,类型)一行 | 唯一(`source`,`target`,`supply_type`) | `source`/`target`→SupplyNode | 优先级、提前期(小时)、启用 |
| 规格分装关系 SkuSemiRelation | `platform_core_skusemirelation` | 每(SKU,半成品)一行 | 唯一(`sku`,`semi_finished`) | `sku`、`semi_finished`、`uom` | 单件用量、数据性质 |

## 4. 业务规则（`models/rules.py`）

`BusinessRule`（`platform_core_businessrule`），唯一(`code`,`rule_version`)：
字段：`code` 规则编号、`name`、`domain`（公共/S&OP/MPS/工厂日计划/低温调拨）、`scope` 适用范围、`param_value` 参数值(字符串)、`unit` 单位、`priority` 优先级、`constraint_type`（硬约束/软约束）、`enabled` 启用、`rule_version` 规则版本、`source` 数据来源、`confirmation_status`（已确认/演示假设/待确认）、`description`。

## 5. S&OP 与 MPS 实体（`models/planning.py`）

所有实体均含 `data_version` FK→DataVersion(PROTECT)；除特别说明外含 `data_nature`。

| 实体 | 表 | 粒度/唯一约束 | 关键字段 |
|---|---|---|---|
| 需求版本 DemandVersion | `platform_core_demandversion` | 唯一(`data_version`,`code`) | 名称、状态(草稿/已发布/已归档)、版本号、来源、数据性质、说明 |
| 需求明细 DemandLine | `platform_core_demandline` | 唯一(`demand_version`,`sku`,`node`,`demand_date`) | `demand_version`→DemandVersion, `sku`, `node`→SupplyNode, `demand_date`, `quantity`, `uom`, 来源, 数据性质 |
| 成品库存及确认供给 FinishedInventorySupply | `platform_core_finishedinventorysupply` | 唯一(`data_version`,`sku`,`node`,`supply_type`,`available_date`) | 供给类型(现货/确认供给)、数量、可用日期、单位 |
| 工厂产线与SKU生产资格 LineSkuQualification | `platform_core_lineskuqualification` | 唯一(`data_version`,`line`,`sku`) | `factory`,`line`,`sku`,`qualified`, 来源 |
| 产线额定产能 LineCapacity | `platform_core_linecapacity` | 唯一(`data_version`,`line`,`sku`,`effective_from`) | 额定产能(箱/小时)、班次有效小时、生效/失效日期 |
| 最小起做量与连续生产 MinBatchRule | `platform_core_minbatchrule` | 唯一(`data_version`,`sku`,`line`) | 最小起做量、连续生产小时、单位 |
| 生产日历及班次 ProductionCalendar | `platform_core_productioncalendar` | 唯一(`data_version`,`line`,`plan_date`,`shift_code`) | 工厂、SKU(可空)、开始/结束时间、日历类型(生产/维护/休息/清洗) |
| 清洗和换线约束 ChangeoverRule | `platform_core_changeoverrule` | 每行一条约束 | 产线、前序/后序 SKU、清洗分钟、换线分钟 |
| 冻结生产计划 FrozenProductionPlan | `platform_core_frozenproductionplan` | 唯一(`data_version`,`line`,`sku`,`plan_date`,`shift_code`) | 冻结数量、预计放行时间、单位 |
| 关键物料用量关系 KeyMaterialUsage | `platform_core_keymaterialusage` | 唯一(`data_version`,`sku`,`material_code`) | 物料名称、单耗、单位 |
| 关键物料库存及预计到货 MaterialInventory | `platform_core_materialinventory` | 唯一(`data_version`,`material_code`) | 物料名称、可用库存、单位、预计到货 |
| 生产及质量放行参数 ReleaseParameter | `platform_core_releaseparameter` | 唯一(`data_version`,`sku`,`param_name`) | 参数值、单位、生效日期、确认状态、数据性质 |
| 计划结果 PlanResult | `platform_core_planresult` | 每行一条输出 | 计划日期、SKU、工厂/产线(可空)、数量、单位、规则版本、状态、创建时间 |
| 供需缺口 SupplyGap | `platform_core_supplygap` | 每行一条缺口 | `plan_result`→PlanResult、SKU、节点、缺口日期、缺口数量、单位、原因 |

## 6. 低温调拨实体（`models/logistics.py`）

| 实体 | 表 | 粒度/唯一约束 | 关键字段/说明 |
|---|---|---|---|
| 案例范围 CaseScope | `platform_core_casescope` | 唯一(`data_version`,`code`) | 场景名称、链路、案例类型、说明、数据性质；其他模板的“场景编码”必须在此定义 |
| 战区需求及阶段保供目标 ZoneDemandTarget | `platform_core_zonedemandtarget` | 唯一(`data_version`,`zone`,`demand_date`,`stage`) | 需求数量、保供阶段、目标数量、单位 |
| 仓库批次库存 WarehouseBatchInventory | `platform_core_warehousebatchinventory` | 唯一(`data_version`,`node`,`sku`,`batch_no`) | 生产日期、有效期至、数量、预占数量、预计/实际放行时间、温区；属性 `net_available = qty - reserved_qty` |
| 调拨在途与直发 SupplyShipment | `platform_core_supplyshipment` | 唯一(`data_version`,`record_type`,`doc_no`,`sku`,`batch_no`) | 记录类型(调拨在途/直发)、来源/目标节点、数量、发运/到达时间、是否已计入现货、温区 |
| 货源优先级 SourcePriority | `platform_core_sourcepriority` | 唯一(`data_version`,`zone`,`source_node`) | 优先级、启用（本轮预留，无导入模板） |
| 运输路线 TransportRoute | `platform_core_transportroute` | `code` 唯一 | 起点/终点节点、类型(直送/中转/等车合发)、启用 |
| 路线分段 RouteLeg | `platform_core_routeleg` | 唯一(`route`,`leg_no`) | 分段起点/终点、运输时长(小时)、温区 |
| 车辆 Vehicle | `platform_core_vehicle` | `code` 唯一 | 车辆类型、载重上限(kg)、容积上限(m3)、支持温区 |
| 车次 TransportTrip | `platform_core_transporttrip` | 唯一(`data_version`,`trip_code`) | 路线、车辆、发车/到达时间、载重/容积上限与已占、发车/收货时窗起止、中转时长、温区；属性 `remaining_kg`、`remaining_m3` |
| 温区兼容关系 TempZoneCompatibility | `platform_core_tempzonecompatibility` | 唯一(`from_zone`,`to_zone`) | 兼容布尔、数据性质（全局，预置 3×3） |
| 调拨建议 TransferSuggestion | `platform_core_transfersuggestion` | 每行建议 | 战区、车次(可空)、SKU、批次号、数量、到达时间、状态、异常原因、规则版本（DEV-03 输出预留） |
| 调拨异常原因 TransferException | `platform_core_transferexception` | 每行异常 | 建议/车次(可空)、异常编码、说明、严重度、数据性质 |
| 人工结果与异常对照 ManualResultComparison | `platform_core_manualresultcomparison` | 唯一(`data_version`,`case_code`,`metric_name`) | 场景编码、人工值、系统值、差异、异常原因 |

## 7. 版本与导入暂存

### 7.1 DataVersion（`platform_core_dataversion`）
`code` 唯一、`name`、`scenario` OneToOne→`poc.Scenario`（可空，PROTECT）、`is_reference`、`source`→self（克隆来源）、`notes`、`created_at`。
- 场景版本：`SCN-0001` 形式，由 `get_or_create_version(scenario)` 按需创建。
- 参考版本：`REF-BASE`，`is_reference=True`，不绑定场景；禁止导入场景业务数据，不参与场景查询。

### 7.2 ImportJob（`platform_core_importjob`）
`file_name`、`file_hash`（SHA256，索引）、`sheet_names`、`status`（preview/invalid/imported/failed）、`data_version`、`payload`（解析暂存）、`preview`、`errors`、`warnings`、`row_count`、`error_count`、`applied_summary`、`created_at`、`confirmed_at`。

## 8. 迁移

- 新应用迁移：`platform_core/migrations/0001_initial.py`（41 个模型、全部唯一约束/外键）。
- 会话表：`sessions.0001_initial`。
- `poc` 迁移无变化（`poc.0001_initial` 保持）。
- 迁移先在 v0.1 备份的隔离副本与临时空库验证，再应用于实际 `poc.sqlite3`；实际库保留原 4 个场景、4 次运行记录。

## 9. 为 DEV-02 / DEV-03 预留能力映射

| 未来能力 | 已就绪数据结构 |
|---|---|
| 共享产能、组批、连续生产 | LineCapacity / LineSkuQualification / MinBatchRule / ProductionCalendar / ChangeoverRule |
| 多规格分装、包材齐套 | SemiFinished / SkuSemiRelation / KeyMaterialUsage / MaterialInventory / FrozenProductionPlan |
| 跨厂分配、放行参数 | Factory / ProductionLine / LineSkuQualification / ReleaseParameter |
| 多战区共享库存、双来源分货 | ZoneDemandTarget / WarehouseBatchInventory / SupplyShipment / SourcePriority / TransferSuggestion |
| 多 SKU 配载、拼车、中转、改派 | TransportRoute / RouteLeg / Vehicle / TransportTrip（载重容积、时窗、中转时长）/ TempZoneCompatibility / TransferException |
| 结果与异常对照 | PlanResult / SupplyGap / ManualResultComparison / TransferException |
