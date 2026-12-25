# DEV-01 架构设计

## 1. 技术架构

- 架构风格：Django 单体（MTV/MVT），SQLite，Django Templates，Python 3.12，HTML/CSS/原生 JavaScript，openpyxl 3.1.5。
- 不引入微服务、React、Redis、消息队列、外部 CDN；所有样式/脚本内置于 `templates/portal/base.html`，离线可用。
- 配置：`config/settings.py` 新增 `django.contrib.sessions`、`django.contrib.messages`、`django.contrib.staticfiles`、`platform_core`；中间件加入 Session/Common/Messages；模板上下文加入 `django.template.context_processors.request`、`django.contrib.messages.context_processors.messages`、`platform_core.context_processors.platform_context`。
- 数据库路径：`POC_DB_PATH` 环境变量，默认 `BASE_DIR/poc.sqlite3`（工程内独立 SQLite）。测试由 Django TestCase 自动使用独立内存测试数据库；迁移测试在 `tempfile.TemporaryDirectory()` 中运行子进程。

## 2. 应用模块与代码结构

```
OnePlan-MilkGround-Poc/
├─ config/
│  ├─ settings.py                  # 新增应用/中间件/上下文/消息存储
│  └─ urls.py                      # 根路由挂载 platform_core.urls + 保留 poc 场景/导出路由
├─ poc/                            # v0.1 旧演示计算（模型/引擎/表单/视图保持不变）
│  ├─ engine.py                    # RULE_VERSION = DEMO-0.1
│  ├─ views.py                     # copy 操作新增结构化版本克隆；page 传递当前场景 id
│  └─ tests.py                     # 原有 6 项回归测试（未修改）
├─ platform_core/                  # DEV-01 新增应用
│  ├─ models/
│  │  ├─ common.py                 # DataVersion（场景/参考数据版本容器）
│  │  ├─ master.py                 # UOM/产品族/SKU/半成品/工厂/产线/仓库/战区/节点/供给关系/分装关系
│  │  ├─ rules.py                  # BusinessRule
│  │  ├─ planning.py               # S&OP/MPS/日计划 结构化实体
│  │  ├─ logistics.py              # 低温调拨、路线车次、调拨建议/异常、案例范围/人工对照
│  │  └─ exchange.py               # ImportJob（导入暂存与记录）
│  ├─ services/
│  │  ├─ versioning.py             # get_or_create_version / ensure_reference_version / clone_scenario_data
│  │  ├─ importer.py               # 模板定义、解析、校验、暂存、确认事务写入
│  │  └─ exports.py                # 结构化数据 Excel 导出（与页面共用 registry 列定义）
│  ├─ views/
│  │  ├─ shell.py                  # 工作台/场景/异常/历史/对比/风险/待开发
│  │  ├─ master.py                 # 通用 CRUD 列表/新增/编辑/删除 + 只读数据集列表
│  │  └─ data.py                   # 导入向导/模板/导入记录/校验/导出
│  ├─ registry.py                  # 统一列/筛选/搜索/导出映射
│  ├─ navigation.py                # 八大菜单、菜单项、待开发说明
│  ├─ forms.py                     # ModelForm + 统一控件样式
│  ├─ context_processors.py        # 菜单、面包屑、顶部场景下拉
│  ├─ templatetags/portal.py       # pretty/cellval 模板过滤器
│  ├─ management/commands/seed_dev01.py  # 幂等合成主数据/规则/参考版本初始化
│  ├─ migrations/0001_initial.py   # 新建 41 个模型（含 1 个暂存记录模型）
│  └─ tests/test_dev01.py          # 16 项 DEV-01 自动化测试
├─ templates/
│  ├─ portal/base.html             # 企业级壳层（侧栏/顶栏/面包屑/消息/表格/表单样式）
│  ├─ portal/*.html                # 工作台、通用列表/表单、导入向导、场景/对比/风险等页面
│  ├─ base.html                    # 兼容旧模板：extends portal/base.html
│  ├─ page.html / home.html        # v0.1 页面接入新壳层（保留原有交互与文案）
└─ docs/dev01/                     # 设计、数据字典、测试用例、报告、证据
```

## 3. 分层与职责

