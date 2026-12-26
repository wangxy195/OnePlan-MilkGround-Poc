# OnePlan 标准 SQLite 演示数据库

本目录随 Git 分发经审核的合成演示数据库快照，作为团队正式发布数据基线，不是成员日常直接读写的活动数据库。

| 项目 | 值 |
|---|---|
| 产品版本 | OnePlan V1.0.5 Team RC2 |
| 共享数据版本 | 1.1.1 |
| 数据库快照版本 | 1.1.1-snap.20261226T135023Z |
| 结构版本 | team-1/platform_core-0008 |
| 生成时间（UTC） | 2026-12-26T13:50:23Z |
| 文件大小 | 5713920 字节 |
| SHA256 | `c9c73464dc708a69f6b1717fc8f36374781b652c8349681dcb88362a654ad561` |
| 数据性质 | 合成演示数据 |
| 共享场景 | DEMO-RICH-A-V0、DEMO-RICH-A-V1、DEMO-RICH-A-V2、DEMO-RICH-B-Q-V0、DEMO-RICH-B-Q-V1、DEMO-RICH-B-Q-V2、DEMO-RICH-B-T-V0、DEMO-RICH-B-T-V1、DEMO-RICH-B-T-V2、DEMO-RICH-B-V0、DEMO-RICH-B-V1、DEMO-RICH-B-V2 |

## 包含内容

- 与 `demo_data/` 同一业务输入基线的共享合成主数据、业务输入与真实计算结果。
- 有效计算批次：S&OP、MPS、工厂日计划、低温战区保供与调拨结果。
- 经批准共享的 12 个预设场景及对应结果摘要。
- 共享基线同步记录，新成员可直接通过 `--db-verify` 与 `--check` 核验。

主要业务表记录量：

- `platform_core_dataversion`：12 条
- `platform_core_demandversion`：17 条
- `platform_core_demandline`：678 条
- `platform_core_planrun`：9 条
- `platform_core_planresult`：149 条
- `platform_core_transferrun`：9 条
- `platform_core_transfersuggestion`：109 条
- `platform_core_warehousebatchinventory`：156 条
- `platform_core_transporttrip`：78 条

完整记录量、场景结果摘要和校验值见 `manifest.json`。

## 明确排除

- 客户真实业务数据、原始资料和来源不明的导入数据。
- API Key、Token、密码等凭据。
- 登录会话、访问令牌和个人账号信息（`django_session` 为空）。
- 个人模拟方案、个人手工调整、导入任务与临时记录。
- 内部访问地址、个人路径、敏感日志和临时记录。

快照通过 SQLite Backup API 从受管运行库取得一致性副本，在副本上剔除个人记录后使用 `VACUUM INTO` 重新构建，避免已删除内容残留在空闲页中。共享范围：仅包含经审核的合成演示业务输入及对应真实计算结果；不包含客户真实资料、凭据、登录会话、个人模拟方案、个人调整和临时记录。

## 操作命令

以下命令在仓库根目录执行。Windows 将 `bash start-poc.sh` 换成 `.\start-poc.bat`。

```sh
bash start-poc.sh --db-version                 # 查看标准数据库版本与记录量
bash start-poc.sh --db-verify                  # 检查完整性、迁移兼容与安全范围
bash start-poc.sh --profile fresh01 --db-clone # 从标准快照创建独立运行环境
bash start-poc.sh --profile fresh01 --port 18038
bash start-poc.sh --backup                     # 备份当前本地数据库
bash start-poc.sh --db-restore --confirm-restore  # 备份并确认后恢复标准演示数据库
bash start-poc.sh --db-build --confirm-synthetic  # 由获准共享的本地数据生成新快照
```

## 更新规范

1. 成员在本地正常维护业务数据和模拟场景。
2. 通过现有导出机制把获准共享的合成输入提交到 `demo_data/`，经 PR 审查合并。
3. 由指定的数据快照维护者在最新 main 上同步共享输入后执行 `--db-build --confirm-synthetic` 生成新版快照。
4. 校验 `--db-verify`，确认快照版本、共享数据版本和计算结果一致后提交。
5. 禁止通过 Git 自动合并两个成员的 SQLite 二进制文件；发现并行修改时基于已合并的共享输入重新生成快照。

本文件与 `oneplan_demo.sqlite3`、`manifest.json` 由 `--db-build` 生成。不要手工编辑二进制数据库。
