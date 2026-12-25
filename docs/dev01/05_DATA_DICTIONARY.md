# DEV-01 数据字典

> 说明：本字典定义 DEV-01 合成模板结构与结构化数据模型字段；正式客户模板精确字段映射待获得获批的脱敏模板后确认（规则 `R-P-002`，状态：待确认）。未读取 `reference/` 下客户原始 Excel。

## 1. 通用枚举与约定

| 枚举 | 取值 |
|---|---|
| 数据性质 | 合成数据 / 演示假设 / 待确认 / 已确认 |
| 业务确认状态 | 已确认 / 演示假设 / 待确认 |
| 温区 | 常温 / 冷藏 / 冷冻 |
| 节点类型（SupplyNode） | 工厂 / 仓库 / 中心仓 / 战区 |
| 仓库类型（Warehouse） | 工厂仓 / 中心仓 / 区域仓 / 战区仓 |
| 日期/时间格式 | 日期 `YYYY-MM-DD`；日期时间 `YYYY-MM-DD HH:MM`（Excel 日期单元格亦可） |
| 空白 | 选填留空表示无值，不视为 0；必填留空判错 |
| 演示日期窗口 | 2026-12-01 至 2027-01-31（演示假设） |

## 2. Excel 模板与字段映射（13 张）

### C01_案例范围 → CaseScope（场景数据，需数据版本）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 场景编码 | code | 文本(40) | 是 | 版本内唯一；其他表“场景编码”引用此处 |
| 场景名称 | name | 文本(100) | 是 | |
| 链路 | chain | 枚举 | 是 | 计划 / 低温调拨 |
| 案例类型 | case_type | 枚举 | 是 | 基准 / 异常 / 演练 |
| 案例说明 | description | 文本(300) | 否 | |
| 数据性质 | data_nature | 枚举 | 是 | 数据性质枚举 |

### C02_SKU与节点 → ProductFamily + SKU + SupplyNode（主数据）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 产品族编码 | family_code | 文本(30) | 是 | 已存在则复用 |
| 产品族名称 | family_name | 文本(100) | 是 | 新建时使用 |
| SKU编码 | sku_code | 文本(40) | 是 | 全局唯一；已存在判重复 |
| SKU名称 | sku_name | 文本(100) | 是 | |
| 规格 | spec | 文本(100) | 否 | |
| 净含量_g | net_weight_g | 数值(12,2) | 否 | ≥0；单位 g |
| 计量单位 | uom_code | 文本(20) | 是 | 必须存在 Uom |
| 节点编码 | node_code | 文本(30) | 是 | 全局唯一；已存在判重复 |
| 节点名称 | node_name | 文本(100) | 是 | |
| 节点类型 | node_type | 枚举 | 是 | 工厂/仓库/中心仓/战区 |
| 温区 | temp_zone | 枚举 | 是 | 常温/冷藏/冷冻 |
| 保质期天 | shelf_life_days | 整数 | 否 | ≥0；单位 天 |
| 数据性质 | data_nature | 枚举 | 是 | |

> 导入新建的 SKU 温区来自本表“温区”、数据来源记为 `Excel导入：<产品族编码>`；导入新建节点不自动绑定工厂/仓库/战区，后续可在基础数据维护。

### C03_规则口径 → BusinessRule（主数据）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 规则编号 | rule_code | 文本(40) | 是 | 与规则版本联合唯一 |
| 规则名称 | rule_name | 文本(100) | 是 | |
| 业务域 | domain | 枚举 | 是 | 公共/S&OP/MPS/工厂日计划/低温调拨 |
| 适用范围 | scope | 文本(150) | 否 | |
| 参数值 | param_value | 文本(100) | 是 | |
| 单位 | unit | 文本(30) | 否 | |
| 优先级 | priority | 整数 | 是 | ≥0 |
| 约束类型 | constraint_type | 枚举 | 是 | 硬约束/软约束 |
| 启用状态 | enabled | 是/否 | 是 | |
| 规则版本 | rule_version | 文本(30) | 是 | 与规则编号联合唯一 |
| 数据来源 | source | 文本(100) | 是 | |
| 业务确认状态 | confirmation_status | 枚举 | 是 | 已确认/演示假设/待确认 |
| 规则说明 | description | 文本(300) | 否 | |

