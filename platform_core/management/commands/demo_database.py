"""Build the reviewed standard SQLite demo snapshot from a managed local database."""
from contextlib import closing
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

import demo_database as dd
from platform_core.services.team_data import read, require, digest, SCHEMA
from team_start import MARK

ROOT = Path(settings.BASE_DIR)


def run_checked(args, env):
    proc = subprocess.run([sys.executable, '-s', '-X', 'utf8', *args], cwd=ROOT, env=env,
                          text=True, encoding='utf-8', capture_output=True)
    if proc.returncode:
        raise CommandError((proc.stdout + proc.stderr)[-1000:].strip() or '命令失败')
    return proc.stdout


def table_counts(db_path):
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True)) as con:
        counts = {}
        for table in dd._tables(con):
            if table.startswith('platform_core_') or table == 'poc_scenario':
                counts[table] = con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    return counts


class Command(BaseCommand):
    help = '从受管本地合成库生成经审核的标准 SQLite 演示快照'

    def add_arguments(self, parser):
        parser.add_argument('action', choices=['build'])
        parser.add_argument('--confirm-synthetic', action='store_true')

    def handle(self, action, **args):
        db = Path(connection.settings_dict['NAME'])
        folder = db.parent
        marker = folder / 'demo.version'
        require(connection.vendor == 'sqlite' and db.name == 'demo.sqlite3' and db.resolve() == db
                and folder.parent == ROOT / '.oneplan' and db.is_file() and db.stat().st_nlink == 1
                and marker.is_file() and not marker.is_symlink() and marker.read_text(encoding='utf8') == MARK,
                '只允许本工程启动器管理的合成库')
        with connection.cursor() as cursor:
            cursor.execute('PRAGMA database_list')
            require(any(name == 'main' and Path(file).resolve() == db
                        for _, name, file in cursor.fetchall()), '实际连接与指定 SQLite 不一致')
        require(args['confirm_synthetic'],
                '需人工确认来源为已批准的合成演示数据：加 --confirm-synthetic')
        package = ROOT / 'demo_data'
        data, meta, results = read(package)
        approved = sorted(meta['scenarios'])
        meta_digest = digest(meta)
        build = Path(tempfile.mkdtemp(prefix='.snapshot-build-', dir=ROOT / '.oneplan'))
        try:
            raw = build / 'raw.sqlite3'
            with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as src, \
                    closing(sqlite3.connect(raw)) as out:
                src.backup(out)
            excluded = dd.sanitize_snapshot(raw, approved, ROOT)
            clean = build / 'demo.sqlite3'
            with closing(sqlite3.connect(raw)) as con:
                con.execute('PRAGMA journal_mode=DELETE')
                target = str(clean).replace("'", "''")
                con.execute(f"VACUUM INTO '{target}'")
            raw.unlink()
            (build / 'demo.version').write_text(MARK, encoding='utf-8')
            env = dict(os.environ, POC_DB_PATH=str(clean), DJANGO_SETTINGS_MODULE='config.settings')
            run_checked(['manage.py', 'migrate', '--check'], env)
            run_checked(['manage.py', 'team_data', 'check', '--package', 'demo_data'], env)
            scan = dd.security_scan(clean, approved)
            require(not scan['issues'], '快照安全检查未通过：' + '；'.join(scan['issues']))
            migrations = dd.migration_state(clean, ROOT)
            require(migrations['compatible'] and migrations['current'], '快照迁移状态与当前代码不一致')

            dest_folder = ROOT / 'demo_database'
            dest_folder.mkdir(exist_ok=True)
            dest = dest_folder / dd.DB_FILE
            staging = dest_folder / '.oneplan_demo.tmp'
            shutil.copyfile(clean, staging)
            os.replace(staging, dest)
            sha = dd.file_sha256(dest)
            now = dd.utc_now()
            snapshot = dd.snapshot_version(meta['dataset'])
            counts = table_counts(dest)
            manifest = {
                'snapshot_format': dd.SNAPSHOT_FORMAT,
                'product_version': dd.PRODUCT_VERSION,
                'product_label': dd.PRODUCT_LABEL,
                'schema': SCHEMA,
                'snapshot_version': snapshot,
                'dataset': meta['dataset'],
                'generated_at': now,
                'data_nature': dd.LABEL,
                'sharing_scope': '仅包含经审核的合成演示业务输入及对应真实计算结果；不包含客户真实资料、凭据、登录会话、个人模拟方案、个人调整和临时记录。',
                'source': dd.LABEL,
                'sqlite': {
                    'file': dd.DB_FILE,
                    'size': dest.stat().st_size,
                    'sha256': sha,
                    'journal_mode': 'delete',
                    'integrity_check': 'ok',
                    'foreign_key_check': 'ok',
                },
                'migrations': {
                    'compatible': True,
                    'current': True,
                    'schema': SCHEMA,
                    'applied': migrations['applied'],
                },
                'demo_data': {
                    'dataset': meta['dataset'],
                    'checksum': meta_digest,
                    'files': len(meta['sha256']),
                    'rows': sum(meta['rows'].values()),
                    'scenarios': approved,
                },
                'tables': counts,
                'business': {
                    'input_rows': sum(meta['rows'].values()),
                    'scenarios': approved,
                    'results': results,
                },
                'excluded': {
                    'tables': excluded['tables'],
                    'scenarios': excluded['scenarios'],
                    'reason': '登录会话、导入任务、个人调整记录和个人模拟方案不属于共享范围，已在快照副本中剔除。',
                },
            }
            manifest_path = dest_folder / dd.MANIFEST_FILE
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            (dest_folder / dd.README_FILE).write_text(dd.readme_text(manifest), encoding='utf-8')
            verify = dd.verify(ROOT)
            require(verify['ok'], '生成后校验失败：' + '；'.join(verify['errors']))
            print('标准演示数据库', dest)
            print(dd.format_version(manifest))
            if excluded['scenarios']:
                print('已排除非共享场景', '、'.join(excluded['scenarios']))
            if excluded['tables']:
                print('已排除个人或临时记录', json.dumps(excluded['tables'], ensure_ascii=False))
        finally:
            shutil.rmtree(build, ignore_errors=True)
