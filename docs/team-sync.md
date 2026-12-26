# OnePlan V1.0.5 Team RC2 代码和数据协同

代码基线为团队 main 的 v1.0.4-team。候选包 1.1.1 含 1979 条合成输入，新增 B-T 三个接驳方案，使用 platform_core 0008。标准 SQLite 快照随 `demo_database/` 分发，与 `demo_data/` 保持同一业务输入基线。两个版本独立维护。维护者用独立分支和 PR 审查变更，合入 main 前检查新增文件、删除、来源和计算差异。不要把个人工程的历史合入团队库。

## 首次打开

在有权限的本地目录执行以下命令。安装 Python 3.12。Windows PowerShell 将每行的 `bash start-poc.sh` 换成 `.\start-poc.bat`。Windows 仅做静态检查。

```sh
git clone https://github.com/wangxy195/OnePlan-MilkGround-Poc.git
cd OnePlan-MilkGround-Poc
bash start-poc.sh --db-verify
bash start-poc.sh --status
bash start-poc.sh --port 18036
```

启动器准备虚拟环境。首次启动先校验 `demo_database/` 标准快照，再把快照复制为 `.oneplan/<profile>/demo.sqlite3`，执行迁移和共享基线检查后直接展示完整业务与计算结果；快照不可用时才按键从 `demo_data/` 重建并调用 S&OP、MPS、日计划和低温调拨服务。打开 http://127.0.0.1:18036/ 。每个环境使用独立的 `.oneplan/<profile>/demo.sqlite3`，默认 profile 为 team。--status 输出绝对路径、共享版本和本地处理记录。若上次中断或存在冲突，以 --preview 和 --check 为准。已有本地修改需要更新时，启动器会提示手工同步。不要并发操作同一环境。

## 更新

退出自己要更新的服务。先确认 Git 没有未保存的改动。分支有分歧时停止并通过团队评审处理。每个命令用同一个 --profile。

```sh
git status --short --branch
bash start-poc.sh --backup
git switch main
git pull --ff-only origin main
git diff ORIG_HEAD HEAD -- demo_data
bash start-poc.sh --status
bash start-poc.sh --db-version
bash start-poc.sh --preview
bash start-poc.sh --sync
bash start-poc.sh --check
bash start-poc.sh --port 18036
```

已有成员 Pull 时保留本地运行数据库，不自动覆盖个人模拟方案或整个数据库；共享输入通过 --preview、--sync 更新，必要时重算。--preview 在已有合成库上只读列出业务键、依赖及 add、update、delete、conflict 和 local。--sync 表示确认正常更新，对已有输入变更先做 SQLite 在线备份和完整性检查。v1.0.2-team 的受管演示库首次升级会备份并迁移到 0008，相同输入直接接管，本地异值按冲突处理。更早的非受管数据库单独保存，用全新 profile 启动，禁止替换 demo.sqlite3。

按上次接收的每条摘要、本地行和新包三方比较。冲突未解决时无冲突变更可先落库，命令返回非零。保留本地差异的场景不确认共享摘要。--check 严格比较输入与有效结果，存在本地差异会报错。以下处理针对本次预览的整组冲突，先确认所有键。需要混合处理时先在副本核对并人工协调。

```sh
bash start-poc.sh --sync --resolve local
# 或明确接收共享冲突值
bash start-poc.sh --sync --resolve shared --confirm-overwrite
# 仅在确认删除清单后使用。若删除本身冲突，另加上述接收参数
bash start-poc.sh --sync --confirm-delete
```

本地新增的非共享行不删除。主数据和场景不允许自动删除，受引用明细禁止级联删除。外键不闭合、单位不合规、模型校验或重算失败会回滚本次输入、结果及同步记录。结构迁移与同步分开执行。共享主数据变化可能使个人方案的旧结果过期，副本输入仍保留，重算前请在页面复核。

## Windows PowerShell 快速操作

首次 Clone 后在项目根目录运行 `.\start-poc.bat --port 18036`。已有成员停止本人的服务后逐条执行以下命令，出现错误或冲突即暂停。Git 命令和下文 PR 步骤与 macOS 相同。

