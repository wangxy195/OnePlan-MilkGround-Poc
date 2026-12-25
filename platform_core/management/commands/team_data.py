"""Read, synchronize or propose a scoped update of the reviewed team pack."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from platform_core import models as m
from platform_core.services.team_data import (
    DETAIL, LABEL, MASTER, PRESETS, encode, files, key, read, require, scope, snapshot, validate,
)
from platform_core.services.team_sync import sync
from team_start import MARK, backup

ROOT = Path(settings.BASE_DIR)
STAGE = """
import django, json, sys
django.setup()
from django.core.management import call_command
from platform_core.services.team_sync import rebuild
call_command('migrate', interactive=False, verbosity=0)
print(json.dumps(rebuild(json.load(sys.stdin))))
"""


def propose(data, selected, masters, promote, label):
    require(selected or masters or promote, '必须明确选择场景或主数据业务键')
    require(set(selected) <= data['DataVersion'].keys(), '仅允许现有共享场景')
    codes = list(data['DataVersion'])
    if promote:
        require(re.fullmatch(r'DRILL-[0-9]+(?:-[0-9]+)?', promote)
                and re.fullmatch(r'S[A-Z0-9]{1,9}', label), '需指定直接副本和 S 开头的共享编号')
        codes.append(promote)
    local, _ = snapshot(codes)
    for item in masters:
        n, _, k = item.partition(':')
        require(n in MASTER and k in local[n], '主数据键无效')
        data[n][k] = local[n][k]
    for code in selected:
        require(code in local['DataVersion'], '本地缺少指定版本')
        for n in DETAIL:
            data[n] = {k: r for k, r in data[n].items() if scope(n, k) != code}
            data[n].update({k: r for k, r in local[n].items() if scope(n, k) == code})
    if promote:
        dv = local['DataVersion'].get(promote)
        require(dv and dv['source'] in PRESETS and
                local['Scenario'][promote]['source'] == dv['source'], '来源必须是已批准预设')
        case = data['DataVersion'][dv['source']]['simulation_code']
        code = case + '-' + label
        require(code not in data['DataVersion'] and not m.DataVersion.objects.filter(code=code).exists(),
                '共享编号已占用')
        title = f'{code} 共享模拟（{LABEL}）'
        dv.update(name=title, code=code, scenario=code, simulation_code=case,
                  simulation_version=label, notes=LABEL)
        local['Scenario'][promote].update(title=title, version=code, inputs={'source': LABEL}, baseline=False)
        for n in DETAIL:
            for k, row in local[n].items():
                if scope(n, k) != promote:
                    continue
                for field in ('data_version', 'demand_version', 'parent_version', 'profile', 'split_profile'):
                    if row.get(field) and row[field].split('/')[0] == promote:
                        row[field] = code + row[field][len(promote):]
                if row.get('data_nature') == '演示假设' and row.get('source') == '场景调整工作区':
                    row.update(data_nature='合成数据', source=LABEL)
                if 'note' in row:
                    row['note'] = ''
                data[n][key(n, row)] = row
    validate(data)


def export(folder, data, meta, args):
    version = args['dataset']
    require(args['approve_synthetic'] and re.fullmatch(r'\d+\.\d+\.\d+', version)
            and tuple(map(int, version.split('.'))) > tuple(map(int, meta['dataset'].split('.'))),
            '需人工确认合成来源并指定递增数据版本')
    dest = folder / ('proposal-' + version)
    require(not dest.exists(), '草案已存在，请先核对')
    with transaction.atomic():
        propose(data, args['scene'], args['master'], args['promote'], args['label'])
    # Rebuild from the proposed inputs only, never using the author's cached results.
    env = dict(os.environ, POC_DB_PATH=':memory:', DJANGO_SETTINGS_MODULE='config.settings')
    proc = subprocess.run([sys.executable, '-s', '-X', 'utf8', '-c', STAGE], cwd=ROOT, env=env,
                          input=encode(data), text=True, encoding='utf-8', capture_output=True)
    require(proc.returncode == 0, '独立内存库业务校验或计算失败，未导出')
    payload = files(data, version, json.loads(proc.stdout))
    with TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp) / 'pack'
        stage.mkdir()
        for name, raw in payload.items():
            (stage / name).write_bytes(raw)
        read(stage)
        stage.rename(dest)
    print('待人工复核的合成草案', dest)


class Command(BaseCommand):
    help = '共享合成数据预览、同步、核验、定向导出'

    def add_arguments(self, parser):
        parser.add_argument('action', choices=['preview', 'sync', 'startup', 'check', 'export'])
        parser.add_argument('--package', default='demo_data')
        parser.add_argument('--scene', action='append', default=[])
        parser.add_argument('--master', action='append', default=[])
        for arg in ('promote', 'label', 'dataset'):
            parser.add_argument('--' + arg, default='')
        parser.add_argument('--resolve', choices=['shared', 'local'])
        for arg in ('approve-synthetic', 'confirm-delete', 'confirm-overwrite'):
            parser.add_argument('--' + arg, action='store_true')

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
        print('SQLite', db)
        package = ROOT / args['package']
        require(package.resolve() == package and (package == ROOT / 'demo_data' or
                (package.is_relative_to(ROOT / '.oneplan') and
                 re.fullmatch(r'proposal-\d+\.\d+\.\d+', package.name))), '数据包路径超出授权范围')
        require(action == 'sync' or not (args['resolve'] or args['confirm_delete'] or args['confirm_overwrite']),
                '仅 sync 可以解决冲突')
        require(args['resolve'] != 'shared' or args['confirm_overwrite'], '接收共享冲突需 --confirm-overwrite')
        try:
            data, meta, results = read(package)
            if action == 'export':
                return export(folder, data, meta, args)
            if sync(data, meta, results, action, args['resolve'], args['confirm_delete'], lambda: backup(db)):
                raise CommandError('无冲突内容已同步，仍有冲突或删除待确认，请预览')
        except CommandError:
            raise
        except Exception as exc:
            raise CommandError(f'同步或校验失败，未提交输入。请检查字段、依赖、版本及计算条件 ({type(exc).__name__})') from exc
