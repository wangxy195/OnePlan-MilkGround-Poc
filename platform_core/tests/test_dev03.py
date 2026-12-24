from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

from django.core.management import call_command
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from poc.models import Scenario
from platform_core.models import (
    DataVersion, DemandVersion, ZoneDemandTarget, WarehouseBatchInventory, SupplyShipment,
    TransportTrip, Vehicle, ScenarioVehicleOverride, TransferRun, TransferSuggestion,
    TransferAdjustment, TransferException, SkuTransportProfile, BusinessRule,
)
from platform_core.services import transfer_engine as T
from platform_core.services.plan_inputs import PlanInputError
from platform_core.services.versioning import clone_scenario_data, ensure_reference_version
from platform_core.navigation import NAV

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


class Dev03Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_dev01', verbosity=0)
        call_command('seed_demo', verbosity=0)
        call_command('seed_dev03', verbosity=0)

    def setUp(self):
        self.client = Client()

    def dv(self, case, ver):
        return Scenario.objects.get(title__startswith=f'{case}-{ver} ').data_version

    def run_case(self, dv):
        run, _ = T.run_transfer(data_version=dv)
        return run

    def rec(self, run):
        return run.result['reconciliation']

    def suggestions(self, run):
        return list(run.suggestions.select_related('zone', 'sku', 'source_node', 'trip'))


