# DEV-01 迁移与发布指南（含 macOS 服务重启）

## 1. 发布前检查

```bash
cd "OnePlan-MilkGround-Poc"
.venv/bin/python manage.py check
.venv/bin/python manage.py showmigrations
git status --short          # 确认无数据库/备份/reference/导出文件被跟踪
```

确认项：
- 当前目录为 `OnePlan-MilkGround-Poc`，未在 business-system / ISCP 内执行命令。
- 不运行 `git push`，不配置远程仓库。
- 不打开 `reference/` 下未经授权的客户原始 Excel。

## 2. 数据库备份（SQLite backup API，禁止直接复制或清空正在写入的库）

```bash
mkdir -p backups
.venv/bin/python - <<'EOF'
import sqlite3, datetime
ts = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
dst_path = f'backups/poc_pre_dev01_{ts}.sqlite3'
src = sqlite3.connect('poc.sqlite3')
dst = sqlite3.connect(dst_path)
src.backup(dst)
dst.close(); src.close()
print('backup:', dst_path)
EOF
```

v0.1 基线备份（本轮已生成）：`backups/poc_v0.1_20261224_145210.sqlite3`（4 场景 / 4 Run）。

## 3. 迁移验证流程（强制：先在隔离副本验证）

```bash
# 3.1 隔离副本：在临时/本目录 tmp 下复制备份，不触碰正式库
cp backups/poc_v0.1_20261224_145210.sqlite3 tmp/verify_iso.sqlite3
POC_DB_PATH="$PWD/tmp/verify_iso.sqlite3" .venv/bin/python manage.py migrate --noinput
POC_DB_PATH="$PWD/tmp/verify_iso.sqlite3" .venv/bin/python manage.py seed_dev01

# 3.2 核对副本：场景与 Run 数量应保持 4/4
.venv/bin/python - <<'EOF'
import sqlite3
c = sqlite3.connect('file:tmp/verify_iso.sqlite3?mode=ro', uri=True)
print('scenarios', c.execute('select count(*) from poc_scenario').fetchone()[0])
print('runs', c.execute('select count(*) from poc_run').fetchone()[0])
print('integrity', c.execute('pragma integrity_check').fetchone()[0])
c.close()
EOF

# 3.3 空数据库初始化验证（可选）
POC_DB_PATH="$PWD/tmp/verify_empty.sqlite3" .venv/bin/python manage.py migrate --noinput
```

通过标准：迁移退出码 0；副本 4 场景/4 Run 保留；平台表 41 张；`integrity ok`。

## 4. 应用到实际数据库

```bash
.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py seed_dev01      # 幂等，可重复执行，不覆盖已有编辑
.venv/bin/python manage.py seed_demo       # 兼容 v0.1，已有场景不会被覆盖
```

核验：

```bash
.venv/bin/python - <<'EOF'
import sqlite3
c = sqlite3.connect('file:poc.sqlite3?mode=ro', uri=True)
print('scenarios', c.execute('select count(*) from poc_scenario').fetchone()[0])
print('runs', c.execute('select count(*) from poc_run').fetchone()[0])
print('versions', c.execute('select code,is_reference from platform_core_dataversion').fetchall())
print('rules', c.execute('select confirmation_status,count(*) from platform_core_businessrule group by confirmation_status').fetchall())
print('integrity', c.execute('pragma integrity_check').fetchone()[0])
c.close()
EOF
```

### OneDrive 目录注意事项
本轮实际迁移首次在 OneDrive 同步目录执行时出现一次瞬时 `sqlite3.OperationalError: disk I/O error`，Django 事务自动回滚（平台表 0 张、原 4 场景/4 Run 完好），立即重试成功。处理建议：
1. 迁移前暂停 OneDrive 对该目录的同步或确保同步完成；
2. 备份后执行迁移；
3. 若遇 disk I/O error：先用只读连接检查 `pragma integrity_check` 与 `platform_core_%` 表数量，确认未应用迁移后重试 `migrate --noinput`；若已部分应用，使用备份恢复后重新发布（见第 7 节）。

## 5. 自动化测试发布门禁

```bash
.venv/bin/python manage.py check
.venv/bin/python -u manage.py test --verbosity 2
```

通过标准：`Ran 22 tests ... OK`（原 v0.1 6 项 + DEV-01 16 项），无 RuntimeWarning。测试使用独立内存 SQLite 数据库与临时目录迁移副本，不破坏演示数据库。

> 注意：若将测试输出直接重定向到 OneDrive 目录内文件，曾观察到 Python 以 120 退出（文件/缓冲问题），建议先重定向到 `/tmp` 再复制，或直接在终端查看。

## 6. macOS 下服务重启说明

本平台不要求模型、不连接外部网络。启动/重启命令：

```bash
cd "OnePlan-MilkGround-Poc"

# 如果 18034 上已有本项目旧进程：仅停止本项目进程（不要停止其他项目服务）
# 查找：lsof -nP -iTCP:18034 -sTCP:LISTEN
# 停止：kill <本项目 PID>

.venv/bin/python manage.py runserver 127.0.0.1:18034 --noreload
```

- 若 18034 被其他项目占用：不要停止其他项目；改用 `127.0.0.1:8011`。
- 浏览器打开 `http://127.0.0.1:18034/`。停止服务按 `Ctrl+C`。
- Windows 使用 `start-poc.cmd`（已追加 `seed_dev01`，幂等）；若端口占用同样改用 8011。
- 只监听 `127.0.0.1`，禁止对局域网/公网开放。

## 7. 回滚方案

迁移只新增表与种子数据，不修改既有 `poc_scenario`/`poc_run` 结构。若需回退到 v0.1：

```bash
# 1. 删除当前损坏/异常数据库前，先确认备份文件存在（不要直接覆盖生产数据）
ls -l backups/poc_v0.1_20261224_145210.sqlite3
# 2. 使用备份恢复（仅在已确认需要回滚并停止服务后执行）
cp poc.sqlite3 "backups/poc_failed_$(date +%Y%m%d_%H%M%S).sqlite3" 2>/dev/null || true
cp backups/poc_v0.1_20261224_145210.sqlite3 poc.sqlite3
# 3. 代码回退到基线 tag（仅本地，不涉及远程）
git checkout v0.1
.venv/bin/python manage.py check
```

> 回滚替换数据库属于破坏性操作，必须在业务方明确确认后执行；本轮未执行任何回滚/清空操作。
