# 客户数据字段映射清单（标准字段 → 原表映射待确认）

| 原表 | 原字段 | 标准字段/模型 | 单位 | 转换规则 | 必填 | 数据来源 | 确认状态 |
|---|---|---|---|---|---|---|---|
| C01 案例范围 | 待客户模板确认 | CaseScope/DataVersion | — | 场景编码+版本 | 是 | 已获批模板待提供 | 待确认 |
| C02 SKU与节点 | 整箱净重/毛重/体积 | SKU.net_weight_g / SkuTransportProfile.gross_weight_kg,box_volume_m3 | g / kg / m3 | 净重与毛重严格分开，不得互相替代 | 计算必需 | 合成样例/客户待回填 | 待确认（R-P-002） |
| A01 需求版本 | 粒度/周期/拆分规则/调整类型/急单/优先级/交期 | DemandVersion/DemandLine/DemandSplitProfile/Weight | 箱 | 月/周拆分按整箱最大余数法；互斥版本单选 | 是 | 合成样例 | 演示假设 |
| A02 成品库存供给 | 可用时间/决策截点/放行状态/单据行/批次 | FinishedInventorySupply | 箱 | 未放行不计按期；同单同行同批次与冻结去重 | 是 | 合成样例 | 演示假设 |
| A03 产线资格与产能 | 产能换算值/产能单位(箱·kg·t/h)/停机 | LineCapacity.capacity_rate/rate_uom/ProductionCalendar.downtime_minutes | 箱/h、kg/h、t/h、分钟 | 重量产能经整箱净重折算箱/h | 是 | 合成样例 | 演示假设 |
| A04 日历与冻结排产 | 生产完成/预计放行/来源单据号/行/批次/供给节点 | ProductionCalendar/FrozenProductionPlan | 分钟/箱 | 冻结先占产能包材并抵减待安排需求 | 是 | 合成样例 | 演示假设 |
| A05 关键物料 | 工厂/节点/单据行/批次/可用时间 | MaterialInventory | SET/KG | 同厂共享，按可用时间生效，禁止跨厂 | 是 | 合成样例 | 演示假设 |
| A06（新增扩展） | 半成品起做量/最大组批/连续/收率/速率/产线/分装比例/可调/上下限 | SemiFinished/SkuSemiRelation | kg、小时、比例 | 投料×收率=合格产出；共享产线先后排程 | 计算必需 | 合成样例 | 演示假设 |
| A07（新增扩展） | 放行检验时长/场景比例覆盖 | ReleaseParameter/ScenarioRatioOverride | 小时/比例 | 仅已确认或演示场景演示假设生效 | 是 | 合成样例 | 演示假设/待确认 |
| B01 战区目标 | 需求版本/目标节点/SKU/阶段/交期/优先级 | ZoneDemandTarget | 箱 | 单一版本+单一阶段，不累加互斥阶段 | 是 | 合成样例 | 演示假设 |
| B02 节点批次库存 | 放行状态/冻结量/数据截点/净可分 | WarehouseBatchInventory | 箱 | 净可分=账面−预占−冻结；未放行仅预计供给 | 是 | 合成样例 | 演示假设 |
| B03 调拨在途直发 | 单据行/战区/实际到达/业务状态/是否计入现货/是否冲减/截点 | SupplyShipment | 箱 | 唯一身份不含 record_type，跨类型去重 | 是 | 合成样例 | 演示假设 |
| B04 路线车次时窗 | 启用状态/两段衔接/中转处理/独立车次容量 | TransportRoute/RouteLeg/Vehicle/TransportTrip | 小时、kg、m3 | 中转两段：到达+处理≤第二段发车 | 是 | 合成样例 | 演示假设 |
| B05（新增扩展） | SKU整箱毛重/体积/到仓货龄 | SkuTransportProfile | kg/m3/天 | 与 DEV-02 整箱净重分离 | 是 | 合成样例 | 演示假设 |
| B06（新增扩展） | 场景车辆启用/容量覆盖 | ScenarioVehicleOverride | kg/m3 | 场景级覆盖，不修改全局主数据 | 否 | 合成样例 | 演示假设 |
| C03 规则口径 | rule_version/confirmation_status | BusinessRule | — | 演示假设仅演示场景；待确认不作硬约束 | 是 | 合成样例 | 演示假设/待确认 |
| C04 人工结果与异常 | 人工值/系统值/差异 | ManualResultComparison | 箱 | 仅对账验收，不参与算法输入 | 否 | 合成样例 | 演示假设 |

> 原客户表字段名尚未获得获批脱敏模板，所有“原字段”精确映射保持**待确认**，不推断客户原始 Excel。