| 层 | 职责 |
|---|---|
| 表现层 `templates/portal` | 企业级蓝白浅灰界面、左侧可折叠菜单、顶部场景/版本/数据状态、面包屑、统一表格与表单组件、消息提示、空态/未计算态 |
| 视图层 `platform_core/views` | 权限外（本地单机无账号）参数解析、筛选分页、CSRF 校验、消息反馈、模板渲染 |
| 配置/注册层 `registry.py` / `navigation.py` | 以数据驱动方式定义菜单、CRUD/数据集列与筛选、导出列，保证页面与 Excel 列口径一致 |
| 服务层 `services` | 版本隔离/克隆、Excel 模板生成/解析/校验/导入事务、Excel 导出 |
| 领域模型层 `models` | 主数据、业务规则、S&OP/MPS、低温调拨、导入记录；外键 `PROTECT` 防误删 |
| 旧引擎层 `poc` | DEMO-0.1 演示规则计算，独立于结构化数据模型；保留 30/70 箱案例 |

## 4. 关键流程

### 4.1 请求处理

浏览器 → `config/urls.py` → `platform_core/urls.py`（命名空间 `platform`）→ 视图 → ORM/服务 → 模板（继承 `portal/base.html`）。旧路径 `/s/<pk>/`、`/s/<pk>/<op>/`、`/r/<pk>/xlsx/` 仍由 `poc.views` 处理。

### 4.2 Excel 导入管线

```
模板下载 template_workbook(code) → HTTP xlsx
上传 import_preview_upload (POST/CSRF)
  → parse_workbook(bytes)            # 工作表识别、表头校验、逐格类型解析（空白 != 0）
  → ImportJob 暂存（payload/preview/errors）  # 只写 platform_core_importjob
  → decode_payload + build_context + validate_all
     校验：必填/类型/范围/枚举/主外键/跨表场景归属/日期窗口/
           业务顺序/文件内重复/数据库已存在/文件指纹重复/参考版本禁止
  → invalid: 展示错误；preview: 展示预览 + 确认按钮
确认 import_confirm (POST/CSRF)
  → 状态检查 → 文件指纹重复检查 → 再次 validate_all
  → transaction.atomic():
       按 C02,C03,C01,C04,A01..B04 顺序 apply_sheet(...)
       更新 ImportJob(status=imported, confirmed_at, applied_summary)
  → 异常：事务回滚，ImportJob= failed + 回滚错误说明
```

### 4.3 场景数据隔离与快照

- `DataVersion(scenario OneToOne, is_reference, source)`：场景专属版本 `SCN-xxxx`；参考版本 `REF-BASE`。
- 所有场景/数据版本维度的结构化行通过 `data_version` 外键归属；`DemandLine` 通过 `DemandVersion.data_version` 归属。
- `clone_scenario_data(source, new)` 在事务内复制 `DemandVersion/DemandLine` 及 19 个直接携带 `data_version` 的模型行，并写入 `source` 指向源版本。
- `Run.snapshot/result` 为 JSON 字段，创建后只读；导出只读取快照与结果；主数据/规则修改不触发重算；输入修订变化后 `stale()` 拦截确认/导出（HTTP 409）。

## 5. 安全与数据保护

- 模板输出默认 HTML 转义；表单携带 `{% csrf_token %}`；删除/确认/复制/重算均为 POST。
- `ALLOWED_HOSTS` 仅本地（127.0.0.1/localhost/testserver），`DEBUG=False`，`SECURE_CONTENT_TYPE_NOSNIFF`，`SECURE_REFERRER_POLICY`。
- 上传限制 `.xlsx`、5MB；文件内容只存解析后的 JSON 暂存，不落磁盘、不执行宏/公式（`data_only=True`、`read_only=True`）。
- 导出响应 `Cache-Control: no-store`，文件名固定为 `dev01_<key>.xlsx` / `template_<code>.xlsx` / `poc_run_<pk>.xlsx`。
- `.gitignore` 排除 `.venv/`、`*.sqlite3*`、`backups/`、`.env*`、`reference/`、`customer_data/`、`*.xlsx`、`exports/`、`tmp/`、缓存与密钥。
- 不配置 Git remote、不执行 Push、不停止其他项目服务。

## 6. 可扩展点（DEV-02 / DEV-03）

- `PlanResult` / `SupplyGap` 已预留输出表；`LineCapacity`、`LineSkuQualification`、`MinBatchRule`、`ProductionCalendar`、`ChangeoverRule`、`FrozenProductionPlan`、`KeyMaterialUsage`、`MaterialInventory`、`ReleaseParameter` 支持共享产能、组批、多规格分装、跨厂分配和包材齐套。
- 调拨侧 `ZoneDemandTarget`、`WarehouseBatchInventory`、`SupplyShipment`、`SourcePriority`、`TransportRoute/RouteLeg`、`Vehicle`、`TransportTrip`、`TempZoneCompatibility`、`TransferSuggestion`、`TransferException` 支持多战区共享库存、双来源分货、多 SKU 配载、拼车、中转与动态改派。
- 计算引擎接入建议见 `10_DEV02_HANDOVER.md`。
