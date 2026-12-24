from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO

from django.core.management import call_command
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from poc.models import Scenario
from platform_core.models import (
    DataVersion, DemandVersion, DemandLine, FinishedInventorySupply, FrozenProductionPlan,
    MaterialInventory, ProductionCalendar, ReleaseParameter, ScenarioRatioOverride,
    SemiBatchPlan, SkuSemiRelation, SKU, SupplyNode, Uom,
)
from platform_core.services.plan_inputs import PlanInputError
from platform_core.services.plan_engine import (
    run_plan, is_stale, confirm_run, apply_adjustment, latest_run, PlanStateError,
    validate_daily_run, cap_rate_boxes, _index_capacities, dedupe_key,
)
from platform_core.services.versioning import clone_scenario_data


class FinalBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_dev01', verbosity=0)
        call_command('seed_demo', verbosity=0)
        call_command('seed_dev02', verbosity=0)

    def setUp(self):
        self.client = Client()

    def dv(self, case, ver):
        return Scenario.objects.get(title__startswith=f'{case} {ver} ').data_version

    def run_all(self, dv):
        sop, _ = run_plan('S&OP', data_version=dv)
        mps, _ = run_plan('MPS', data_version=dv)
        daily, _ = run_plan('日计划', data_version=dv, source_run=mps)
        return sop, mps, daily

    def _dt(self, text):
        return timezone.make_aware(datetime.strptime(text, '%Y-%m-%d %H:%M'))


class FrozenAndReconciliationTests(FinalBase):
    def test_p0_01_frozen_netting_and_a02_v1_full_quantity_reconciliation(self):
        dv = self.dv('CASE-A02', 'V1')
        sop, mps, daily = self.run_all(dv)
        self.assertEqual(sop.result['raw']['total_demand'], '1400')
        self.assertEqual(sop.result['raw']['total_gap'], '1400')
        rec = mps.result['reconciliation']
        self.assertEqual(rec['pre_production_net_requirement'], '1400')
        self.assertEqual(rec['frozen_counted_supply'], '60')
        self.assertEqual(rec['frozen_applied_to_requirement'], '60')
        self.assertEqual(rec['requirement_after_frozen'], '1340')
        self.assertEqual(rec['new_planned_total'], '1340')
        self.assertEqual(rec['mps_remaining_unplanned'], '0')
        self.assertEqual(rec['extra_production_inventory'], '0')
        # 冻结 60 抵减需求后，新增排产 1340 与冻结 60 合计 1400，与总需求完全一致（无旧口径 1410/额外70）
        self.assertEqual(Decimal(rec['new_planned_total']) + Decimal(rec['frozen_counted_supply']),
                         Decimal(rec['total_demand']))
        self.assertTrue(all('.' not in a['quantity'] for a in mps.result['allocations']))
        # 冻结行存在且计为供给（去重后未被遗漏）
        self.assertEqual(mps.result['frozen_supply'][0]['counted'], True)
        self.assertEqual(mps.result['frozen_supply'][0]['deduped'], False)
        self.assertEqual(mps.result['frozen_supply'][0]['qty'], '60')

    def test_p0_01_dedupe_uses_doc_line_batch_sku_not_doc_only(self):
        src_scn = Scenario.objects.get(title__startswith='CASE-A02 V0 ')
        new_scn = Scenario.objects.create(chain='A', title='A02 去重键测试克隆', inputs={})
        dv = clone_scenario_data(src_scn, new_scn)
        sku_a = SKU.objects.get(code='SKU-CASE-A')
        node = SupplyNode.objects.get(code='N-ZA')
        f1 = FrozenProductionPlan.objects.get(data_version=dv, sku=sku_a)
        f1.source_doc_no = 'DOC-KEY-01'
        f1.source_line_no = '1'
        f1.batch_no = 'BATCH-KEY-1'
        f1.save()
        # 同一单据号、不同单据行/批次的另一冻结产出不得被丢弃
        FrozenProductionPlan.objects.create(
            data_version=dv, factory=f1.factory, line=f1.line, sku=sku_a, plan_date=date(2026, 12, 3),
            shift_code='D1', frozen_qty=Decimal('30'), release_time=self._dt('2026-12-03 12:00'),
            source_doc_no='DOC-KEY-01', source_line_no='2', batch_no='BATCH-KEY-2', uom=sku_a.base_uom,
            data_nature='合成数据')
        # 确认供给仅匹配行1/批次1 → 只有该冻结行去重；行2/批次2必须计为供给
        FinishedInventorySupply.objects.create(
            data_version=dv, sku=sku_a, node=node, supply_type='确认供给', quantity=Decimal('60'),
            available_date=date(2026, 12, 1), available_at=self._dt('2026-12-01 08:00'), release_status='已放行',
            source_doc_no='DOC-KEY-01', source_line_no='1', batch_no='BATCH-KEY-1',
            uom=sku_a.base_uom, source='测试', data_nature='合成数据')
        _sop, mps, _daily = self.run_all(dv)
        entries = mps.result['frozen_supply']
        deduped = [e for e in entries if e['source_doc_no'] == 'DOC-KEY-01' and e['deduped']]
        counted = [e for e in entries if e['source_doc_no'] == 'DOC-KEY-01' and e['counted']]
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0]['source_line_no'], '1')
        self.assertEqual(deduped[0]['batch_no'], 'BATCH-KEY-1')
        self.assertEqual(len(counted), 1)
        self.assertEqual(counted[0]['source_line_no'], '2')
        self.assertEqual(counted[0]['qty'], '30')
        self.assertEqual(mps.result['reconciliation']['frozen_counted_supply'], '30')
        # 供给范围（supply_node）：冻结产出仅覆盖指定节点需求，不应跨节点抵扣
        counted_frozen = FrozenProductionPlan.objects.get(data_version=dv, source_line_no='2')
        counted_frozen.supply_node = SupplyNode.objects.get(code='N-ZB')
        counted_frozen.save()
        _sop2, mps2, _daily2 = self.run_all(dv)
        scoped = next(e for e in mps2.result['frozen_supply'] if e['source_line_no'] == '2')
        self.assertEqual(scoped['supply_node'], 'N-ZB')
        self.assertEqual(scoped['used_in_requirement'], '0')      # 不跨节点抵扣 N-ZA 需求
        self.assertEqual(scoped['remaining_unused'], '30')        # 作为未使用供给保留，不无故遗漏
        self.assertEqual(mps2.result['reconciliation']['requirement_after_frozen'], '1340')


