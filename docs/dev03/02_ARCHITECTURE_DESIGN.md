# DEV-03 架构设计

```
页面 views/cold.py + templates/portal/cold_*.html
        │
services/transfer_engine.py  (规则版本 DEV03-1.0)
  load_transfer_inputs / snapshot+master snapshot / SHA-256 哈希
  compute_transfer：既有供给净算 → 批次状态 → 联合分货与运输可行性 → 指标/对账 → 独立候选方案
  run_transfer（幂等 TransferRun 唯一约束）/ is_transfer_stale / confirm_transfer_run
  validate_transfer_run（全量硬校验）/ apply_transfer_adjustment（子版本链）
        │
services/transfer_export.py（Excel 9 个工作表）
models/logistics.py + migration 0005_dev03_cold_transfer
```

## 模型与隔离
- 扩展：ZoneDemandTarget（需求版本/目标节点/SKU/交期/优先级/唯一约束含SKU与版本）、WarehouseBatchInventory（放行状态/冻结/数据截点）、SupplyShipment（单据行/战区/实际到达/业务状态/是否冲减目标/数据截点/唯一身份）、SourcePriority（SKU/生效日）、RouteLeg（中转处理）、Vehicle/TransportTrip（启用/状态/两段衔接时间/数据截点）、TransferSuggestion/TransferException（绑定运行、来源/目标/路线/载重/容积/按期/供给性质/异常对象与调整建议）。
- 新增：`SkuTransportProfile`（整箱毛重/体积/到仓货龄要求，与 DEV-02 整箱净重严格分离，不修改 SKU 表）、`ScenarioVehicleOverride`（场景级车辆启用/容量覆盖）、`TransferRun`（绑定数据版本/场景/阶段/选定需求版本/输入修订/输入快照/主数据快照/结果/假设/哈希/父运行）、`TransferAdjustment`。
- DEV-03 规则/新增主数据不在 DEV-02 master_payload 列表中，DEV-02 历史运行不因 DEV-03 数据失效。
- 过期：输入、规则、依赖主数据、输入修订变化或父运行过期 → 旧 TransferRun 过期；过期不可确认/调整/导出（导出 409）。
- 幂等：唯一约束 (data_version, stage, rule_version, input_hash)。
