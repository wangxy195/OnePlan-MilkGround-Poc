# OnePlan V1.0.3 Team

[团队协同、数据提案与 PR](docs/team-sync.md) · [V1.0.2 历史说明](docs/release/07_RELEASE_NOTES_V1.0.2.md)

本机运行的合成演示数据，覆盖 S&OP、MPS、工厂日计划和低温调拨。代码、迁移和生成逻辑随仓库分发，数据库由每位成员在本地生成。仅供演示，未连接客户系统，不执行真实发运、锁库或下单。

共享数据版本 **1.0.0** 位于 `demo_data/`，随 Git 分发 36 类合成输入及校验摘要。每人独立生成真实计算结果。个人方案保存在本机 SQLite，默认不参与共享。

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

等待控制台打印访问地址，再打开 [计划工作台](http://127.0.0.1:18034/)。Ctrl+C 停止。默认只绑定 127.0.0.1。占用时换端口，不强杀进程。新端口仍使用同一库，独立数据要换 profile。不要同时初始化同一环境。Windows 也可用 cmd 运行 start-poc.bat。若 Git 未保留执行位，直接使用表中 bash 命令。

启动器创建或复用本目录 .venv，缺依赖时用 pip 安装 requirements.txt 指定版本，可能需要访问包源。离线安装需自行准备可信、匹配的全套 wheel。macOS 使用 `POC_WHEELS="/path/to/wheels" bash start-poc.sh`，PowerShell 先执行 `$env:POC_WHEELS="D:\wheels"`。设置后只从该目录安装。Python 选择错误可用 POC_PYTHON 指定可执行文件路径。参考 .env.example，变量通过终端设置，启动器不会执行 .env。旧虚拟环境不兼容时先关闭服务，移走旧 .venv 再启动，勿删除任何旧库。

## 本地数据与更新

**Pull 只更新 Git 文件。** 接收新版前退出自己的服务并备份。工作区干净后切回 main，执行 `git pull --ff-only origin main`。随后按表中对应平台依次运行 `--status`、`--preview`、`--sync`、`--check`。遇到冲突先按 [冲突处理说明](docs/team-sync.md#更新) 核对，避免盲目接收。启动器可以自动导入新增输入，更新既有共享行需要显式同步。更新完成再正常启动。

- 默认数据库为项目内 `.oneplan/team/demo.sqlite3`。环境名以小写字母开头，只允许小写字母、数字、下划线和短横线，最长 40 字符。更换环境时每次都带同一 --profile，或设置 POC_PROFILE。启动器拒绝继承外部 POC_DB_PATH。运行时密钥随机生成，重启后重新打开页面选择版本，业务副本保存在 SQLite 中。
- 启动器执行 migrate 和 team_data。首次按 demo_data 的业务键重建合成输入和真实计算。更新前请阅读 [团队协同指南](docs/team-sync.md)，执行 --preview、--sync。--check 不迁移也不生成，首次仍可能准备 Python 依赖。
- V1.0.2 Team 受管库支持原地升级到迁移 0007，已有同值输入和有效计算批次可以复用。更早的非受管旧库请单独保存，使用全新 profile。本版不会读取根目录 poc.sqlite3。不要将旧数据库改名塞入新环境。
- Pull 前停止自己的服务，对使用的每个环境执行 --backup，将生成的带时间戳备份另存到受控位置。备份采用 SQLite 在线备份接口并检查完整性。首次升级旧版尚无本启动器时，先用旧版的备份流程。确认本地修改已妥善保留后再拉取团队批准的版本。对已由本工具管理的环境依次运行 --preview、--sync、--check，再启动。迁移失败时保留原库和错误信息。
- 生成逻辑变化时使用全新且未用过的 --profile 名称对照，旧环境继续保留。若需恢复，停服后将整个环境目录另存，再把备份和原 demo.version 标识复制到空的新环境目录，备份副本改名 demo.sqlite3。用与备份匹配的代码运行 --check，必要时先在这个副本迁移。不要覆盖原文件。
- 启动后先看 [A 需求版本](http://127.0.0.1:18034/data/demand-versions/?version=3) 和 [B 战区保供](http://127.0.0.1:18034/insights/cold-matrix/?version=4)。预设编号以新空库为例。详见 [初始化说明](docs/demo-rich.md) 与 [25 分钟验收指南](docs/demo-acceptance.md)。换端口时按终端地址替换链接端口。

## 本地验证与发布范围

用 `bash start-poc.sh --test` 或 `.\start-poc.bat --test` 在内存库跑测试。测试前会在 docs/dev04/templates 生成标准合成工作簿，请勿在该位置保存个人文件。已有首页旧文案断言失败，缺 v0.1 备份的升级用例会跳过，不能据此声称全套通过。Windows 脚本需在 Windows 上实机复核。

共享包仅分发经审核的源文件。不要上传 .oneplan、.venv、.env、数据库、日志、密钥、备份、运行时生成的 Excel 或测试下载物。禁止公网部署、本地跨机共享数据目录或当作生产服务。
