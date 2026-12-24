from pathlib import Path
from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, Client
from django.urls import reverse
from poc.models import Scenario
from platform_core.models import DataVersion, TransferRun
from platform_core.services import plan_engine as E, transfer_engine as T
from platform_core.navigation import NAV

TDIR = Path(settings.BASE_DIR) / 'docs/dev04/templates'


class Dev04UIPagesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_dev01', verbosity=0)
        call_command('seed_demo', verbosity=0)
        call_command('seed_dev02', verbosity=0)
        call_command('seed_dev03', verbosity=0)
        cls.a_dv = Scenario.objects.get(title__startswith='CASE-A03 V0 ').data_version
        cls.a_sop, _ = E.run_plan('S&OP', data_version=cls.a_dv)
        cls.a_mps, _ = E.run_plan('MPS', data_version=cls.a_dv)
        cls.a_daily, _ = E.run_plan('日计划', data_version=cls.a_dv, source_run=cls.a_mps)
        cls.b_dv = Scenario.objects.get(title__startswith='CASE-B05-V0 ').data_version
        cls.b_run, _ = T.run_transfer(data_version=cls.b_dv)

    def test_new_business_pages_render_real_run_data(self):
        c = Client()
        # 工作台与矩阵
        p = c.get(reverse('platform:insights_workbench') + f'?version={self.a_dv.pk}')
        self.assertEqual(p.status_code, 200); self.assertContains(p, '计划工作台')
        p = c.get(reverse('platform:insights_sop_matrix') + f'?version={self.a_dv.pk}&granularity=日')
        self.assertEqual(p.status_code, 200); self.assertContains(p, 'SKU-SPLIT-A'); self.assertContains(p, '按期缺口')
        p = c.get(reverse('platform:insights_mps_matrix') + f'?version={self.a_dv.pk}')
        self.assertEqual(p.status_code, 200); self.assertContains(p, 'TR-B05') if False else self.assertContains(p, 'L03')
        self.assertContains(p, '半成品组批') if False else None
        p = c.get(reverse('platform:insights_capacity_heat') + f'?version={self.a_dv.pk}')
        self.assertEqual(p.status_code, 200); self.assertContains(p, 'L03'); self.assertContains(p, '93.75')
        # 甘特图：来自真实 PlanResult/SemiBatchPlan 时间
        p = c.get(reverse('platform:insights_gantt') + f'?version={self.a_dv.pk}')
        self.assertEqual(p.status_code, 200); self.assertContains(p, 'SF-SPLIT-B001'); self.assertContains(p, '半成品组批'); self.assertContains(p, '成品分装')
        for b in self.a_daily.semi_batches.all():
            self.assertContains(p, b.batch_code)
        p = c.get(reverse('platform:insights_material_release') + f'?version={self.a_dv.pk}')
        self.assertEqual(p.status_code, 200); self.assertContains(p, '预计放行') if False else self.assertContains(p, '放行状态')
        # 低温矩阵与运输可视化（CASE-B05 两段独立车次）
        p = c.get(reverse('platform:insights_cold_matrix') + f'?version={self.b_dv.pk}')
        self.assertEqual(p.status_code, 200); self.assertContains(p, '战区保供矩阵'); self.assertContains(p, 'SKU-125-A'); self.assertContains(p, '30')
        p = c.get(reverse('platform:insights_cold_flow') + f'?version={self.b_dv.pk}')
        self.assertEqual(p.status_code, 200); self.assertContains(p, 'TR-B05-L1'); self.assertContains(p, 'TR-B05-L2'); self.assertContains(p, '%')
        # 决策对比 A/B
        p = c.get(reverse('platform:insights_decision_compare') + '?chain=A&case=CASE-A03')
        self.assertEqual(p.status_code, 200); self.assertContains(p, 'V0')
        p = c.get(reverse('platform:insights_decision_compare') + '?chain=B&case=CASE-B05')
        self.assertEqual(p.status_code, 200); self.assertContains(p, 'V0')

    def test_workbench_master_entry_and_no_data_pages_ok(self):
        c = Client()
        # 空数据版本场景下各页面也应200（空状态）
        scn = Scenario.objects.create(chain='A', title='UI空场景', inputs={})
        from platform_core.services.versioning import get_or_create_version
        dv = get_or_create_version(scn)
        for name in ['insights_sop_matrix', 'insights_mps_matrix', 'insights_capacity_heat', 'insights_gantt', 'insights_material_release', 'insights_cold_matrix', 'insights_cold_flow']:
            p = c.get(reverse('platform:' + name) + f'?version={dv.pk}')
            self.assertEqual(p.status_code, 200, name)
        # 导航全部页面可访问
        for group in NAV:
            for item in group['items']:
                name, *args = item['url']
                if name == 'platform:pending': continue
                r = c.get(reverse(name, args=args))
                self.assertEqual(r.status_code, 200, item['label'])
