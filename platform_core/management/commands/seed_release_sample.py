"""初始化 OnePlan 标准合成样例（幂等、仅新增缺失数据，不删除或覆盖已有业务数据）。

内容：基础主数据/规则 + S&OP/MPS/日计划与低温调拨样例 + 六个正式样例版本：
集成生产计划 SCN-0040/0041/0042（基准/变更/调整方案），
低温供应计划 SCN-0037/0038/0039（基准/变更/调整方案）。
所有数据均为合成数据/演示假设，不含任何客户真实经营数据。
"""
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from poc.models import Scenario
from platform_core.models import DataVersion
from platform_core.services.importer import preview_upload, confirm_import
from platform_core.services import plan_engine as E, transfer_engine as T


GROUPS = {
    'A': {
        'sim': 'MASTER-A', 'domain': '集成生产计划',
        'versions': [('V0', 'SCN-0040', '基准方案'), ('V1', 'SCN-0041', '变更方案'), ('V2', 'SCN-0042', '调整方案')],
        'template': 'MASTER-A_{ver}.xlsx',
    },
    'B': {
        'sim': 'MASTER-B', 'domain': '低温供应计划',
        'versions': [('V0', 'SCN-0037', '基准方案'), ('V1', 'SCN-0038', '变更方案'), ('V2', 'SCN-0039', '调整方案')],
        'template': 'MASTER-B_{ver}.xlsx',
    },
}


class Command(BaseCommand):
    help = 'Initialize OnePlan synthetic standard sample data (idempotent; never overwrites existing business data).'

    def handle(self, *args, **options):
        # 1) 基础数据、规则与既有合成案例（均为幂等 get_or_create，不清库）
        for cmd in ('seed_dev01', 'seed_demo', 'seed_dev02', 'seed_dev03'):
            call_command(cmd, verbosity=0)

        # 2) 生成标准样例 Excel 工作簿（若缺失；输出目录在工程内，文件不入 Git）
        tdir = Path(settings.BASE_DIR) / 'docs/dev04/templates'
        needed = [g['template'].format(ver=ver) for g in GROUPS.values() for ver, _c, _l in g['versions']]
        if any(not (tdir / name).exists() for name in needed):
            call_command('dev04_master_workbooks', verbosity=0)

        cutoff = timezone.make_aware(datetime(2026, 12, 7, 0, 0))
        created_versions = []
        skipped = []
        for chain, g in GROUPS.items():
            for ver, code, label in g['versions']:
                existing = DataVersion.objects.filter(code=code, is_reference=False).first()
                if existing is not None:
                    skipped.append(code)
                    continue
                title = f"{g['domain']}－{label}（样例）"
                scn = Scenario.objects.create(chain=chain, title=title, baseline=False, inputs={})
                dv = DataVersion.objects.create(
                    scenario=scn, code=code, name=title, simulation_code=g['sim'], simulation_version=ver,
                    demo_rules_enabled=True, decision_cutoff=cutoff, revision=1,
                    notes='OnePlan 合成标准样例（不含客户真实数据）')
                wb_path = tdir / g['template'].format(ver=ver)
                job = preview_upload(wb_path.name, wb_path.read_bytes(), dv)
                if job.status != 'preview':
                    raise RuntimeError(f'{code} 样例导入预校验失败: {job.errors[:3]}')
                confirm_import(job)
                if chain == 'A':
                    sop, _ = E.run_plan('S&OP', data_version=dv)
                    mps, _ = E.run_plan('MPS', data_version=dv)
                    daily, _ = E.run_plan('日计划', data_version=dv, source_run=mps)
                    created_versions.append(f'{code} {ver} → S&OP#{sop.pk}/MPS#{mps.pk}/日计划#{daily.pk}')
                else:
                    run, _ = T.run_transfer(data_version=dv)
                    created_versions.append(f'{code} {ver} → 调拨#{run.pk}')
        self.stdout.write(self.style.SUCCESS(
            'OnePlan synthetic sample ready. '
            f'created={len(created_versions)} {created_versions}; kept={skipped}. '
            'All data are synthetic/demo assumptions; existing database records were not overwritten or deleted.'))
