# OnePlan · 集成供应链计划平台（V1.0.1-POC）

OnePlan 是一个本地独立运行的供应链计划演示与方案验证平台（Django + SQLite + 原生 HTML/CSS/JS），覆盖集成生产计划（S&OP / MPS / 工厂排产）与低温供应计划（调拨 / 运输计划）。所有初始化数据、模板与业务规则均为**合成数据/演示假设**，不连接生产系统，不包含真实客户经营数据。

## 1. 产品简介
- 产品名称：**OnePlan · 集成供应链计划平台**
- 业务基线：**V1.0.1-POC**；团队共享版本 Tag：**`v1.0.1-team`**（本仓库为干净独立共享历史，不含原始开发 Git 历史）
- 定位：本地演示、方案验证与团队协同开发基础；非生产系统，不代表客户已完成正式业务验收。
- 团队共享版本说明：`docs/release/TEAM_SHARING_RELEASE_V1.0.1.md`
- 本版本发布说明：`docs/release/06_RELEASE_NOTES_V1.0.1.md`
- 经审查空白 Excel 模板：`docs/templates/DEV04_标准扩展空白模板.xlsx`

## 2. 产品功能及业务模块
- **计划工作台**：按集成生产计划/低温供应计划分别展示六组 KPI、计划进度、真实供需预警、基准/变更/调整方案概览与方案对比入口、正式方案管理。
- **集成生产计划**：S&OP 供需平衡（供需矩阵/周期摘要/日明细/需求差异）、主生产计划（新增生产计划矩阵/计划明细与策略/工厂分配/物料齐套/产能分析）、工厂排产（甘特图/任务列表/班次边界/待确认时间任务）、物料齐套与放行、模拟调整（需求/产能/物料/组批分装/质量放行）。
- **低温供应计划**：战区保供矩阵、批次库存、运输计划（推荐运输计划/车次配载/运输分段/备选方案/异常原因）、调拨结果、模拟调整（战区需求/批次供给/车辆车次/收货时窗/中转条件）。
- **场景模拟**：方案管理、模拟调整、方案对比。
- **数据管理**：样例数据导入、校验、导出、导入记录。

## 3. 项目目录说明
```text
oneplan-poc/
├── config/                 # Django 配置与路由（相对路径/环境变量）
├── platform_core/          # 计划与低温引擎、页面、API、导入导出、管理命令、测试
├── poc/                    # 旧版兼容模块
├── templates/              # 页面模板
├── docs/                   # 脱敏发布说明与团队共享说明、经审查空白 Excel 模板
├── manage.py
├── requirements.txt        # 运行依赖（版本锁定）
├── .env.example            # 本地环境变量模板（无真实密钥）
├── start-poc.sh            # macOS/Linux 启动脚本
├── start-poc.bat           # Windows 启动脚本（待 Windows 实机验证）
└── start-poc.cmd           # 旧版 Windows 脚本（兼容保留）
```
- `poc.sqlite3`、`backups/`、`.venv/`、`.env`、导出的 Excel、日志及本机缓存均被 `.gitignore` 排除，不入库、不共享。
- 本共享仓库仅包含经审查的源码、必要脱敏发布说明、空白 Excel 模板与团队运行脚本；不包含内部历史文档、数据库/备份、个人路径或客户资料。

## 4. Python 及运行环境要求
- Python **3.12+**（推荐 3.12.x）；依赖见 `requirements.txt`：
  - `Django==6.0.11`、`openpyxl==3.1.5`、`asgiref==3.13.0`、`sqlparse==0.6.1`、`et-xmlfile==2.0.0`、`tzdata==2026.6`。
- 本地 SQLite 运行，无需 PostgreSQL、Docker 或外部服务；仅监听 `127.0.0.1:8010`。
- 环境变量模板见 `.env.example`（`POC_SECRET_KEY`、`POC_DB_PATH`、`POC_PORT`，均为可选本地配置；禁止提交真实 `.env` 或密钥）。

## 5. macOS 安装和启动方式
1. 获取源码到独立目录（例如 `~/Projects/oneplan-poc`），打开终端进入该目录。
2. 首次可直接运行启动脚本；脚本会在当前工程创建 `.venv`、按 `requirements.txt` 安装依赖，并在数据库不存在时初始化标准合成样例：
   ```bash
   cd ~/Projects/oneplan-poc
   ./start-poc.sh
   ```
3. 如脚本提示 8010 被占用，不会停止其他服务；可确认占用归属或 `POC_PORT=8011 ./start-poc.sh`。
4. 停止服务在终端按 `Ctrl+C`。停止前如需确认进程归属：`lsof -nP -iTCP:8010 -sTCP:LISTEN` 与 `lsof -a -p <PID> -d cwd -Fn`。

### 手动安装（可选）
```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py seed_release_sample
.venv/bin/python manage.py runserver 127.0.0.1:8010 --noreload
```

## 6. Windows 安装和启动方式
> 说明：`start-poc.bat` 按项目实际入口（`manage.py` / 当前工程 `.venv`）编写，但本轮在 macOS 环境完成，**未在 Windows 实机执行验证**，需团队成员首次在 Windows 实机复核。

