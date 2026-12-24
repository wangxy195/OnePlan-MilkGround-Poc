from datetime import date
from decimal import Decimal
from io import BytesIO

from django.core.management import call_command
from django.test import TestCase, Client
from django.urls import reverse
from openpyxl import load_workbook

from poc.models import Scenario
from platform_core.models import (
    DataVersion, DemandVersion, DemandLine, DemandSplitProfile, FinishedInventorySupply,
    MaterialInventory, ReleaseParameter, SkuSemiRelation, SemiFinished, SKU,
)
from platform_core.services.plan_inputs import PlanInputError
from platform_core.services.plan_engine import (
    run_plan, is_stale, confirm_run, apply_adjustment, latest_run, PlanStateError,
    validate_daily_run, load_rule_set, copy_demand_version, diff_demand_versions,
)
from platform_core.services.versioning import get_or_create_version, clone_scenario_data
from platform_core.navigation import NAV

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


class GapBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_dev01', verbosity=0)
        call_command('seed_demo', verbosity=0)
        call_command('seed_dev02', verbosity=0)

    def setUp(self):
        self.client = Client()

    def dv(self, case, ver):
        return Scenario.objects.get(title__startswith=f'{case} {ver} ').data_version

    def run_all(self, dv, selected_demand_version_id=None):
        sop, _ = run_plan('S&OP', data_version=dv, selected_demand_version_id=selected_demand_version_id)
        mps, _ = run_plan('MPS', data_version=dv, selected_demand_version_id=selected_demand_version_id)
        daily, _ = run_plan('日计划', data_version=dv, source_run=mps)
        return sop, mps, daily


