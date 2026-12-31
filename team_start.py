"""Bootstrap the local synthetic demo using only this checkout's environment."""
import argparse
from datetime import datetime
from importlib import metadata
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import demo_database as dd  # noqa: E402

ENV = ROOT / '.venv'
PY = ENV / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
DATA = ROOT / '.oneplan'
MARK = 'OnePlan DEMO-RICH SQLite v1'


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def run(*args):
    subprocess.run([str(PY), '-s', '-X', 'utf8', *args], check=True, cwd=ROOT)


def dependencies():
    required = (ROOT / 'requirements.txt').read_text(encoding='utf-8').splitlines()
    for pin in required:
        if not pin.strip() or pin.startswith('#'):
            continue
        package, version = pin.split('==')
        try:
            if metadata.version(package) != version:
                return False
        except metadata.PackageNotFoundError:
            return False
    return True


def backup(db):
    require(db.is_file(), '指定演示库不存在，无法备份。')
    dest = db.with_name(datetime.now().strftime('backup-%Y%m%d-%H%M%S-%f.sqlite3'))
    dest.touch(exist_ok=False)
    from contextlib import closing
    with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as src, \
            closing(sqlite3.connect(dest)) as out:
        src.backup(out)
        require(out.execute('PRAGMA integrity_check').fetchall() == [('ok',)], '备份完整性检查失败。')
    print('备份已核对', dest)


def snapshot_result():
    return dd.verify(ROOT)


def init_from_snapshot(folder, db, marker):
    result = snapshot_result()
    if not result['ok']:
        print('未使用标准数据库快照：' + '；'.join(result['errors'][:3]))
        return False
    manifest = result['info']['manifest']
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / '.snapshot-init.tmp'
    try:
        shutil.copyfile(dd.FOLDER / dd.DB_FILE, tmp)
        os.replace(tmp, db)
        marker.write_text(MARK, encoding='utf-8')
    finally:
        if tmp.exists():
            tmp.unlink()
    for warning in result['warnings']:
        print('提示', warning)
    print('已从标准演示数据库快照初始化', manifest['dataset'], manifest['snapshot_version'], flush=True)
    return True


def show_db_version(db):
    path = dd.FOLDER / dd.DB_FILE
    if not path.is_file():
        raise SystemExit('未找到标准演示数据库 demo_database/oneplan_demo.sqlite3。')
    try:
        manifest = dd.load_json(dd.FOLDER / dd.MANIFEST_FILE)
    except (OSError, ValueError) as exc:
        raise SystemExit('标准数据库清单无法读取：' + type(exc).__name__)
    print('标准演示数据库', path)
    print(dd.format_version(manifest))
    print('本地环境', db, '已存在' if db.is_file() else '未初始化')
    if db.is_file():
        from contextlib import closing
        try:
            with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as con:
                row = con.execute('SELECT version FROM platform_core_sharedbaseline').fetchone()
                print('本地共享基线', row[0] if row else '未接管')
        except sqlite3.Error:
            print('本地共享基线 无法读取')


def verify_shared_database(db):
    result = snapshot_result()
    manifest = result['info'].get('manifest')
    print('标准演示数据库', dd.FOLDER / dd.DB_FILE)
    if manifest:
        print(dd.format_version(manifest))
    for warning in result['warnings']:
        print('提示', warning)
    if not result['ok']:
        print('校验失败：')
        for error in result['errors']:
            print(' -', error)
        raise SystemExit(1)
    print('校验通过：清单、SHA256、integrity_check、foreign_key_check、迁移兼容、安全范围与 demo_data 基线一致。')
    if db.is_file():
        from contextlib import closing
        try:
            with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as con:
                row = con.execute('SELECT version FROM platform_core_sharedbaseline').fetchone()
            print('本地环境', db, '共享基线', row[0] if row else '未接管')
        except sqlite3.Error:
            print('本地环境', db, '无法读取共享基线')


