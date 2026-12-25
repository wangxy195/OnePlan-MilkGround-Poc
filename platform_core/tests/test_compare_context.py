from html import unescape
import re
from urllib.parse import parse_qs, urlsplit

from django.urls import reverse

from poc.models import Scenario
from platform_core.models import ZoneDemandTarget
from platform_core.services.versioning import clone_scenario_data, get_or_create_version
from platform_core.tests.test_dev03 import Dev03Base


class CompareContextTests(Dev03Base):
    def links(self, dv, chain='B'):
        view = 'cold_workspace' if chain == 'B' else 'scenario_workspace'
        page = self.client.get(reverse('platform:' + view), {'version': dv.pk})
        self.assertEqual(page.status_code, 200)
        doc = page.content.decode()
        menu = re.search(r'<a [^>]*href="([^"]+)"[^>]*title="方案对比"', doc)
        button = re.search(r'<a [^>]*href="([^"]+)"[^>]*>方案对比</a>', doc)
        self.assertIsNotNone(menu)
        self.assertIsNotNone(button)
        return unescape(menu[1]), unescape(button[1])

    def follow_link(self, link, dv, chain, case):
        page = self.client.get(link)
        self.assertEqual(page.status_code, 200)
        ctx = page.context
        self.assertEqual((ctx['top_chain'], ctx['chain'], ctx['case']), (chain, chain, case))
        self.assertEqual(ctx['top_dv'], dv)
        self.assertContains(page, dv.code)
        if chain == 'B':
            self.assertContains(page, f'{dv.code} <span class="badge">当前版本</span>')
        rows = {e['dv'].pk: e for e in ctx['entries']}
        self.assertIn(dv.pk, rows)
        return page, rows

    def test_b04_menu_and_workspace_without_run(self):
        dv = self.dv('CASE-B04', 'V0')
        menu, button = self.links(dv)
        self.assertEqual(menu, button)
        for link in (menu, button):
            page, rows = self.follow_link(link, dv, 'B', 'CASE-B04')
            self.assertIsNone(rows[dv.pk]['trun'])
            self.assertContains(page, '<b>未计算</b>', html=True)
            self.assertNotContains(page, 'CASE-A03')

    def test_b04_recomputed_copy_and_stale_result(self):
        src = self.dv('CASE-B04', 'V0')
        sc = Scenario.objects.create(chain='B', title='调拨副本', inputs={}, source=src.scenario)
        dv = clone_scenario_data(src.scenario, sc)
        old = self.run_case(dv)
        target = ZoneDemandTarget.objects.get(data_version=dv)
        target.target_qty = target.demand_qty = 80
        target.save()
        dv.revision += 1
        dv.save()
        menu, button = self.links(dv)
        self.assertEqual(menu, button)
        self.assertEqual(parse_qs(urlsplit(menu).query)['drill'], [str(dv.pk)])
        page, rows = self.follow_link(menu, dv, 'B', 'CASE-B04')
        self.assertIsNone(rows[dv.pk]['trun'])
        self.assertNotContains(page, f'计算批次 #{old.pk}</span>')
        self.assertContains(page, '已过期，请重新计算')
        new = self.run_case(dv)
        self.assertNotEqual(old.pk, new.pk)
        for link in self.links(dv):
            page, rows = self.follow_link(link, dv, 'B', 'CASE-B04')
            self.assertIn(src.pk, rows)
            self.assertEqual(rows[dv.pk]['trun'], new)
            self.assertEqual(rows[dv.pk]['rec']['suggested_total'], '80')
            self.assertContains(page, f'计算批次 #{new.pk}</span>')

    def test_a_workspace_and_menu_after_b(self):
        self.links(self.dv('CASE-B04', 'V0'))
        sc = Scenario.objects.create(chain='A', title='集成生产计划基准', inputs={})
        dv = get_or_create_version(sc)
        dv.simulation_code = 'MASTER-A'
        dv.simulation_version = 'V0'
        dv.save()
        for link in self.links(dv, 'A'):
            page, rows = self.follow_link(link, dv, 'A', 'MASTER-A')
            self.assertEqual(rows[dv.pk]['version'], 'V0')
            self.assertNotContains(page, 'CASE-B04')