class DemandGranularityTests(GapBase):
    def test_01_02_month_week_day_no_double_count_and_explicit_split(self):
        dv = self.dv('CASE-A01', 'V0')
        sop, mps, daily = self.run_all(dv)
        self.assertEqual(sop.result['raw']['total_demand'], '880')
        # 月需求经显式月权重拆分为 30/天（1-7日）与 60/天（8-14日），非默认平均拆分
        daily_a = {r['demand_date']: Decimal(r['quantity']) for r in sop.result['demand_rows'] if r['sku_code'] == 'SKU-CASE-A'}
        self.assertEqual(daily_a['2026-12-01'], Decimal('30'))
        self.assertEqual(daily_a['2026-12-07'], Decimal('30'))
        self.assertEqual(daily_a['2026-12-08'], Decimal('60'))
        self.assertEqual(daily_a['2026-12-14'], Decimal('60'))
        self.assertEqual(sum(daily_a.values()), Decimal('630'))
        # 草稿周度版本存在，但不与已发布月/日版本重复累计
        self.assertEqual(sop.result['selected_demand_version']['code'], 'DV-A01-V0')
        self.assertNotIn('DV-A01-WK', [r['source'] for r in sop.result['demand_rows']])

        # 指定版本计算：复制版本独立计算并记录选定需求版本
        self.assertEqual(DemandVersion.objects.filter(data_version=dv).count(), 2)
        original = DemandVersion.objects.get(data_version=dv, code='DV-A01-V0')
        copied = copy_demand_version(original)
        self.assertEqual(copied.status, '草稿')
        self.assertEqual(copied.lines.count(), original.lines.count())
        sop_copy, created = run_plan('S&OP', data_version=dv, selected_demand_version_id=copied.pk)
        self.assertTrue(created)
        self.assertEqual(sop_copy.selected_demand_version_id, copied.pk)
        self.assertEqual(sop_copy.result['raw']['total_demand'], '880')
        # 默认计算仍只选最新已发布版本
        self.assertEqual(sop.result['selected_demand_version']['code'], 'DV-A01-V0')
        # 差异对比支持不同粒度
        wk = DemandVersion.objects.get(data_version=dv, code='DV-A01-WK')
        diff = diff_demand_versions(original, wk)
        self.assertEqual(diff['total_a'], '880')
        self.assertEqual(diff['total_b'], '340')

        # 无显式拆分规则时禁止默认平均拆分
        dv2 = self._new_demo_version('GAP-NOSPLIT')
        sku = SKU.objects.get(code='SKU-CASE-A')
        node = sku  # placeholder replaced below
        from platform_core.models import SupplyNode
        node = SupplyNode.objects.get(code='N-ZA')
        dv_line = DemandVersion.objects.create(data_version=dv2, code='DV-NS', name='无拆分规则周需求',
                                               status='已发布', version_no='V1', granularity='周')
        DemandLine.objects.create(demand_version=dv_line, sku=sku, node=node, demand_date=date(2026, 12, 1),
                                  period_end=date(2026, 12, 7), granularity='周', quantity=Decimal('70'),
                                  uom=sku.base_uom)
        with self.assertRaises(PlanInputError) as ctx:
            run_plan('S&OP', data_version=dv2)
        self.assertIn('显式拆分规则', str(ctx.exception))

        # 同版本月/周/日周期重叠禁止重复累计
        dv3 = self._new_demo_version('GAP-OVERLAP')
        profile = DemandSplitProfile.objects.create(data_version=dv3, code='SP', name='月权重', basis='月')
        from platform_core.models import DemandSplitWeight
        for d in range(1, 32):
            DemandSplitWeight.objects.create(profile=profile, bucket=d, weight=Decimal('1'))
        dv_ov = DemandVersion.objects.create(data_version=dv3, code='DV-OV', name='重叠需求', status='已发布',
                                             version_no='V1', granularity='混合')
        DemandLine.objects.create(demand_version=dv_ov, sku=sku, node=node, demand_date=date(2026, 12, 1),
                                  period_end=date(2026, 12, 31), granularity='月', split_profile=profile,
                                  quantity=Decimal('310'), uom=sku.base_uom)
        DemandLine.objects.create(demand_version=dv_ov, sku=sku, node=node, demand_date=date(2026, 12, 5),
                                  granularity='日', quantity=Decimal('10'), uom=sku.base_uom)
        with self.assertRaises(PlanInputError) as ctx:
            run_plan('S&OP', data_version=dv3)
        self.assertIn('重复', str(ctx.exception))

        # 订单已包含在预测中：不重复累计
        dv4 = self._new_demo_version('GAP-ORDER')
        dv_o = DemandVersion.objects.create(data_version=dv4, code='DV-O', name='预测含订单', status='已发布',
                                            version_no='V1', granularity='日', demand_type='预测含订单')
        DemandLine.objects.create(demand_version=dv_o, sku=sku, node=node, demand_date=date(2026, 12, 5),
                                  quantity=Decimal('100'), demand_kind='预测', uom=sku.base_uom)
        DemandLine.objects.create(demand_version=dv_o, sku=sku, node=node, demand_date=date(2026, 12, 6),
                                  quantity=Decimal('40'), demand_kind='订单', order_included_in_forecast=True,
                                  uom=sku.base_uom)
        DemandLine.objects.create(demand_version=dv_o, sku=sku, node=node, demand_date=date(2026, 12, 7),
                                  quantity=Decimal('25'), demand_kind='急单', order_included_in_forecast=False,
                                  uom=sku.base_uom)
        sop_o, _ = run_plan('S&OP', data_version=dv4)
        self.assertEqual(sop_o.result['raw']['total_demand'], '125')
        self.assertTrue(any('不重复累计' in w for w in sop_o.warnings))

    def _new_demo_version(self, code):
        scn = Scenario.objects.create(chain='A', title=f'{code} 合成场景', inputs={})
        dv = get_or_create_version(scn)
        dv.demo_rules_enabled = True
        dv.save(update_fields=['demo_rules_enabled'])
        return dv

    def test_03_inventory_carryover_no_double_use_and_unreleased_excluded(self):
        dv = self.dv('CASE-A01', 'V0')
        inv = FinishedInventorySupply.objects.get(data_version=dv, sku__code='SKU-CASE-A', supply_type='现货')
        inv.quantity = Decimal('300')  # 大于第1周需求210，余90应结转第2周
        inv.save()
        # 未放行供给不得抵扣需求
        sku_b = SKU.objects.get(code='SKU-CASE-B')
        from platform_core.models import SupplyNode
        FinishedInventorySupply.objects.create(
            data_version=dv, sku=sku_b, node=SupplyNode.objects.get(code='N-ZA'), supply_type='确认供给',
            quantity=Decimal('500'), available_date=date(2026, 12, 1), release_status='未放行',
            uom=sku_b.base_uom, source='测试', data_nature='合成数据')
        sop, _ = run_plan('S&OP', data_version=dv)
        self.assertTrue(any('未放行' in w for w in sop.warnings))
        a_weeks = sorted([w for w in sop.result['weekly_rows'] if w['sku_code'] == 'SKU-CASE-A'],
                         key=lambda w: w['week_start'])
        self.assertGreaterEqual(len(a_weeks), 2)
        # 每周期初 = 上周期末，且存在跨周结存 90（第1个自然周剩余 120 继续结转）
        prev_ending = Decimal('0')
        for w in a_weeks:
            self.assertEqual(Decimal(w['opening_inventory']), prev_ending)
            self.assertEqual(Decimal(w['ending_inventory']),
                             Decimal(w['opening_inventory']) + Decimal(w['spot_supply']) + Decimal(w['confirmed_supply']) - Decimal(w['on_time_satisfied']))
            prev_ending = Decimal(w['ending_inventory'])
        self.assertTrue(any(Decimal(w['opening_inventory']) > 0 for w in a_weeks[1:]))
        # 跨周汇总：供给只使用一次，不重复抵扣
        self.assertEqual(sum(Decimal(w['spot_supply']) for w in a_weeks), Decimal('300'))
        self.assertEqual(sum(Decimal(w['confirmed_supply']) for w in a_weeks), Decimal('0'))
        self.assertEqual(sum(Decimal(w['demand_qty']) for w in a_weeks), Decimal('630'))
        self.assertEqual(sum(Decimal(w['on_time_satisfied']) for w in a_weeks), Decimal('300'))
        self.assertEqual(sum(Decimal(w['on_time_gap']) for w in a_weeks), Decimal('330'))
        # 未放行 500 未计入覆盖：总覆盖=300（A）+50（B现货）=350
        self.assertEqual(sop.result['raw']['total_covered'], '350')
        self.assertEqual(sop.result['raw']['total_gap'], str(Decimal('880') - Decimal('350')))

    def test_04_frozen_confirmed_dedupe_and_release_timing(self):
        dv = self.dv('CASE-A04', 'V0')
        sop, mps, daily = self.run_all(dv)
        self.assertEqual(sop.result['raw']['total_covered'], '40')  # 仅确认供给40，冻结同单不重复
        frozen_a = daily.plan_results.get(status='冻结锁定', sku__code='SKU-CASE-A')
        self.assertIn('去重', frozen_a.note)
        fm = {m['label']: m['value'] for m in daily.result['fulfillment_metrics']}
        # F02 修正：确认供给A40与冻结同单预计放行12-10 10:00，不得计入12-09按期供给
        fm = {m['label']: m['value'] for m in daily.result['fulfillment_metrics']}
        self.assertEqual(fm['按期满足量'], '270')
        self.assertEqual(fm['延期可满足量'], '100')
        self.assertEqual(fm['未满足量'], '90')
        gm = {m['label']: m['value'] for m in daily.result['gross_fulfillment_metrics']}
        self.assertEqual(gm['总需求'], '500')
        self.assertEqual(gm['按期满足量（全需求口径）'], '310')
        self.assertEqual(gm['延期可满足量（全需求口径）'], '100')
        self.assertEqual(gm['最终未满足量（全需求口径）'], '90')
        self.assertTrue(daily.result['reconciliation']['demand_scope']['equation_ok'])
        ff = {(f['sku_code'], f['gap_date']): f for f in daily.result['fulfillment']}
        self.assertEqual(ff[('SKU-CASE-B', '2026-12-09')]['on_time_qty'], '0')
        self.assertEqual(ff[('SKU-CASE-B', '2026-12-09')]['delayed_qty'], '100')
        self.assertEqual(ff[('SKU-CASE-A', '2026-12-09')]['demand_gap'], '200')
        self.assertEqual(ff[('SKU-CASE-A', '2026-12-09')]['on_time_qty'], '110')
        self.assertEqual(ff[('SKU-CASE-A', '2026-12-09')]['unmet_qty'], '90')
        self.assertEqual(ff[('SKU-CASE-A', '2026-12-10')]['demand_gap'], '160')
        self.assertEqual(ff[('SKU-CASE-A', '2026-12-10')]['on_time_qty'], '160')
        # 冻结行不可被无授权修改
        with self.assertRaises(PlanStateError) as ctx:
            apply_adjustment(daily, frozen_a, '调整数量', '10', '无授权修改')
        self.assertIn('冻结', str(ctx.exception))
        daily.plan_results.filter(pk=frozen_a.pk).update(quantity=Decimal('999'))
        self.assertTrue(any('冻结计划行被改动' in v for v in validate_daily_run(daily)))
        with self.assertRaises(PlanStateError):
            confirm_run(daily)

        # 完成时间≠放行时间：放行参数待确认时未放行产出不得按期抵扣
        p = ReleaseParameter.objects.get(data_version=dv, param_name='放行检验时长')
        p.confirmation_status = '待确认'
        p.save()
        sop2, _ = run_plan('S&OP', data_version=dv)
        mps2, _ = run_plan('MPS', data_version=dv)
        daily2, _ = run_plan('日计划', data_version=dv, source_run=mps2)
        suggestion = daily2.plan_results.filter(status='日计划建议').first()
        self.assertEqual(suggestion.release_status, '未放行')
        self.assertIsNone(suggestion.expected_release_time)
        fm2 = {m['label']: m['value'] for m in daily2.result['fulfillment_metrics']}
        self.assertEqual(fm2['按期满足量'], '0')
        self.assertTrue(any('没有生效的质量放行参数' in w for w in daily2.warnings))


