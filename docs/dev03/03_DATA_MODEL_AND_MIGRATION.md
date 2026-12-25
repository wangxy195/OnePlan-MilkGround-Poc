# DEV-03 数据模型与迁移

迁移：`platform_core/migrations/0005_dev03_cold_transfer.py`（纯增量；迁移前备份 `backups/poc_pre_dev03_20261224.sqlite3`）。

## 新增模型
- `SkuTransportProfile`：sku(OneToOne)、gross_weight_kg、box_volume_m3、min_remaining_shelf_life_days、data_nature。
- `ScenarioVehicleOverride`：data_version、vehicle、enabled、max_weight_kg、max_volume_m3、note；唯一(data_version, vehicle)。
- `TransferRun`：data_version、scenario、stage、input_revision、selected_demand_version、rule_version、input_hash、snapshot、master_snapshot、result、assumptions、warnings、status、parent_run、created_at、confirmed_at；唯一(data_version, stage, rule_version, input_hash)。
- `TransferAdjustment`：run、suggestion、action、before_data、after_data、reason、created_by、created_at。

## 扩展字段
- ZoneDemandTarget：demand_version、target_node、sku、due_time、priority；唯一改为(data_version, demand_version, zone, sku, demand_date, stage)。
- WarehouseBatchInventory：release_status（已放行/待放行/未放行）、frozen_qty、data_cutoff；净可分=账面−预占−冻结。
- SupplyShipment：doc_line、zone、actual_arrival_time、business_status、deduct_target、data_cutoff；唯一身份=(data_version, record_type, doc_no, doc_line, sku, batch_no, source_node, target_node)。
- SourcePriority：sku、effective_from；唯一(data_version, zone, source_node, sku)。
- RouteLeg：handling_hours；Vehicle：enabled、status；TransportTrip：leg1_arrival_time、leg2_depart_time、enabled、status、data_cutoff；transit_hours 作为中转处理时长。
- TransferSuggestion：run、target_node、source_node、route、target_date、due_time、weight_kg、volume_m3、is_on_time、supply_status、source_priority。
- TransferException：run、object_type、object_key、business_qty、adjustment_action。

## 验证
空库迁移、v0.1 备份升级与隔离副本验证迁移保留原数据（docs/dev03/evidence/03_migration_isolated_copy.txt）。
