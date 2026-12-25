# DEV-03 集成测试报告

执行：2026-12-24；命令与日志见 evidence/01、02、05、06、07。

```
manage.py check -> no issues
manage.py makemigrations --check --dry-run -> No changes detected
manage.py test --verbosity 2 -> Ran 66 tests ... OK
```

## 测试构成
- 原 54 项 DEV-01/02 回归全部保留通过；新增 F01/F02 2 项（`test_dev02_final.py`）；新增 DEV-03 10 项（`test_dev03.py`）覆盖任务书第十一节 22 条断言：
  1 单一版本/阶段（含互斥阶段报错）→ `test_stage_single...`；2/3 在途/现货去重与直发不重复 → `test_inbound_stock_dedupe...`；4 决策截点不倒灌 → 同上；5 批次未放行不得提前发运 → `test_b02...`；6 货龄淘汰、7 温区淘汰 → `test_shelf_life...`/`test_b03...`；8 两战区共享不超分 → `test_b01...`；9/10 同车多SKU载重容积不超 → `test_b03...`（断言 POOL 174kg/1.39m³ ≤180/1.4）；11 车辆任务不重叠 → `test_shelf_life...`（EX_VEHICLE_OVERLAP）；12 收货时窗 → 同上；13 中转衔接 → `test_b03...`/EX_TRANSIT_CONNECTION；14 中转数量不重复累计 → `test_b03...`（分段18 vs 满足9）；15 备选来源 → `test_b01`/`test_b02`；16 车辆停用重新计算 → `test_b03`/`test_b04`/workspace；17 无解保留缺口 → `test_shelf_life...`（全车停用未满足100）与 B02 V1 70；18 人工调整违反硬约束拒绝 → `test_manual_adjustment...`；19 输入变化过期 → `test_workspace...`；20 历史快照/子版本不被覆盖 → `test_manual_adjustment...`；21 页面/Run/Excel一致 → `test_pages_run_excel...`；22 四案例 V0/V1/V2 对账 → `CaseReconciliationTests` 4 项。
- 迁移：备份 `backups/poc_pre_dev03_20261224.sqlite3` → 隔离副本验证 0005 迁移保留 17 场景/4 Run/14 版本/27 规则 → 实际库迁移+seed_dev03 → 原 DEV-02 最新运行仍有效（True），DEV-03 12 版本运行全部有效、校验违规0。
- 冒烟：10 个 DEV-03 页面全部 HTTP 200；12 个版本 Excel 导出 200；过期导出 409（测试覆盖）。

## 页面/导出
Excel 工作表：运行摘要、输入快照引用、战区保供、批次分货、车次及装载、运输分段、异常及淘汰原因、业务规则与方案对比、调整记录；测试断言批次分货行与 DB 建议行逐行一致、分段行数一致。
