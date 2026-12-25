# DEV-04A 完整 Excel 扩展导入闭环报告

## 实现文件
- `platform_core/services/importer_ext.py`：12 张扩展子表（A01X/A03X/A04X/A05X/A06/A07/B01X/B02X/B03X/B04X/B05X/B06X/B07X）的列定义、校验器与事务写入器；通过 `importer.register` 注册到既有 `TEMPLATES / VALIDATORS / APPLIERS / SHEET_TO_CODE`。
- `platform_core/services/importer.py`：末尾注册扩展导入；既有 13 表流程、预览不写业务表、确认原子事务、失败回滚、文件哈希重复防护全部复用。
- `platform_core/management/commands/dev04_master_workbooks.py`：生成标准扩展空白/样例模板与 MASTER-A/B V0/V1/V2 工作簿（docs/dev04/templates/）。
- `platform_core/tests/test_dev04.py`：MASTER-A/B 通过真实 Excel 导入驱动引擎、扩展字段持久化、预览不写入、重复导入阻止、参考版本拒绝等断言。

## 支持字段闭环
- A链：需求月/周/日粒度、周期、拆分规则权重、需求性质/调整类型/优先级/交期（A01X）；产能换算值/单位（KG/TON/BOX每小时）/资格/班次/停机/起做量/连续（A03X）；日历/计划停机/冻结/放行/来源单据行/批次/供给节点（A04X）；工厂级物料单据行/批次/可用时间（A05X）；半成品组批/连续/收率/速率/产线（A06）；规格分装用量/比例/可调/上下限（A06）；放行参数与场景级比例覆盖（A07）。
- B链：战区目标/需求版本/节点/SKU/阶段/交期/优先级（B01X）；批次账面/预占/冻结/放行状态/预计与实际放行/数据截点/温区（B02X）；在途与直发单据行/战区/实际到达/业务状态/已计入现货/是否冲减/截点（B03X）；路线/分段/车辆/车次/独立两段配对与容量/时窗/中转（B04X）；SKU 整箱毛重/体积/货龄（B05X）；场景级车辆覆盖（B06X）；主备货源关系（B07X）。

## 校验与约束
必填缺失由 parse_cell 报错（空白≠0）；类型/日期时间/枚举由列定义校验；业务校验含：周期重叠/周月拆分必须带显式权重、整箱净重/产能单位量纲、产线属于工厂、班次时长/停机、冻结必须有放行时间、预占+冻结≤账面量、有效期晚于生产日期、未放行批次必须有预计放行时间、运单来源≠目标与到达≥发运、车次占用不超容量、中转路线分段时长>0、比例上下限、相同文件 SHA256 重复导入阻止、参考版本禁止导入。预览仅写 ImportJob 暂存；确认导入单事务，异常整体回滚；C04 仅对账不参与计算。

## 验证结果
- 测试：`test_master_a_excel_import_persists_extended_fields_and_drives_engine`、`test_master_b_excel_import_persists_and_drives_transfer_engine_v0_v1_v2` 通过；全量 72 项通过。
- 实际演示库经 MySQL? SQLite backup API 备份 `backups/poc_pre_dev04_20261224.sqlite3` → 隔离副本验证 0006 迁移保留数据 → 实际库迁移 0006 → `seed_dev03` 补齐 B05/V2R → 通过 `preview_upload + confirm_import` 实际导入 MASTER-A/B V0/V1/V2 六个工作簿。

## 限制
- 扩展表为平台合成标准结构，原客户表字段精确映射仍待确认（R-P-002）。
- 扩展导入按新建/更新语义（A06/A07/B05X/B06X 为更新 upsert），其余为新增；同文件重复导入阻止。