class CapacityMaterialTests(GapBase):
    def test_05_06_16_qualification_shared_capacity_cross_factory_recovery(self):
        results = {}
        for ver in ('V0', 'V1', 'V2'):
            dv = self.dv('CASE-A02', ver)
            sop, mps, daily = self.run_all(dv)
            results[ver] = (dv, sop, mps, daily)
            # 不合资格/无产能产线不排产：L02 从未生产 SKU-CASE-A
            self.assertFalse(any(a['line_code'] == 'L02' and a['sku_code'] == 'SKU-CASE-A' for a in mps.result['allocations']))
            for a in mps.result['allocations']:
                self.assertIn((a['line_code'], a['sku_code']), {('L01', 'SKU-CASE-A'), ('L01', 'SKU-CASE-B'), ('L02', 'SKU-CASE-B'), ('L03', 'SKU-CASE-A'), ('L03', 'SKU-CASE-B')})
            # 多 SKU 共享产线不超分：班次负荷 ≤100%，全量复校通过
            self.assertEqual(validate_daily_run(daily), [])
            for r in daily.result['slot_checks']:
                if r['calendar_type'] == '生产':
                    self.assertLessEqual(Decimal(r['load_pct']), Decimal('100.01'), f'{ver} {r["line_code"]} {r["plan_date"]}')
        # V0：主工厂产能充足，F02 未被使用
        v0_alloc = results['V0'][2].result['allocations']
        self.assertEqual(sum(a['quantity'] for a in v0_alloc if a['factory_code'] == 'F02'), 0)
        # V1：主工厂 L01 停机 420 分钟，冻结产出 60 先抵减待安排需求后，备选 F02 L03 合法补产 410 箱
        # （旧预期 470 未抵减冻结产出；新口径 1340 = 60 冻结 + 1340 新增中的 410 F02，总计 1400 无额外库存）
        v1_alloc = results['V1'][2].result['allocations']
        self.assertEqual(sum(Decimal(a['quantity']) for a in v1_alloc if a['factory_code'] == 'F02'), Decimal('410'))
        self.assertEqual(results['V1'][2].result['raw']['remaining_total'], '0')
        self.assertEqual(results['V1'][2].result['raw']['requirement_after_frozen'], '1340')
        self.assertEqual(results['V1'][2].result['raw']['planned_total'], '1340')
        self.assertEqual(results['V1'][2].result['reconciliation']['frozen_counted_supply'], '60')
        self.assertEqual(results['V1'][2].result['reconciliation']['extra_production_inventory'], '0')
        self.assertEqual(results['V1'][2].result['reconciliation']['total_demand'], '1400')
        self.assertEqual(results['V0'][2].result['raw']['planned_total'], '1340')
        self.assertEqual(results['V2'][2].result['raw']['planned_total'], '1340')
        # V2：恢复班次（L01/L02 D2）重新计算后减少外厂依赖，F02 回归 0，且约束全部满足
        v2_alloc = results['V2'][2].result['allocations']
        self.assertEqual(sum(Decimal(a['quantity']) for a in v2_alloc if a['factory_code'] == 'F02'), Decimal('0'))
        self.assertEqual(results['V2'][2].result['raw']['remaining_total'], '0')
        self.assertNotEqual(results['V2'][0].pk, results['V0'][0].pk)
        self.assertNotEqual(results['V2'][1].input_hash, results['V0'][1].input_hash)

    def test_07_08_09_materials_factory_isolation_batches_and_shared_balance(self):
        dv = self.dv('CASE-A04', 'V0')
        sop, mps, daily = self.run_all(dv)
        # 多批次到货按时间生效：12-09 只用 12-01 到货批次（含冻结40占用），不足 50 保留缺口
        self.assertEqual(sop.result['raw']['total_gap'], '460')
        self.assertEqual(mps.result['raw']['planned_total'], '340')
        self.assertEqual(mps.result['raw']['remaining_total'], '90')
        self.assertEqual(mps.result['reconciliation']['frozen_counted_supply'], '30')
        self.assertEqual(mps.result['reconciliation']['requirement_after_frozen'], '430')
        rem = mps.result['remaining_gaps'][0]
        self.assertEqual(rem['gap_qty'], '90')
        self.assertIn('包材', rem['reason'])
        mats = {m['material_code']: m for m in mps.result['material_summary']}
        self.assertEqual(mats['MAT-CASE-A']['factory_code'], 'F01')
        self.assertEqual(mats['MAT-CASE-A']['available'], '450')
        batches = {b['batch_no']: b for b in mats['MAT-CASE-A']['batches']}
        self.assertEqual(batches['B-A04-A1']['frozen_used'], '40')
        self.assertEqual(batches['B-A04-A1']['planned_used'], '110')
        self.assertEqual(batches['B-A04-A1']['remaining'], '0')
        self.assertEqual(batches['B-A04-A2']['planned_used'], '160')
        self.assertEqual(batches['B-A04-A2']['remaining'], '140')
        for m in mps.result['material_summary']:
            self.assertGreaterEqual(Decimal(m['remaining']), Decimal('0'))

        # A02 V1：备选工厂 F02 使用本厂物料；F02 物料置0后不得借用 F01 物料
        dv2 = self.dv('CASE-A02', 'V1')
        mps2, _ = run_plan('MPS', data_version=dv2)
        f2 = [m for m in mps2.result['material_summary'] if m['factory_code'] == 'F02']
        self.assertTrue(f2 and all(Decimal(m['available']) > 0 for m in f2))
        mat_f2 = MaterialInventory.objects.filter(data_version=dv2, factory__code='F02', material_code='MAT-CASE-A')
        self.assertEqual(mat_f2.count(), 1)
        mat_f2.update(available_qty=Decimal('0'))
        mps3, _ = run_plan('MPS', data_version=dv2)
        self.assertFalse(any(a['factory_code'] == 'F02' and a['sku_code'] == 'SKU-CASE-A' for a in mps3.result['allocations']))
        self.assertGreater(Decimal(mps3.result['raw']['remaining_total']), 0)
        mats3 = {(m['factory_code'], m['material_code']): m for m in mps3.result['material_summary']}
        self.assertEqual(mats3[('F02', 'MAT-CASE-A')]['remaining'], '0')
        self.assertGreaterEqual(Decimal(mats3[('F01', 'MAT-CASE-A')]['remaining']), 0)

        # A03 V0：同厂多 SKU 共享同一物料余额且不超分
        dv3 = self.dv('CASE-A03', 'V0')
        _sop3, mps4, _daily3 = self.run_all(dv3)
        m_split = next(m for m in mps4.result['material_summary'] if m['material_code'] == 'MAT-SPLIT-PACK')
        self.assertEqual(m_split['factory_code'], 'F02')
        self.assertEqual(m_split['available'], '1200')
        self.assertEqual(m_split['planned_used'], '400')
        self.assertEqual(m_split['remaining'], '800')
        self.assertGreaterEqual(Decimal(m_split['remaining']), Decimal('0'))

    def test_15_packaging_delay_and_quality_exception_replanned_across_versions(self):
        metrics = {}
        for ver in ('V0', 'V1', 'V2'):
            dv = self.dv('CASE-A04', ver)
            _sop, mps, daily = self.run_all(dv)
            metrics[ver] = (mps.result['raw'], {m['label']: m['value'] for m in daily.result['fulfillment_metrics']})
        # P0-01/P0-04 修正：去重后冻结 B30 抵减需求，新增排产旧口径 410/210/460 → 新口径 380/180/430
        self.assertEqual(metrics['V0'][0]['planned_total'], '340')
        self.assertEqual(metrics['V1'][0]['planned_total'], '180')  # 第二批包材延期至12-13
        self.assertEqual(metrics['V1'][0]['remaining_total'], '250')
        self.assertEqual(metrics['V2'][0]['planned_total'], '430')  # 拆批加急恢复
        self.assertEqual(metrics['V2'][0]['remaining_total'], '0')
        self.assertEqual(metrics['V1'][1]['未满足量'], '250')
        self.assertEqual(metrics['V2'][1]['按期满足量'], '360')
        self.assertEqual(metrics['V2'][1]['延期可满足量'], '100')
        self.assertEqual(metrics['V2'][1]['未满足量'], '0')
        self.assertEqual(metrics['V1'][1]['按期满足量'], '110')


