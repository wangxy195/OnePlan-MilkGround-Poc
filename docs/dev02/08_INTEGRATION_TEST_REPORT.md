# DEV-02 集成测试报告

执行日期：2026-12-24
环境：macOS / Python 3.12.16（工程内 `.venv`）/ Django 6.0.11 / SQLite
工作目录：`OnePlan-MilkGround-Poc`

## 1. 系统检查

见 `evidence/01_system_check.txt`：

- `manage.py check`：`System check identified no issues (0 silenced).`
- `manage.py makemigrations --check --dry-run`：`No changes detected`（模型与迁移一致）。

## 2. 自动化测试

见 `evidence/02_full_tests_verbosity2.txt`：

```
Ran 54 tests
OK
```

- `poc.tests.POC`：6 项通过（v0.1 旧演示链路与 30/70 箱业务约束未改变）。
- `platform_core.tests.test_dev01`：16 项通过（DEV-01 回归全部保留）。
- `platform_core.tests.test_dev02`：14 项通过（规则、隔离、计算、调整、导出、过期）。
- `platform_core.tests.test_dev02_gap`：10 项通过（月周日需求、库存结转、去重、跨厂、多批次、半成品组批分装、全量复校、过期、页面/导出一致性）。
- 合计 **46 项全部通过，0 失败、0 错误**。

## 3. 数据库迁移验证

见 `evidence/04_migration_isolated_copy.txt`。

| 步骤 | 结果 |
|---|---|
| 备份实际库至 `backups/poc_pre_dev02_20261224.sqlite3` | 场景 4 / Run 4 / DataVersion 1 / BusinessRule 10 |
| 在备份隔离副本执行 `migrate` | rc=0，应用 `0002_dev02_plan_run_adjustment`；场景 4 / Run 4 / DataVersion 1 / Rule 10 不变，新表存在 |
| 隔离副本执行 `seed_dev02` | rc=0 幂等；场景 5（新增 DEV-02 演示场景）/ Run 4 / DataVersion 2 / Rule 24（+14） |
| 实际库执行 `migrate` 与 `seed_dev02` | 成功；原有 4 场景 4 Run 保留 |

## 4. 实际数据库状态（迁移与演示运行后）

见 `evidence/03_actual_db_state.txt`：
- 场景 5（原 v0.1 4 个 + DEV-02 合成演示 1 个），v0.1 Run 4 个未变。
- DataVersion：`REF-BASE`（参考）+ `SCN-0005`（DEV-02 演示场景，非参考）。
- DEMO-0.1 规则 10 条保留；DEV02-1.0 规则 14 条（13 演示假设 + 1 待确认）。
- 合成演示数据：DemandVersion 2、DemandLine 16、FinishedInventorySupply 5、LineSkuQualification 6、LineCapacity 4、MinBatchRule 3、ProductionCalendar 12、ChangeoverRule 3、FrozenProductionPlan 2、KeyMaterialUsage 4、MaterialInventory 4、ReleaseParameter 2。
- 计划运行：S&OP #1、MPS #2、日计划 #3；PlanResult 12、SupplyGap 10、PlanAdjustment 0。

## 5. 计算引擎集成结果

见 `evidence/06_plan_run_snapshot.txt`：

### S&OP #1（输入哈希 e9c36da8e9317404…）
- 总需求 1780，按期覆盖 350，缺口合计 1430，缺口行数 7，覆盖率 19.66%。
- 缺口：125-A@N-ZA 12-10=480、12-11=220、12-12=200；125-B@N-ZA 12-10=200、12-11=200；450-A@N-ZB 12-11=70、12-12=60。

### MPS #2（输入哈希 cda1e47245e2e956…）
- 缺口总量 1430，安排 1300，剩余缺口 130，覆盖率 90.91%。
- 分配：
  - 125-A L01 12-09 D1 480；
  - 125-B L01 12-09 D1 309（换线扣减 35 分钟）；
  - 125-B L02 12-09 D1 91（L02 无 125-A 资格，仅生产 125-B）；
  - 450-A L03 12-09 D1 60；
  - 125-A L01 12-10 D1 360（同班次已有冻结 60，冻结先占产能与包材）。
- 剩余缺口：450-A 12-11 缺 10、12-12 缺 60（450g 双包材限制）；125-A 12-12 缺 60（MAT-PACK-125 可用 900 − 冻结 60 − 计划 840 = 0）。

### 日计划 #3（上游 MPS #2）
- 冻结锁定 2 行共 80 箱（L01 12-10 125-A 60；L03 12-10 450-A 20）；建议 5 行共 1300 箱。
- 班次校验：L01 12-09 高负荷 99.9%（换线 35 分钟）；L02 12-12 维护不可排产；其余正常。
- 放行参数：冷链放行确认（待确认）标记“否（仅提示）”，未作为硬约束。

## 6. 页面与导出冒烟（实际数据库）

见 `evidence/05_actual_db_page_smoke.txt`：

| 页面 | HTTP | 导出 | HTTP | Content-Type |
|---|---|---|---|---|
| 需求差异 | 200 | S&OP #1 | 200 | xlsx |
| 供需平衡 | 200 | MPS #2 | 200 | xlsx |
| 保供分析 | 200 | 日计划 #3 | 200 | xlsx |
| 主生产计划 | 200 | | | |
| 工厂分配 | 200 | | | |
| 产能负荷 | 200 | | | |
| 物料齐套 | 200 | | | |
| 日计划建议 | 200 | | | |
| 计划调整 | 200 | | | |