def clone_profile(folder, db, marker):
    require(not db.exists(), '目标环境已存在，请换用新的 --profile 或使用 --db-restore。')
    result = snapshot_result()
    require(result['ok'], '标准数据库快照校验失败：' + '；'.join(result['errors'][:3]))
    manifest = result['info']['manifest']
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / '.snapshot-clone.tmp'
    try:
        shutil.copyfile(dd.FOLDER / dd.DB_FILE, tmp)
        os.replace(tmp, db)
        marker.write_text(MARK, encoding='utf-8')
        run('manage.py', 'migrate', '--noinput')
        run('manage.py', 'team_data', 'check')
    except BaseException:
        for path in (tmp, db, marker):
            try:
                path.unlink()
            except OSError:
                pass
        raise
    print('已从标准快照创建独立运行环境', folder)
    print('共享数据版本', manifest['dataset'], '快照版本', manifest['snapshot_version'])
    print('启动命令：bash start-poc.sh --profile', folder.name, '--port 18038')


def local_overview(db, manifest):
    from contextlib import closing
    info = {}
    try:
        with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as con:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            row = con.execute('SELECT version FROM platform_core_sharedbaseline').fetchone() \
                if 'platform_core_sharedbaseline' in tables else None
            info['version'] = row[0] if row else '未接管'
            codes = {r[0] for r in con.execute('SELECT code FROM platform_core_dataversion')} \
                if 'platform_core_dataversion' in tables else set()
            info['personal'] = sorted(codes - set(manifest['business']['scenarios']))
            info['sessions'] = con.execute('SELECT COUNT(*) FROM django_session').fetchone()[0] \
                if 'django_session' in tables else 0
            info['imports'] = con.execute('SELECT COUNT(*) FROM platform_core_importjob').fetchone()[0] \
                if 'platform_core_importjob' in tables else 0
            info['adjustments'] = sum(
                con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                for table in ('platform_core_planadjustment', 'platform_core_transferadjustment')
                if table in tables)
    except sqlite3.Error:
        pass
    return info


def restore_profile(folder, db, marker, confirmed):
    require(db.is_file(), '当前环境未初始化，请使用 --profile 新名称 --db-clone 从标准快照创建。')
    result = snapshot_result()
    require(result['ok'], '标准数据库快照校验失败：' + '；'.join(result['errors'][:3]))
    manifest = result['info']['manifest']
    overview = local_overview(db, manifest)
    print('恢复标准演示数据库将覆盖当前本地数据库：', db)
    print(' - 当前本地共享基线', overview.get('version', '未知'), '，将恢复为', manifest['dataset'], manifest['snapshot_version'])
    print(' - 个人模拟方案', len(overview.get('personal', [])), '个，将被移除')
    print(' - 手工调整记录', overview.get('adjustments', 0), '条、导入任务', overview.get('imports', 0),
          '条、登录会话', overview.get('sessions', 0), '条，将被清除')
    print(' - 本地未同步输入、个人场景及其计算结果将被标准快照替换；备份文件保留在本地。')
    backup(db)
    if not confirmed:
        if sys.stdin.isatty():
            answer = input('确认恢复请输入 RESTORE：')
            require(answer.strip() == 'RESTORE', '未确认，已取消恢复；备份已保留。')
        else:
            require(False, '非交互环境需加 --confirm-restore 明确确认；备份已保留。')
    tmp = db.with_name('.restore-snapshot.tmp')
    try:
        shutil.copyfile(dd.FOLDER / dd.DB_FILE, tmp)
        require(dd.file_sha256(tmp) == manifest['sqlite']['sha256'], '快照文件校验失败，已取消恢复。')
        os.replace(tmp, db)
    finally:
        if tmp.exists():
            tmp.unlink()
    for suffix in ('-wal', '-shm', '-journal'):
        sidecar = db.with_name(db.name + suffix)
        if sidecar.exists():
            sidecar.unlink()
    run('manage.py', 'migrate', '--noinput')
    run('manage.py', 'team_data', 'check')
    print('已恢复标准演示数据库', manifest['dataset'], manifest['snapshot_version'])


