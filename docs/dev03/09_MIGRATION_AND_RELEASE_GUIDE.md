# DEV-03 迁移与发布说明

## 迁移
1. 备份：SQLite backup API → `backups/poc_pre_dev03_20261224.sqlite3`（已执行）。
2. 隔离副本执行 `POC_DB_PATH=<copy> .venv/bin/python manage.py migrate --noinput` 与 `seed_dev03` 验证。
3. 实际库：`.venv/bin/python manage.py migrate --noinput`；`.venv/bin/python manage.py seed_dev03`（幂等）。
4. 迁移 `0005_dev03_cold_transfer.py` 纯增量：新增 4 表 + 扩展 9 个物流模型字段/唯一约束；不修改 DEV-02 已计算结果。

## 启动与演示
```bash
.venv/bin/python manage.py seed_dev01
.venv/bin/python manage.py seed_demo
.venv/bin/python manage.py seed_dev02
.venv/bin/python manage.py seed_dev03
.venv/bin/python manage.py runserver 127.0.0.1:18034 --noreload
```
导航 06 低温调拨：战区保供与缺口 → 批次库存可用性 → 双来源分货 → 多战区共享 → 路线车次装载 → 拼车/直发/中转对比 → 动态改派及异常 → 场景调整工作区 → V0/V1/V2 对比 → 调拨结果与导出。默认选择 CASE-B01 V0；工作区默认 V1。

## 回滚
停止服务后以 `backups/poc_pre_dev03_20261224.sqlite3` 恢复（会丢失备份后新增 DEV-03 运行，需确认后执行）；代码回退至 `dev-02` Tag。

## 边界
DEV-03 不输出成本/节省；不真实锁库/下单/发运；不将 DEV-02 未放行建议产量自动转为 DEV-03 已放行现货。
