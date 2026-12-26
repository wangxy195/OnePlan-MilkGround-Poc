"""标准 SQLite 演示数据库快照的校验、安全扫描与清理（仅标准库）。

运行库 `.oneplan/<profile>/demo.sqlite3` 是每位成员自己的活动数据库；
`demo_database/oneplan_demo.sqlite3` 是经审核、随 Git 分发的只读发布基线。
本模块不连接 Django，也不修改源运行库。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FOLDER_NAME = 'demo_database'
FOLDER = ROOT / FOLDER_NAME
DB_FILE = 'oneplan_demo.sqlite3'
MANIFEST_FILE = 'manifest.json'
README_FILE = 'README.md'
PRODUCT_VERSION = '1.0.5'
PRODUCT_LABEL = 'OnePlan V1.0.5 Team RC1'
SNAPSHOT_FORMAT = 1
SNAPSHOT_VERSION_RE = re.compile(r'^\d+\.\d+\.\d+-snap\.\d{8}T\d{6}Z$')
DATASET_RE = re.compile(r'^\d+\.\d+\.\d+$')
MARK = 'OnePlan DEMO-RICH SQLite v1'
LABEL = '合成演示数据'

# 本地工作记录、登录会话，不进入共享发布快照。
PERSONAL_TABLES = (
    'django_session',
    'platform_core_importjob',
    'platform_core_planadjustment',
    'platform_core_transferadjustment',
)
ALLOWED_NON_BUSINESS = {'django_migrations', 'django_session', 'sqlite_sequence'}

# 敏感内容模式：仅报告命中位置，不输出字段值。
CONTENT_PATTERNS = {
    '私有路径': re.compile(r'(?i)(/Users/|/home/|[A-Za-z]:\\Users|/var/folders/|/private/var/)'),
    '网址': re.compile(r'(?i)https?://'),
    '邮箱': re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'),
    '凭据': re.compile(r'(?i)(api[_-]?key|secret[_-]?key|access[_-]?token|token\s*=|password|passwd|bearer\s+[a-z0-9]|sk-[a-z0-9]{16,}|ghp_[a-z0-9]{16,}|-----BEGIN)'),
    '客户资料': re.compile(r'客户原始|真实客户|原始资料|127\.0\.0\.1:8010|:8010\b'),
    '内部地址': re.compile(r'\b(?:127\.0\.0\.1|localhost|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+)\b'),
}
RAW_MARKERS = (
    b'/Users/', b'/home/', b'C:\\Users', b'file://', b'127.0.0.1', b'localhost',
    b'BEGIN PRIVATE KEY', b'ghp_', b'sk-', b'password', b'password=', b'api_key',
    b'OnePlan-MilkGround-Poc',
)


def digest(obj):
    raw = json.dumps(obj, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def demo_data_manifest(root=ROOT):
    return load_json(Path(root) / 'demo_data' / 'manifest.json')


def demo_data_results(root=ROOT):
    return load_json(Path(root) / 'demo_data' / 'results.json')


def demo_data_digest(root=ROOT):
    return digest(demo_data_manifest(root))


def repo_migrations(root=ROOT):
    found = {}
    for app in ('platform_core', 'poc'):
        folder = Path(root) / app / 'migrations'
        found[app] = sorted(p.stem for p in folder.glob('[0-9]*.py'))
    return found


def migration_state(db_path, root=ROOT):
    """已应用迁移必须全部能在当前代码中找到；缺少的迁移可在启动时应用。"""
    available = repo_migrations(root)
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True)) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='django_migrations'").fetchone():
            return {'compatible': False, 'current': False, 'unknown': [['django_migrations', '缺失']],
                    'pending': {app: list(names) for app, names in available.items()}, 'applied': {}}
        rows = con.execute('SELECT app, name FROM django_migrations ORDER BY id').fetchall()
    applied = {}
    unknown = []
    for app, name in rows:
        applied.setdefault(app, []).append(name)
        if app in available and name not in available[app]:
            unknown.append([app, name])
    pending = {app: sorted(set(names) - set(applied.get(app, []))) for app, names in available.items()}
    pending = {app: names for app, names in pending.items() if names}
    return {
        'compatible': not unknown,
        'current': not unknown and not pending,
        'unknown': unknown,
        'pending': pending,
        'applied': {app: sorted(names) for app, names in sorted(applied.items())},
    }


def _tables(con):
    return [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def _columns(con, table):
    return [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]


def _foreign_keys(con, table):
    rows = con.execute(f'PRAGMA foreign_key_list("{table}")').fetchall()
    return [{'from': r[3], 'table': r[2], 'to': r[4] or 'id'} for r in rows]


def _table_exists(con, table):
    return bool(con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def _chunks(values, size=400):
    values = list(values)
    for i in range(0, len(values), size):
        yield values[i:i + size]


def security_scan(db_path, expected_scenarios=None):
    """按表结构检查快照内容。返回问题列表与统计，不返回敏感字段值。"""
    issues = []
    checked = {'tables': 0, 'rows': 0, 'text_values': 0, 'patterns': sorted(CONTENT_PATTERNS)}
    path = Path(db_path)
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as con:
        tables = _tables(con)
        for table in tables:
            if table in ALLOWED_NON_BUSINESS or table.startswith('platform_core_') or table.startswith('poc_'):
                continue
            issues.append(f'存在未授权数据表 {table}')
        if 'django_session' in tables:
            count = con.execute('SELECT COUNT(*) FROM django_session').fetchone()[0]
            if count:
                issues.append(f'登录会话记录未清除（{count} 条）')
        labels = {'platform_core_importjob': '导入任务', 'platform_core_planadjustment': '计划调整',
                  'platform_core_transferadjustment': '调拨调整'}
        for table in PERSONAL_TABLES:
            if table in tables and table != 'django_session':
                count = con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                if count:
                    issues.append(f'个人或临时记录未清除：{labels.get(table, table)} {table}（{count} 条）')
        if 'platform_core_dataversion' in tables:
            codes = sorted(r[0] for r in con.execute('SELECT code FROM platform_core_dataversion'))
            checked['scenarios'] = codes
            if expected_scenarios is not None:
                extra = sorted(set(codes) - set(expected_scenarios))
                missing = sorted(set(expected_scenarios) - set(codes))
                if extra:
                    issues.append('快照含非共享场景：' + ', '.join(extra))
                if missing:
                    issues.append('快照缺少共享场景：' + ', '.join(missing))
            if 'source_id' in _columns(con, 'platform_core_dataversion'):
                if con.execute('SELECT COUNT(*) FROM platform_core_dataversion WHERE source_id IS NOT NULL').fetchone()[0]:
                    issues.append('数据版本存在个人副本来源')
            if 'poc_scenario' in tables:
                n = con.execute('SELECT COUNT(*) FROM poc_scenario').fetchone()[0]
                if n != len(codes):
                    issues.append(f'场景数与共享数据版本数不一致（{n} / {len(codes)}）')
                if 'source_id' in _columns(con, 'poc_scenario'):
                    if con.execute('SELECT COUNT(*) FROM poc_scenario WHERE source_id IS NOT NULL').fetchone()[0]:
                        issues.append('场景存在个人副本来源')
        for table in tables:
            cols = _columns(con, table)
            checked['tables'] += 1
            for row in con.execute(f'SELECT * FROM "{table}"'):
                checked['rows'] += 1
                for col, value in zip(cols, row):
                    if not isinstance(value, str):
                        continue
                    checked['text_values'] += 1
                    for name, pattern in CONTENT_PATTERNS.items():
                        if pattern.search(value):
                            issues.append(f'疑似{name}：{table}.{col}')
        try:
            freelist = con.execute('PRAGMA freelist_count').fetchone()[0]
            if freelist:
                issues.append(f'数据库存在空闲页（{freelist} 页），未清理敏感残留')
        except sqlite3.Error:
            pass
    raw = path.read_bytes()
    for marker in RAW_MARKERS:
        if marker in raw:
            issues.append(f'原始文件包含敏感标记 {marker.decode("ascii", "replace")}')
    checked['raw_bytes'] = len(raw)
    return {'issues': sorted(set(issues)), 'checked': checked}


def sanitize_snapshot(db_path, approved_scenarios, root=ROOT):
    """在快照副本上剔除个人/临时记录和非共享场景，返回剔除摘要。

    仅操作传入的副本；调用方负责重新构建干净文件（VACUUM INTO）。
    """
    approved = set(approved_scenarios)
    path = Path(db_path)
    excluded = {'tables': {}, 'scenarios': []}
    with closing(sqlite3.connect(path)) as con:
        con.execute('PRAGMA foreign_keys=OFF')
        tables = _tables(con)
        for table in PERSONAL_TABLES:
            if table not in tables:
                continue
            count = con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            if count:
                con.execute(f'DELETE FROM "{table}"')
                excluded['tables'][table] = count
        if 'platform_core_dataversion' not in tables or 'poc_scenario' not in tables:
            con.commit()
            return excluded
        rows = con.execute('SELECT id, code, scenario_id FROM platform_core_dataversion').fetchall()
        extra_ids = {r[0] for r in rows if r[1] not in approved}
        excluded['scenarios'] = sorted(r[1] for r in rows if r[1] not in approved)
        extra_scenarios = {r[2] for r in rows if r[1] not in approved and r[2] is not None}
        approved_scenarios_ids = {r[2] for r in rows if r[1] in approved and r[2] is not None}
        all_scenarios = {r[0] for r in con.execute('SELECT id FROM poc_scenario')}
        seeds = {
            'platform_core_dataversion': set(extra_ids),
            'poc_scenario': set(extra_scenarios) | (all_scenarios - approved_scenarios_ids),
        }
        # 收集所有以非共享数据版本或场景为根的从属行。
        closure = {t: set() for t in tables}
        for table, ids in seeds.items():
            if table in closure:
                closure[table] |= ids
        fk_cache = {t: _foreign_keys(con, t) for t in tables}
        col_cache = {t: set(_columns(con, t)) for t in tables}
        changed = True
        while changed:
            changed = False
            for table in tables:
                for fk in fk_cache[table]:
                    parent = fk['table']
                    if parent not in closure or not closure[parent]:
                        continue
                    if fk['from'] not in col_cache[table] or fk['to'] not in col_cache[parent]:
                        continue
                    values = set()
                    for chunk in _chunks(closure[parent]):
                        marks = ','.join('?' * len(chunk))
                        values |= {r[0] for r in con.execute(
                            f'SELECT "{fk["to"]}" FROM "{parent}" WHERE id IN ({marks})', chunk)}
                    values.discard(None)
                    if not values:
                        continue
                    for chunk in _chunks(values):
                        marks = ','.join('?' * len(chunk))
                        found = {r[0] for r in con.execute(
                            f'SELECT id FROM "{table}" WHERE "{fk["from"]}" IN ({marks})', chunk)}
                        new = found - closure[table]
                        if new:
                            closure[table] |= new
                            changed = True
        for table, ids in closure.items():
            for chunk in _chunks(ids):
                marks = ','.join('?' * len(chunk))
                con.execute(f'DELETE FROM "{table}" WHERE id IN ({marks})', chunk)
        con.commit()
        bad = con.execute('PRAGMA foreign_key_check').fetchall()
        if bad:
            raise ValueError(f'清理后外键不闭合（{len(bad)} 条）')
        codes = {r[0] for r in con.execute('SELECT code FROM platform_core_dataversion')}
        if codes != approved:
            raise ValueError('清理后共享场景与 demo_data 不一致')
    return excluded


def manifest_errors(manifest, root=ROOT):
    errors = []
    if not isinstance(manifest, dict):
        return ['manifest.json 不是对象']
    for key in ('schema', 'product_version', 'snapshot_version', 'dataset', 'generated_at',
                'data_nature', 'sharing_scope', 'sqlite', 'migrations', 'demo_data', 'tables',
                'business', 'excluded'):
        if key not in manifest:
            errors.append(f'manifest 缺少字段 {key}')
    if errors:
        return errors
    if manifest.get('snapshot_format') != SNAPSHOT_FORMAT:
        errors.append('快照格式版本不支持')
    if manifest.get('product_version') != PRODUCT_VERSION:
        errors.append(f'产品版本不是 {PRODUCT_VERSION}')
    if not SNAPSHOT_VERSION_RE.match(str(manifest.get('snapshot_version'))):
        errors.append('快照版本格式错误')
    if not DATASET_RE.match(str(manifest.get('dataset'))):
        errors.append('共享数据版本格式错误')
    meta = demo_data_manifest(root)
    if manifest.get('dataset') != meta.get('dataset'):
        errors.append('快照共享数据版本与 demo_data 不一致')
    if manifest.get('schema') != meta.get('schema'):
        errors.append('快照结构版本与 demo_data 不一致')
    if manifest['sqlite'].get('file') != DB_FILE:
        errors.append('manifest 数据库文件名错误')
    if manifest['demo_data'].get('checksum') != digest(meta):
        errors.append('demo_data 校验值与当前仓库不一致')
    if manifest['demo_data'].get('dataset') != meta.get('dataset'):
        errors.append('manifest.demo_data 版本不一致')
    if manifest['demo_data'].get('scenarios') != sorted(meta.get('scenarios', [])):
        errors.append('manifest.demo_data 场景列表不一致')
    if manifest['business'].get('scenarios') != sorted(meta.get('scenarios', [])):
        errors.append('manifest.business 场景列表不一致')
    try:
        if manifest['business'].get('results') != demo_data_results(root):
            errors.append('manifest 计算结果摘要与 demo_data/results.json 不一致')
    except (OSError, ValueError):
        errors.append('缺少可读的 demo_data/results.json')
    if manifest.get('data_nature') != LABEL:
        errors.append('数据性质不是合成演示数据')
    if not str(manifest.get('sharing_scope', '')).strip():
        errors.append('共享范围说明为空')
    return errors


def verify(root=ROOT, db_path=None):
    """核对标准快照的清单、文件、结构、迁移、安全及 demo_data 基线。"""
    root = Path(root)
    folder = root / FOLDER_NAME
    manifest_path = folder / MANIFEST_FILE
    target = Path(db_path) if db_path else folder / DB_FILE
    errors, warnings, info = [], [], {}
    if not folder.is_dir() or folder.is_symlink():
        return {'ok': False, 'errors': ['缺少 demo_database 目录'], 'warnings': [], 'info': info}
    allowed_files = {DB_FILE, MANIFEST_FILE, README_FILE}
    for entry in sorted(folder.iterdir()):
        if entry.name not in allowed_files:
            errors.append(f'标准数据库目录含未授权文件 {entry.name}')
    if not manifest_path.is_file():
        return {'ok': False, 'errors': ['缺少 manifest.json'], 'warnings': [], 'info': info}
    try:
        manifest = load_json(manifest_path)
    except (OSError, ValueError):
        return {'ok': False, 'errors': ['manifest.json 无法解析'], 'warnings': [], 'info': info}
    errors.extend(manifest_errors(manifest, root))
    if errors:
        return {'ok': False, 'errors': errors, 'warnings': warnings, 'info': info}
    info['manifest'] = manifest
    if not target.is_file() or target.is_symlink():
        errors.append('缺少标准数据库文件')
        return {'ok': False, 'errors': errors, 'warnings': warnings, 'info': info}
    for suffix in ('-wal', '-shm', '-journal'):
        if target.with_name(target.name + suffix).exists():
            errors.append(f'存在未清理的 SQLite 临时文件 {target.name}{suffix}')
    size = target.stat().st_size
    sha = file_sha256(target)
    info.update(size=size, sha256=sha)
    if size != manifest['sqlite'].get('size'):
        errors.append('数据库文件大小与 manifest 不一致')
    if sha != manifest['sqlite'].get('sha256'):
        errors.append('数据库 SHA256 与 manifest 不一致')
    try:
        with closing(sqlite3.connect(target.resolve().as_uri() + '?mode=ro', uri=True)) as con:
            integrity = con.execute('PRAGMA integrity_check').fetchall()
            if integrity != [('ok',)]:
                errors.append('SQLite integrity_check 未通过')
            fk = con.execute('PRAGMA foreign_key_check').fetchall()
            if fk:
                errors.append(f'SQLite foreign_key_check 未通过（{len(fk)} 条）')
            mode = con.execute('PRAGMA journal_mode').fetchone()[0]
            if str(mode).lower() != 'delete':
                errors.append('数据库日志模式不是 delete')
            tables = _tables(con)
            actual = {}
            for table in tables:
                if table.startswith('platform_core_') or table == 'poc_scenario':
                    actual[table] = con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            for table, count in manifest['tables'].items():
                if actual.get(table) != count:
                    errors.append(f'表 {table} 记录量与 manifest 不一致')
            extra_tables = sorted(set(actual) - set(manifest['tables']))
            if extra_tables:
                errors.append('manifest 未列出的业务表：' + ', '.join(extra_tables))
            baseline = con.execute('SELECT version, checksum, hashes FROM platform_core_sharedbaseline').fetchone() \
                if 'platform_core_sharedbaseline' in tables else None
            if not baseline:
                errors.append('缺少共享基线同步记录')
            else:
                version, checksum, hashes = baseline
                meta = demo_data_manifest(root)
                if version != meta['dataset']:
                    errors.append('本地共享基线版本与 demo_data 不一致')
                if checksum != digest(meta):
                    errors.append('本地共享基线校验值与 demo_data 不一致')
                try:
                    hashes = json.loads(hashes) if isinstance(hashes, str) else hashes
                    if sum(len(v) for v in hashes.values()) != sum(meta['rows'].values()):
                        errors.append('本地共享基线业务键数量与 demo_data 不一致')
                except (TypeError, ValueError, AttributeError):
                    errors.append('本地共享基线记录无法解析')
            meta = demo_data_manifest(root)
            for name, count in meta['rows'].items():
                table = 'poc_scenario' if name == 'Scenario' else 'platform_core_' + name.lower()
                if actual.get(table) != count:
                    errors.append(f'共享输入表 {table} 与 demo_data 行数不一致（{actual.get(table)} / {count}）')
    except sqlite3.Error as exc:
        errors.append(f'SQLite 读取失败：{type(exc).__name__}')
    migrations = migration_state(target, root)
    info['migrations'] = migrations
    if not migrations['compatible']:
        errors.append('数据库包含当前代码不认识的迁移：' + ', '.join('/'.join(x) for x in migrations['unknown']))
    if migrations['pending']:
        warnings.append('存在待执行迁移：' + ', '.join(f'{a}:{len(v)}' for a, v in migrations['pending'].items()))
    if manifest['migrations'].get('applied') != migrations['applied']:
        errors.append('manifest 迁移记录与数据库不一致')
    scan = security_scan(target, demo_data_manifest(root)['scenarios'])
    info['security'] = scan
    errors.extend(scan['issues'])
    return {'ok': not errors, 'errors': errors, 'warnings': warnings, 'info': info}


def snapshot_version(dataset, moment=None):
    moment = moment or datetime.now(timezone.utc)
    return f'{dataset}-snap.{moment.strftime("%Y%m%dT%H%M%SZ")}'


def utc_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def readme_text(manifest):
    tables = manifest['tables']
    main_tables = ['platform_core_dataversion', 'platform_core_demandversion', 'platform_core_demandline',
                   'platform_core_planrun', 'platform_core_planresult', 'platform_core_transferrun',
                   'platform_core_transfersuggestion', 'platform_core_warehousebatchinventory',
                   'platform_core_transporttrip']
    counts = '\n'.join(f'- `{t}`：{tables.get(t, 0)} 条' for t in main_tables)
    scenarios = '、'.join(manifest['business']['scenarios'])
    return f"""# OnePlan 标准 SQLite 演示数据库