class CaseReconciliationTests(Dev03Base):
    def test_b01_shared_stock_two_zones_no_over_allocation_and_recovery(self):
        exp = {
            'V0': dict(existing='100', pre='160', sug='130', unmet='30', main='130', bak='0'),
            'V1': dict(existing='100', pre='160', sug='110', unmet='50', main='90', bak='20'),
            'V2': dict(existing='100', pre='160', sug='160', unmet='0', main='130', bak='30'),
        }
        for ver, e in exp.items():
            dv = self.dv('CASE-B01', ver)
            run = self.run_case(dv)
            r = self.rec(run)
            self.assertEqual(r['total_target'], '260')
            self.assertEqual(r['existing_ontime'], e['existing'])
            self.assertEqual(r['pre_net_requirement'], e['pre'])
            self.assertEqual(r['suggested_total'], e['sug'])
            self.assertEqual(r['final_unmet'], e['unmet'])
            self.assertTrue(r['equation_ok'])
            sugs = self.suggestions(run)
            by_src = {}
            for s in sugs:
                by_src[s.source_node.code] = by_src.get(s.source_node.code, Decimal('0')) + s.qty
            self.assertEqual(by_src.get('N-WH02', Decimal('0')), Decimal(e['main']))
            self.assertEqual(by_src.get('N-WH01', Decimal('0')), Decimal(e['bak']))
            # 同一批次净可分余额不被超分
            for batch_no in {s.batch_no for s in sugs}:
                b = WarehouseBatchInventory.objects.get(data_version=dv, batch_no=batch_no)
                used = sum((s.qty for s in sugs if s.batch_no == batch_no), Decimal('0'))
                self.assertLessEqual(used, b.net_available)
            self.assertEqual(T.validate_transfer_run(run), [])
        # V0 具体：A 100 全满足（40既有+100），B 60 缺口共享剩余30 -> 最终缺口30
        run0 = self.run_case(self.dv('CASE-B01', 'V0'))
        per_zone = {}
        for s in self.suggestions(run0):
            per_zone[s.zone.code] = per_zone.get(s.zone.code, Decimal('0')) + s.qty
        self.assertEqual(per_zone, {'Z-A': Decimal('100'), 'Z-B': Decimal('30')})

    def test_b02_main_batch_release_delay_backup_and_expected_supply(self):
        for ver, expected_total, expected_unmet, supply in [('V0', '100', '0', '预计供给'), ('V1', '30', '70', None), ('V2', '100', '0', '预计供给')]:
            dv = self.dv('CASE-B02', ver)
            run = self.run_case(dv)
            r = self.rec(run)
            self.assertEqual(r['total_target'], '100')
            self.assertEqual(r['suggested_total'], expected_total)
            self.assertEqual(r['final_unmet'], expected_unmet)
            sugs = self.suggestions(run)
            if ver in ('V0', 'V2'):
                main = [s for s in sugs if s.source_node.code == 'N-WH02']
                self.assertEqual(main[0].qty, Decimal('70'))
                self.assertEqual(main[0].supply_status, supply)  # 待放行批次按预计供给标记
                self.assertEqual(sum((s.qty for s in sugs if s.source_node.code == 'N-WH01'), Decimal('0')), Decimal('30'))
            else:
                self.assertEqual(len(sugs), 1)
                self.assertEqual(sugs[0].source_node.code, 'N-WH01')
                self.assertEqual(sugs[0].qty, Decimal('30'))
                codes = {e['reason_code'] for e in run.result['exceptions']}
                self.assertIn('EX_BATCH_NOT_RELEASED', codes)
            self.assertEqual(T.validate_transfer_run(run), [])
        # 未放行且无预计放行时间的批次不可发运
        dv = self.dv('CASE-B02', 'V1')
        b = WarehouseBatchInventory.objects.get(data_version=dv, batch_no='B02-MAIN-V1')
        b.expected_release_time = None
        b.release_status = '未放行'
        b.save()
        dv.revision = 2; dv.save()
        run = self.run_case(dv)
        self.assertEqual(self.rec(run)['suggested_total'], '30')
        self.assertIn('EX_BATCH_NOT_RELEASED', {e['reason_code'] for e in run.result['exceptions']})

    def test_b03_multi_sku_pooling_direct_transit_alternatives_and_recovery(self):
        dv0 = self.dv('CASE-B03', 'V0')
        run0 = self.run_case(dv0)
        r0 = self.rec(run0)
        self.assertEqual((r0['total_target'], r0['suggested_total'], r0['new_ontime'], r0['final_unmet']), ('110', '110', '110', '0'))
        sugs0 = self.suggestions(run0)
        by_trip = {}
        for s in sugs0:
            by_trip.setdefault(s.trip.trip_code, {})[s.sku.code] = s.qty
        self.assertEqual(by_trip['TR-B03-POOL'], {'SKU-125-A': Decimal('60'), 'SKU-125-B': Decimal('10')})  # 多SKU拼车
        self.assertEqual(by_trip['TR-B03-SMALL'], {'SKU-125-B': Decimal('31')})
        self.assertEqual(by_trip['TR-B03-TRANSIT-OK'], {'SKU-125-B': Decimal('9')})
        # 同一车次多SKU载重/容积不超限
        loads = {t['trip_code']: t for t in run0.result['trip_loads']}
        self.assertLessEqual(Decimal(loads['TR-B03-POOL']['used_kg']), Decimal(loads['TR-B03-POOL']['capacity_kg']))
        self.assertLessEqual(Decimal(loads['TR-B03-POOL']['used_m3']), Decimal(loads['TR-B03-POOL']['capacity_m3']))
        self.assertEqual(loads['TR-B03-POOL']['used_kg'], '174')
        self.assertEqual(loads['TR-B03-POOL']['used_m3'], '1.39')
        # 中转两段：运输分段2条，最终需求满足量只计一次（9箱，不因两段计18）
        segs = [s for s in run0.result['segments'] if s['trip_code'] == 'TR-B03-TRANSIT-OK']
        self.assertEqual(len(segs), 2)
        self.assertEqual([s['leg_no'] for s in segs], [1, 2])
        self.assertEqual(sum(Decimal(s['qty']) for s in segs), Decimal('18'))
        self.assertEqual(sum(s.qty for s in sugs0 if s.trip.trip_code == 'TR-B03-TRANSIT-OK'), Decimal('9'))
        # 淘汰原因：温区不兼容、中转衔接不足
        codes = {e['reason_code'] for e in run0.result['exceptions']}
        self.assertIn('EX_TEMP_ZONE', codes)
        self.assertIn('EX_TRANSIT_CONNECTION', codes)
        # 候选方案独立快照对比
        alts = {a['name']: a for a in run0.result['alternatives']}
        self.assertEqual(alts['仅P1等车合发']['ontime'], '70')  # 拼车 A60+B10
        self.assertEqual(alts['仅P2小车直发']['ontime'], '30')
        self.assertEqual(alts['仅P3中心仓中转']['ontime'], '75')  # 中转 A60+B15
        self.assertEqual(alts['推荐组合(P1+P2+P3)']['ontime'], '110')
        # V1 车辆停用：真实重新计算，部分恢复并保留真实缺口
        run1 = self.run_case(self.dv('CASE-B03', 'V1'))
        r1 = self.rec(run1)
        self.assertEqual((r1['suggested_total'], r1['final_unmet']), ('107', '3'))
        self.assertIn('EX_VEHICLE_DISABLED', {e['reason_code'] for e in run1.result['exceptions']})
        self.assertNotIn('TR-B03-POOL', {s.trip.trip_code for s in self.suggestions(run1)})
        # V2 恢复：增加小车班次后全量恢复；使用自身输入重新计算
        run2 = self.run_case(self.dv('CASE-B03', 'V2'))
        self.assertEqual((self.rec(run2)['suggested_total'], self.rec(run2)['final_unmet']), ('110', '0'))
        self.assertNotEqual(run2.input_hash, run0.input_hash)
        for run in (run0, run1, run2):
            self.assertEqual(T.validate_transfer_run(run), [])

    def test_b04_vehicle_disabled_reassignment_delay_and_partial_recovery(self):
        exp = {'V0': ('100', '100', '0', '0'), 'V1': ('60', '0', '60', '40'), 'V2': ('90', '30', '60', '10')}
        for ver, (sug, ontime, delayed, unmet) in exp.items():
            run = self.run_case(self.dv('CASE-B04', ver))
            r = self.rec(run)
            self.assertEqual((r['suggested_total'], r['new_ontime'], r['new_delayed'], r['final_unmet']), (sug, ontime, delayed, unmet))
            self.assertTrue(r['equation_ok'])
            if ver == 'V1':
                self.assertIn('EX_VEHICLE_DISABLED', {e['reason_code'] for e in run.result['exceptions']})
            self.assertEqual(T.validate_transfer_run(run), [])

    def test_stage_single_demand_version_pending_rule_and_reference_rejected(self):
        dv = self.dv('CASE-B01', 'V0')
        inputs = T.load_transfer_inputs(data_version=dv)
        self.assertNotIn('R-T-010', inputs['rules'].by_code)  # 待确认规则不参与硬约束
        self.assertEqual([r.code for r in inputs['pending_rules']], ['R-T-010'])
        # 增加互斥阶段目标：不指定阶段时报错，指定后只取单一阶段
        dver = inputs['demand_versions'][0]
        t0 = ZoneDemandTarget.objects.filter(data_version=dv).first()
        ZoneDemandTarget.objects.create(
            data_version=dv, demand_version=dver, zone=t0.zone, target_node=t0.target_node, sku=t0.sku,
            demand_date=t0.demand_date, due_time=t0.due_time, demand_qty=Decimal('50'), target_qty=Decimal('50'),
            stage='阶段一', priority=10, uom=t0.uom, data_nature='合成数据')
        dv.revision = 2; dv.save()
        with self.assertRaises(T.TransferInputError):
            T.run_transfer(data_version=dv)
        run_stage, _ = T.run_transfer(data_version=dv, stage='阶段一')
        self.assertEqual(run_stage.stage, '阶段一')
        self.assertEqual(sum(Decimal(t['target_qty']) for t in run_stage.result['targets']), Decimal('50'))
        # 参考版本禁止计算
        ref = ensure_reference_version()
        with self.assertRaises(T.TransferInputError):
            T.load_transfer_inputs(data_version=ref)
        # 非演示场景不启用演示规则时拒绝
        scn = Scenario.objects.create(chain='A', title='DEV03非演示场景', inputs={})
        from platform_core.services.versioning import get_or_create_version
        ndv = get_or_create_version(scn)
        with self.assertRaises(T.TransferInputError):
            T.run_transfer(data_version=ndv)


