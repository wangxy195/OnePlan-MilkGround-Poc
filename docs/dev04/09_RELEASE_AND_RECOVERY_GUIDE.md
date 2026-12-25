# 发布与恢复说明

- 本地提交：DEV-02 `dev-02` Tag；DEV-03 收口 `dev-03` Tag；DEV-04 未打最终 Release Tag（等待集中审查）。无 Git Push、无远程仓库。
- 模板生成：`.venv/bin/python manage.py dev04_templates`（输出至 docs/dev04/templates，xlsx 默认在 .gitignore 中不提交，可随时再生成）。
- 回滚：代码回退至 `dev-03` 或 `dev-02` Tag；数据库备份 `backups/poc_pre_dev03_20261224.sqlite3`、`backups/poc_pre_dev02_final_20261224.sqlite3`（均不入 Git）。本轮未改数据库结构，无需新迁移。
- 服务：如需本地运行，使用项目 `.venv/bin/python manage.py runserver 127.0.0.1:18034 --noreload`。
