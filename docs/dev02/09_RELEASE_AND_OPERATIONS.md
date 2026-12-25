# DEV-02 发布、迁移与运维说明

## 1. 本地运行

```bash
cd OnePlan-MilkGround-Poc
.venv/bin/python manage.py check
.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py seed_dev01      # 已有数据时幂等保留
.venv/bin/python manage.py seed_dev02      # 创建 DEV-02 合成演示场景与 DEV02-1.0 规则（幂等）
.venv/bin/python manage.py seed_demo       # 旧 v0.1 演示场景（幂等）
.venv/bin/python manage.py runserver 127.0.0.1:18034 --noreload
```

访问 `http://127.0.0.1:18034/`，左侧 03 S&OP / 04 MPS / 05 工厂日计划 即为 DEV-02 功能。

## 2. 演示操作顺序（合成场景）

1. **03 S&OP → 需求差异**：默认对比 DV-2026-12-V1（已发布）与 DV-2026-12-V2（草稿），查看 4 行变化。
2. **03 S&OP → 供需平衡**：点击“生成 / 重算 S&OP”，查看缺口 1430；可导出 S&OP xlsx。
3. **03 S&OP → 保供分析**：查看缺口分级与基于 MPS 的建议。
4. **04 MPS → 主生产计划**：点击“生成 / 重算 MPS”，查看 5 行计划结果与 130 剩余缺口。
5. **04 MPS → 工厂分配 / 产能负荷 / 物料齐套**：查看分配、班次负荷（L01 12-09 99.9%）与包材结余。
6. **05 日计划 → 日计划建议**：点击“生成 / 重算日计划”，查看冻结锁定行与建议行。
7. **05 日计划 → 计划调整**：对非冻结行调整数量（原因必填），查看调整记录；确认后不可再调整。
8. 任一页面修改结构化数据（或规则参数）后返回列表：旧运行标记“已过期”，不可确认/调整/导出，重新生成后产生新运行。

## 3. 迁移与备份

- DEV-02 迁移：`platform_core/migrations/0002_dev02_plan_run_adjustment.py`，仅新增表/字段/约束，不改写既有数据。
- 本次迁移前已用 SQLite backup API 备份：`backups/poc_pre_dev02_20261224.sqlite3`（在 `.gitignore` 内，不入 Git）。
- 迁移前已在隔离副本验证（`docs/dev02/evidence/04_migration_isolated_copy.txt`）。
- 后续迁移建议沿用同样流程：先备份 → 在副本执行 `migrate` 并核对场景/Run 数量 → 再迁移实际库。

## 4. 回滚方案

- 代码回滚：恢复上一提交（如需要）。
- 数据库回滚：停止服务后，用 `backups/poc_pre_dev02_20261224.sqlite3` 覆盖 `poc.sqlite3`（会丢失备份之后的 DEV-02 演示运行与调整记录，属于恢复性操作，需先确认）。
- 兼容性：新增字段均可空或带默认值，旧 v0.1 页面与 DEV-01 页面不依赖新表。

## 5. 常见问题

| 现象 | 处理 |
|---|---|
| 页面提示“无可用场景数据版本” | 未执行 `seed_dev02` 或未导入场景数据；参考版本 REF-BASE 不可用于计算 |
| 生成失败提示缺少规则 | 业务规则表中缺少 DEV02-1.0 对应规则；执行 `seed_dev02` 或检查规则是否被删除/停用/改为待确认 |
| 生成失败提示上游 MPS 已过期 | 结构化数据或规则已变化；先重新生成 S&OP/MPS，再生成日计划 |
| 调整失败提示超过班次产能上限 | 目标数量使同班次负荷（含冻结/换线）超过产能；降低数量或调整其他行 |
| 导出返回 409 | 运行已过期；重新生成计划后再导出 |
| 数据版本下拉没有参考版本 | 设计如此：参考版本仅供数据查看，不参与计算 |


## 6. GAP 补齐迁移与新页面运维

- 新增迁移：`platform_core/migrations/0003_dev02_gap_closure.py`（纯增量）；本轮迁移前备份：`backups/poc_pre_dev02_gap_20261224.sqlite3`。
- `seed_dev02` 现在同时幂等创建主演示场景与 CASE-A01~A04 的 V0/V1/V2 演示场景（含主数据 SKU-CASE-A/B、SKU-SPLIT-A/B、SF-SPLIT 与分装关系），并补齐既有主演示物料工厂/批次字段。
- 演示入口：07 场景模拟 → “V0/V1/V2方案对比”，选择 CASE-A01~A04，点击重算（V2 按自身输入重新计算），可分别导出 S&OP/MPS/日计划 Excel。
- 旧计划运行（输入/主数据/规则变更前生成）会自动标记过期并保留历史；需要当前结果时在对应页面重新生成。
- 回滚：代码回退后使用 `backups/poc_pre_dev02_gap_20261224.sqlite3` 恢复数据库（会丢失备份后的演示运行，需确认后执行）。


## 7. FINAL 收口迁移与运维

- 新增迁移：`platform_core/migrations/0004_final_business_fixes.py`（纯增量）；本轮迁移前备份：`backups/poc_pre_dev02_final_20261224.sqlite3`。
- `seed_dev02` 幂等补充 R-S-005 规则与 A04 去重键字段；实际库重建后主演示与 CASE-A01~A04 的 V0/V1/V2 最新运行全部有效，历史运行保留为过期。
- 新增页面：07 场景模拟 → 场景调整工作区（`/plan/workspace/`）。V0 基准只读；V1/V2/主演示可在线调整 6 类参数，保存后旧计算自动过期，可点击重算并跳转 V0/V1/V2 对比页。
- 人工调整不再覆盖原日计划运行，而是生成子版本 Run（父运行链接）；确认/导出/对比默认取最新版本，历史版本可查看但被替代后不可确认。
