# OnePlan V1.0.5 Team

## 妙可蓝多 POC · 团队模拟演示

[PostgreSQL 17 备份与本地还原手册](postgres/README.md) · [团队模拟库备份](postgres/oneplan_milkdemo.dump) · [校验文件](postgres/oneplan_milkdemo.dump.sha256)

以下为原有 SQLite 启动方式。PostgreSQL 团队还原环境使用独立端口 18048。

执行 `bash start-poc.sh --profile milkdemo --port 18047`，Windows 使用 `.\start-poc.bat --profile milkdemo --port 18047`。打开[团队工作台](http://127.0.0.1:18047/)。

[46 步操作手册](milk_demo/README.md) · [演示与验收 Excel](milk_demo/OnePlan演示与验收.xlsx) · [流程讲解](docs/milkground-workflow.md) · [启动和口径](docs/milkground.md)

仅包含虚构数据。下文为原有团队合成环境。

[DEV-06 验收与候选版说明](docs/dev06/acceptance.md) · [DEV-05 演示路线和验收记录](docs/dev05/acceptance.md) · 正式标签 `v1.0.5-team`。

[团队协同、数据提案与 PR](docs/team-sync.md) · [V1.0.2 历史说明](docs/release/07_RELEASE_NOTES_V1.0.2.md)

本机运行的合成演示数据，覆盖 S&OP、MPS、工厂日计划和低温调拨。代码、迁移和生成逻辑随仓库分发。标准 SQLite 演示数据库快照位于 `demo_database/`，新成员首次启动时自动复制为本地运行库，无需手工录入业务数据，也无需首次重新生成全部计算结果。仅供演示，未连接客户系统，不执行真实发运、锁库或下单。

共享数据版本 **1.1.1** 位于 `demo_data/`，随 Git 分发 36 类合成输入及校验摘要；对应标准快照见 `demo_database/manifest.json`。个人方案保存在本机 SQLite，默认不参与共享。

## V1.0.5 Team 发布说明

- 需求差异可下钻到变化行。S&OP、MPS 与日计划校验上下游版本，区分按期、延期和最终未满足。修复历史批次切换及并发重算问题。
- 低温调拨补齐接驳时窗校验。B-T 三个合成场景演示正常接驳、错过二程及备用车恢复。12 个共享场景共 1979 条输入。
- 既有成员先停止自己的服务并备份，再更新代码、预览和同步。迁移 0008 保留原批次创建时间。使用独立接驳车次的个人方案如提示过期，请重新计算。遇到冲突先保留本地数据并联系维护者。
- 验收 127 项，126 通过，缺少 v0.1 备份的升级用例跳过。Windows 未实机验证，A-03 延期统计截止日仍待确认。详见上方 DEV-06 历史验收记录。

## 首次 Clone 与启动

```sh
git clone https://github.com/wangxy195/OnePlan-MilkGround-Poc.git
cd OnePlan-MilkGround-Poc
```

从获授权的私有仓库克隆后，进入有 `manage.py` 的仓库根目录。安装带 venv、pip、SQLite 的 Python，推荐 3.12，启动器允许 3.12–3.14。无需手工建库、导入 Excel 或复制 .env。路径有空格时记得加引号。

|场景|macOS 终端|Windows PowerShell|
|---|---|---|
|首次或日常启动| `bash start-poc.sh` | `.\start-poc.bat` |
|仅迁移、生成或验证已有数据| `bash start-poc.sh --init-only` | `.\start-poc.bat --init-only` |
|只检查迁移和已有预设| `bash start-poc.sh --check` | `.\start-poc.bat --check` |
|启动其他端口| `bash start-poc.sh --port 18035` | `.\start-poc.bat --port 18035` |
|数据库路径及数据版本| `bash start-poc.sh --status` | `.\start-poc.bat --status` |
|只读查看差异| `bash start-poc.sh --preview` | `.\start-poc.bat --preview` |
|接收无冲突更新| `bash start-poc.sh --sync` | `.\start-poc.bat --sync` |
|本地备份| `bash start-poc.sh --backup` | `.\start-poc.bat --backup` |
|安全重建到新目录| `bash start-poc.sh --profile demo2` | `.\start-poc.bat --profile demo2` |
|查看标准数据库版本| `bash start-poc.sh --db-version` | `.\start-poc.bat --db-version` |
|检查标准数据库完整性| `bash start-poc.sh --db-verify` | `.\start-poc.bat --db-verify` |
|从标准快照创建独立环境| `bash start-poc.sh --profile fresh01 --db-clone` | `.\start-poc.bat --profile fresh01 --db-clone` |
|备份并确认后恢复标准演示数据库| `bash start-poc.sh --db-restore --confirm-restore` | `.\start-poc.bat --db-restore --confirm-restore` |
|由获准共享的本地数据生成新快照| `bash start-poc.sh --db-build --confirm-synthetic` | `.\start-poc.bat --db-build --confirm-synthetic` |

等待控制台打印访问地址，再打开 [计划工作台](http://127.0.0.1:18034/)。Ctrl+C 停止。默认只绑定 127.0.0.1。占用时换端口，不强杀进程。新端口仍使用同一库，独立数据要换 profile。不要同时初始化同一环境。Windows 也可用 cmd 运行 start-poc.bat。若 Git 未保留执行位，直接使用表中 bash 命令。

启动器创建或复用本目录 .venv，缺依赖时用 pip 安装 requirements.txt 指定版本，可能需要访问包源。离线安装需自行准备可信、匹配的全套 wheel。macOS 使用 `POC_WHEELS="/path/to/wheels" bash start-poc.sh`，PowerShell 先执行 `$env:POC_WHEELS="D:\wheels"`。设置后只从该目录安装。Python 选择错误可用 POC_PYTHON 指定可执行文件路径。参考 .env.example，变量通过终端设置，启动器不会执行 .env。旧虚拟环境不兼容时先关闭服务，移走旧 .venv 再启动，勿删除任何旧库。

## 本地数据与更新

**新成员首次启动**时，启动器先检查 `demo_database/` 中标准快照的清单、SHA256、完整性和迁移兼容性；校验通过后把标准快照复制为本机 `.oneplan/<profile>/demo.sqlite3`，执行迁移和共享基线检查，再启动 OnePlan。打开页面即可直接查看需求版本、保供分析、MPS、日计划和低温运输计划的完整业务及计算结果。若标准快照缺失、损坏或与当前代码/共享数据不一致，启动器会提示并回退为按 `demo_data` 本地生成，不中断使用。

**已有成员 Pull 新版**时，Pull 只更新 Git 文件。接收新版前退出自己的服务并备份。工作区干净后切回 main，执行 `git pull --ff-only origin main`。随后按表中对应平台依次运行 `--status`、`--db-version`、`--preview`、`--sync`、`--check`。启动器保留成员已有的本地运行数据库，不自动覆盖个人模拟方案或整个数据库，只通过现有共享数据同步机制更新业务输入并按需重算。遇到冲突先按 [冲突处理说明](docs/team-sync.md#更新) 核对，避免盲目接收。更新完成再正常启动。

- 默认数据库为项目内 `.oneplan/team/demo.sqlite3`。环境名以小写字母开头，只允许小写字母、数字、下划线和短横线，最长 40 字符。更换环境时每次都带同一 --profile，或设置 POC_PROFILE。启动器拒绝继承外部 POC_DB_PATH。运行时密钥随机生成，重启后重新打开页面选择版本，业务副本保存在 SQLite 中。
- 启动器执行 migrate 和 team_data。首次优先使用标准快照；快照不可用时按 demo_data 的业务键重建合成输入和真实计算。更新前请阅读 [团队协同指南](docs/team-sync.md)，执行 --preview、--sync。--check 不迁移也不生成，首次仍可能准备 Python 依赖。
- V1.0.2 Team 受管库支持原地升级到迁移 0008，已有同值输入和有效计算批次可以复用。更早的非受管旧库请单独保存，使用全新 profile。本版不会读取根目录 poc.sqlite3。不要将旧数据库改名塞入新环境。
- Pull 前停止自己的服务，对使用的每个环境执行 --backup，将生成的带时间戳备份另存到受控位置。备份采用 SQLite 在线备份接口并检查完整性。首次升级旧版尚无本启动器时，先用旧版的备份流程。确认本地修改已妥善保留后再拉取团队批准的版本。对已由本工具管理的环境依次运行 --preview、--sync、--check，再启动。迁移失败时保留原库和错误信息。
- 生成逻辑变化时使用全新且未用过的 --profile 名称对照，旧环境继续保留。若需恢复，优先使用 `--db-restore`：它会先备份当前库，明确列出将被移除的个人模拟方案、手工调整、导入任务和登录会话，取得确认后才恢复标准快照；非交互环境必须加 `--confirm-restore`。不要手工覆盖原文件。也可停服后将整个环境目录另存，再把备份和原 demo.version 标识复制到空的新环境目录，备份副本改名 demo.sqlite3，用与备份匹配的代码运行 --check。
- 启动后先看 [A 需求版本](http://127.0.0.1:18034/data/demand-versions/?version=3) 和 [B 战区保供](http://127.0.0.1:18034/insights/cold-matrix/?version=4)。预设编号以新空库为例。详见 [初始化说明](docs/demo-rich.md) 与 [25 分钟验收指南](docs/demo-acceptance.md)。换端口时按终端地址替换链接端口。

## 标准 SQLite 演示数据库

`demo_database/` 随 Git 分发经审核的合成演示数据库快照，作为团队正式发布数据基线，不是成员日常直接读写的活动数据库。文件包括：

- `demo_database/oneplan_demo.sqlite3`：标准 SQLite 快照，包含 12 个共享场景的输入与有效计算结果，不含登录会话、个人模拟方案、个人调整和临时记录。
- `demo_database/manifest.json`：产品版本、共享数据版本、快照版本、结构及迁移兼容状态、生成时间、SHA256、文件大小、主要业务表记录量、共享场景结果摘要、`demo_data` 校验值和共享范围。
- `demo_database/README.md`：快照内容、排除项与操作命令。

只有这一个标准数据库文件允许进入 Git；其他 SQLite 运行库、备份、WAL、SHM 和 journal 文件继续被忽略，禁止使用 `git add -f` 纳入本地运行库。

```sh
bash start-poc.sh --db-version                  # 查看标准快照版本、记录量与本地基线
bash start-poc.sh --db-verify                   # 校验清单、SHA256、integrity_check、foreign_key_check、迁移兼容和安全范围
bash start-poc.sh --profile fresh01 --db-clone  # 从标准快照创建一套新的独立运行环境
bash start-poc.sh --profile fresh01 --port 18038
bash start-poc.sh --backup                      # 备份当前本地数据库
bash start-poc.sh --db-restore                  # 备份、列出影响并交互确认后恢复标准演示数据库
bash start-poc.sh --db-restore --confirm-restore # 非交互环境明确确认恢复
bash start-poc.sh --db-build --confirm-synthetic # 由获准共享的本地数据生成新的标准快照
```

快照由 `--db-build` 从受管本地库通过 SQLite Backup API 取得一致性副本，在副本上剔除个人/临时记录和非共享场景，再用 `VACUUM INTO` 重建干净文件，最后生成 `manifest.json` 和 `README.md` 并校验。源运行库保持不变。`--db-restore` 会先备份并明确提示将影响哪些本地数据，未确认不会覆盖。

团队后续发布新版数据库：

1. 成员在本地正常维护业务数据或模拟场景，通过现有机制导出共享合成输入到 `demo_data/`，提交业务数据变更并经 PR 审查合并。
2. 由指定的数据快照维护者在最新 main 上同步共享输入后执行 `--db-build --confirm-synthetic`，生成新的快照版本。
3. 执行 `--db-verify` 和回归测试，确认快照版本、共享数据版本、`demo_data` 校验值和计算结果一致后，提交 `demo_database/` 三个文件。
4. 禁止通过 Git 自动合并两个成员的 SQLite 二进制文件。发现快照并行修改时，应基于已合并的共享输入和业务服务重新生成标准快照，不能选择其中一个数据库覆盖另一个。

## 本地验证与发布范围

用 `bash start-poc.sh --test` 或 `.\start-poc.bat --test` 在内存库跑测试。测试前会在 docs/dev04/templates 生成标准合成工作簿，请勿在该位置保存个人文件。缺 v0.1 备份时旧库升级用例会跳过。Windows 脚本需在 Windows 上实机复核。

共享包仅分发经审核的源文件和 `demo_database/` 标准快照。不要上传 .oneplan、.venv、.env、本地运行数据库、日志、密钥、备份、运行时生成的 Excel 或测试下载物。禁止公网部署、本地跨机共享数据目录或当作生产服务。