class ConstraintAndAdjustmentTests(Dev03Base):
    def test_inbound_stock_dedupe_direct_supply_and_decision_cutoff(self):
        src_scn = Scenario.objects.get(title__startswith='CASE-B01-V0 ')
        new_scn = Scenario.objects.create(chain='A', title='DEV03 在途去重测试克隆', inputs={})
        dv = clone_scenario_data(src_scn, new_scn)
        dv.demo_rules_enabled = True; dv.decision_cutoff = T._dt('2026-12-07 00:00'); dv.save()
        node_a = t0 = ZoneDemandTarget.objects.get(data_version=dv, zone__code='Z-A').target_node
        node_b = ZoneDemandTarget.objects.get(data_version=dv, zone__code='Z-B').target_node
        src_node = node_a.warehouse.factory.nodes.first() if False else None
        from platform_core.models import SupplyNode
        src = SupplyNode.objects.get(code='N-WH02')
        sku = WarehouseBatchInventory.objects.get(data_version=dv, batch_no='B01-MAIN-V0').sku
        # 已计入现货的调拨在途：不得重复抵扣
        SupplyShipment.objects.create(
            data_version=dv, record_type='调拨在途', doc_no='SHP-STOCK', doc_line='1', zone=node_a.zone,
            source_node=src, target_node=node_a, sku=sku, batch_no='B1', qty=Decimal('50'),
            ship_time=T._dt('2026-12-08 08:00'), arrival_time=T._dt('2026-12-10 10:00'), is_in_stock=True,
            business_status='在途', temp_zone='冷藏', data_cutoff=T._dt('2026-12-07 00:00'), data_nature='合成数据')
        # 直发：仅计一次（20箱按期到达战区B）
        SupplyShipment.objects.create(
            data_version=dv, record_type='直发', doc_no='DIRECT-1', doc_line='1', zone=node_b.zone,
            source_node=src, target_node=node_b, sku=sku, batch_no='B2', qty=Decimal('20'),
            ship_time=T._dt('2026-12-08 08:00'), arrival_time=T._dt('2026-12-10 10:00'), is_in_stock=False,
            business_status='在途', temp_zone='冷藏', data_cutoff=T._dt('2026-12-07 00:00'), data_nature='合成数据')
        # 决策截点之后才知道的直发供给（30箱）：不得倒灌
        SupplyShipment.objects.create(
            data_version=dv, record_type='直发', doc_no='DIRECT-FUTURE', doc_line='1', zone=node_b.zone,
            source_node=src, target_node=node_b, sku=sku, batch_no='B3', qty=Decimal('30'),
            ship_time=T._dt('2026-12-08 08:00'), arrival_time=T._dt('2026-12-10 11:00'), is_in_stock=False,
            business_status='在途', temp_zone='冷藏', data_cutoff=T._dt('2026-12-08 00:00'), data_nature='合成数据')
        run = self.run_case(dv)
        r = self.rec(run)
        # Z-A 既有40（在途已计现货50不重复）；Z-B 既有60+直发20=80；截点后30忽略
        self.assertEqual(r['existing_ontime'], '120')
        self.assertEqual(r['pre_net_requirement'], '140')
        self.assertEqual(r['suggested_total'], '130')
        self.assertEqual(r['final_unmet'], '10')
        targets = {t['zone_code']: t for t in run.result['targets']}
        self.assertEqual(targets['Z-A']['existing_ontime'], '40')
        self.assertEqual(targets['Z-B']['existing_ontime'], '80')
        codes = {e['reason_code'] for e in run.result['exceptions']}
        self.assertIn('EX_DEDUPE_IN_STOCK', codes)
        self.assertIn('EX_DECISION_CUTOFF', codes)

    def test_shelf_life_receive_window_capacity_vehicle_overlap_and_no_solution_gap(self):
        # 货龄不足淘汰：克隆 B02 V0，将备选批次有效期改为 12-08（到达12-08 剩余0天<7）
        src_scn = Scenario.objects.get(title__startswith='CASE-B02-V0 ')
        nscn = Scenario.objects.create(chain='A', title='DEV03 货龄测试', inputs={})
        dv = clone_scenario_data(src_scn, nscn)
        dv.demo_rules_enabled = True; dv.decision_cutoff = T._dt('2026-12-07 00:00'); dv.save()
        b = WarehouseBatchInventory.objects.get(data_version=dv, batch_no='B02-BAK')
        b.expiry_date = date(2026, 12, 8); b.save()
        run = self.run_case(dv)
        self.assertEqual(self.rec(run)['suggested_total'], '70')
        self.assertEqual(self.rec(run)['final_unmet'], '30')
        self.assertIn('EX_SHELF_LIFE', {e['reason_code'] for e in run.result['exceptions']})
        # 收货时窗不满足淘汰：克隆 B02 V0，改备选车次收货时窗 10:00-11:00（到达14:00）
        nscn2 = Scenario.objects.create(chain='A', title='DEV03 时窗测试', inputs={})
        dv2 = clone_scenario_data(src_scn, nscn2)
        dv2.demo_rules_enabled = True; dv2.decision_cutoff = T._dt('2026-12-07 00:00'); dv2.save()
        trip = TransportTrip.objects.get(data_version=dv2, trip_code='TR-B02-BAK')
        trip.receive_window_start = T._dt('2026-12-08 10:00'); trip.receive_window_end = T._dt('2026-12-08 11:00'); trip.save()
        run2 = self.run_case(dv2)
        self.assertEqual(self.rec(run2)['suggested_total'], '70')
        self.assertIn('EX_RECEIVE_WINDOW', {e['reason_code'] for e in run2.result['exceptions']})
        # 容量/温区/中转/车辆任务重叠：B03 V0/V1 异常码覆盖
        run_b03 = self.run_case(self.dv('CASE-B03', 'V0'))
        codes = {e['reason_code'] for e in run_b03.result['exceptions']}
        self.assertIn('EX_TEMP_ZONE', codes)
        self.assertIn('EX_TRANSIT_CONNECTION', codes)
        run_b03v1 = self.run_case(self.dv('CASE-B03', 'V1'))
        self.assertIn('EX_CAPACITY', {e['reason_code'] for e in run_b03v1.result['exceptions']})
        # 车辆任务时间重叠：同车辆新增重叠车次
        nscn3 = Scenario.objects.create(chain='A', title='DEV03 车辆重叠测试', inputs={})
        dv3 = clone_scenario_data(Scenario.objects.get(title__startswith='CASE-B03-V0 '), nscn3)
        dv3.demo_rules_enabled = True; dv3.decision_cutoff = T._dt('2026-12-07 00:00'); dv3.save()
        sm = TransportTrip.objects.get(data_version=dv3, trip_code='TR-B03-SMALL')
        chk = self.dv('CASE-B03', 'V0')
        # 新增与 TR-B03-SMALL 同车重叠的车次（绕开唯一约束使用新编码）
        from platform_core.models import TransportRoute, Vehicle
        TransportTrip.objects.create(
            data_version=dv3, route=sm.route, vehicle=sm.vehicle, trip_code='TR-B03-SMALL-OVERLAP',
            depart_time=sm.depart_time - timedelta(minutes=15), arrival_time=sm.arrival_time - timedelta(minutes=15),
            capacity_kg=sm.capacity_kg, capacity_m3=sm.capacity_m3, depart_window_start=sm.depart_window_start,
            depart_window_end=sm.depart_window_end, receive_window_start=sm.receive_window_start,
            receive_window_end=sm.receive_window_end, temp_zones='冷藏', data_cutoff=T._dt('2026-12-07 00:00'), data_nature='合成数据')
        run3 = self.run_case(dv3)
        self.assertIn('EX_VEHICLE_OVERLAP', {e['reason_code'] for e in run3.result['exceptions']})
        # 无解保留缺口：克隆 B04 V1 停用所有车辆 -> 最终未满足100
        nscn4 = Scenario.objects.create(chain='A', title='DEV03 无解测试', inputs={})
        dv4 = clone_scenario_data(Scenario.objects.get(title__startswith='CASE-B04-V1 '), nscn4)
        dv4.demo_rules_enabled = True; dv4.decision_cutoff = T._dt('2026-12-07 00:00'); dv4.save()
        ScenarioVehicleOverride.objects.update_or_create(data_version=dv4, vehicle=Vehicle.objects.get(code='V-B04-BACKUP'), defaults={'enabled': False})
        run4 = self.run_case(dv4)
        self.assertEqual(self.rec(run4)['suggested_total'], '0')
        self.assertEqual(self.rec(run4)['final_unmet'], '100')
        self.assertIn('EX_VEHICLE_DISABLED', {e['reason_code'] for e in run4.result['exceptions']})

    def test_manual_adjustment_versioned_hard_constraint_rejection_and_confirm(self):
        dv = self.dv('CASE-B04', 'V0')
        run = self.run_case(dv)
        sug = run.suggestions.get()
        snap = dict(run.snapshot); res = dict(run.result)
        count = TransferRun.objects.count()
        # 超过阶段目标（100）被拒绝并回滚
        with self.assertRaises(T.TransferStateError):
            T.apply_transfer_adjustment(run, sug, {'qty': '120'}, '超额调整')
        self.assertEqual(TransferRun.objects.count(), count)
        # 调整批次为不存在被拒绝
        with self.assertRaises(T.TransferStateError):
            T.apply_transfer_adjustment(run, sug, {'batch_no': 'NO-SUCH-BATCH'}, '非法批次')
        self.assertEqual(TransferRun.objects.count(), count)
        # 合法调整生成独立子版本，旧运行不变
        adj = T.apply_transfer_adjustment(run, sug, {'qty': '80'}, '合法下调至80')
        child = adj.run
        self.assertNotEqual(child.pk, run.pk)
        self.assertEqual(child.parent_run_id, run.pk)
        self.assertNotEqual(child.input_hash, run.input_hash)
        sug.refresh_from_db(); run.refresh_from_db()
        self.assertEqual(sug.qty, Decimal('100'))
        self.assertEqual(run.result, res)
        self.assertEqual(run.snapshot, snap)
        new_sug = child.suggestions.get()
        self.assertEqual(new_sug.qty, Decimal('80'))
        self.assertEqual(new_sug.weight_kg, Decimal('200.000'))
        self.assertEqual(T.validate_transfer_run(child), [])
        # 旧运行被替代不可确认；新版本可确认
        with self.assertRaises(T.TransferStateError):
            T.confirm_transfer_run(run)
        T.confirm_transfer_run(child)
        child.refresh_from_db()
        self.assertEqual(child.status, '已确认')
        self.assertEqual(child.adjustments.count(), 1)
        # 过期后不可调整/确认/导出
        dv.revision = 2; dv.save()
        self.assertTrue(T.is_transfer_stale(child))
        self.assertEqual(self.client.get(reverse('platform:cold_run_export', args=[child.pk])).status_code, 409)

    def test_workspace_edits_structured_data_stale_and_recompute_v0_readonly(self):
        dv1 = self.dv('CASE-B04', 'V1')
        old = self.run_case(dv1)
        self.assertEqual(old.status, '草稿')
        dv0 = self.dv('CASE-B04', 'V0')
        t0 = ZoneDemandTarget.objects.get(data_version=dv0)
        rev0 = dv0.revision
        resp = self.client.post(reverse('platform:cold_workspace_apply'), {
            'version': dv0.pk, 'action': 'target_edit', 'target_id': t0.pk, 'target_qty': '80', 'priority': '10'})
        self.assertEqual(resp.status_code, 302)
        t0.refresh_from_db(); dv0.refresh_from_db()
        self.assertEqual(t0.target_qty, Decimal('100'))
        self.assertEqual(dv0.revision, rev0)
        # V1 编辑目标数量 -> 旧运行过期
        t1 = ZoneDemandTarget.objects.get(data_version=dv1)
        resp = self.client.post(reverse('platform:cold_workspace_apply'), {
            'version': dv1.pk, 'action': 'target_edit', 'target_id': t1.pk, 'target_qty': '100', 'due_time': '2026-12-10 17:00', 'priority': '10'})
        self.assertEqual(resp.status_code, 302)
        t1.refresh_from_db(); dv1.refresh_from_db()
        self.assertEqual(timezone.localtime(t1.due_time).strftime('%Y-%m-%d %H:%M'), '2026-12-10 17:00')
        self.assertTrue(T.is_transfer_stale(old))
        # 批次编辑：数量/预占/放行时间
        b = WarehouseBatchInventory.objects.get(data_version=dv1, batch_no='B04-MAIN')
        rev = dv1.revision
        resp = self.client.post(reverse('platform:cold_workspace_apply'), {
            'version': dv1.pk, 'action': 'batch_edit', 'batch_id': b.pk, 'qty': '90', 'reserved_qty': '10',
            'frozen_qty': '0', 'release_status': '已放行', 'actual_release_time': '2026-12-09 08:00'})
        self.assertEqual(resp.status_code, 302)
        b.refresh_from_db(); dv1.refresh_from_db()
        self.assertEqual((b.qty, b.reserved_qty, b.net_available), (Decimal('90'), Decimal('10'), Decimal('80')))
        self.assertEqual(dv1.revision, rev + 1)
        # 车次编辑：收货时窗/中转/启用状态/占用容量
        trip = TransportTrip.objects.get(data_version=dv1, trip_code='TR-B04-BACKUP')
        resp = self.client.post(reverse('platform:cold_workspace_apply'), {
            'version': dv1.pk, 'action': 'trip_edit', 'trip_id': trip.pk, 'enabled': '1', 'status': '正常',
            'occupied_kg': '50', 'occupied_m3': '0.5', 'receive_window_start': '2026-12-10 16:00',
            'receive_window_end': '2026-12-10 20:00', 'transit_hours': '0'})
        self.assertEqual(resp.status_code, 302)
        trip.refresh_from_db()
        self.assertEqual(trip.occupied_kg, Decimal('50'))
        self.assertEqual(trip.occupied_m3, Decimal('0.500'))
        # 车辆场景级覆盖：重新启用主车辆（不修改全局 Vehicle.enabled）
        main_v = Vehicle.objects.get(code='V-B04-MAIN')
        self.assertTrue(main_v.enabled)
        resp = self.client.post(reverse('platform:cold_workspace_apply'), {
            'version': dv1.pk, 'action': 'vehicle_edit', 'vehicle_id': main_v.pk, 'enabled': '1'})
        self.assertEqual(resp.status_code, 302)
        ov = ScenarioVehicleOverride.objects.get(data_version=dv1, vehicle=main_v)
        self.assertTrue(ov.enabled)
        # 重新计算生成新运行，旧运行保留过期
        resp = self.client.post(reverse('platform:cold_workspace_recompute'), {'version': dv1.pk})
        self.assertEqual(resp.status_code, 302)
        new_run = T.latest_transfer_run(dv1)
        self.assertNotEqual(new_run.pk, old.pk)
        self.assertFalse(T.is_transfer_stale(new_run))
        self.assertTrue(T.is_transfer_stale(old))
        self.assertTrue(any(s.trip.trip_code == 'TR-B04-MAIN' for s in new_run.suggestions.select_related('trip')))
        page = self.client.get(reverse('platform:cold_workspace') + f'?version={dv1.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '模拟调整')


class PagesAndExcelTests(Dev03Base):
    def test_pages_run_excel_consistency_and_idempotency(self):
        for ver in ('V0', 'V1', 'V2'):
            for case in ('CASE-B01', 'CASE-B02', 'CASE-B03', 'CASE-B04'):
                self.run_case(self.dv(case, ver))
        # 全部菜单页面可访问（含 DEV-03 十个页面）
        for group in NAV:
            for item in group['items']:
                name, *args = item['url']
                url = reverse(name, args=args)
                self.assertEqual(self.client.get(url).status_code, 200, f'{item["label"]} {url}')
        dv = self.dv('CASE-B03', 'V0')
        run = T.latest_transfer_run(dv)
        # 幂等：同输入重复计算复用
        run_again, created = T.run_transfer(data_version=dv)
        self.assertFalse(created)
        self.assertEqual(run_again.pk, run.pk)
        # 页面读取实际运行结果
        page = self.client.get(reverse('platform:cold_results') + f'?version={dv.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, run.suggestions.first().sku.code)
        self.assertContains(page, 'TR-B03-POOL')
        # Excel 导出与页面/Run 一致
        resp = self.client.get(reverse('platform:cold_run_export', args=[run.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], XLSX)
        wb = load_workbook(BytesIO(resp.content), read_only=True)
        for sheet in ('运行摘要', '输入快照引用', '战区保供', '批次分货', '车次及装载', '运输分段', '异常及淘汰原因', '业务规则与方案对比', '调整记录'):
            self.assertIn(sheet, wb.sheetnames)
        sug_rows = list(wb['批次分货'].iter_rows(values_only=True))
        self.assertEqual(len(sug_rows) - 1, run.suggestions.count())
        for row, obj in zip(sug_rows[1:], run.suggestions.select_related('sku').order_by('pk')):
            self.assertEqual(row[1], obj.zone.code)
            self.assertEqual(row[2], obj.sku.code)
            self.assertEqual(Decimal(str(row[9])), obj.qty)
        seg_rows = list(wb['运输分段'].iter_rows(values_only=True))
        self.assertEqual(len(seg_rows) - 1, len(run.result['segments']))
        wb.close()
        # 对比页重算
        resp = self.client.post(reverse('platform:cold_compare_run'), {'case': 'CASE-B03'})
        self.assertEqual(resp.status_code, 302)
        page_cmp = self.client.get(reverse('platform:cold_compare') + '?case=CASE-B03')
        self.assertEqual(page_cmp.status_code, 200)
        self.assertContains(page_cmp, 'V0')
        self.assertContains(page_cmp, 'V2')


class Dev04GapTests(Dev03Base):
    def test_t03_same_document_across_record_types_deduped_once(self):
        src=Scenario.objects.get(title__startswith='CASE-B01-V0 ')
        scn=Scenario.objects.create(chain='A', title='T03 跨记录类型去重', inputs={})
        dv=clone_scenario_data(src, scn); dv.demo_rules_enabled=True; dv.decision_cutoff=T._dt('2026-12-07 00:00'); dv.save()
        node_b=ZoneDemandTarget.objects.get(data_version=dv, zone__code='Z-B').target_node
        from platform_core.models import SupplyNode
        srcn=SupplyNode.objects.get(code='N-WH02'); sku=WarehouseBatchInventory.objects.get(data_version=dv, batch_no='B01-MAIN-V0').sku
        from platform_core.models import SupplyShipment
        for rt in ('调拨在途','直发'):
            SupplyShipment.objects.create(data_version=dv, record_type=rt, doc_no='DOC-SAME', doc_line='1', zone=node_b.zone,
                source_node=srcn, target_node=node_b, sku=sku, batch_no='BX', qty=Decimal('20'),
                ship_time=T._dt('2026-12-08 08:00'), arrival_time=T._dt('2026-12-10 10:00'), is_in_stock=False,
                business_status='在途', temp_zone='冷藏', data_cutoff=T._dt('2026-12-07 00:00'), data_nature='合成数据')
        run=self.run_case(dv); r=self.rec(run)
        # 同一单据号+行+SKU+批次+来源+目标即使record_type不同也只计一次20
        self.assertEqual(r['existing_ontime'], '120')
        self.assertEqual(r['final_unmet'], '10')

    def test_t04_b02_v2r_keeps_main_delay_and_recovers_via_new_trip_and_batch(self):
        dv=self.dv('CASE-B02','V2R'); run=self.run_case(dv); r=self.rec(run)
        self.assertEqual(r['suggested_total'],'100'); self.assertEqual(r['final_unmet'],'0')
        sugs=self.suggestions(run)
        self.assertFalse(any(s.source_node.code=='N-WH02' for s in sugs))  # 主批次仍延期未使用
        self.assertEqual(sum((s.qty for s in sugs if s.source_node.code=='N-WH01'),Decimal('0')),Decimal('100'))
        self.assertIn('TR-B02-REC',{s.trip.trip_code for s in sugs})
        self.assertIn('EX_BATCH_NOT_RELEASED',{e['reason_code'] for e in run.result['exceptions']})

    def test_t05_on_time_backup_priority_over_late_main_source(self):
        src=Scenario.objects.get(title__startswith='CASE-B02-V0 ')
        scn=Scenario.objects.create(chain='A', title='T05 按期优先', inputs={})
        dv=clone_scenario_data(src, scn); dv.demo_rules_enabled=True; dv.decision_cutoff=T._dt('2026-12-07 00:00'); dv.save()
        # 目标降为50；主货源批次已放行但主车次到达15:00晚于交期12:00（延期），备选车次14:00按期
        t=ZoneDemandTarget.objects.get(data_version=dv); t.target_qty=Decimal('50'); t.demand_qty=Decimal('50')
        t.due_time=T._dt('2026-12-08 14:00'); t.save()
        b=WarehouseBatchInventory.objects.get(data_version=dv,batch_no='B02-MAIN-V0'); b.release_status='已放行'; b.actual_release_time=T._dt('2026-12-08 08:00'); b.expected_release_time=None; b.save()
        main_trip=TransportTrip.objects.get(data_version=dv,trip_code='TR-B02-MAIN'); main_trip.receive_window_end=T._dt('2026-12-08 18:00'); main_trip.save()
        run=self.run_case(dv); r=self.rec(run); sugs=self.suggestions(run)
        on_time=sum((s.qty for s in sugs if s.is_on_time),Decimal('0'))
        delayed=sum((s.qty for s in sugs if not s.is_on_time),Decimal('0'))
        # 先按期可行供给：备选30按期；剩余20才由主货源延期满足（主货源优先级高但不得牺牲按期）
        self.assertEqual(on_time,Decimal('30'))
        self.assertEqual(delayed,Decimal('20'))
        self.assertEqual(r['new_delayed'],'20'); self.assertEqual(r['new_ontime'],'30')
        by_src={}
        for s in sugs: by_src[(s.source_node.code,s.is_on_time)]=by_src.get((s.source_node.code,s.is_on_time),Decimal('0'))+s.qty
        self.assertEqual(by_src.get(('N-WH01',True)),Decimal('30'))
        self.assertEqual(by_src.get(('N-WH02',False)),Decimal('20'))


class IndependentTransitTests(Dev03Base):
    def test_t01_b05_two_independent_trips_second_leg_bottleneck_and_recovery(self):
        ex={ 'V0': ('30','30','30'), 'V1': ('0','0','60'), 'V2': ('60','60','0')}
        for ver,(sug,on,unmet) in ex.items():
            dv=self.dv('CASE-B05',ver); run=self.run_case(dv); r=self.rec(run)
            self.assertEqual((r['suggested_total'],r['new_ontime'],r['final_unmet']),(sug,on,unmet))
            self.assertEqual(T.validate_transfer_run(run),[])
            sugs=self.suggestions(run)
            for s in sugs:
                self.assertEqual(s.trip.trip_code+'→'+(s.second_trip.trip_code if s.second_trip else ''), 'TR-B05-L1→TR-B05-L2' if (ver!='V2' or s.trip.trip_code.endswith('L1')) else 'TR-B05-L1B→TR-B05-L2B')
                self.assertIsNotNone(s.second_trip)
                self.assertEqual(s.trip.route.route_type,'中转')
            segs=[x for x in run.result['segments']]
            if sug!='0':
                self.assertEqual(len(segs), int(sug)//30*2)
                # 同一中转只在最终建议计一次需求满足；分段数量合计为2倍
                self.assertEqual(sum(Decimal(x['qty']) for x in segs), Decimal(sug)*2)
                self.assertEqual(sum(s.qty for s in sugs), Decimal(sug))
            # 两段车次各自扣减容量且不超限
            loads={t['trip_code']:t for t in run.result['trip_loads']}
            for code in ('TR-B05-L1','TR-B05-L2','TR-B05-L1B','TR-B05-L2B'):
                if code in loads:
                    t=loads[code]
                    self.assertLessEqual(Decimal(t['used_kg']), Decimal(t['capacity_kg']))
                    self.assertLessEqual(Decimal(t['used_m3']), Decimal(t['capacity_m3']))
            if ver=='V0':
                loads0={t['trip_code']:t for t in run.result['trip_loads']}
                self.assertEqual(loads0['TR-B05-L1']['used_kg'],'75')
                self.assertEqual(loads0['TR-B05-L2']['used_kg'],'75')  # 30箱*2.5kg
                self.assertEqual(loads0['TR-B05-L2']['remaining_m3'],'0.15')  # 0.75-30*0.02
            if ver=='V1':
                codes={e['reason_code'] for e in run.result['exceptions']}
                self.assertIn('EX_VEHICLE_DISABLED',codes)
        # 人工调整：V0 将数量从30调至40 -> 第二段小车容量仅30箱，硬约束拒绝
        dv=self.dv('CASE-B05','V0'); run=self.run_case(dv); sug=run.suggestions.get()
        with self.assertRaises(T.TransferStateError):
            T.apply_transfer_adjustment(run,sug,{'qty':'40'},'超第二段容量')
        # 合法下调至25 -> 子版本通过全量复校，两段同步扣减
        adj=T.apply_transfer_adjustment(run,sug,{'qty':'25'},'合法下调')
        child=adj.run; self.assertEqual(T.validate_transfer_run(child),[])
        loads={t['trip_code']:t for t in child.result['trip_loads']}
        self.assertEqual(loads['TR-B05-L1']['used_kg'],'62.5')
        self.assertEqual(loads['TR-B05-L2']['used_kg'],'62.5')