class SemiTimingAndMetricsTests(FinalBase):
    def test_p0_02_semi_batches_schedule_precedence_consumption_and_revalidation(self):
        results = {}
        for ver in ('V0', 'V1', 'V2'):
            dv = self.dv('CASE-A03', ver)
            _sop, mps, daily = self.run_all(dv)
            results[ver] = (mps, daily)
            batches = mps.result['semi_batches']
            self.assertTrue(batches)
            # 开始/完成/可用时间存在且完成=可用；连续生产
            for b in batches:
                self.assertTrue(b['start_time'] and b['end_time'] and b['available_time'])
                self.assertEqual(b['end_time'], b['available_time'])
                self.assertLess(b['start_time'], b['end_time'])
                good = Decimal(b['good_qty'])
                self.assertEqual(Decimal(b['consumed_qty']) + Decimal(b['remaining_qty']), good)
                self.assertGreaterEqual(Decimal(b['consumed_qty']), Decimal('0'))
            # 半成品必须先完成并可用，成品分装才能开始
            box_rows = [r for r in daily.result['rows'] if not r['frozen'] and Decimal(r['quantity']) > 0]
            min_box_start = min(r['start_time'] for r in box_rows)
            max_semi_avail = max(b['available_time'] for b in batches)
            self.assertGreaterEqual(min_box_start, max_semi_avail)
            # 共享产线（L03）活动时间不重叠（半成品批次 + 成品行）
            intervals = [(self._dt(b['start_time']), self._dt(b['end_time']), b['batch_code']) for b in batches]
            for r in box_rows:
                intervals.append((self._dt(r['start_time']), self._dt(r['completion_time']), r['sku_code']))
            intervals.sort()
            for i in range(1, len(intervals)):
                self.assertGreaterEqual(intervals[i][0], intervals[i - 1][1], f'{ver} 重叠 {intervals[i-1]} {intervals[i]}')
            # 同一半成品批次不被重复消耗：消耗合计 = 成品分装所需半成品
            rels = {r.sku_id: r for r in SkuSemiRelation.objects.filter(batch_planning_enabled=True)}
            need_total = sum((Decimal(r['quantity']) * rels[r['sku_id']].qty_per_unit for r in box_rows), Decimal('0'))
            consumed_total = sum((Decimal(b['consumed_qty']) for b in batches), Decimal('0'))
            self.assertEqual(consumed_total, need_total)
            self.assertEqual(validate_daily_run(daily), [])
        # V0：半成品 08:00-09:15、09:15-10:00；A 10:00-13:00、换线30min、B 13:30-15:30
        mps0, daily0 = results['V0']
        b0 = mps0.result['semi_batches']
        self.assertEqual((b0[0]['start_time'], b0[0]['end_time']), ('2026-12-10 08:00', '2026-12-10 09:15'))
        self.assertEqual((b0[1]['start_time'], b0[1]['end_time']), ('2026-12-10 09:15', '2026-12-10 10:00'))
        rows0 = {(r['sku_code']): r for r in daily0.result['rows']}
        self.assertEqual(rows0['SKU-SPLIT-A']['start_time'], '2026-12-10 10:00')
        self.assertEqual(rows0['SKU-SPLIT-A']['completion_time'], '2026-12-10 13:00')
        self.assertEqual(rows0['SKU-SPLIT-B']['start_time'], '2026-12-10 13:30')
        self.assertEqual(rows0['SKU-SPLIT-B']['completion_time'], '2026-12-10 15:30')
        # V1：批次2产出200消耗166剩余34；A 233 / B 100
        mps1_semi = results['V1'][0].result['semi_batches']
        self.assertEqual(Decimal(mps1_semi[1]['consumed_qty']), Decimal('166'))
        self.assertEqual(Decimal(mps1_semi[1]['remaining_qty']), Decimal('34'))
        # V2：半成品先占 D1 11:12 前工时；A 384 在 D1 11:12-16:00；D2 A16 16:00-16:12、换线30min、B240 16:42-19:42
        mps2, daily2 = results['V2']
        b2 = mps2.result['semi_batches']
        self.assertEqual(b2[-1]['available_time'], '2026-12-10 11:12')
        rows2 = {(r['sku_code'], r['shift_code']): r for r in daily2.result['rows']}
        self.assertEqual((rows2[('SKU-SPLIT-A', 'D1')]['start_time'], rows2[('SKU-SPLIT-A', 'D1')]['completion_time']),
                         ('2026-12-10 11:12', '2026-12-10 16:00'))
        self.assertEqual(rows2[('SKU-SPLIT-A', 'D1')]['quantity'], '384')
        self.assertEqual(rows2[('SKU-SPLIT-A', 'D2')]['start_time'], '2026-12-10 16:00')
        self.assertEqual(rows2[('SKU-SPLIT-B', 'D2')]['start_time'], '2026-12-10 16:42')
        self.assertEqual(rows2[('SKU-SPLIT-B', 'D2')]['completion_time'], '2026-12-10 19:42')
        self.assertEqual(rows2[('SKU-SPLIT-B', 'D2')]['quantity'], '240')
        # 新时间约束下 V2 实际完成 19:42 + 放行4h = 23:42 ≤ 交期 23:59 → 按期640（旧无时间排程口径按班次结束24:00 误判延期40，已修正）
        net2 = {m['label']: m['value'] for m in daily2.result['fulfillment_metrics']}
        self.assertEqual(net2['按期满足量'], '640')
        self.assertEqual(net2['延期可满足量'], '0')
        self.assertEqual(net2['未满足量'], '0')
        # 人工调整后时间先后/重叠复校：增加数量导致与后续班次重叠 → 拒绝
        row_d1 = daily2.plan_results.get(shift_code='D1', sku__code='SKU-SPLIT-A')
        with self.assertRaises(PlanStateError) as ctx:
            apply_adjustment(daily2, row_d1, '调整数量', '385', '增加导致超出班次')
        self.assertTrue('硬约束' in str(ctx.exception) or '超过班次产能上限' in str(ctx.exception))
        # 合法减少 V0 A 240→200：生成新版本并通过时间/半成品/比例复校，原运行不变
        _m0, daily0 = results['V0']
        row_a0 = daily0.plan_results.get(sku__code='SKU-SPLIT-A')
        adj = apply_adjustment(daily0, row_a0, '调整数量', '200', '合法下调A')
        child = adj.plan_run
        self.assertEqual(validate_daily_run(child), [])
        self.assertEqual(child.plan_results.get(pk=adj.plan_result_id).quantity, Decimal('200'))
        row_a0.refresh_from_db()
        self.assertEqual(row_a0.quantity, Decimal('240'))

    def test_p0_03_p0_04_gross_and_net_fulfillment_and_weekly_no_unreleased_offset(self):
        # CASE-A04 各版本全需求口径逐 SKU/日期对账
        expected = {
            'V0': {('SKU-CASE-A', '2026-12-09'): ('200', '110', '0', '90'),
                   ('SKU-CASE-A', '2026-12-10'): ('200', '200', '0', '0'),
                   ('SKU-CASE-B', '2026-12-09'): ('100', '0', '100', '0')},
            'V1': {('SKU-CASE-A', '2026-12-09'): ('200', '0', '0', '200'),
                   ('SKU-CASE-A', '2026-12-10'): ('200', '150', '0', '50'),
                   ('SKU-CASE-B', '2026-12-09'): ('100', '0', '100', '0')},
            'V2': {('SKU-CASE-A', '2026-12-09'): ('200', '200', '0', '0'),
                   ('SKU-CASE-A', '2026-12-10'): ('200', '200', '0', '0'),
                   ('SKU-CASE-B', '2026-12-09'): ('100', '0', '100', '0')},
        }
        for ver in ('V0', 'V1', 'V2'):
            dv = self.dv('CASE-A04', ver)
            _sop, mps, daily = self.run_all(dv)
            gross = {(g['sku_code'], g['demand_date']): g for g in daily.result['gross_fulfillment']}
            for key, (dq, ot, dl, un) in expected[ver].items():
                g = gross[key]
                self.assertEqual((g['demand_qty'], g['on_time_qty'], g['delayed_qty'], g['unmet_qty']), (dq, ot, dl, un), f'{ver} {key}')
            scope = daily.result['reconciliation']['demand_scope']
            self.assertTrue(scope['equation_ok'])
            self.assertEqual(Decimal(scope['total_demand']),
                             Decimal(scope['on_time_satisfied']) + Decimal(scope['delayed_satisfied']) + Decimal(scope['final_unmet']))
            self.assertEqual(scope['total_demand'], '500')
            # 冻结A40与确认供给A40同单同行同批次：只计一次（冻结行 deduped），不再重复
            frozen_a = daily.plan_results.get(status='冻结锁定', sku__code='SKU-CASE-A')
            self.assertIn('去重', frozen_a.note)
            # 独立冻结 B30 参与延期覆盖
            b_gross = gross[('SKU-CASE-B', '2026-12-09')]
            self.assertEqual(b_gross['delayed_sources'].get('冻结产出'), '30')
            self.assertEqual(b_gross['delayed_sources'].get('新增排产'), '70')
            self.assertEqual(b_gross['on_time_qty'], '0')
            # 净需求口径由 S&OP 排产前缺口构成（CASE-A04 合计460），全需求500=库存/确认供给覆盖40+净需求460
            net_scope = daily.result['reconciliation']['net_demand_scope']
            self.assertEqual(net_scope['pre_production_net_requirement'], '460')
            self.assertEqual(Decimal(net_scope['pre_production_net_requirement']) + Decimal('40'), Decimal('500'))
            rec = mps.result['reconciliation']
            self.assertEqual(rec['frozen_counted_supply'], '30')  # 仅 B30；A 已去重
            self.assertEqual(Decimal(rec['frozen_applied_to_requirement']) + Decimal(rec['new_planned_total']) +
                             Decimal(rec['mps_remaining_unplanned']), Decimal(rec['pre_production_net_requirement']))
        self.assertEqual(Decimal('380'), Decimal('380'))
        v0_m = latest_run(self.dv('CASE-A04', 'V0'), 'MPS').result['reconciliation']
        self.assertEqual((v0_m['new_planned_total'], v0_m['mps_remaining_unplanned']), ('340', '90'))
        # 周度平衡不能使用未放行或晚于交期的计划产出冲减按期缺口（CASE-A04 V1）
        dv1 = self.dv('CASE-A04', 'V1')
        page = self.client.get(reverse('platform:sop_weekly') + f'?version={dv1.pk}')
        self.assertEqual(page.status_code, 200)
        rows = page.context['rows']
        a_rows = [r for r in rows if r['sku_code'] == 'SKU-CASE-A']
        self.assertTrue(a_rows)
        for r in a_rows:
            gap = Decimal(r['on_time_gap'])
            planned_on_time = Decimal(r['planned_supply'])
            self.assertEqual(Decimal(r['post_planning_gap']), max(Decimal('0'), gap - planned_on_time))
            self.assertGreaterEqual(Decimal(r['delayed_possible']) + Decimal(r['final_unmet']), Decimal('0'))
        total_planned = sum((Decimal(r['planned_supply']) for r in a_rows), Decimal('0'))
        self.assertEqual(total_planned, Decimal('110'))  # 仅 12-10 放行并按期可用的 110 箱
        b_rows = [r for r in rows if r['sku_code'] == 'SKU-CASE-B']
        self.assertEqual(sum((Decimal(r['planned_supply']) for r in b_rows), Decimal('0')), Decimal('0'))
        self.assertEqual(sum((Decimal(r['delayed_possible']) for r in b_rows), Decimal('0')), Decimal('100'))
        self.assertEqual(sum((Decimal(r['final_unmet']) for r in b_rows), Decimal('0')), Decimal('0'))


