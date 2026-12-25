# DEV-04 端到端测试报告（最新一轮）

- `manage.py check` 通过；`manage.py test --verbosity 1` → **Ran 70 tests OK**。
- T01 新增证据：`IndependentTransitTests.test_t01_b05_two_independent_trips_second_leg_bottleneck_and_recovery`（两段独立容量分别扣减、第二段瓶颈、V1停用、V2新增配对恢复、人工调整超第二段容量拒绝、合法下调两段同步扣减、SEGMENTS两段数量合计为需求满足2倍但只计一次）。
- 既有 T02~T05：CASE-B02 V2R、T03去重、T05按期优先测试均在70项内通过。
- 未完成项（无测试）：扩展Excel导入闭环、UI深化、MASTER-A/B、浏览器E2E。
- 说明：本轮未修改实际演示库；未执行迁移0006（需先备份再迁移）。