class SemiAndRevalidationTests(GapBase):
    def test_11_12_13_semi_batching_split_ratio_yield_and_conservation(self):
        kpis = {}
        for ver in ('V0', 'V1', 'V2'):
            dv = self.dv('CASE-A03', ver)
            sop, mps, daily = self.run_all(dv)
            kpis[ver] = mps.result['raw']
            self.assertEqual(validate_daily_run(daily), [])
            # 收率与数量守恒，组批范围与连续生产
            rels = SkuSemiRelation.objects.filter(batch_planning_enabled=True, semi_finished__code='SF-SPLIT')
            ratios = {}
            boxes = {}
            for r in mps.result['allocations']:
                boxes[r['sku_id']] = boxes.get(r['sku_id'], Decimal('0')) + Decimal(r['quantity'])
            for rel in rels:
                if rel.sku_id in boxes:
                    semi_qty = boxes[rel.sku_id] * rel.qty_per_unit
                    ratios[rel.sku.code] = semi_qty
            total_semi = sum(ratios.values(), Decimal('0'))
            for rel in rels:
                if rel.sku.code in ratios and total_semi > 0:
                    share = ratios[rel.sku.code] / total_semi
                    self.assertGreaterEqual(share, rel.min_ratio)
                    self.assertLessEqual(share, rel.max_ratio)
            good_total = Decimal('0')
            for b in mps.result['semi_batches']:
                good = Decimal(b['good_qty'])
                raw = Decimal(b['raw_input_qty'])
                yield_rate = Decimal(b['yield_rate'])
                good_total += good
                self.assertLessEqual(abs(raw * yield_rate - good), Decimal('0.01'))
                self.assertGreaterEqual(good, Decimal('200'))  # 有效最小起做量 = max(200, 0.5*400)
                self.assertLessEqual(good, Decimal('500'))    # 最大组批量
                self.assertGreaterEqual(Decimal(b['hours_used']), Decimal('0.5'))  # 连续生产小时
            if total_semi > 0:
                self.assertGreaterEqual(good_total, total_semi)
            if ver == 'V0':
                self.assertEqual(mps.result['raw']['planned_total'], '400')
                self.assertEqual([b['good_qty'] for b in mps.result['semi_batches']], ['500', '300'])
                self.assertEqual(ratios['SKU-SPLIT-A'] / total_semi, Decimal('0.6'))
            if ver == 'V1':
                # 比例上限 0.7：A 被裁剪到 233 箱，B 100 箱，剩余缺口 167 受 R-M-007 约束
                self.assertEqual(mps.result['raw']['planned_total'], '333')
                self.assertEqual(mps.result['raw']['remaining_total'], '167')
                self.assertIn('分装比例约束', mps.result['remaining_gaps'][0]['reason'])
                shares = {k: v / total_semi for k, v in ratios.items()}
                self.assertLessEqual(shares['SKU-SPLIT-A'], Decimal('0.7'))
                self.assertEqual([b['good_qty'] for b in mps.result['semi_batches']], ['500', '200'])
                self.assertEqual(mps.result['semi_batches'][-1]['extra_qty'], '34')
            if ver == 'V2':
                self.assertEqual(mps.result['raw']['planned_total'], '640')
                self.assertEqual(mps.result['raw']['remaining_total'], '0')
                self.assertEqual([b['batch_code'] for b in mps.result['semi_batches']], ['SF-SPLIT-B001', 'SF-SPLIT-B002', 'SF-SPLIT-B003'])
                self.assertEqual(sum(Decimal(b['hours_used']) for b in mps.result['semi_batches']), Decimal('3.2'))
        self.assertEqual(kpis['V1']['planned_total'], '333')
        self.assertEqual(kpis['V2']['planned_total'], '640')
        self.assertNotEqual(kpis['V2']['total_gap'], kpis['V0']['total_gap'])

        # 共享半成品+共享产线工时：L03 12-10 D1 负荷 = 成品5h + 换线0.5h + 半成品2h = 7.5h/8h = 93.75%
        dv0 = self.dv('CASE-A03', 'V0')
        _s, _m, daily0 = self.run_all(dv0)
        slot = next(c for c in daily0.result['slot_checks'] if c['line_code'] == 'L03' and c['plan_date'] == '2026-12-10' and c['shift_code'] == 'D1')
        self.assertEqual(slot['semi_hours'], '2')
        self.assertEqual(slot['load_hours'], '7.5')
        self.assertEqual(slot['load_pct'], '93.75')
        self.assertEqual(slot['status'], '高负荷')

        # 固定分装比例（非可调）：克隆 A03 V1 场景并改为固定比例 0.6/0.4，验证裁剪到 250 箱
        rel_a = SkuSemiRelation.objects.get(sku__code='SKU-SPLIT-A', semi_finished__code='SF-SPLIT')
        rel_b = SkuSemiRelation.objects.get(sku__code='SKU-SPLIT-B', semi_finished__code='SF-SPLIT')
        for rel, ratio in ((rel_a, Decimal('0.6')), (rel_b, Decimal('0.4'))):
            rel.ratio_adjustable = False
            rel.split_ratio = ratio
            rel.min_ratio = None
            rel.max_ratio = None
            rel.save()
        src_scn = Scenario.objects.get(title__startswith='CASE-A03 V1 ')
        new_scn = Scenario.objects.create(chain='A', title='A03 固定比例克隆', inputs={})
        clone_dv = clone_scenario_data(src_scn, new_scn)
        mps_fixed, _ = run_plan('MPS', data_version=clone_dv)
        # 固定比例下 A:B = 0.6:0.4 -> 可行半成品500kg -> A 150箱 / B 100箱
        alloc_fixed = {a['sku_code']: Decimal(a['quantity']) for a in mps_fixed.result['allocations']}
        self.assertEqual(alloc_fixed.get('SKU-SPLIT-A'), Decimal('150'))
        self.assertEqual(alloc_fixed.get('SKU-SPLIT-B'), Decimal('100'))
        self.assertEqual(mps_fixed.result['raw']['planned_total'], '250')
        self.assertEqual(mps_fixed.result['raw']['remaining_total'], '250')

    def test_10_11_17_manual_adjustment_full_revalidation_and_confirm_reject(self):
        # 主演示场景：SKU-125-A 最小起做量50 + 连续生产0.5h*106.5 -> 向上取整54
        dv = Scenario.objects.get(title='DEV-02 结构化计划演示（合成）').data_version
        sop, mps, daily = self.run_all(dv)
        row = daily.plan_results.filter(status='日计划建议', sku__code='SKU-125-A').first()
        with self.assertRaises(PlanStateError) as ctx:
            apply_adjustment(daily, row, '调整数量', '10', '低于起做量')
        self.assertIn('最小起做量', str(ctx.exception))
        # A03 V1：调整后破坏分装比例上限 -> 拒绝
        dv3 = self.dv('CASE-A03', 'V1')
        sop3, mps3, daily3 = self.run_all(dv3)
        row_a = daily3.plan_results.filter(sku__code='SKU-SPLIT-A').first()
        with self.assertRaises(PlanStateError) as ctx:
            apply_adjustment(daily3, row_a, '调整数量', '240', '提高A比例')
        self.assertIn('分装比例', str(ctx.exception))
        # 减少 B 使比例超出限制 -> 拒绝；在比例与产能/物料允许范围内的调整则通过并留痕
        row_b = daily3.plan_results.filter(sku__code='SKU-SPLIT-B').first()
        with self.assertRaises(PlanStateError):
            apply_adjustment(daily3, row_b, '调整数量', '80', '减少B导致A比例超限')
        with self.assertRaises(PlanStateError):
            apply_adjustment(daily3, row_b, '取消计划', '', '取消B导致比例超限')
        adj = apply_adjustment(daily3, row_a, '调整数量', '200', '计划员下调A同时保持分装比例')
        row_a.refresh_from_db()
        self.assertEqual(row_a.quantity, Decimal('233'))  # 旧运行不被覆盖
        child = adj.plan_run
        self.assertNotEqual(child.pk, daily3.pk)
        self.assertEqual(child.parent_run_id, daily3.pk)
        new_row_a = child.plan_results.get(pk=adj.plan_result_id)
        self.assertEqual(new_row_a.quantity, Decimal('200'))
        self.assertEqual(adj.after_qty, Decimal('200'))
        self.assertEqual(validate_daily_run(child), [])
        self.assertEqual(validate_daily_run(daily3), [])
        # A04 V0：增加数量导致物料不足 -> 拒绝
        dv4 = self.dv('CASE-A04', 'V0')
        _s4, _m4, daily4 = self.run_all(dv4)
        row_4 = daily4.plan_results.filter(status='日计划建议', sku__code='SKU-CASE-A', plan_date=date(2026, 12, 9)).first()
        with self.assertRaises(PlanStateError) as ctx:
            apply_adjustment(daily4, row_4, '调整数量', '160', '超出包材可用量')
        self.assertIn('物料', str(ctx.exception))
        # 直接篡改计划行绕过调整接口 -> 确认时全量复校拒绝
        daily4.plan_results.filter(pk=row_4.pk).update(quantity=Decimal('9999'))
        with self.assertRaises(PlanStateError) as ctx:
            confirm_run(daily4)
        self.assertIn('全量硬约束复校', str(ctx.exception))


