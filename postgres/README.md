# OnePlan 本机 PostgreSQL 备份与还原

本目录的 `oneplan_milkdemo.dump` 是团队虚构数据。它从仓库已有的合成 SQLite 快照和 `milk_demo/00原始数据` 在隔离实例生成，不含个人会话或真实工作区。客户业务备份和同名的 `.sha256` 只放在被 Git 忽略的 `postgres/local/`。备份包含工作簿原件、单据及审批数据，文件未加密，请限制访问。

| 用途 | 数据库 | 启动环境 | 页面端口 |
|---|---|---|---|
| 已有业务库，保留不动 | oneplan_milkground | milkground | 18046 |
| 从公开样例还原 | oneplan_milkdemo | milkdemo_pg | 18048 |
| 从本地授权备份还原 | oneplan_milkground_restore | milkrestore | 18049 |

## 1. 准备环境

以下命令在项目根目录执行。使用 Python 3.12、PostgreSQL 17 和同版本的 pg_restore。先启动本机 PostgreSQL，确认接受 127.0.0.1 连接。DBeaver 用于查看库。脚本会创建数据库和专用登录角色，请使用本机有相应权限的管理员。首次运行时若无 .venv，先用 `python3.12 -m venv .venv` 创建，Windows 使用 `py -3.12 -m venv .venv`。

macOS 终端

```bash
pg_restore --version
.venv/bin/python -m pip install -r postgres/requirements.txt
```

Windows PowerShell

```powershell
pg_restore --version
.\.venv\Scripts\python.exe -m pip install -r postgres/requirements.txt
```

找不到 pg_restore 时把 PostgreSQL 的 bin 目录加入 PATH。只从可信渠道取得备份，保留同目录下同名的 `.dump.sha256`。脚本先核验 SHA-256，校验通过才能建库。校验和用于检查文件完整性，不能证明来源可信。

## 2. 选择一种还原方式

### A. 团队演示

在 macOS 上默认用当前用户名和 /tmp 下的本地套接字连接 5432。管理员使用密码时，在还原命令末尾加 `--host 127.0.0.1 --admin postgres --ask-password`，用户名按本机情况替换。可用 `--port` 指定其他 PostgreSQL 端口。

```bash
.venv/bin/python postgres/restore.py
bash start-poc.sh --profile milkdemo_pg --status
bash start-poc.sh --profile milkdemo_pg --port 18048
```

Windows PowerShell

```powershell
.\.venv\Scripts\python.exe postgres/restore.py --admin postgres --ask-password
.\start-poc.bat --profile milkdemo_pg --status
.\start-poc.bat --profile milkdemo_pg --port 18048
```

打开[团队还原工作台](http://127.0.0.1:18048/)。首次应有 59 行业务源数据、39 项规则、工作区修订 0、发布 0 份。打开[改派案例](http://127.0.0.1:18048/?case=backup)，可调拨 1,000 箱，剩余 4,400 箱。使用[演示步骤](../milk_demo/README.md)时将页面端口换为 18048。

### B. 本地业务备份

从授权备份位置取得一对文件，放入 postgres/local。将命令中示例文件名换成实际文件名。此命令保留现有 18046 服务和数据库。真实备份目录旁的本地说明含本次可直接执行的命令。

```bash
.venv/bin/python postgres/restore.py --business postgres/local/oneplan_milkground_YYYYMMDD_HHMMSS.dump
bash start-poc.sh --profile milkrestore --status
bash start-poc.sh --profile milkrestore --port 18049
```

Windows 使用相同参数，启动命令的程序名按 A 节替换，并提供管理员连接参数。打开[业务还原工作台](http://127.0.0.1:18049/)，检查数据与接口、规则、归档下载和方案计算。还原库独立运行，两个环境后续修改不会互相同步。后续启动只需最后一条命令。

## 3. 在 DBeaver 中核对

新建 PostgreSQL 连接。主机填写 127.0.0.1，端口默认为 5432。数据库、用户名、密码按 `.oneplan/<启动环境>/pg.local.json` 中 NAME、USER 和 PASSWORD 填写。不要分享该配置。脚本生成随机应用密码，不保留管理员密码。

在 Schemas 下打开 public 查看原平台表，打开 milk 查看 10 张业务源表、仓库映射、规则字典、工作区和源文件归档。工作区中的 JSONB 保存模拟、发布和审批状态。Excel 未参与计算的其他页签保留在原件中。以下 SQL 只读。

```sql
SELECT current_database(), current_user;
SELECT rev FROM milk.workspace;
SELECT count(*) FROM milk.v_rules;
SELECT code, released_at FROM milk.v_releases;
SELECT filename, octet_length(content) FROM milk.original_files;
SELECT * FROM milk.v_plans;
```

## 4. 备份和故障处理

本机 macOS 创建新的业务备份，命令使用当前系统用户的本地数据库权限。停止录入后执行，以便与之后的验收值一致。

```bash
umask 077
mkdir -p postgres/local
p="postgres/local/oneplan_milkground_$(date +%Y%m%d_%H%M%S).dump"
pg_dump -h /tmp -p 5432 -d oneplan_milkground -Fc --no-owner --no-acl -f "$p" &&
pg_restore --list "$p" >/dev/null &&
shasum -a 256 "$p" > "$p.sha256"
```

- 自定义格式备份包含该数据库的表、数据、视图和序列。集群角色、密码和 DBeaver 配置不在文件内。另在授权的独立存储上保管备份副本。
- 还原工具不使用清库选项。遇到同名库、角色或配置时停止。已有成功的环境直接执行启动命令。还原失败时先检查 PostgreSQL 服务、工具版本和权限。单事务失败会回滚本次导入，已创建的空库、角色和本地配置可能保留。核对归属后由管理员处理，勿删除已有运行库。
- 连接失败时核对服务端口、认证模式和管理员用户名。出现校验失败时重新取得配套文件。未启用的还原环境不会自动回退到 SQLite。
- 若要结束演练，用 Ctrl+C 停止还原服务。原业务环境仍使用 `bash start-poc.sh --profile milkground --port 18046`。不要把业务备份、原表或配置复制到公开团队文件名下。
