# OnePlan 合成演示数据

这套虚构数据仅用于本机模拟。计划和物流结果均由现有服务生成。所有批次都是模拟建议，不执行锁库、下单或发运。业务编码以 `DEMO-RICH-` 开头。共用单位、温区兼容和演示规则使用已有 seed。无外部文件输入，无需上传工作簿。

## 生成与复核

使用 [团队启动说明](../README.md)。首次运行 bash start-poc.sh --init-only，日常复核用 bash start-poc.sh --check。Windows 用 start-poc.bat 加相同参数。默认库为 .oneplan/team/demo.sqlite3。

命令核对绝对路径、SQLite 实际连接、项目内的专用目录和文件名。首次仅接受空业务库，避免共享主数据改变其他案例快照。固定种子 1207，按业务键建立输入并校验模型字段，数据库约束、生成、真实计算、守恒与硬约束核验处于同一事务。失败全部回滚。再次执行只校验演示版本与最新有效结果，不重置用户副本、历史结果或手工调整。已有库遇到残缺或过期时报告错误。可使用新目录重新生成。生成过程不产生 Excel 导入任务。

```sh
POC_DB_PATH=:memory: .venv/bin/python manage.py test platform_core.tests.test_demo_rich platform_core.tests.test_compare_context platform_core.tests.test_copy_origin --noinput
```

## 菜单验收索引

以下示例省略编码前缀。版本筛选使用顶栏，批次号为本次空库生成值。显式 URL 的 version 是数据版本主键，需求版本另用 demand_version，计算批次由各服务分别编号。

|页面|选择或筛选|实际来源|样例与预期|
|---|---|---|---|
|计划工作台|业务域、计划版本|有效 PlanRun 或 TransferRun|A-V2 或 B-V0，组内三版对比|
|供需预警|跨场景|日计划或调拨 reconciliation|9 个场景共 18 条延期和缺口指标|
|产品与SKU、工厂与产线|编码、名称|ProductFamily、SKU、SemiFinished、SkuSemiRelation、Factory、ProductionLine|3 族、12 SKU、1 基料、3 厂、6 线|
|仓库与战区|编码、名称|Warehouse、Zone、SupplyNode、SupplyRelation|2 工厂仓、1 中心仓、3 战区、9 条供给关系|
|计量单位、业务规则|量纲、域等|Uom、BusinessRule|6 单位、27 规则，演示假设仍按原规则标注|
|需求版本 → 查看明细|A-V2，需求版、SKU、节点、日期、搜索|DemandVersion、DemandLine|D0 到 D3 只读明细、净量、周期、状态、导出|
|需求差异|同一方案的 A、B 两个需求版|diff_demand_versions|D0→D1 净 0，D1→D2 加 950，D2→D3 减 20 箱|
|供需平衡|日/周/月、SKU、节点|S&OP #7，FinishedInventorySupply|A-V2，4 周、28 日，需求 9400 箱，排产前净需求 8810 箱|
|保供分析|计划版本、对应需求与上下游批次|S&OP #7、MPS #8、日计划 #9|83 条排产前缺口，全需求 84 行，可追到交期与来源|
|主生产计划、工厂分配|版本，矩阵可选工厂/线/SKU|MPS allocations、factory_summary、LineSkuQualification|A-V2，新增排产 8006 箱，含额外生产 80 箱|
|产能分析、物料齐套|计划版本|LineCapacity、ProductionCalendar、KeyMaterialUsage、MaterialInventory、MPS|A-V1 与 V2 比较 M7 到货、F1 补产|
|生产日历、冻结排产|版本、搜索|ProductionCalendar、FrozenProductionPlan|A 每版 168 个班次，独立冻结单 50 箱|
|日计划建议、计划调整|版本、日计划批次|日计划、PlanResult、PlanAdjustment|A-V2 #9 有 27 行，初始无手工调整记录|
|组批与分装、质量放行|版本|SemiBatchPlan、ReleaseParameter、日计划|S01 与 S02 共用基料，3 个组批，检验 6 小时|
|工厂排产、物料齐套与放行|版本，甘特可选日期、厂、线|日计划、生产日历、MPS 物料占用|A-V2，查看生产完成至预计可用时间|
|战区保供矩阵|低温版本|ZoneDemandTarget、SupplyShipment、调拨批次|B-V0 #1，12 行，阶段目标 1200 箱，现货 240、直发和在途各 45|
|批次库存|低温版本|WarehouseBatchInventory、TransferRun|B-Q-V1 #5，25 批，O0-09 放行错过末班|
|运输计划、调拨结果|版本、计算批次、配载与异常页签|TransportTrip、TransferSuggestion、TransferException|B-V1 #2，TR00 停用，TR01 接替，80 箱延期，可导出|
|低温模拟调整、场景模拟中的模拟调整|B 或 A 版本|clone_scenario_data、当前结构化输入|预设方案工作区只读。复制后未计算，修改后须重算|
|方案管理、方案对比|业务链、案例、版本、副本|DataVersion、有效 PlanRun、TransferRun|B 与 B-Q 分组，副本跟随来源，过期不参与当前对比|
|数据导入、数据校验、导入记录|模板、场景、任务|现有导入模板、ImportJob、业务表计数|可查看模板与记录数，无 Excel 导入历史属于正常状态|
|数据导出|数据集，版本级导出从业务页进入|registry、运行快照及对应结果|导出中心为全表。需求明细按筛选导出，计划与调拨按批次导出|

## 两条演示路径

1. 集成生产计划选 A-V2，进入需求版本，打开供需确认，按上一版对比。来源列 D007 可追踪 130 箱从 12 月 9 日提前至 7 日，差异服务按日显示原日取消与新日新增。另有 950 箱独立急单。每版保留 20 箱预测已含订单，明细原数与净量相差 20 箱。转到供需平衡、保供分析、工厂分配、组批与分装、质量放行。V1 同时改变需求和外箱到货与数量，V2 更新确认需求并给合格补产线配料。属于多因素对照，不能把缺口变化全部归给单一约束。
2. 低温选 B-V0，查看战区保供矩阵、批次库存、运输计划。O0-09 的 210 箱扣预占和冻结各 5 箱后，Z0/Z1/Z2 分 80/80/40 箱。TR00 拼载 4 个 SKU，含已占用共 688 kg、3.58 m³，限额 800 kg、5 m³。切到 V1 查看改派，V2 查看备车提前。换到 B-Q 查看放行约束。进入模拟调整复制 B-V0，保存一项战区目标，重新计算，再进方案对比、调拨结果导出。

## 口径与边界

- A 窗口为 2026-12-07 至 2027-01-03，B 至 2026-12-16，决策截点均为首日 06:00。A 的 FinishedInventorySupply 没有批次有效期字段，保质期在 SKU 上维护，B 批次有生产与到期日期。没有增加 A 的效期算法。冻结单与确认供给使用不同单据键。
- 供需平衡的排产前净需求、按期缺口和日计划最终缺口分别展示。未改变 A-03 延期统计截止日。预计放行属于模拟假设。
- 本包用等车合发演示共享运力，无两段中转样例。原 CASE、MASTER 和 B04 没有导入本空库。旧版演算、旧历史计算、其他导出样式不在本次范围。
