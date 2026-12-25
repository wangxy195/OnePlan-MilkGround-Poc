"""Bootstrap the local synthetic demo using only this checkout's environment."""
import argparse
from datetime import datetime
from importlib import metadata
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent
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


def main():
    require((3, 12) <= sys.version_info[:2] <= (3, 14), '请使用 Python 3.12–3.14，推荐 3.12。')
    parser = argparse.ArgumentParser()
    parser.add_argument('--profile', default=os.getenv('POC_PROFILE', 'team'))
    parser.add_argument('--port', type=int, default=os.getenv('POC_PORT', '18034'))
    mode = parser.add_mutually_exclusive_group()
    for name in ('init-only', 'check', 'backup', 'test', 'sync', 'preview', 'export', 'status'):
        mode.add_argument('--' + name, action='store_true')
    for name in ('scene', 'master'):
        parser.add_argument('--' + name, action='append', default=[])
    for name in ('package', 'promote', 'label', 'dataset', 'resolve'):
        parser.add_argument('--' + name)
    for name in ('approve-synthetic', 'confirm-overwrite', 'confirm-delete'):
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
    db = folder / 'demo.sqlite3'
    marker = folder / 'demo.version'
    for path in (ENV, DATA, folder, db, marker):
        require(path.resolve() == path and not path.is_symlink(), '拒绝重定向的本地路径 ' + str(path))
    if db.exists():
        require(db.is_file() and db.stat().st_nlink == 1 and marker.is_file()
                and marker.read_text(encoding='utf-8') == MARK, '已有非本工具管理的数据库，请换用新的 --profile。')
    if args.backup:
        return backup(db)
    if args.status:
        import json
        print('SQLite', db, '共享版本', json.loads((ROOT / 'demo_data/manifest.json').read_bytes())['dataset'])
        if db.exists():
            from contextlib import closing
            with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as src:
                if src.execute("SELECT 1 FROM sqlite_master WHERE name='platform_core_sharedbaseline'").fetchone():
                    print('本地同步记录', src.execute('SELECT version FROM platform_core_sharedbaseline').fetchall())
        return
    if action in ('preview', 'check', 'export'):
        require(db.is_file(), '未初始化，先运行 --init-only。')
    if action == 'startup' and not (args.init_only or args.test):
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
    if action in ('startup', 'sync'):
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
    else:
        run('manage.py', 'migrate', '--check')
    run('manage.py', 'team_data', action, *options)
    if args.init_only or action != 'startup':
        return
    print(f'OnePlan 合成演示数据 http://127.0.0.1:{args.port}/  Ctrl+C 停止', flush=True)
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