本目录随 Git 分发经审核的合成演示数据库快照，作为团队正式发布数据基线，不是成员日常直接读写的活动数据库。

| 项目 | 值 |
|---|---|
| 产品版本 | {manifest['product_label']} |
| 共享数据版本 | {manifest['dataset']} |
| 数据库快照版本 | {manifest['snapshot_version']} |
| 结构版本 | {manifest['schema']} |
| 生成时间（UTC） | {manifest['generated_at']} |
| 文件大小 | {manifest['sqlite']['size']} 字节 |
| SHA256 | `{manifest['sqlite']['sha256']}` |
| 数据性质 | {manifest['data_nature']} |
| 共享场景 | {scenarios} |

## 包含内容

- 与 `demo_data/` 同一业务输入基线的共享合成主数据、业务输入与真实计算结果。
- 有效计算批次：S&OP、MPS、工厂日计划、低温战区保供与调拨结果。
- 经批准共享的 {len(manifest['business']['scenarios'])} 个预设场景及对应结果摘要。
- 共享基线同步记录，新成员可直接通过 `--db-verify` 与 `--check` 核验。

主要业务表记录量：

{counts}

完整记录量、场景结果摘要和校验值见 `manifest.json`。

## 明确排除

- 客户真实业务数据、原始资料和来源不明的导入数据。
- API Key、Token、密码等凭据。
- 登录会话、访问令牌和个人账号信息（`django_session` 为空）。
- 个人模拟方案、个人手工调整、导入任务与临时记录。
- 内部访问地址、个人路径、敏感日志和临时记录。