DEV-03 待开发页面 `dual-source`、`cold-pooling` 仍返回 200 并显示“待开发”。

## 7. 测试结论

功能、隔离、规则驱动、快照/过期、页面/导出一致性、迁移兼容性与原有回归均通过；可以使用当前实际数据库进行本地演示与审查。


## 8. GAP 补齐集成验证（2026-12-24 增量）

- 系统检查与迁移检查：`check` 无问题、`makemigrations --check` 无变更（`evidence/01_system_check.txt`）。
- 全量测试：`Ran 46 tests OK`（`evidence/02_full_tests_verbosity2.txt`）。
- 数据库：备份 `backups/poc_pre_dev02_gap_20261224.sqlite3`（5 场景/4 Run/2 版本/24 规则）→ 隔离副本验证 0003 迁移保留原数据 → 实际库迁移 + 幂等 seed_dev02 → 17 场景（原 4 + 主演示 + 12 案例版本）、14 个 DataVersion（1 参考 + 13 业务）、26 条规则（`evidence/04_migration_isolated_copy.txt`、`evidence/03_actual_db_state.txt`）。
- 计划运行：实际库共 48 条运行，39 条有效（旧主演示 1-3、旧 A01 运行 10-15 保留为过期历史）；主演示最新运行 #4/#5/#6，四案例各 V0/V1/V2 最新运行有效。
- 案例结果：
  - CASE-A01：V0 需求 880/缺口 730/MPS 730；V1 需求 1,150/缺口 1,000/MPS 1,008.58；V2 需求 1,150/缺口 800/MPS 808.58。
  - CASE-A02：V0 F02=0；V1 主厂停机后 F02 L03 补产 470；V2 恢复班次 F02=0；三版本剩余缺口 0。
  - CASE-A03：V0 400（半成品批 500+300，比例 0.6/0.4）；V1 计划 333、缺口 167（R-M-007 裁剪 A 到 233 箱）、批 500+200（余量34）；V2 640（3 批 500/500/280，D2 班次，按期 600+延期 40）。
  - CASE-A04：V0 MPS 410/缺口50，保供按期310/延期100/未满足50；V1 批次延期+放行12h → MPS 210/缺口250，按期110/延期100/未满足250；V2 拆批加急 → MPS 460/缺口0，按期360/延期100/未满足0。
- 页面与导出：15 个计划页面全部 HTTP 200；每个有效最新运行导出 200；待开发 DEV-03 两项保持 200“待开发”（`evidence/05_actual_db_page_smoke.txt`、`evidence/06_plan_run_snapshot.txt`）。


## 9. FINAL 收口集成验证（2026-12-24 增量）

- 系统检查与迁移检查无问题；`Ran 54 tests OK`（`evidence/01_system_check.txt`、`evidence/02_full_tests_verbosity2.txt`）。
- 迁移 `0004_final_business_fixes` 前备份 `backups/poc_pre_dev02_final_20261224.sqlite3`；隔离副本验证保留 17 场景/4 v0.1 Run/14 版本/26 规则/48 运行；实际库迁移并幂等 seed 后 DEV02 规则 17 条（16 生效演示假设 + 1 待确认 R-D-004）。
- 实际库重新生成主演示与 12 个案例版本最新运行（#49-#87 全部有效）。最终关键结果：
  - 主演示：S&OP 1780/350/1430；MPS 排产前净需求1430、有效冻结供给80、待安排1350、新增排产1290、未安排60、额外库存0；全需求 1270+450+60=1780。
  - CASE-A01：V0 730/730；V1 净需求1000、新增1009、额外库存9；V2 净需求800（确认供给200）、新增809、额外库存9。
  - CASE-A02：V0/V1/V2 排产前净需求1400、冻结60、待安排1340、新增1340、未安排0、额外0；V1 F02补产410（旧口径470）。
  - CASE-A03：V0 400 按期400；V1 333/剩余167；V2 640，半成品08:00-11:12、D1 A384 11:12-16:00、D2 A16 16:00-16:12、B240 16:42-19:42，按期640、延期0。
  - CASE-A04：V0 新增380/未安排50，净需求310/100/50，全需求350/100/50；V1 新增180/未安排250，净需求110/100/250，全需求150/100/250；V2 新增430/未安排0，净需求360/100/0，全需求400/100/0；全需求等式与净需求=总需求−确认供给40均成立。
- 16 个计划页面（含场景调整工作区）HTTP 200；有效运行导出 200（`evidence/05_actual_db_page_smoke.txt`、`evidence/06_plan_run_snapshot.txt`）。


## 附：DEV-02 固化（F01/F02/F03）
- F01 子版本半成品消耗/剩余与调整结果同步重算并保留原历史Run；F02 A04 确认供给A40可用时间与同单冻结放行统一为12-10 10:00，A04 V0 修正为 MPS新增340/未安排90、全需求310/100/90、净需求270/100/90；F03 文档口径统一，主演示 1430=冻结80+新增1290+未安排60，旧结果标记历史。DEV-02 测试 56 项（54+2）全部通过。