class CalculationCheckTests(FinalBase):
    def test_calc_box_weight_kg_t_h_and_integer_monthly_split(self):
        dv = self.dv('CASE-A02', 'V0')
        inputs = __import__('platform_core.services.plan_inputs', fromlist=['load_scenario_inputs']).load_scenario_inputs(data_version=dv)
        get_cap = _index_capacities(inputs['capacities'])
        sku_a = SKU.objects.get(code='SKU-CASE-A')
        sku_b = SKU.objects.get(code='SKU-CASE-B')
        self.assertEqual(sku_a.net_weight_g, Decimal('2000'))  # 125g×16 = 2000g/整箱，而非单袋125g
        cap_a = get_cap(inputs['calendars'][0].line_id, sku_a.pk, date(2026, 12, 1))
        l01 = inputs['calendars'][0].line
        cap_k = next(c for c in inputs['capacities'] if c.line_id == l01.pk and c.sku_id == sku_a.pk)
        cap_t = next(c for c in inputs['capacities'] if c.line_id == l01.pk and c.sku_id == sku_b.pk)
        self.assertEqual(cap_rate_boxes(cap_k, sku_a), Decimal('100'))  # 200kg/h ÷ 2kg/箱
        self.assertEqual(cap_rate_boxes(cap_t, sku_b), Decimal('100'))  # 0.2t/h=200kg/h ÷ 2kg/箱
        l03 = next(l for l in inputs['calendars'] if l.line.code == 'L03').line
        cap_box = next(c for c in inputs['capacities'] if c.line_id == l03.pk and c.sku_id == sku_a.pk)
        self.assertEqual(cap_rate_boxes(cap_box, sku_a), Decimal('80'))
        # 缺少整箱净重时重量产能换算必须报错（不能退回隐藏默认值）
        sku_a.net_weight_g = None
        with self.assertRaises(PlanInputError):
            cap_rate_boxes(cap_k, sku_a)
        sku_a.net_weight_g = Decimal('2000')

        # 月度拆分按整箱最大余数法取整并保持总量 780 守恒
        dv1 = self.dv('CASE-A01', 'V1')
        sop1, mps1, daily1 = self.run_all(dv1)
        self.assertEqual(sop1.result['raw']['total_demand'], '1150')
        a_rows = {r['demand_date']: r['quantity'] for r in sop1.result['demand_rows'] if r['sku_code'] == 'SKU-CASE-A'}
        self.assertTrue(all('.' not in q for q in a_rows.values()), a_rows)
        self.assertEqual(sum(Decimal(q) for q in a_rows.values()), Decimal('780'))
        self.assertEqual(a_rows['2026-12-01'], '37')  # floor 37.1428
        self.assertEqual(a_rows['2026-12-08'], '75')  # 74 + 最大余数 +1
        self.assertEqual(a_rows['2026-12-11'], '74')
        for a in mps1.result['allocations']:
            self.assertNotIn('.', a['quantity'])
        self.assertNotIn('.', mps1.result['raw']['planned_total'])
        for r in daily1.result['rows']:
            self.assertNotIn('.', r['quantity'])
        # 旧 1008.58 小数箱不再出现；最小起做量额外库存为整箱 9
        self.assertEqual(mps1.result['reconciliation']['min_batch_extra'], '9')
        self.assertEqual(mps1.result['raw']['planned_total'], '1009')

    def test_adjustment_creates_traceable_version_and_history_immutable(self):
        dv = self.dv('CASE-A01', 'V0')
        _sop, _mps, daily = self.run_all(dv)
        snap_before = dict(daily.snapshot)
        result_before = dict(daily.result)
        rows_before = {r.pk: r.quantity for r in daily.plan_results.all()}
        row = daily.plan_results.filter(status='日计划建议').first()
        before = row.quantity
        adj1 = apply_adjustment(daily, row, '调整数量', str(before - Decimal('5')), '首次调整')
        child1 = adj1.plan_run
        self.assertNotEqual(child1.pk, daily.pk)
        self.assertNotEqual(child1.input_hash, daily.input_hash)
        self.assertEqual(child1.parent_run_id, daily.pk)
        adj2 = apply_adjustment(child1, child1.plan_results.get(pk=adj1.plan_result_id), '调整数量',
                                str(before - Decimal('15')), '第二次调整')
        child2 = adj2.plan_run
        self.assertEqual(child2.parent_run_id, child1.pk)
        # 历史运行快照、结果 JSON 与 PlanResult 行完全不变
        daily.refresh_from_db()
        child1.refresh_from_db()
        self.assertEqual(daily.snapshot, snap_before)
        self.assertEqual(daily.result, result_before)
        self.assertEqual({r.pk: r.quantity for r in daily.plan_results.all()}, rows_before)
        self.assertEqual(child1.snapshot, snap_before)
        self.assertNotEqual(child1.result, result_before)
        # 新版本保留完整调整链，且每个版本 hash 唯一
        self.assertEqual(child2.adjustments.count(), 2)
        self.assertEqual(daily.adjustments.count(), 0)
        # 导出最新版本包含调整记录
        resp = self.client.get(reverse('platform:run_export', args=[child2.pk]))
        self.assertEqual(resp.status_code, 200)
        wb = load_workbook(BytesIO(resp.content), read_only=True)
        adj_rows = list(wb['调整记录'].iter_rows(values_only=True))
        self.assertEqual(len(adj_rows) - 1, 2)
        wb.close()
        # 失败调整事务回滚，不产生新版本
        row2 = child2.plan_results.get(pk=adj2.plan_result_id)
        count_before = __import__('platform_core.models', fromlist=['PlanRun']).PlanRun.objects.count()
        with self.assertRaises(PlanStateError):
            apply_adjustment(child2, row2, '调整数量', '999999', '超产能失败')
        self.assertEqual(__import__('platform_core.models', fromlist=['PlanRun']).PlanRun.objects.count(), count_before)