快照通过 SQLite Backup API 从受管运行库取得一致性副本，在副本上剔除个人记录后使用 `VACUUM INTO` 重新构建，避免已删除内容残留在空闲页中。共享范围：{manifest['sharing_scope']}

## 操作命令

以下命令在仓库根目录执行。Windows 将 `bash start-poc.sh` 换成 `.\\start-poc.bat`。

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
"""


def format_version(manifest):
    lines = [
        f"产品版本 {manifest['product_label']}",
        f"共享数据版本 {manifest['dataset']}",
        f"数据库快照版本 {manifest['snapshot_version']}",
        f"结构版本 {manifest['schema']}（迁移{'一致' if manifest['migrations'].get('current') else '有差异'}）",
        f"生成时间 {manifest['generated_at']}",
        f"文件大小 {manifest['sqlite']['size']} 字节",
        f"SHA256 {manifest['sqlite']['sha256']}",
        f"数据性质 {manifest['data_nature']}",
        f"共享场景（{len(manifest['business']['scenarios'])}）" + '、'.join(manifest['business']['scenarios']),
        f"共享输入 {manifest['business']['input_rows']} 条，业务表 {len(manifest['tables'])} 张",
    ]
    for table in ('platform_core_dataversion', 'platform_core_demandline', 'platform_core_planrun',
                  'platform_core_planresult', 'platform_core_transferrun', 'platform_core_transfersuggestion'):
        lines.append(f"  {table} {manifest['tables'].get(table, 0)} 条")
    return '\n'.join(lines)