```powershell
git status --short --branch
.\start-poc.bat --backup
git switch main
git pull --ff-only origin main
.\start-poc.bat --status
.\start-poc.bat --preview
.\start-poc.bat --sync
.\start-poc.bat --check
.\start-poc.bat --port 18036
```

## 标准 SQLite 演示数据库

`demo_database/` 中的 `oneplan_demo.sqlite3`、`manifest.json`、`README.md` 是正式发布数据基线，不是成员日常直接读写的活动数据库。只有该快照文件允许进入 Git；其他 SQLite 运行库、备份、WAL、SHM 和 journal 文件继续被忽略，禁止 `git add -f`。

```sh
bash start-poc.sh --db-version                  # 查看快照版本、记录量与本地基线
bash start-poc.sh --db-verify                   # 完整性、迁移兼容、安全范围与 demo_data 基线
bash start-poc.sh --profile fresh01 --db-clone  # 从标准快照创建独立运行环境
bash start-poc.sh --backup                      # 备份当前本地数据库
bash start-poc.sh --db-restore                  # 备份、提示影响并确认后恢复标准快照
bash start-poc.sh --db-restore --confirm-restore # 非交互环境明确确认
bash start-poc.sh --db-build --confirm-synthetic # 由获准共享的本地数据生成新快照
```

恢复标准快照会覆盖本地个人模拟方案、手工调整、未同步输入和登录会话，必须先备份并取得确认，不得静默覆盖。生成新快照只允许从受管本地合成库执行，且要求本地共享输入与 `demo_data/` 一致；个人/临时记录和非共享场景会被排除并在输出中列出。

**快照发布流程**：成员通过现有机制导出共享合成输入到 `demo_data/`，提交业务数据变更并经 PR 审查合并；由指定的数据快照维护者在最新 main 上同步共享输入后执行 `--db-build --confirm-synthetic`；校验 `--db-verify` 与回归测试后提交 `demo_database/` 三个文件。禁止通过 Git 自动合并两个成员的 SQLite 二进制文件；发现快照并行修改时，应基于已合并的共享输入和业务服务重新生成标准快照，不能选择其中一个数据库覆盖另一个。

## 提议共享

先从当前 main 拉出工作分支，使用已确认的纯合成环境。审核场景内所有行及自由文本后才加 --approve-synthetic。禁止从客户库、未知导入或未授权的个人方案导出。以下是独立示例，数据版本要大于仓库版本，已有同名草案时停止。使用前把 DRILL 编号换成实际直接复制自预设的方案。

```sh
bash start-poc.sh --export --scene DEMO-RICH-A-V0 --dataset 1.2.1 --approve-synthetic
bash start-poc.sh --export --promote DRILL-0010 --label S1 --dataset 1.2.2 --approve-synthetic
bash start-poc.sh --export --master SKU:DEMO-RICH-S01 --dataset 1.2.3 --approve-synthetic
```

--scene 可重复，替换入选共享版本的结构化输入。--master 只替换明确选定的模型和业务键，新依赖要一并选择。--promote 会给副本分配来源案例下的唯一 S 编号，清除个人标题和备注，保留结构化调整及来源。首次只支持直接从九个共享预设复制。个人副本本身仍独立。其他范围沿用 Git 数据包。草案是完整快照，使用独立内存库真实重算，不写作者库。

```sh
git diff --no-index --stat demo_data .oneplan/team/proposal-1.2.1
git diff --no-index demo_data .oneplan/team/proposal-1.2.1
bash start-poc.sh --profile review101 --init-only --package .oneplan/team/proposal-1.2.1
bash start-poc.sh --profile review101 --check --package .oneplan/team/proposal-1.2.1
```

