"""PRODUCT-UX-02：统一业务上下文（全局场景/计划版本与页面 DataVersion 一致）、A/B 记忆、默认正式版本组与导航。"""
import re
from django.core.management import call_command
from django.test import TestCase, Client
from django.urls import reverse
from poc.models import Scenario
from platform_core.models import DataVersion
from platform_core.services.versioning import get_or_create_version
from platform_core.navigation import NAV

CODES = {'A': ['SCN-0040', 'SCN-0041', 'SCN-0042'], 'B': ['SCN-0037', 'SCN-0038', 'SCN-0039']}
VERS = ['V0', 'V1', 'V2']


class ProductUx2ContextTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        for name in ('seed_dev01', 'seed_demo', 'seed_dev02', 'seed_dev03'):
            call_command(name, verbosity=0)
        cls.formal = {}
        for chain, codes in CODES.items():
            for code, ver in zip(codes, VERS):
                scn = Scenario.objects.create(chain=chain, title=f'UX02 正式样例 {code}', inputs={})
                dv = DataVersion.objects.create(
                    scenario=scn, code=code, name=f'UX02 {code}',
                    simulation_code='MASTER-A' if chain == 'A' else 'MASTER-B',
                    simulation_version=ver, demo_rules_enabled=True)
                cls.formal[(chain, ver)] = dv
        old_scn = Scenario.objects.create(chain='A', title='UX02 历史版本样例', inputs={})
        old_dv = DataVersion.objects.create(
            scenario=old_scn, code='SCN-0036', name='UX02 历史版本', simulation_code='MASTER-A',
            simulation_version='V2', demo_rules_enabled=True)
        cls.old_dv = old_dv

    def _assert_page_ctx(self, resp, expected_dv):
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['dv'].pk, expected_dv.pk)
        self.assertEqual(resp.context['top_dv'].pk, expected_dv.pk)
        html = resp.content.decode()
        self.assertIn(f'<option value="{expected_dv.pk}" selected>', html)
        self.assertIn(expected_dv.code, html)

    def test_default_pages_use_formal_current_group_and_not_old_version(self):
        c = Client()
        pages = [
            '/', reverse('platform:sop_balance'), reverse('platform:mps_plan'),
            reverse('platform:mps_capacity'), reverse('platform:daily_plan'),
            reverse('platform:scenario_workspace'), reverse('platform:insights_sop_matrix'),
            reverse('platform:insights_mps_matrix'), reverse('platform:insights_capacity_heat'),
            reverse('platform:insights_gantt'), reverse('platform:insights_material_release'),
        ]
        for url in pages:
            r = c.get(url)
            self._assert_page_ctx(r, self.formal[('A', 'V2')])
            # 明确不使用测试/旧 DEV 演示版本（SCN-0005）
            self.assertNotIn('SCN-0005', r.content.decode())
        # 显式历史版本可内部查询，但不改变默认正式版本组
        r = c.get(reverse('platform:insights_sop_matrix') + f'?version={self.old_dv.pk}')
        self.assertEqual(r.status_code, 200); self.assertEqual(r.context['dv'].pk, self.old_dv.pk)
        self.assertEqual(r.context['top_dv'].pk, self.old_dv.pk)
        r = c.get('/')
        self._assert_page_ctx(r, self.formal[('A', 'V2')])
        # B 链默认正式版本 SCN-0039（不是旧 CASE-B / 最大 ID 推定）
        r = c.get(reverse('platform:insights_cold_flow'))
        self._assert_page_ctx(r, self.formal[('B', 'V2')])
        r = c.get(reverse('platform:cold_workspace'))
        self._assert_page_ctx(r, self.formal[('B', 'V2')])

    def test_ab_memory_filters_and_domain_switch(self):
        c = Client()
        a1, b1 = self.formal[('A', 'V1')], self.formal[('B', 'V1')]
        r = c.get(reverse('platform:insights_workbench') + f'?version={a1.pk}')
        self._assert_page_ctx(r, a1)
        # 工作台进入 S&OP / MPS / 产能 / 工厂排产 / 物料 / 模拟调整保持当前版本
        for url in [reverse('platform:sop_balance'), reverse('platform:mps_plan'),
                    reverse('platform:insights_capacity_heat'), reverse('platform:insights_gantt'),
                    reverse('platform:insights_material_release'), reverse('platform:scenario_workspace')]:
            self._assert_page_ctx(c.get(url), a1)
        # 查询筛选不丢失版本上下文
        r = c.get(reverse('platform:insights_sop_matrix') + '?granularity=月&sku=SKU-125-A')
        self._assert_page_ctx(r, a1)
        r = c.get(reverse('platform:insights_sop_matrix') + '?granularity=周')
        self._assert_page_ctx(r, a1)
        # 显式进入 B 链并记忆 B 版本，不覆盖 A 链记忆
        r = c.get(reverse('platform:insights_cold_flow') + f'?version={b1.pk}')
        self._assert_page_ctx(r, b1)
        self.assertIn('低温供应计划', r.content.decode())
        self._assert_page_ctx(c.get(reverse('platform:sop_balance')), a1)
        r = c.get(reverse('platform:insights_workbench') + '?chain=B')
        self._assert_page_ctx(r, b1)
        r = c.get(reverse('platform:insights_workbench') + '?chain=A')
        self._assert_page_ctx(r, a1)
        # 全平台仅顶部一个计划版本选择器
        for url in [reverse('platform:insights_sop_matrix'), reverse('platform:scenario_workspace'),
                    reverse('platform:cold_workspace'), reverse('platform:insights_mps_matrix')]:
            html = c.get(url).content.decode()
            self.assertEqual(len(re.findall(r'<select[^>]*name="version"', html)), 1, url)
        # 显式错误业务域版本：A 页面不读取 B 版本，回退当前 A 记忆
        r = c.get(reverse('platform:sop_balance') + f'?version={b1.pk}')
        self._assert_page_ctx(r, a1)

    def test_copy_enters_new_scenario_and_original_unchanged(self):
        c = Client()
        a1 = self.formal[('A', 'V1')]
        before_rev = DataVersion.objects.get(pk=a1.pk).revision
        r = c.post(reverse('platform:scenario_copy'), {'source_version': a1.pk, 'new_title': '模拟复制验证方案'})
        self.assertEqual(r.status_code, 302)
        new_dv = DataVersion.objects.select_related('scenario').get(scenario__title='模拟复制验证方案')
        self.assertEqual(r['Location'], reverse('platform:scenario_workspace') + f'?version={new_dv.pk}')
        page = c.get(r['Location'])
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context['dv'].pk, new_dv.pk)
        self.assertEqual(page.context['top_dv'].pk, new_dv.pk)
        self.assertEqual(new_dv.source_id, a1.pk)
        self.assertEqual(DataVersion.objects.get(pk=a1.pk).revision, before_rev)

    def test_new_navigation_and_compat_routes(self):
        c = Client()
        labels = [item['label'] for group in NAV for item in group['items']]
        for label in ('计划工作台', '供需平衡', '主生产计划', '产能分析', '工厂排产', '运输计划', '方案管理', '模拟调整', '方案对比'):
            self.assertIn(label, labels)
        for group in NAV:
            for item in group['items']:
                name, *args = item['url']
                if name == 'platform:pending': continue
                r = c.get(reverse(name, args=args))
                self.assertEqual(r.status_code, 200, item['label'])
        # 兼容历史/详情路由仍然可访问
        for name in ('mps_matrix', 'daily_matrix', 'sop_weekly', 'sop_balance', 'simulation_compare',
                     'cold_compare', 'cold_coverage', 'cold_trips', 'cold_alternatives', 'cold_sources',
                     'cold_shared', 'cold_exceptions', 'runs', 'exceptions'):
            r = c.get(reverse('platform:' + name))
            self.assertEqual(r.status_code, 200, name)
