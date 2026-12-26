import re
from decimal import Decimal
from html import unescape
from io import BytesIO
from unittest.mock import patch

from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from platform_core.management.commands import seed_demo_rich as seed
from platform_core import models as m


def url(name, *args):
    return reverse('platform:' + name, args=args)


def links(response, label):
    return [unescape(u) for u in re.findall(r'href="([^"]+)">' + label + '</a>', response.content.decode())]


def book(response):
    return load_workbook(BytesIO(response.content), read_only=True, data_only=True)


class AtomicSeedTests(TestCase):
    def test_failed_compute_leaves_no_input_or_run(self):
        with patch.object(seed.cold, 'run_transfer', side_effect=ValueError('合成失败')):
            with self.assertRaisesRegex(ValueError, '合成失败'):
                seed.generate()
        for model in (m.SKU, m.DataVersion, m.DemandLine, m.PlanRun, m.TransportTrip):
            self.assertFalse(model.objects.exists())
        with self.assertRaises(CommandError):
            seed.generate(check=True)


class RichTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.initial = seed.generate()
        cls.a = m.DataVersion.objects.get(code='DEMO-RICH-A-V2')
        cls.b = m.DataVersion.objects.get(code='DEMO-RICH-B-V0')

    def test_demand_links_totals_filters_and_excel(self):
        page = self.client.get(url('dataset', 'demand-versions'))
        self.assertEqual(page.context['top_dv'], self.a)
        details = links(page, '查看明细')
        self.assertEqual(len(details), 4)
        totals = {}
        for href in details:
            response = self.client.get(href)
            revision = response.context['revision']
            self.assertEqual(revision.data_version, self.a)
            totals[revision.version_no] = response.context['totals'][0]['qty']
            rows = response.context['page_obj'].paginator
            self.assertEqual(rows.count, revision.lines.count())
            self.assertFalse(rows.object_list.exclude(demand_version=revision).exists())
            for diff_url in links(response, '与上一版对比'):
                diff = self.client.get(diff_url).context['diff']
                self.assertEqual(Decimal(diff['total_b']), totals[revision.version_no])
                self.assertEqual(sum(Decimal(x['delta']) for x in diff['rows']), Decimal(diff['delta']))
                self.assertGreater(diff['changed_rows'], 0)
            if revision.version_no == 'D3':
                filtered = self.client.get(href + '&demand_date=2026-12-07&sku__code=DEMO-RICH-S01')
                self.assertEqual(filtered.context['page_obj'].paginator.count, 1)
                data = book(self.client.get(links(filtered, '导出 Excel')[0]))
                self.assertEqual(dict(data['导出说明'].values)['筛选后净需求（箱）'], 130)
                row, = list(data.worksheets[0].values)[1:]
                self.assertEqual(row[:5], (self.a.code, revision.code, 'DEMO-RICH-S01', 'DEMO-RICH-N0', '2026-12-07'))
                self.assertEqual(row[9:11], ('130', 'BOX'))
        self.assertEqual(totals, dict(D0=8470, D1=8470, D2=9420, D3=9400))

    def test_guarantee_empty_uncalculated_and_zero(self):
        from platform_core.services.plan_engine import run_plan

        copy = self.client.post(url('scenario_copy'), {
            'source_version': self.a.pk, 'new_title': '合成演示数据保供状态',
        }, follow=True).context['dv']
        path = url('sop_guarantee') + f'?version={copy.pk}'
        self.assertContains(self.client.get(path), '尚无 S&amp;OP 运行结果')
        lines = m.DemandLine.objects.filter(demand_version__data_version=copy,
                                            demand_version__status='已发布')
        lines.update(quantity=1)
        run, _ = run_plan('S&OP', data_version=copy)
        self.assertGreater(Decimal(run.result['raw']['total_demand']), 0)
        self.assertEqual(run.result['raw']['total_gap'], '0')
        self.assertContains(self.client.get(path), '现行 S&amp;OP 结果无缺口')
        lines.delete()
        run_plan('S&OP', data_version=copy)
        page = self.client.get(path)
        self.assertContains(page, '无需求输入')
        self.assertNotContains(page, '结果无缺口')

    def test_fulfillment_and_stale(self):
        page = self.client.get(url('sop_guarantee'))
        run = page.context['daily']
        self.assertEqual(run.data_version, self.a)
        self.assertEqual(len(run.result['gross_fulfillment']), 84)
        self.assertContains(page, '8146')
        self.assertContains(page, '半成品先后约束/共享产线可用时间窗不足')
        self.assertEqual(run.result['reconciliation']['mps_reconciliation']['frozen_counted_supply'], '50')
        self.assertEqual(len(run.result['semi_batches']), 3)
        data = book(self.client.get(url('run_export', run.pk)))
        summary = dict(data['运行摘要'].values)
        self.assertEqual(summary['数据版本'], self.a.code)
        self.assertEqual(summary['最终未满足量（全需求口径）'], '834')
        m.DemandLine.objects.filter(demand_version=run.source_run.selected_demand_version).update(quantity=90)
        page = self.client.get(url('sop_guarantee'))
        self.assertTrue(page.context['stale'])
        self.assertNotContains(page, '8146')
        with self.assertRaises(CommandError):
            seed.generate()

    def test_competition_load_and_single_constraint_variants(self):
        for case, expected in {
            'B': [(0, 40), (80, 40), (0, 40)],
            'B-Q': [(0, 40), (0, 240), (200, 40)],
        }.items():
            for i, values in enumerate(expected):
                run = m.TransferRun.objects.get(data_version__code=f'DEMO-RICH-{case}-V{i}')
                rec = run.result['reconciliation']
                self.assertEqual((int(rec['delayed_satisfied']), int(rec['final_unmet'])), values)
                allocations = [s for s in run.result['suggestions'] if s['batch_no'] == 'DEMO-RICH-O0-09']
                if values[1] == 240:
                    self.assertFalse(allocations)
                else:
                    self.assertEqual([int(s['qty']) for s in allocations], [80, 80, 40])
                if case == 'B':
                    self.assertEqual(allocations[0]['trip_code'], 'DEMO-RICH-TR01' if i else 'DEMO-RICH-TR00')
                    if i == 0:
                        load = next(t for t in run.result['trip_loads'] if t['trip_code'] == 'DEMO-RICH-TR00')
                        self.assertEqual((load['used_kg'], load['used_m3'], len(load['tasks'])), ('688', '3.58', 4))

    def test_plan_switch_and_release_case(self):
        home = self.client.get(url('insights_workbench'))
        self.assertEqual(len(home.context['formal_versions']), 12)
        self.assertEqual(len(self.client.get(url('risks')).context['rows']), 24)
        self.assertEqual(len(self.client.get(url('insights_sop_matrix')).context['periods']), 4)
        self.assertEqual(len(self.client.get(url('insights_sop_matrix'), {'granularity': '日'}).context['periods']), 28)
        case = m.DataVersion.objects.get(code='DEMO-RICH-B-Q-V1')
        workspace = self.client.get(url('cold_workspace'), {'version': case.pk})
        page = self.client.get(links(workspace, '方案对比')[0])
        self.assertEqual(page.context['case'], 'DEMO-RICH-B-Q')
        self.assertEqual(page.context['entries'][1]['rec']['final_unmet'], '240')
        self.assertEqual(page.context['top_dv'], case)
        flow = self.client.get(url('insights_cold_flow'), {'version': case.pk})
        self.assertContains(flow, '按期满足 960 / 阶段目标')

    def test_copy_recompute_compare_and_repeat(self):
        response = self.client.post(url('scenario_copy'), {'source_version': self.b.pk, 'new_title': '合成演示数据副本'}, follow=True)
        copy = response.context['dv']
        self.assertEqual(copy.source_id, self.b.pk)
        target = m.ZoneDemandTarget.objects.filter(data_version=copy).first()
        self.client.post(url('cold_workspace_apply'), dict(version=copy.pk, action='target_edit',
                         target_id=target.pk, target_qty=110))
        page = self.client.post(url('cold_workspace_recompute'), {'version': copy.pk}, follow=True)
        run = page.context['latest_run']
        self.assertEqual(run.result['reconciliation']['total_target'], '1210')
        compare = self.client.get(links(page, '方案对比')[0])
        self.assertEqual(compare.context['case'], self.b.simulation_code)
        self.assertEqual(compare.context['entries'][-1]['trun'], run)
        menu = {item['id']: item['url'] for g in compare.context['nav_groups'] for item in g['items']}
        for key in ('cold-matrix', 'cold-batches', 'cold-flow', 'cold-results'):
            result = self.client.get(menu[key])
            self.assertEqual(result.context['run'], run)
        data = book(self.client.get(links(result, '导出 Excel')[0]))
        summary = dict(data['运行摘要'].values)
        self.assertEqual((summary['数据版本'], summary['运行编号'], summary['数量单位']), (copy.code, f'#{run.pk}', '箱'))
        self.assertEqual(sum(Decimal(r[9]) for r in list(data['批次分货'].values)[1:]),
                         Decimal(run.result['reconciliation']['suggested_total']))
        self.assertEqual(seed.generate(), self.initial)
        target.refresh_from_db()
        self.assertEqual(target.target_qty, 110)
        self.assertEqual(m.TransferRun.objects.count(), 10)
        self.assertEqual(m.PlanRun.objects.count(), 9)
        self.assertEqual(m.DemandLine.objects.count(), 678)
        self.assertEqual(m.SKU.objects.count(), 12)


    def test_new_a_copy_can_compute_and_stale_result_is_hidden(self):
        page = self.client.post(url('scenario_copy'), {
            'source_version': self.a.pk, 'new_title': 'DEMO-RICH-A-V2 合成演示数据副本',
        }, follow=True)
        copy = page.context['dv']
        self.assertEqual(copy.source_id, self.a.pk)
        self.assertContains(page, '首次计算')
        action = re.search(r'<form method="post" action="([^"]*recompute/)"', page.content.decode())[1]
        first = self.client.post(action, {'version': copy.pk}, follow=True)
        old = first.context['latest_daily']
        self.assertEqual(old.result['reconciliation']['demand_scope']['total_demand'], '9400')
        line = m.DemandLine.objects.get(demand_version__data_version=copy,
                                        demand_version__status='已发布', source='DEMO-RICH-RUSH')
        page = self.client.post(url('scenario_workspace_apply'), {
            'version': copy.pk, 'action': 'demand_edit', 'line_id': line.pk, 'quantity': '970',
        }, follow=True)
        self.assertFalse(page.context['can_export'])
        self.assertEqual(self.client.get(url('run_export', old.pk)).status_code, 409)
        compare = links(page, '方案对比')[0]
        stale = self.client.get(compare)
        self.assertContains(stale, '已过期，请重新计算')
        self.assertIsNone(stale.context['entries'][-1]['daily'])
        current = self.client.post(action, {'version': copy.pk}, follow=True)
        run = current.context['latest_daily']
        self.assertNotEqual(old.pk, run.pk)
        self.assertEqual(self.client.get(compare).context['entries'][-1]['daily'], run)
        self.assertEqual(run.result['reconciliation']['demand_scope']['total_demand'], '9420')
        self.assertEqual(m.DemandLine.objects.get(demand_version__data_version=self.a,
                         demand_version__status='已发布', source=line.source).quantity, 950)
        data = book(self.client.get(links(current, '导出')[0]))
        self.assertEqual(dict(data['运行摘要'].values)['方案名称'], copy.scenario.title)
        self.assertEqual(sum(Decimal(row[4]) for row in list(data['全需求口径保供'].values)[1:]), 9420)