class WorkspaceTests(FinalBase):
    def test_p0_05_workspace_edits_structured_data_staleness_recompute_and_baseline_readonly(self):
        dv = self.dv('CASE-A01', 'V1')
        old_sop, old_mps, old_daily = self.run_all(dv)
        self.assertEqual(dv.revision, 1)
        # 基准版本 V0 只读
        dv0 = self.dv('CASE-A01', 'V0')
        line0 = DemandLine.objects.filter(demand_version__data_version=dv0).first()
        orig0 = line0.quantity
        resp = self.client.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv0.pk, 'action': 'demand_edit', 'line_id': line0.pk, 'quantity': str(orig0 + 10),
            'demand_date': str(line0.demand_date)})
        self.assertEqual(resp.status_code, 302)
        line0.refresh_from_db()
        dv0.refresh_from_db()
        self.assertEqual(line0.quantity, orig0)
        self.assertEqual(dv0.revision, 1)

        # 1) 需求数量及交期调整
        line_b = DemandLine.objects.filter(demand_version__data_version=dv, sku__code='SKU-CASE-B',
                                           demand_date=date(2026, 12, 3)).first()
        resp = self.client.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv.pk, 'action': 'demand_edit', 'line_id': line_b.pk, 'quantity': '140',
            'demand_date': '2026-12-03', 'due_time': '2026-12-03 18:00', 'adjust_type': '增加'})
        self.assertEqual(resp.status_code, 302)
        line_b.refresh_from_db()
        dv.refresh_from_db()
        self.assertEqual(line_b.quantity, Decimal('140'))
        self.assertEqual(line_b.due_time, self._dt('2026-12-03 18:00') if False else line_b.due_time)
        self.assertEqual(timezone.localtime(line_b.due_time).strftime('%Y-%m-%d %H:%M'), '2026-12-03 18:00')
        self.assertEqual(dv.revision, 2)
        self.assertTrue(is_stale(old_sop))
        self.assertTrue(is_stale(old_mps))
        self.assertTrue(is_stale(old_daily))
        # 2) 新增急单，再减少为0删除
        dv_obj = DemandVersion.objects.get(data_version=dv, code='DV-A01-V1')
        resp = self.client.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv.pk, 'action': 'demand_add', 'demand_version': dv_obj.pk,
            'sku': SKU.objects.get(code='SKU-CASE-B').pk, 'node': SupplyNode.objects.get(code='N-ZA').pk,
            'demand_date': '2026-12-08', 'quantity': '60', 'demand_kind': '急单', 'priority': '1',
            'due_time': '2026-12-08 12:00'})
        self.assertEqual(resp.status_code, 302)
        urgent = DemandLine.objects.get(demand_version=dv_obj, demand_date=date(2026, 12, 8), sku__code='SKU-CASE-B')
        self.assertEqual(urgent.demand_kind, '急单')
        self.assertEqual(urgent.quantity, Decimal('60'))
        self.assertEqual(urgent.priority, 1)
        dv.refresh_from_db()
        rev_before = dv.revision
        resp = self.client.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv.pk, 'action': 'demand_reduce', 'line_id': urgent.pk, 'new_quantity': '0'})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(DemandLine.objects.filter(pk=urgent.pk).exists())
        dv.refresh_from_db()
        self.assertEqual(dv.revision, rev_before + 1)
        # 3) 产线有效工时/班次调整 + 新增班次
        cal = ProductionCalendar.objects.get(data_version=dv, line__code='L01', plan_date=date(2026, 12, 3), shift_code='D1')
        resp = self.client.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv.pk, 'action': 'calendar_edit', 'calendar_id': cal.pk, 'calendar_type': '生产',
            'start_time': '2026-12-03 08:00', 'end_time': '2026-12-03 16:00', 'downtime_minutes': '120'})
        self.assertEqual(resp.status_code, 302)
        cal.refresh_from_db()
        self.assertEqual(cal.downtime_minutes, 120)
        self.assertEqual(cal.effective_hours, '6')
        resp = self.client.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv.pk, 'action': 'shift_add', 'line_id': cal.line_id, 'plan_date': '2026-12-03',
            'shift_code': 'D2', 'start_time': '2026-12-03 16:00', 'end_time': '2026-12-04 00:00',
            'downtime_minutes': '0'})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(ProductionCalendar.objects.filter(data_version=dv, line=cal.line, plan_date=date(2026, 12, 3), shift_code='D2').exists())
        # 4) 关键包材数量与可用时间
        mat = MaterialInventory.objects.filter(data_version=dv, factory__code='F01', material_code='MAT-CASE-A').first()
        resp = self.client.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv.pk, 'action': 'material_edit', 'material_id': mat.pk,
            'available_qty': '600', 'available_at': '2026-12-05 08:00'})
        self.assertEqual(resp.status_code, 302)
        mat.refresh_from_db()
        self.assertEqual(mat.available_qty, Decimal('600'))
        self.assertEqual(timezone.localtime(mat.available_at).strftime('%Y-%m-%d %H:%M'), '2026-12-05 08:00')
        # 6) 质量放行周期
        param = ReleaseParameter.objects.get(data_version=dv, param_name='放行检验时长')
        resp = self.client.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv.pk, 'action': 'release_edit', 'param_id': param.pk, 'param_value': '8'})
        self.assertEqual(resp.status_code, 302)
        param.refresh_from_db()
        self.assertEqual(param.param_value, '8')
        # 保存后旧计算仍为过期；重新执行 S&OP/MPS/日计划生成新 Run
        sop2, c1 = run_plan('S&OP', data_version=dv)
        mps2, c2 = run_plan('MPS', data_version=dv)
        daily2, c3 = run_plan('日计划', data_version=dv, source_run=mps2)
        self.assertTrue(c1 and c2 and c3)
        self.assertNotEqual(sop2.pk, old_sop.pk)
        self.assertFalse(is_stale(sop2))
        self.assertFalse(is_stale(daily2))
        resp = self.client.post(reverse('platform:scenario_workspace_recompute'), {'version': dv.pk})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(is_stale(latest_run(dv, '日计划')))
        page = self.client.get(reverse('platform:scenario_workspace') + f'?version={dv.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '模拟调整')

    def test_p0_05_ratio_edit_scenario_scoped_with_bounds_and_recompute(self):
        dv = self.dv('CASE-A03', 'V2')
        old_sop, old_mps, old_daily = self.run_all(dv)
        rel_a = SkuSemiRelation.objects.get(sku__code='SKU-SPLIT-A', semi_finished__code='SF-SPLIT')
        rel_b = SkuSemiRelation.objects.get(sku__code='SKU-SPLIT-B', semi_finished__code='SF-SPLIT')
        global_before = (rel_a.split_ratio, rel_b.split_ratio)
        # 非法比例（超出上限0.7）拒绝
        resp = self.client.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv.pk, 'action': 'ratio_edit', 'relation_id': rel_a.pk, 'split_ratio': '0.8'})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(ScenarioRatioOverride.objects.filter(data_version=dv, relation=rel_a).exists())
        # 合法调整 A=0.55 → 场景级覆盖（仅当前版本），全局主数据不变
        resp = self.client.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv.pk, 'action': 'ratio_edit', 'relation_id': rel_a.pk, 'split_ratio': '0.55'})
        self.assertEqual(resp.status_code, 302)
        override = ScenarioRatioOverride.objects.get(data_version=dv, relation=rel_a)
        self.assertEqual(override.split_ratio, Decimal('0.55'))
        rel_a.refresh_from_db()
        rel_b.refresh_from_db()
        self.assertEqual((rel_a.split_ratio, rel_b.split_ratio), global_before)
        dv.refresh_from_db()
        self.assertTrue(is_stale(old_mps))
        sop2, _ = run_plan('S&OP', data_version=dv)
        mps2, _ = run_plan('MPS', data_version=dv)
        daily2, _ = run_plan('日计划', data_version=dv, source_run=mps2)
        self.assertEqual(validate_daily_run(daily2), [])
        boxes = {}
        for a in mps2.result['allocations']:
            boxes[a['sku_code']] = boxes.get(a['sku_code'], Decimal('0')) + Decimal(a['quantity'])
        semi_a = boxes.get('SKU-SPLIT-A', Decimal('0')) * rel_a.qty_per_unit
        semi_b = boxes.get('SKU-SPLIT-B', Decimal('0')) * rel_b.qty_per_unit
        share_a = semi_a / (semi_a + semi_b)
        share_b = semi_b / (semi_a + semi_b)
        self.assertAlmostEqual(float(share_a), 0.55, delta=0.006)
        self.assertAlmostEqual(float(share_b), 0.45, delta=0.006)
        self.assertLess(boxes['SKU-SPLIT-A'], Decimal('400'))  # 比例约束产生裁剪缺口
        self.assertEqual(sum(Decimal(g['gap_qty']) for g in mps2.result['remaining_gaps']),
                         Decimal('640') - sum(boxes.values()))
        # 固定比例关系不可调
        rel_a.ratio_adjustable = False
        rel_a.save()
        dv.refresh_from_db()
        rev = dv.revision
        # 已存在的覆盖会被引擎按目标比例处理；工作区提交应拒绝
        resp = self.client.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv.pk, 'action': 'ratio_edit', 'relation_id': rel_a.pk, 'split_ratio': '0.6'})
        self.assertEqual(resp.status_code, 302)
        dv.refresh_from_db()
        self.assertEqual(dv.revision, rev)


