from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from platform_core import models as m
from platform_core.management.commands import seed_demo_rich as seed
from platform_core.services import plan_engine as plan, transfer_engine as cold


class ChainTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        seed.generate()
        cls.a = m.DataVersion.objects.get(code='DEMO-RICH-A-V2')
        cls.b = m.DataVersion.objects.get(code='DEMO-RICH-B-V0')

    def matrix(self):
        run, _ = cold.run_transfer(data_version=self.b)
        page = self.client.get(reverse('platform:insights_cold_matrix'), {'version': self.b.pk})
        summary = page.context['summary']
        rec = run.result['reconciliation']
        self.assertEqual((summary['new_ontime'], summary['new_delayed'], summary['unmet'], summary['rate']),
                         (rec['new_ontime'], rec['new_delayed'], rec['final_unmet'], rec['satisfaction_rate']))
        return run

    def test_second_due(self):
        t = m.ZoneDemandTarget.objects.filter(data_version=self.b).order_by('pk').first()
        t.pk = None
        t.demand_date += timedelta(days=1)
        t.due_time += timedelta(days=1)
        t.save()
        self.matrix()

    def test_existing_late(self):
        s = m.SupplyShipment.objects.filter(data_version=self.b).first()
        s.arrival_time = seed.at(10, 9)
        s.save()
        self.assertEqual(self.matrix().result['reconciliation']['existing_delayed'], '15')

    def test_rollback(self):
        m.DemandLine.objects.filter(demand_version__data_version=self.a).update(quantity=90)
        before = m.PlanRun.objects.count()
        with patch.object(plan, 'compute_daily', side_effect=plan.PlanInputError('合成故障')):
            response = self.client.post(reverse('platform:scenario_workspace_recompute'),
                                        {'version': self.a.pk}, follow=True)
        self.assertContains(response, '合成故障')
        self.assertEqual(m.PlanRun.objects.count(), before)

    def test_cross_version(self):
        revision = m.DemandVersion.objects.get(data_version=self.a, version_no='D2')
        plan.run_plan('S&OP', data_version=self.a, selected_demand_version_id=revision.pk)
        response = self.client.get('/', {'version': self.a.pk})
        self.assertEqual(response.context['kpi']['ontime'], '—')
        daily = plan.latest_run(self.a, '日计划')
        self.assertEqual(self.client.get(reverse('platform:run_export', args=[daily.pk])).status_code, 409)
        self.assertTrue(self.client.get(reverse('platform:daily_plan'), {'version': self.a.pk}).context['stale'])

    def test_carry_shipment(self):
        shipment = m.SupplyShipment.objects.filter(data_version=self.b).first()
        t = self.b.zone_targets.get(sku=shipment.sku, zone=shipment.zone)
        t.pk = None
        t.demand_date += timedelta(days=1)
        t.due_time += timedelta(days=1)
        t.save()
        shipment.qty = 120
        shipment.save()
        run, _ = cold.run_transfer(data_version=self.b)
        used = sum(Decimal(d['qty']) for r in run.result['targets'] for d in r['existing_detail']
                   if d.get('doc_no') == shipment.doc_no)
        self.assertEqual(used, 120)

    def test_relay(self):
        for step, gap in enumerate(('0', '100', '0')):
            dv = m.DataVersion.objects.get(code=f'DEMO-RICH-B-T-V{step}')
            run = cold.latest_transfer_run(dv)
            self.assertEqual(cold.validate_transfer_run(run), [])
            self.assertEqual(run.result['reconciliation']['final_unmet'], gap)
            self.assertEqual(sum(Decimal(x['qty']) for x in run.result['segments']), 2*(100-int(gap)))
            for trip in run.result['trip_loads']:
                for unit in ('kg', 'm3'):
                    self.assertLessEqual(Decimal(trip['used_'+unit]), Decimal(trip['capacity_'+unit]))
            page = self.client.get(reverse('platform:insights_cold_flow'), {'version': dv.pk})
            self.assertContains(page, '未赶上二程' if step == 1 else '衔接时间充足')
            balances = self.client.get(reverse('platform:cold_batches'), {'version': dv.pk})
            self.assertEqual(sum(b['balance'] for b in balances.context['batch_rows']), int(gap))

    def test_repeat(self):
        before = list(m.PlanRun.objects.values_list('id', flat=True))
        for _ in range(2):
            self.client.post(reverse('platform:scenario_workspace_recompute'), {'version': self.a.pk})
        self.assertEqual(list(m.PlanRun.objects.values_list('id', flat=True)), before)
