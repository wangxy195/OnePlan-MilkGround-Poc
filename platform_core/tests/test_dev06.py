from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse

from platform_core import models as m
from platform_core.management.commands import seed_demo_rich as seed
from platform_core.services import plan_engine as plan, transfer_engine as cold


class AcceptanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        seed.generate()
        cls.a = m.DataVersion.objects.get(code='DEMO-RICH-A-V2')
        cls.b = m.DataVersion.objects.get(code='DEMO-RICH-B-T-V0')

    def test_switch_back(self):
        original = plan.current_chain(self.a)
        for number in ('D2', 'D3', 'D3'):
            version = m.DemandVersion.objects.get(data_version=self.a, version_no=number)
            self.client.post(reverse('platform:scenario_workspace_recompute'),
                             {'version': self.a.pk, 'demand_version': version.pk})
            sop, mps, daily = plan.current_chain(self.a)
            self.assertEqual(sop.selected_demand_version.version_no, number)
            self.assertEqual(mps.selected_demand_version_id, version.pk)
            self.assertEqual(daily.source_run_id, mps.pk)
            self.assertFalse(any(r.stale for r in (sop, mps, daily)))
        self.assertEqual((sop, mps, daily), tuple(original))
        self.assertEqual(self.a.plan_runs.count(), 6)

    def test_leg_two_depart(self):
        self.invalid_window('LEG2', 'depart_window_start', 'depart_time')

    def test_leg_one_receive(self):
        self.invalid_window('LEG1', 'receive_window_start', 'arrival_time')

    def invalid_window(self, leg, field, event):
        old = cold.latest_transfer_run(self.b)
        trip = m.TransportTrip.objects.get(data_version=self.b, trip_code='DEMO-RICH-'+leg)
        setattr(trip, field, getattr(trip, event) + timedelta(minutes=1))
        trip.save()
        run, _ = cold.run_transfer(data_version=self.b)
        self.assertEqual(run.result['reconciliation']['final_unmet'], '100')
        self.assertFalse(run.result['suggestions'])
        self.assertTrue(any('时窗' in v for v in cold.validate_transfer_run(old)))

    def test_csrf(self):
        for name, dv in [('scenario_workspace_recompute', self.a), ('cold_workspace_recompute', self.b)]:
            response = Client(enforce_csrf_checks=True).post(reverse('platform:'+name), {'version': dv.pk})
            self.assertEqual(response.status_code, 403)

    def test_recover_original_trip(self):
        old = cold.latest_transfer_run(self.b)
        trip = m.TransportTrip.objects.get(data_version=self.b, trip_code='DEMO-RICH-LEG2')
        for enabled in (False, True):
            trip.enabled = enabled
            trip.save()
            run, _ = cold.run_transfer(data_version=self.b)
            self.assertEqual(cold.latest_transfer_run(self.b).pk, run.pk)
        self.assertEqual(old.pk, run.pk)

    def test_reject_cross_version_daily(self):
        d2 = m.DemandVersion.objects.get(data_version=self.a, version_no='D2')
        plan.run_plan('S&OP', data_version=self.a, selected_demand_version_id=d2.pk)
        mps = plan.latest_run(self.a, 'MPS')
        with self.assertRaises(plan.PlanStateError):
            plan.run_plan('日计划', data_version=self.a, source_run=mps)
        with self.assertRaises(plan.PlanStateError):
            plan.confirm_run(plan.latest_run(self.a, '日计划'))