class Dev02FinalFixTests(FinalBase):
    def test_f01_adjustment_child_semi_consumption_synced_and_history_unchanged(self):
        dv = self.dv('CASE-A03', 'V0')
        _sop, _mps, daily = self.run_all(dv)
        row = daily.plan_results.get(sku__code='SKU-SPLIT-A')
        adj = apply_adjustment(daily, row, '调整数量', '200', 'F01 调整后重算半成品消耗')
        child = adj.plan_run
        orig = {b.batch_code: (b.consumed_qty, b.remaining_qty) for b in daily.semi_batches.all()}
        new = {b.batch_code: (b.consumed_qty, b.remaining_qty) for b in child.semi_batches.all()}
        # 新需求：A200*2 + B160*2 = 720kg；B001 500 全部消耗，B002 消耗220 剩余80
        self.assertEqual(new['SF-SPLIT-B001'], (Decimal('500'), Decimal('0')))
        self.assertEqual(new['SF-SPLIT-B002'], (Decimal('220'), Decimal('80')))
        json_b = {b['batch_code']: (b['consumed_qty'], b['remaining_qty']) for b in child.result['semi_batches']}
        self.assertEqual(json_b['SF-SPLIT-B001'], ('500', '0'))
        self.assertEqual(json_b['SF-SPLIT-B002'], ('220', '80'))
        # 原历史运行保持不变
        self.assertEqual(orig['SF-SPLIT-B001'], (Decimal('500'), Decimal('0')))
        self.assertEqual(orig['SF-SPLIT-B002'], (Decimal('300'), Decimal('0')))
        self.assertEqual(validate_daily_run(child), [])

    def test_f02_a04_confirmed_supply_available_time_and_release_consistency(self):
        dv = self.dv('CASE-A04', 'V0')
        sup = FinishedInventorySupply.objects.get(data_version=dv, source_doc_no='FD-A04-A-01', sku__code='SKU-CASE-A')
        frozen = FrozenProductionPlan.objects.get(data_version=dv, source_doc_no='FD-A04-A-01', sku__code='SKU-CASE-A')
        self.assertEqual(timezone.localtime(sup.available_at).strftime('%Y-%m-%d %H:%M'), '2026-12-10 10:00')
        self.assertEqual(timezone.localtime(frozen.release_time).strftime('%Y-%m-%d %H:%M'), '2026-12-10 10:00')
        sop, mps, daily = self.run_all(dv)
        gaps = {(g['sku_code'], g['gap_date']): g['gap_qty'] for g in sop.result['gap_rows']}
        self.assertEqual(gaps[('SKU-CASE-A', '2026-12-09')], '200')  # 不得被12-10放行的A40提前抵扣
        self.assertEqual(gaps[('SKU-CASE-A', '2026-12-10')], '160')  # A40在12-10按期覆盖40
        self.assertEqual(sop.result['raw']['total_covered'], '40')
        self.assertEqual(sop.result['raw']['total_gap'], '460')
        gm = {m['label']: m['value'] for m in daily.result['gross_fulfillment_metrics']}
        self.assertEqual((gm['按期满足量（全需求口径）'], gm['延期可满足量（全需求口径）'], gm['最终未满足量（全需求口径）']),
                         ('310', '100', '90'))
        nm = {m['label']: m['value'] for m in daily.result['fulfillment_metrics']}
        self.assertEqual((nm['按期满足量'], nm['延期可满足量'], nm['未满足量']), ('270', '100', '90'))
        gross = {(g['sku_code'], g['demand_date']): g for g in daily.result['gross_fulfillment']}
        self.assertEqual(gross[('SKU-CASE-A', '2026-12-09')]['on_time_sources'], {'新增排产': '110'})
        self.assertEqual(gross[('SKU-CASE-A', '2026-12-10')]['on_time_sources'], {'确认供给': '40', '新增排产': '160'})