git diff --no-index 有差异时退出码为 1。核准后在工作分支只将草案中的已审文件更新至 demo_data，逐项处理已批准的文件移除，检查 git status 和 git diff，若有新文件同步更新 SHARE_FILES.txt。绝不提交 .oneplan。请用新 profile 从仓库目录再执行一次 --init-only 和 --check，并由另一名成员审阅 PR。共享数据变动必须升版，版本倒退、同版异内容会被拒绝。并行提案要在最新 Git 包上按业务键重新整理、重算并评审，不能手工拼接 manifest。

## 数据与功能的 PR 流程

在干净的团队工程中，先按更新步骤对齐 main 和本地输入。每项提案使用新的分支名。提交前复核业务来源和 Git 差异，禁止提交运行库、备份、原始 Excel、日志和个人方案。

**数据提案示例** 仅修改一个需求明细文件时，先执行 `git switch -c data/demand-101`，维护合成输入，执行上文导出和草案核验。下面的文件列表仅适用于差异确实只有这三份文件的提案。如果增加模型文件，还要更新 SHARE_FILES.txt。Windows 用 Copy-Item 对应替换 macOS 的 cp。

```sh
cp .oneplan/team/proposal-1.2.1/DemandLine.jsonl demo_data/
cp .oneplan/team/proposal-1.2.1/results.json demo_data/
cp .oneplan/team/proposal-1.2.1/manifest.json demo_data/
git diff --no-index demo_data .oneplan/team/proposal-1.2.1
```

确认目录内容一致后，用未用过的 profile 从 demo_data 初始化并校验。若出现换行或业务差异，先核查。仅在获准提交团队提案后执行分支推送。

```sh
bash start-poc.sh --profile verify101 --init-only
bash start-poc.sh --profile verify101 --check
git status --short
git add -- demo_data/DemandLine.jsonl demo_data/results.json demo_data/manifest.json
git diff --cached --check
git diff --cached
git commit -m "data: update approved synthetic demand to 1.2.1"
git push -u origin data/demand-101
```

**功能提案** 从最新 main 执行 `git switch -c feature/plan-review`，开发并补充针对性测试。用 `bash start-poc.sh --test` 或 `.\start-poc.bat --test` 记录实际结果。显式暂存经过审查的源码、测试和文档，检查暂存区后提交，用 `git push -u origin feature/plan-review` 推送工作分支。

在 GitHub 新建 Pull Request，base 选 main，compare 选自己的工作分支。写明输入来源、版本、迁移、计算差异、测试结果和已知限制。审查人核对文件及业务键，按仓库规则通过检查和评审后合并。有冲突时保留双方修改，先与作者协调。合并后各成员按更新步骤接收代码和数据。个人试验用独立 profile 或未晋升的 DRILL 副本。不得直接提交个人库。

## 备份、恢复与复验

```sh
bash start-poc.sh --backup
bash start-poc.sh --profile fresh01 --port 18037
.venv/bin/python tools/team_sync_check.py
```

最后一条命令单独跑双成员联测，仅使用新建的 verify 环境。Windows 对应解释器为 .venv\Scripts\python.exe。备份仅本地保存。恢复时停止对应服务，新建空环境目录，复制匹配的 demo.version 及备份到新目录，将备份副本命名为 demo.sqlite3。使用对应代码和 --profile 核对，再决定升级。不得覆盖当前环境。

## 文件与结果

每类输入一份 UTF-8 JSONL，模型字段顺序固定，关联按业务键，复合键用 / 分隔，日期为 ISO 格式，带时区的时刻按 UTC 传输。manifest.json 包含模型版本、演示周期、场景、行数与 SHA-256。results.json 记录箱数、重量及体积单位、真实汇总与按业务键、交期、到仓时间和数量排序后的明细摘要。摘要只用于核验。数据库主键、批次编号、创建时间与个人同步记录不共享。校验值用于识别内容差异，来源授权仍依赖人工审核和受控 Git 历史。

首版有 36 种输入、1,946 行，覆盖 A、B、B-Q 各 V0 至 V2。详见 [菜单与结果](demo-rich.md)。新增共享模拟在对应案例选择器中打开，从该版本进入方案对比。入库后计算使用原有服务的版本哈希及批次复用机制，维持 A-03 现有口径。