class StalenessAndPagesTests(GapBase):
    def test_18_19_rules_master_change_staleness_demo_mode_isolation_and_snapshot(self):
        dv = self.dv('CASE-A02', 'V0')
        sop, mps, daily = self.run_all(dv)
        self.assertEqual(sop.scenario_id, dv.scenario_id)
        self.assertEqual(sop.input_revision, dv.revision)
        self.assertIsNotNone(sop.selected_demand_version_id)
        self.assertIn('sku', sop.master_snapshot)
        snapshot_before = {k: v for k, v in sop.snapshot.items() if k != 'data_version'}
        result_before = dict(sop.result)

        # 主数据变化（SKU 净含量影响 kg/h→箱/h）触发过期，历史快照与结果不变
        sku = SKU.objects.get(code='SKU-CASE-A')
        sku.net_weight_g = Decimal('2500')
        sku.save()
        self.assertTrue(is_stale(sop))
        self.assertTrue(is_stale(mps))
        self.assertTrue(is_stale(daily))
        sop.refresh_from_db()
        self.assertEqual({k: v for k, v in sop.snapshot.items() if k != 'data_version'}, snapshot_before)
        self.assertEqual(sop.result, result_before)
        with self.assertRaises(PlanStateError):
            confirm_run(sop)
        sop2, created = run_plan('S&OP', data_version=dv)
        self.assertTrue(created)
        self.assertNotEqual(sop2.input_hash, sop.input_hash)

        # 输入修订变化触发过期
        dv.revision = 2
        dv.save(update_fields=['revision'])
        self.assertTrue(is_stale(sop2))
        sop3, created = run_plan('S&OP', data_version=dv)
        self.assertTrue(created)
        self.assertEqual(sop3.input_revision, 2)

        # 演示假设规则必须在显式启用的演示场景使用
        scn = Scenario.objects.create(chain='A', title='非演示场景未启用', inputs={})
        non_demo = get_or_create_version(scn)
        self.assertFalse(non_demo.demo_rules_enabled)
        with self.assertRaises(PlanInputError) as ctx:
            run_plan('S&OP', data_version=non_demo)
        self.assertIn('演示假设', str(ctx.exception))
        non_demo.demo_rules_enabled = True
        non_demo.save(update_fields=['demo_rules_enabled'])
        run, _ = run_plan('S&OP', data_version=non_demo)
        self.assertEqual(run.result['raw']['total_demand'], '0')

        # 场景隔离：修改克隆场景数据不影响源场景有效期
        new_scn = Scenario.objects.create(chain='A', title='A02 克隆隔离', inputs={})
        clone_dv = clone_scenario_data(Scenario.objects.get(title__startswith='CASE-A02 V0 '), new_scn)
        clone_sop, _ = run_plan('S&OP', data_version=clone_dv)
        clone_sop.result['raw']['total_demand'] = 'tampered-in-memory'
        self.assertNotEqual(clone_sop.result['raw']['total_demand'], '1400')
        clone_sop.refresh_from_db()
        self.assertEqual(clone_sop.result['raw']['total_demand'], '1400')
        clone_mps, _ = run_plan('MPS', data_version=clone_dv)
        mat = MaterialInventory.objects.filter(data_version=clone_dv).first()
        mat.available_qty = Decimal('1')
        mat.save()
        self.assertTrue(is_stale(clone_mps))
        self.assertFalse(is_stale(sop3))

    def test_20_pages_simulation_run_and_excel_consistency(self):
        # 模拟运行 CASE-A03 的 V0/V1/V2，并校验页面/运行/Excel 一致
        resp = self.client.post(reverse('platform:simulation_run'), {'case': 'CASE-A03'})
        self.assertEqual(resp.status_code, 302)
        page = self.client.get(reverse('platform:simulation_compare') + '?case=CASE-A03')
        self.assertEqual(page.status_code, 200)
        for label in ('V0', 'V1', 'V2', '基准方案', '变更方案', '调整方案', 'CASE-A03'):
            self.assertContains(page, label)
        for ver in ('V0', 'V1', 'V2'):
            dv = self.dv('CASE-A03', ver)
            daily = latest_run(dv, '日计划')
            self.assertIsNotNone(daily)
            self.assertEqual(daily.plan_run_snapshot if hasattr(daily, 'plan_run_snapshot') else daily.status, daily.status)
            # 页面（组批与分装明细）读取的是实际计算结果
            page_semi = self.client.get(reverse('platform:daily_semi') + f'?version={dv.pk}')
            self.assertEqual(page_semi.status_code, 200)
            self.assertContains(page_semi, 'SF-SPLIT-B001')
            self.assertContains(page_semi, '分装比例')
            # 页面（质量放行及保供）与运行结果一致
            page_ff = self.client.get(reverse('platform:quality_fulfillment') + f'?version={dv.pk}')
            self.assertEqual(page_ff.status_code, 200)
            for m in daily.result['fulfillment_metrics']:
                self.assertContains(page_ff, m['value'])
            # Excel 导出与 PlanResult / SemiBatchPlan / 保供结果一致
            exp = self.client.get(reverse('platform:run_export', args=[daily.pk]))
            self.assertEqual(exp.status_code, 200)
            self.assertEqual(exp['Content-Type'], XLSX)
            wb = load_workbook(BytesIO(exp.content), read_only=True)
            self.assertIn('半成品组批', wb.sheetnames)
            self.assertIn('质量放行保供', wb.sheetnames)
            self.assertIn('质量放行与组批', wb.sheetnames)
            semi_rows = list(wb['半成品组批'].iter_rows(values_only=True))[1:]
            self.assertEqual(len(semi_rows), daily.semi_batches.count())
            self.assertEqual([r[0] for r in semi_rows], [b.batch_code for b in daily.semi_batches.order_by('plan_date', 'line__code', 'batch_code')])
            ff_rows = list(wb['质量放行保供'].iter_rows(values_only=True))[1:]
            self.assertEqual(len(ff_rows), len(daily.result['fulfillment']))
            plan_rows = list(wb['计划结果'].iter_rows(values_only=True))[1:]
            self.assertEqual(len(plan_rows), daily.plan_results.count())
            wb.close()
            # 日计划页面展示组批编号与预计放行时间
            page_daily = self.client.get(reverse('platform:daily_plan') + f'?version={dv.pk}')
            self.assertEqual(page_daily.status_code, 200)
            first = daily.plan_results.order_by('plan_date', 'line__code', 'shift_code', 'sku__code').first()
            self.assertContains(page_daily, first.batch_code)
        # 所有菜单页面可访问
        for group in NAV:
            for item in group['items']:
                name, *args = item['url']
                url = reverse(name, args=args)
                self.assertEqual(self.client.get(url).status_code, 200, f'{item["label"]} {url}')
        # 周度平衡页读取实际结果并在有 MPS 时给出计划供给列
        dv0 = self.dv('CASE-A01', 'V0')
        self.run_all(dv0)
        page_week = self.client.get(reverse('platform:sop_weekly') + f'?version={dv0.pk}')
        self.assertEqual(page_week.status_code, 200)
        self.assertContains(page_week, '期初库存')
        self.assertContains(page_week, '排产后未满足缺口')
        self.assertContains(page_week, 'SKU-CASE-A')
        page_matrix = self.client.get(reverse('platform:mps_matrix') + f'?version={dv0.pk}')
        self.assertEqual(page_matrix.status_code, 200)
        self.assertContains(page_matrix, '工厂 × SKU × 日期')
        page_dm = self.client.get(reverse('platform:daily_matrix') + f'?version={dv0.pk}')
        self.assertEqual(page_dm.status_code, 200)
        self.assertContains(page_dm, '产线 × 日期/班次')