### A01_需求版本 → DemandVersion + DemandLine（场景数据）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 场景编码 | scenario_code | 文本 | 是 | 须存在于当前版本 CaseScope |
| 需求版本编码 | version_code | 文本(40) | 是 | 数据版本内唯一；联合主键之一 |
| 需求版本名称 | version_name | 文本(100) | 是 | 同编码须一致 |
| SKU编码 | sku_code | 文本 | 是 | 须存在 SKU |
| 节点编码 | node_code | 文本 | 是 | 须存在 SupplyNode |
| 需求日期 | demand_date | 日期 | 是 | 窗口内；唯一键之一 |
| 需求数量 | quantity | 数值(14,2) | 是 | ≥0；单位=本行计量单位（通常箱） |
| 计量单位 | uom_code | 文本(20) | 是 | 须存在 Uom |
| 数据来源 | source | 文本(100) | 否 | 默认 Excel导入 |
| 数据性质 | data_nature | 枚举 | 是 | |

### A02_成品库存供给 → FinishedInventorySupply（场景数据）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 场景编码 | scenario_code | 文本 | 是 | 须存在 CaseScope |
| SKU编码 | sku_code | 文本 | 是 | 须存在 SKU |
| 节点编码 | node_code | 文本 | 是 | 须存在节点 |
| 供给类型 | supply_type | 枚举 | 是 | 现货 / 确认供给 |
| 数量 | quantity | 数值(14,2) | 是 | ≥0 |
| 可用日期 | available_date | 日期 | 是 | 窗口内 |
| 计量单位 | uom_code | 文本 | 是 | 须存在 Uom |
| 数据来源 | source | 文本 | 否 | |
| 数据性质 | data_nature | 枚举 | 是 | |

### A03_产线资格与产能 → LineSkuQualification + LineCapacity + MinBatchRule（场景数据）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 场景编码 | scenario_code | 文本 | 是 | 须存在 CaseScope |
| 工厂编码 | factory_code | 文本 | 是 | 须存在 Factory |
| 产线编码 | line_code | 文本 | 是 | 须存在产线且属于该工厂 |
| SKU编码 | sku_code | 文本 | 是 | 须存在 SKU |
| 具备生产资格 | qualified | 是/否 | 是 | |
| 班次有效小时 | shift_hours | 数值(6,2) | 是 | ≥0；单位 小时 |
| 额定产能_箱每小时 | rated_boxes_per_hour | 数值(12,2) | 是 | ≥0；单位 箱/小时 |
| 生效日期 | effective_from | 日期 | 是 | 窗口内，≤失效日期 |
| 失效日期 | effective_to | 日期 | 是 | 窗口内，≥生效日期 |
| 最小起做量 | min_batch_qty | 数值(14,2) | 是 | ≥0；单位=SKU 基本单位 |
| 连续生产小时 | continuous_hours | 数值(6,2) | 是 | ≥0；单位 小时 |
| 数据性质 | data_nature | 枚举 | 是 | |
| 数据来源 | source | 文本 | 否 | |

### A04_日历与冻结排产 → ProductionCalendar + FrozenProductionPlan + ChangeoverRule（场景数据）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 场景编码 | scenario_code | 文本 | 是 | 须存在 CaseScope |
| 工厂编码 / 产线编码 / SKU编码 | factory_code/line_code/sku_code | 文本 | 是 | 主外键存在，产线属于工厂 |
| 计划日期 | plan_date | 日期 | 是 | 窗口内 |
| 班次编码 | shift_code | 文本(20) | 是 | 产线+日期+班次唯一 |
| 开始时间 / 结束时间 | start_time / end_time | 日期时间 | 是 | 窗口内，结束>开始 |
| 日历类型 | calendar_type | 枚举 | 是 | 生产/维护/休息/清洗 |
| 清洗分钟 | cleaning_minutes | 整数 | 否 | ≥0；与换线任一非空则创建换线约束 |
| 换线分钟 | changeover_minutes | 整数 | 否 | ≥0 |
| 冻结数量 | frozen_qty | 数值(14,2) | 否 | ≥0；空白=无冻结计划（不视为0）；单位=SKU 基本单位 |
| 冻结放行时间 | release_time | 日期时间 | 否 | 窗口内 |
| 数据性质 | data_nature | 枚举 | 是 | |

### A05_关键物料 → KeyMaterialUsage + MaterialInventory（场景数据）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 场景编码 | scenario_code | 文本 | 是 | 须存在 CaseScope |
| SKU编码 | sku_code | 文本 | 是 | 须存在 SKU |
| 物料编码 | material_code | 文本(40) | 是 | 同表内物料编码唯一（同时形成库存行） |
| 物料名称 | material_name | 文本(100) | 是 | |
| 单耗 | qty_per_unit | 数值(14,4) | 是 | ≥0；单位=本行计量单位 |
| 计量单位 | uom_code | 文本 | 是 | 须存在 Uom |
| 可用库存数量 | available_qty | 数值(14,2) | 是 | ≥0 |
| 预计到货时间 | expected_arrival | 日期时间 | 否 | 窗口内 |
| 数据性质 | data_nature | 枚举 | 是 | |