def main():
    require((3, 12) <= sys.version_info[:2] <= (3, 14), '请使用 Python 3.12–3.14，推荐 3.12。')
    parser = argparse.ArgumentParser()
    parser.add_argument('--profile', default=os.getenv('POC_PROFILE', 'team'))
    parser.add_argument('--port', type=int, default=os.getenv('POC_PORT', '18034'))
    mode = parser.add_mutually_exclusive_group()
    for name in ('init-only', 'check', 'backup', 'test', 'sync', 'preview', 'export', 'status',
                 'db-version', 'db-verify', 'db-clone', 'db-restore', 'db-build'):
        mode.add_argument('--' + name, action='store_true')
    for name in ('scene', 'master'):
        parser.add_argument('--' + name, action='append', default=[])
    for name in ('package', 'promote', 'label', 'dataset', 'resolve'):
        parser.add_argument('--' + name)
    for name in ('approve-synthetic', 'confirm-overwrite', 'confirm-delete',
                 'confirm-restore', 'confirm-synthetic'):
        parser.add_argument('--' + name, action='store_true')
    args = parser.parse_args()
    action = next((n for n in ('preview', 'sync', 'export', 'check', 'status') if getattr(args, n)), 'startup')
    options = []
    for name in ('scene', 'master', 'package', 'promote', 'label', 'dataset', 'resolve'):
        values = getattr(args, name)
        for value in (values if isinstance(values, list) else [values]):
            if value:
                options.append('--' + name + '=' + value)
    for flag in ('approve-synthetic', 'confirm-overwrite', 'confirm-delete'):
        if getattr(args, flag.replace('-', '_')):
            options.append('--' + flag)
    require(re.fullmatch(r'[a-z][a-z0-9_-]{0,39}', args.profile), '环境名请用小写字母开头，限字母、数字、_ 和 -。')
    require(1024 <= args.port <= 65535, '端口需为 1024–65535。')
    require(not os.getenv('POC_DB_PATH'), '请先取消外部 POC_DB_PATH，使用 --profile 指定独立环境。')
    folder = DATA / args.profile
    os.environ.pop('ONEPLAN_MILK_POSTGRES', None)
    os.environ.pop('ONEPLAN_MILK_PROFILE', None)
    if args.profile in ('milkrestore', 'milkdemo_pg') and not args.test:
        require((folder / 'postgres.active').is_file(), '请先按 postgres/README.md 还原数据库。')
    if args.profile in ('milkground', 'milkrestore', 'milkdemo_pg') and (folder / 'postgres.active').is_file() and not args.test:
        unsupported = (args.backup, args.db_version, args.db_verify, args.db_restore, args.db_build, args.db_clone)
        require(action in ('startup', 'status', 'check') and not any(unsupported),
                '当前数据源为 PostgreSQL，请用 pg_dump 备份。SQLite 管理选项不适用于此环境。')
        os.environ['ONEPLAN_MILK_POSTGRES'] = '1'
        os.environ['ONEPLAN_MILK_PROFILE'] = args.profile
        os.environ['POC_TEAM_PORT'] = str(args.port)
        run('manage.py', 'migrate', '--check')
        run('manage.py', 'shell', '-c',
            'from django.db import connection; from platform_core.services import milk_pg as pg; '
            'print("PostgreSQL", connection.settings_dict["NAME"], "源表行数", '
            'sum(len(v) for k,v in pg.load_sources().items() if k!="routing"), "工作区修订", pg.read_state()[0])')
        if args.init_only or action != 'startup':
            return
        print(f'OnePlan 妙可蓝多 · PostgreSQL http://127.0.0.1:{args.port}/  Ctrl+C 停止', flush=True)
        return run('manage.py', 'runserver', f'127.0.0.1:{args.port}', '--noreload')
    db = folder / 'demo.sqlite3'
    marker = folder / 'demo.version'
    for path in (ENV, DATA, folder, db, marker):
        require(path.resolve() == path and not path.is_symlink(), '拒绝重定向的本地路径 ' + str(path))
    if db.exists():
        require(db.is_file() and db.stat().st_nlink == 1 and marker.is_file()
                and marker.read_text(encoding='utf-8') == MARK, '已有非本工具管理的数据库，请换用新的 --profile。')
    if args.backup:
        return backup(db)
    if args.db_version:
        return show_db_version(db)
    if args.db_verify:
        return verify_shared_database(db)
    if args.status:
        print('SQLite', db, '共享版本', json.loads((ROOT / 'demo_data/manifest.json').read_bytes())['dataset'])
        try:
            snapshot = dd.load_json(dd.FOLDER / dd.MANIFEST_FILE)
            print('标准数据库快照', snapshot.get('snapshot_version'), '产品', snapshot.get('product_label'))
        except (OSError, ValueError):
            print('标准数据库快照 未提供')
        if db.exists():
            from contextlib import closing
            with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as src:
                if src.execute("SELECT 1 FROM sqlite_master WHERE name='platform_core_sharedbaseline'").fetchone():
                    print('本地同步记录', src.execute('SELECT version FROM platform_core_sharedbaseline').fetchall())
        return
    if action in ('preview', 'check', 'export'):
        require(db.is_file(), '未初始化，先运行 --init-only。')
    if args.db_restore or args.db_build:
        require(db.is_file(), '未初始化，先运行 --init-only。')
    if action == 'startup' and not (args.init_only or args.test) and not args.db_clone:
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', args.port))
    if not PY.is_file():
        require(not ENV.exists(), '.venv 不完整或平台不匹配，请先移走旧环境。')
        venv.create(ENV, with_pip=True)
    for key in ('PYTHONHOME', 'PYTHONPATH', 'DJANGO_SETTINGS_MODULE', 'POC_SECRET_KEY'):
        os.environ.pop(key, None)
    os.environ['PYTHONUTF8'] = '1'
    if Path(sys.prefix).resolve() != ENV:
        return run('-I', 'team_start.py', *sys.argv[1:])
    require(sys.prefix != sys.base_prefix, '请使用本项目独立虚拟环境。')
    if not dependencies():
        wheels = os.getenv('POC_WHEELS')
        flags = ['--no-index', '--find-links', str(Path(wheels).resolve())] if wheels else []
        print('安装锁定依赖', '离线' if wheels else '需要访问 Python 包源', flush=True)
        run('-m', 'pip', '--disable-pip-version-check', 'install', *flags, '-r', 'requirements.txt')
        require(dependencies(), '锁定依赖版本不匹配。')
    run('-m', 'pip', '--disable-pip-version-check', 'check')
    os.environ['POC_DB_PATH'] = ':memory:' if args.test else str(db)
    os.environ['POC_TEAM_PORT'] = str(args.port)
    if args.test:
        run('manage.py', 'dev04_master_workbooks')
        return run('manage.py', 'test', '--noinput', '-v', '2')
    if action == 'preview':
        return run('manage.py', 'team_data', 'preview', *options)
    if args.db_clone:
        return clone_profile(folder, db, marker)
    if args.db_restore:
        return restore_profile(folder, db, marker, args.confirm_restore)
    if args.db_build:
        require(args.confirm_synthetic,
                '需人工确认来源为已批准的合成演示数据：加 --confirm-synthetic')
        return run('manage.py', 'demo_database', 'build', '--confirm-synthetic')
    if action in ('startup', 'sync'):
        used_snapshot = action == 'startup' and not db.exists() and init_from_snapshot(folder, db, marker)
        if db.exists():
            from contextlib import closing
            with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as src:
                if not src.execute("SELECT 1 FROM sqlite_master WHERE name='platform_core_sharedbaseline'").fetchone():
                    backup(db)
        folder.mkdir(parents=True, exist_ok=True)
        if not marker.exists():
            with marker.open('x', encoding='utf-8') as file:
                file.write(MARK)
        require(marker.read_text(encoding='utf-8') == MARK, '环境标识不匹配。')
        run('manage.py', 'migrate', '--noinput')
        if used_snapshot:
            try:
                run('manage.py', 'team_data', 'check')
            except subprocess.CalledProcessError:
                print('标准快照与当前代码或共享数据不一致，改为从 demo_data 重新生成。', flush=True)
                for path in (db, marker):
                    if path.exists():
                        path.unlink()
                folder.mkdir(parents=True, exist_ok=True)
                with marker.open('x', encoding='utf-8') as file:
                    file.write(MARK)
                run('manage.py', 'migrate', '--noinput')
                run('manage.py', 'team_data', 'startup', *options)
                used_snapshot = False
            if used_snapshot and args.init_only:
                return
        else:
            run('manage.py', 'team_data', action, *options)
    else:
        run('manage.py', 'migrate', '--check')
        run('manage.py', 'team_data', action, *options)
    if args.init_only or action != 'startup':
        return
    title = '妙可蓝多 · 业务工作簿演示' if args.profile == 'milkground' else '妙可蓝多 · 团队模拟' if args.profile == 'milkdemo' else '合成演示数据'
    print(f'OnePlan {title} http://127.0.0.1:{args.port}/  Ctrl+C 停止', flush=True)
    run('manage.py', 'runserver', f'127.0.0.1:{args.port}', '--noreload')


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except subprocess.CalledProcessError as exc:
        sys.exit(f'步骤失败 {exc.cmd[4:6]}，退出码 {exc.returncode}。请检查上方提示。')
    except (OSError, sqlite3.Error) as exc:
        sys.exit(f'请检查端口、路径权限及本地环境。{exc}')