1. 安装 Python 3.12+ 并勾选加入 PATH（或使用 `py -3` 启动器）。
2. 在项目目录双击或命令行运行：
   ```bat
   cd /d <项目目录>\oneplan-poc
   start-poc.bat
   ```
3. 脚本流程：检查端口 8010 → 检查/创建当前工程 `.venv` → 检查/安装 `requirements.txt` → 若 `poc.sqlite3` 不存在则执行迁移并加载标准合成样例；若已存在则保留现有数据、不清空不重建 → 启动 `127.0.0.1:8010`。
4. 旧脚本 `start-poc.cmd` 保留兼容；建议使用 `start-poc.bat`。
5. 若端口被占用，脚本会退出提示，不结束其他进程；可设置 `POC_PORT=8011`。

## 7. 默认系统访问地址
- 本地地址：`http://127.0.0.1:8010/`
- 默认进入“计划工作台”；业务域与计划版本通过顶栏全局选择器切换。
- 不默认监听 `0.0.0.0` 或公网地址；请勿将开发服务器暴露到局域网/公网。

## 8. 样例数据初始化方式
- 推荐：首次运行 `./start-poc.sh` 或 `start-poc.bat`，数据库不存在时自动执行 `migrate` + `seed_release_sample`。
- 手动/重复执行（幂等，仅补充缺失的正式样例版本，不覆盖已有业务数据）：
  ```bash
  .venv/bin/python manage.py seed_release_sample
  ```
- `seed_release_sample` 使用合成 Excel 工作簿（通过标准导入器）初始化六个正式样例版本（幂等，不影响其他已有数据）：
  - 集成生产计划：`SCN-0040` 基准方案 V0、`SCN-0041` 变更方案 V1、`SCN-0042` 调整方案 V2；
  - 低温供应计划：`SCN-0037` 基准方案 V0、`SCN-0038` 变更方案 V1、`SCN-0039` 调整方案 V2。
- 样例工作簿由工程代码生成，不依赖当前运行数据库或正式备份；全部数据为合成/演示假设。
- 不提供/不共享当前运行 `poc.sqlite3` 或正式发布备份；如需样例 SQLite 文件，须单独脱敏审批（见发布报告“待批准共享范围”）。

## 9. 常见问题
- **端口被占用**：脚本不会停止其他项目；确认归属或使用 `POC_PORT=8011 ./start-poc.sh`（Windows 设置环境变量 `POC_PORT`）。
- **依赖安装失败**：确认 Python 3.12+ 与所在环境批准的软件包源；脚本不会修改全局 Python。
- **已有数据库会不会被覆盖**：不会；启动脚本仅在 `poc.sqlite3` 不存在时初始化样例。请勿手动删除/覆盖数据库。
- **如何切换业务域/方案版本**：使用顶栏“业务域”“计划版本”选择器；A/B 分别记忆当前选择；修改前请“创建模拟方案”，不直接改正式方案。
- **如何恢复演示数据**：停止当前项目服务并人工确认后，按项目负责人的内部发布流程处理数据库备份；数据库与备份文件不随共享源码仓库分发。
- **页面显示样例数据/待确认规则含义**：全部为合成样例；尚未确认的业务规则保持待确认标识，不能当作客户正式规则。
- **旧版本/历史页面**：兼容路由保留；当前默认入口为 OnePlan 业务导航。
- **运行完整测试**：部分测试使用标准合成 Excel 工作簿；如 `docs/dev04/templates/*.xlsx` 不存在，先执行 `.venv/bin/python manage.py dev04_master_workbooks` 在本地生成（生成文件已被 `.gitignore` 排除），再执行 `.venv/bin/python manage.py test platform_core.tests --verbosity 1`。

## 10. Git 团队协同开发约定
- 推荐分支模型：`main` 为稳定发布源码；`develop` 为后续团队协同开发；`feature/<topic>` 为成员独立功能分支。
- 提交前检查：`git status`、`git diff --cached --name-only`，禁止提交 `.env`、密钥、数据库、备份、日志、客户资料、个人 IDE 配置及无关工程文件。
- 提交信息简明说明变更目的；合入前至少执行相关业务测试，不降低既有业务断言。
- 本仓库采用干净独立共享历史，不继承原始开发仓库历史；团队成员请从 `main`/`develop`/`feature/*` 协作，不向本仓库加入历史审计材料、个人路径或客户资料。
- 本仓库暂未添加开源许可证；知识产权与外部共享授权由项目负责人确认，不得擅自添加 MIT/Apache 等许可证。

## 11. 数据安全及保密要求
- 仅使用合成/演示数据；不得将真实客户数据、客户原始资料、未脱敏数据库备份复制进本仓库或上传 GitHub。
- 禁止在代码、文档、Issue/PR 或聊天中写入 API Key、Access Token、模型密钥、数据库密码、本机个人路径及身份配置。
- `.env`、`.env.local`、`backups/`、`*.sqlite*`、`logs/`、导出文件与缓存已忽略；新增文件前先确认不包含敏感信息。
- 本平台为本地模拟建议与方案验证工具；模拟确认不构成实际下单、锁库或发运；客户正式验收及正式数据接入需另行确认。