### B01_战区需求与目标 → ZoneDemandTarget（场景数据）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 场景编码 | scenario_code | 文本 | 是 | 须存在 CaseScope |
| 战区编码 | zone_code | 文本 | 是 | 须存在 Zone |
| 需求日期 | demand_date | 日期 | 是 | 窗口内；唯一键之一 |
| 需求数量 | demand_qty | 数值(14,2) | 是 | ≥0 |
| 保供阶段 | stage | 枚举 | 是 | 常规/阶段一/阶段二/紧急 |
| 目标数量 | target_qty | 数值(14,2) | 是 | ≥0；单位 箱（计量单位列） |
| 计量单位 | uom_code | 文本 | 是 | 须存在 Uom |
| 数据性质 | data_nature | 枚举 | 是 | |

### B02_节点批次库存 → WarehouseBatchInventory（场景数据）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 场景编码 | scenario_code | 文本 | 是 | 须存在 CaseScope |
| 节点编码 | node_code | 文本 | 是 | 须存在节点 |
| SKU编码 | sku_code | 文本 | 是 | 须存在 SKU |
| 批次号 | batch_no | 文本(40) | 是 | 数据版本内节点+SKU+批次唯一 |
| 生产日期 | production_date | 日期 | 是 | 窗口内 |
| 有效期至 | expiry_date | 日期 | 是 | 必须晚于生产日期 |
| 数量 | qty | 数值(14,2) | 是 | ≥0 |
| 预占数量 | reserved_qty | 数值(14,2) | 是 | ≥0 且 ≤数量；净可分=数量−预占 |
| 预计放行时间 | expected_release_time | 日期时间 | 否 | 窗口内 |
| 实际放行时间 | actual_release_time | 日期时间 | 否 | 窗口内 |
| 温区 | temp_zone | 枚举 | 是 | 常温/冷藏/冷冻 |
| 数据性质 | data_nature | 枚举 | 是 | |

### B03_调拨在途与直发 → SupplyShipment（场景数据）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 场景编码 | scenario_code | 文本 | 是 | 须存在 CaseScope |
| 记录类型 | record_type | 枚举 | 是 | 调拨在途 / 直发 |
| 单据号 | doc_no | 文本(40) | 是 | 与类型+SKU+批次唯一 |
| 来源节点 / 目标节点 | source_node / target_node | 文本 | 是 | 须存在节点且不相同 |
| SKU编码 | sku_code | 文本 | 是 | 须存在 SKU |
| 批次号 | batch_no | 文本(40) | 否 | 空保存为 '' |
| 数量 | qty | 数值(14,2) | 是 | ≥0 |
| 发运时间 / 到达时间 | ship_time / arrival_time | 日期时间 | 是 | 窗口内，到达≥发运 |
| 是否已计入现货 | is_in_stock | 是/否 | 是 | 已计入现货的在途不重复扣减（业务口径，算法待 DEV-03） |
| 温区 | temp_zone | 枚举 | 是 | |
| 数据性质 | data_nature | 枚举 | 是 | |

### B04_路线车次与时窗 → TransportRoute + RouteLeg + Vehicle + TransportTrip（路线/车辆=主数据，车次=场景数据）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 场景编码 | scenario_code | 文本 | 是 | 须存在 CaseScope（车次归属） |
| 路线编码 | route_code | 文本(40) | 是 | 已存在判重复 |
| 路线名称 | route_name | 文本(100) | 是 | 同路线一致 |
| 路线类型 | route_type | 枚举 | 是 | 直送/中转/等车合发；同路线一致 |
| 分段号 | leg_no | 整数 | 是 | ≥1；同路线 1..N 连续 |
| 起点节点 / 终点节点 | origin / destination | 文本 | 是 | 须存在节点；首段起点=路线起点，末段终点=路线终点，相邻分段衔接 |
| 车辆编码 | vehicle_code | 文本(30) | 是 | 已存在判重复 |
| 车辆名称 / 类型 | vehicle_name / vehicle_type | 文本 | 是 | 同车辆一致 |
| 车次编码 | trip_code | 文本(40) | 是 | 数据版本内唯一 |
| 发车时间 / 到达时间 | depart_time / arrival_time | 日期时间 | 是 | 窗口内，发车<到达 |
| 载重上限_kg / 容积上限_m3 | capacity_kg / capacity_m3 | 数值 | 是 | ≥0；同车辆一致；车辆上限取该值（演示口径） |
| 已占载重_kg / 已占容积_m3 | occupied_kg / occupied_m3 | 数值 | 是 | ≥0 且 ≤上限；剩余=上限−已占 |
| 发车时窗起 / 止 | depart_window_start / end | 日期时间 | 是 | 窗口内；发车时间须在时窗内 |
| 收货时窗起 / 止 | receive_window_start / end | 日期时间 | 是 | 窗口内；到达时间须在时窗内 |
| 中转时长_小时 | transit_hours | 数值(8,2) | 是 | ≥0 |
| 温区 | temp_zones | 文本 | 是 | |
| 数据性质 | data_nature | 枚举 | 是 | |

### C04_人工结果与异常 → ManualResultComparison（场景数据）
| 列名 | 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|---|
| 场景编码 | scenario_code | 文本 | 是 | 须存在 CaseScope |
| 案例编号 | case_code | 文本(40) | 是 | 与指标名称联合唯一 |
| 指标名称 | metric_name | 文本(80) | 是 | |
| 人工值 | manual_value | 数值(14,2) | 是 | |
| 系统值 | system_value | 数值(14,2) | 是 | |
| 差异 | variance | 数值(14,2) | 是 | 须等于 系统值−人工值（容差 0.01） |
| 异常原因 | exception_reason | 文本(200) | 否 | |
| 数据性质 | data_nature | 枚举 | 是 | |

## 3. 其余数据模型字段（无直接导入模板）

| 模型/字段 | 类型 | 说明 |
|---|---|---|
| Uom.dimension | 枚举 | 数量/重量/体积/时间 |
| Uom.is_base / base_uom / factor | 布尔 / FK / 数值(16,6) | 基本单位；非基本单位必须指定基准单位与 >0 换算系数 |
| SKU.temp_zone / shelf_life_days / net_weight_g | 枚举 / 整数 / 数值(12,2) | 温区 / 天 / g |
| ProductionLine.line_type / rated_boxes_per_hour / shift_hours | 枚举 / 数值(12,2) / 数值(6,2) | 箱/小时、小时 |
| SupplyRelation.lead_time_hours | 数值(8,2) | 小时 |
| SkuSemiRelation.qty_per_unit | 数值(14,4) | 单件用量；与 Uom 配套 |
| ReleaseParameter | 文本/枚举 | 参数名称、参数值、单位、生效日期、确认状态、数据性质；预留 |
| PlanResult / SupplyGap | 数值(14,2) | 计划数量/缺口数量，DEV-02 算法输出预留 |
| SourcePriority | 整数/布尔 | 战区货源优先级，DEV-03 预留（当前无导入模板，可通过 ORM/后续模板维护） |
| TempZoneCompatibility | 文本/布尔 | 全局温区兼容矩阵（9 组合，仅同温区兼容为演示假设） |
| TransferSuggestion / TransferException | 数值/文本 | 调拨建议与异常原因，DEV-03 输出预留 |

## 4. 预置演示规则（`seed_dev01`，规则版本 `DEMO-0.1`）

| 规则编号 | 名称 | 业务域 | 参数值 | 单位 | 确认状态 |
|---|---|---|---|---|---|
| R-A-001 | 增量产能折算 | 计划工作台 | 106.5 | 箱/小时 | 演示假设 |
| R-A-002 | 冻结生产数量 | 计划工作台 | 60 | 箱 | 演示假设 |
| R-A-003 | 包材可用时间截点 | 计划工作台 | 开工时点 | — | 演示假设 |
| R-A-004 | 第二SKU现货覆盖上限 | 计划工作台 | 25 | 箱 | 演示假设 |
| R-B-001 | 到仓剩余保质期下限 | 低温调拨 | 7 | 天 | 演示假设 |
| R-B-002 | 每箱重量与体积折算 | 低温调拨 | 3kg/箱；0.01612m3/箱 | — | 演示假设 |
| R-B-003 | 战区B独立现货覆盖 | 低温调拨 | 20 | 箱 | 演示假设 |
| R-B-004 | 中转处理时长 | 低温调拨 | 2 | 小时 | 演示假设 |
| R-P-001 | 空白数据不得视为0 | 公共 | 强制 | — | 演示假设 |
| R-P-002 | 正式客户模板字段映射 | 公共 | 待提供获批脱敏模板 | — | 待确认 |

> 以上均由 `seed_dev01` 生成，数据来源 `DEV-01 演示规则`，不代表客户正式规则；未出现“已确认”规则。
