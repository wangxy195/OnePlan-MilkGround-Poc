from datetime import date
from decimal import Decimal
from io import BytesIO

from django.core.management import call_command
from django.test import TestCase, Client
from django.urls import reverse
from openpyxl import load_workbook

from poc.models import Scenario
from platform_core.models import (
    DataVersion, DemandVersion, DemandLine, FinishedInventorySupply, ChangeoverRule, BusinessRule,
    PlanRun, PlanResult, SupplyGap, PlanAdjustment, ReleaseParameter, FrozenProductionPlan,
    MaterialInventory, SKU, SupplyNode, Uom,
)
from platform_core.services.plan_inputs import (
    load_scenario_inputs, load_rules, RULE_VERSION, PlanInputError,
)
from platform_core.services.plan_engine import (
    run_plan, is_stale, confirm_run, apply_adjustment, latest_run, PlanStateError,
    compute_sop, load_rule_set, diff_demand_versions, compute_mps,
)
from platform_core.services.versioning import ensure_reference_version, clone_scenario_data, get_or_create_version
from platform_core.navigation import NAV, PENDING

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


class Dev02Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_dev01', verbosity=0)
        call_command('seed_demo', verbosity=0)
        call_command('seed_dev02', verbosity=0)

    def setUp(self):
        self.scenario = Scenario.objects.get(title='DEV-02 结构化计划演示（合成）')
        self.dv = self.scenario.data_version
        self.client = Client()

    def run_all(self):
        sop, _ = run_plan('S&OP', data_version=self.dv)
        mps, _ = run_plan('MPS', data_version=self.dv)
        daily, _ = run_plan('日计划', data_version=self.dv, source_run=mps)
        return sop, mps, daily


class RuleAndInputTests(Dev02Base):
    def test_seed_dev02_idempotent_and_rules_versioned_with_assumptions(self):
        before = (BusinessRule.objects.count(), DemandLine.objects.count(), FinishedInventorySupply.objects.count(),
                  PlanRun.objects.count())
        call_command('seed_dev02', verbosity=0)
        after = (BusinessRule.objects.count(), DemandLine.objects.count(), FinishedInventorySupply.objects.count(),
                 PlanRun.objects.count())
        self.assertEqual(before, after)
        usable, pending = load_rules()
        codes = {r.code for r in usable}
        self.assertIn('R-S-003', codes)
        self.assertNotIn('R-D-004', codes)  # 待确认规则不得作为硬约束
        self.assertEqual([r.code for r in pending], ['R-D-004'])
        self.assertTrue(all(r.rule_version == RULE_VERSION for r in usable + pending))
        # 旧 DEMO-0.1 规则不参与 DEV-02 规则集
        self.assertFalse(any(r.rule_version == 'DEMO-0.1' for r in usable + pending))

    def test_reference_version_is_rejected_and_not_read(self):
        ref = ensure_reference_version()
        with self.assertRaises(PlanInputError):
            load_scenario_inputs(data_version=ref)
        with self.assertRaises(PlanInputError):
            run_plan('S&OP', data_version=ref)
        # 场景版本输入不包含参考版本的 100 箱需求
        inputs = load_scenario_inputs(scenario=self.scenario)
        self.assertTrue(all(v.data_version_id == self.dv.pk for v in inputs['demand_versions']))
        self.assertFalse(any(l.demand_version.data_version_id == ref.pk for l in inputs['demand_lines']))
        sop, _ = run_plan('S&OP', data_version=self.dv)
        self.assertEqual(sop.result['raw']['total_demand'], '1780')

    def test_missing_required_rule_fails_instead_of_hidden_default(self):
        BusinessRule.objects.filter(code='R-S-003', rule_version=RULE_VERSION).delete()
        with self.assertRaises(PlanInputError):
            run_plan('S&OP', data_version=self.dv)
        self.assertEqual(PlanRun.objects.count(), 0)

    def test_rules_are_driven_by_business_rule_parameters_not_hardcoded(self):
        # 删除 L01 A↔B 的 ChangeoverRule，回退到规则 R-M-006 默认 30 分钟
        ChangeoverRule.objects.filter(data_version=self.dv, line__code='L01').delete()
        mps, _ = run_plan('MPS', data_version=self.dv)
        row = next(a for a in mps.result['allocations'] if a['sku_code'] == 'SKU-125-B' and a['line_code'] == 'L01')
        self.assertEqual(row['changeover_minutes'], 30)
        self.assertIn('R-M-006', row['note'])
        assumption_codes = {a['code'] for a in mps.assumptions}
        self.assertIn('R-M-006', assumption_codes)
        # 修改规则参数为 45 分钟：输入哈希变化生成新运行，换线分钟随规则变化
        rule = BusinessRule.objects.get(code='R-M-006', rule_version=RULE_VERSION)
        rule.param_value = '45'
        rule.save()
        mps2, created = run_plan('MPS', data_version=self.dv)
        self.assertTrue(created)
        self.assertNotEqual(mps2.pk, mps.pk)
        self.assertTrue(is_stale(mps))
        row2 = next(a for a in mps2.result['allocations'] if a['sku_code'] == 'SKU-125-B' and a['line_code'] == 'L01')
        self.assertEqual(row2['changeover_minutes'], 45)

    def test_pending_release_parameter_not_hard_constraint(self):
        sop, mps, daily = self.run_all()
        params = {p['param_name']: p for p in daily.result['release_params']}
        self.assertFalse(params['冷链放行确认']['applied_as_hard_constraint'])
        self.assertEqual(params['冷链放行确认']['confirmation_status'], '待确认')
        # 改为已确认后旧运行过期，重新生成后作为硬约束
        p = ReleaseParameter.objects.get(param_name='冷链放行确认', data_version=self.dv)
        p.confirmation_status = '已确认'
        p.save()
        self.assertTrue(is_stale(sop))
        self.assertTrue(is_stale(mps))
        self.assertTrue(is_stale(daily))
        mps2, created_mps = run_plan('MPS', data_version=self.dv)
        self.assertTrue(created_mps)
        daily2, created = run_plan('日计划', data_version=self.dv, source_run=mps2)
        self.assertTrue(created)
        params2 = {x['param_name']: x for x in daily2.result['release_params']}
        self.assertTrue(params2['冷链放行确认']['applied_as_hard_constraint'])


class SopEngineTests(Dev02Base):
    def test_sop_balance_from_structured_data_and_draft_excluded(self):
        sop, created = run_plan('S&OP', data_version=self.dv)
        self.assertTrue(created)
        self.assertEqual(sop.rule_version, RULE_VERSION)
        self.assertEqual(sop.result['selected_demand_version']['code'], 'DV-2026-12-V1')
        self.assertEqual(sop.result['raw']['total_demand'], '1780')
        self.assertEqual(sop.result['raw']['total_covered'], '350')
        self.assertEqual(sop.result['raw']['total_gap'], '1430')
        self.assertEqual(len(sop.result['gap_rows']), 7)
        gaps = {(g['sku_code'], g['gap_date']): g['gap_qty'] for g in sop.result['gap_rows']}
        self.assertEqual(gaps[('SKU-125-A', '2026-12-10')], '480')
        self.assertEqual(gaps[('SKU-125-A', '2026-12-11')], '220')
        self.assertEqual(gaps[('SKU-125-A', '2026-12-12')], '200')
        self.assertEqual(gaps[('SKU-125-B', '2026-12-10')], '200')
        self.assertEqual(gaps[('SKU-125-B', '2026-12-11')], '200')
        self.assertEqual(gaps[('SKU-450-A', '2026-12-11')], '70')
        self.assertEqual(gaps[('SKU-450-A', '2026-12-12')], '60')
        # 确认供给按可用日期纳入：12-11 可用 80 箱仅抵扣 12-11 之后
        bal = {(r['sku_code'], r['gap_date']): r for r in sop.result['balance_rows']}
        self.assertEqual(bal[('SKU-125-A', '2026-12-11')]['covered_qty'], '80')
        # 草稿 V2 不参与计算
        self.assertNotIn('DV-2026-12-V2', [r['source'] for r in sop.result['demand_rows']])
        # 假设标识：所用规则全部为演示假设
        self.assertTrue(all(a['is_assumption'] for a in sop.assumptions))
        self.assertIn('R-S-003', {a['code'] for a in sop.assumptions})
        # 写入 SupplyGap 并关联运行
        self.assertEqual(SupplyGap.objects.filter(plan_run=sop).count(), 7)
        self.assertTrue(all(g.plan_result_id is None for g in SupplyGap.objects.filter(plan_run=sop)))

    def test_demand_version_diff(self):
        v1 = DemandVersion.objects.get(data_version=self.dv, code='DV-2026-12-V1')
        v2 = DemandVersion.objects.get(data_version=self.dv, code='DV-2026-12-V2')
        diff = diff_demand_versions(v1, v2)
        self.assertEqual(diff['total_a'], '1780')
        self.assertEqual(diff['total_b'], '1860')
        self.assertEqual(diff['delta'], '80')
        self.assertEqual(diff['changed_rows'], 4)
        changes = {(r['sku_code'], r['node_code'], r['demand_date']): (r['delta'], r['change']) for r in diff['rows']}
        self.assertEqual(changes[('SKU-125-A', 'N-ZA', '2026-12-10')], ('40', '增加'))
        self.assertEqual(changes[('SKU-125-A', 'N-ZA', '2026-12-12')], ('-40', '减少'))
        self.assertEqual(changes[('SKU-125-B', 'N-ZB', '2026-12-12')], ('40', '新增'))

    def test_sop_result_changes_with_structured_input_not_fixed(self):
        sop1, _ = run_plan('S&OP', data_version=self.dv)
        inv = FinishedInventorySupply.objects.get(data_version=self.dv, sku__code='SKU-125-A', supply_type='现货')
        inv.quantity = Decimal('20')
        inv.save()
        self.assertTrue(is_stale(sop1))
        sop2, created = run_plan('S&OP', data_version=self.dv)
        self.assertTrue(created)
        self.assertNotEqual(sop2.input_hash, sop1.input_hash)
        self.assertEqual(sop2.result['raw']['total_covered'], '250')
        self.assertEqual(sop2.result['raw']['total_gap'], '1530')
        # 旧运行保留且不可确认
        self.assertEqual(sop1.result['raw']['total_gap'], '1430')
        with self.assertRaises(PlanStateError):
            confirm_run(sop1)


class MpsDailyTests(Dev02Base):
    def test_mps_allocation_capacity_material_changeover_frozen_and_idempotent(self):
        sop, _ = run_plan('S&OP', data_version=self.dv)
        mps, created = run_plan('MPS', data_version=self.dv)
        self.assertTrue(created)
        # P0-01 修正后：S&OP 排产前净需求 1430，去重冻结产出 80 抵减后待安排 1350，
        # 新增排产 1290 + 未安排 60 = 1350（旧预期 1300/130 未扣减冻结供给，已按新口径修正）
        self.assertEqual(mps.result['raw']['total_gap'], '1430')
        self.assertEqual(mps.result['raw']['requirement_after_frozen'], '1350')
        self.assertEqual(mps.result['raw']['planned_total'], '1290')
        self.assertEqual(mps.result['raw']['remaining_total'], '60')
        self.assertEqual(mps.result['reconciliation']['frozen_counted_supply'], '80')
        self.assertEqual(mps.result['reconciliation']['frozen_applied_to_requirement'], '80')
        self.assertEqual(mps.result['reconciliation']['extra_production_inventory'], '0')
        alloc_by_key = {(a['sku_code'], a['line_code'], a['plan_date']): a for a in mps.result['allocations']}
        # 换线扣减：L01 12-09 先 125-A 后 125-B，扣减 15+20=35 分钟
        b_row = alloc_by_key[('SKU-125-B', 'L01', '2026-12-09')]
        self.assertEqual(b_row['changeover_minutes'], 35)
        self.assertIn('换线扣减 35 分钟', b_row['note'])
        # 跨厂/跨线分配：未取得资格的 L02 不能生产 125-A；L02 可生产 125-B
        self.assertNotIn(('SKU-125-A', 'L02', '2026-12-09'), alloc_by_key)
        self.assertIn(('SKU-125-B', 'L02', '2026-12-09'), alloc_by_key)
        # 冻结排产占用：L01 12-10 冻结 60 箱 125-A 先占产能与包材；其供给已抵减待安排需求
        self.assertEqual(alloc_by_key[('SKU-125-A', 'L01', '2026-12-10')]['quantity'], '313')
        # 包材齐套：MAT-PACK-125 可用 900，冻结占 60，计划占 840，结余 0
        mats = {m['material_code']: m for m in mps.result['material_summary']}
        self.assertEqual(mats['MAT-PACK-125']['frozen_used'], '60')
        self.assertEqual(mats['MAT-PACK-125']['planned_used'], '840')
        self.assertEqual(mats['MAT-PACK-125']['remaining'], '0')
        # 450g 双包材限制：MAT-PACK-450 可用 80（冻结 20，计划 50，结余 10）导致 12-12 缺口 60 未满足
        self.assertEqual(mats['MAT-PACK-450']['frozen_used'], '20')
        self.assertEqual(mats['MAT-PACK-450']['planned_used'], '50')
        self.assertEqual(sum(Decimal(g['gap_qty']) for g in mps.result['remaining_gaps']), Decimal('60'))
        # PlanResult/SupplyGap 持久化归属本次运行
        self.assertEqual(PlanResult.objects.filter(plan_run=mps).count(), len(mps.result['allocations']))
        self.assertEqual(SupplyGap.objects.filter(plan_run=mps).count(), len(mps.result['remaining_gaps']))
        # 幂等：相同输入再次运行复用同一 PlanRun
        mps_again, created_again = run_plan('MPS', data_version=self.dv)
        self.assertFalse(created_again)
        self.assertEqual(mps_again.pk, mps.pk)
        self.assertEqual(PlanRun.objects.filter(run_type='MPS').count(), 1)
        # 旧 S&OP 不受影响但仍有效
        self.assertFalse(is_stale(sop))

    def test_daily_plan_frozen_locked_capacity_and_adjustments(self):
        sop, mps, daily = self.run_all()
        self.assertEqual(daily.source_run_id, mps.pk)
        frozen_rows = daily.plan_results.filter(status='冻结锁定')
        self.assertEqual(frozen_rows.count(), 2)
        self.assertEqual(sum(r.quantity for r in frozen_rows), Decimal('80'))
        self.assertEqual(daily.plan_results.filter(status='日计划建议').count(), 5)
        checks = {c['line_code'] + c['plan_date']: c for c in daily.result['slot_checks']}
        self.assertEqual(checks['L012026-12-09']['status'], '高负荷')
        self.assertEqual(checks['L022026-12-12']['status'], '维护')
        # 冻结行不可调整
        frozen_row = frozen_rows.first()
        with self.assertRaises(PlanStateError):
            apply_adjustment(daily, frozen_row, '调整数量', '10', '测试')
        # 缺原因不可调整
        suggestion = daily.plan_results.filter(status='日计划建议').first()
        with self.assertRaises(PlanStateError):
            apply_adjustment(daily, suggestion, '调整数量', '10', '  ')
        # 超过班次产能上限不可调整
        with self.assertRaises(PlanStateError):
            apply_adjustment(daily, suggestion, '调整数量', '99999', '超产能测试')
        # 合法调整：减少数量并留痕；调整生成新的可追溯结果版本，原运行保持不变
        before = suggestion.quantity
        adj = apply_adjustment(daily, suggestion, '调整数量', str(before - Decimal('10')), '设备保养临时减量')
        child = adj.plan_run
        self.assertNotEqual(child.pk, daily.pk)
        suggestion.refresh_from_db()
        self.assertEqual(suggestion.quantity, before)  # 旧运行结果不被覆盖
        new_row = child.plan_results.get(pk=adj.plan_result_id)
        self.assertEqual(new_row.quantity, before - Decimal('10'))
        self.assertEqual(new_row.status, '已调整')
        self.assertEqual(adj.before_qty, before)
        self.assertEqual(adj.after_qty, before - Decimal('10'))
        self.assertEqual(PlanAdjustment.objects.filter(plan_run=child).count(), 1)
        # 取消计划与恢复建议：在最新调整版本上继续，历史版本链完整保留
        adj2 = apply_adjustment(child, new_row, '取消计划', '', '暂停生产')
        child2 = adj2.plan_run
        new_row2 = child2.plan_results.get(pk=adj2.plan_result_id)
        self.assertEqual(new_row2.quantity, 0)
        self.assertEqual(new_row2.status, '已取消')
        new_row.refresh_from_db()
        self.assertEqual(new_row.quantity, before - Decimal('10'))
        adj3 = apply_adjustment(child2, new_row2, '恢复建议', '', '恢复原建议')
        child3 = adj3.plan_run
        new_row3 = child3.plan_results.get(pk=adj3.plan_result_id)
        self.assertEqual(new_row3.quantity, before)
        self.assertEqual(child3.parent_run_id, child2.pk)
        # 旧版本已被后续调整替代：不允许将旧版本确认或再次调整
        with self.assertRaises(PlanStateError):
            confirm_run(daily)
        with self.assertRaises(PlanStateError):
            apply_adjustment(daily, suggestion, '调整数量', '1', '旧版本调整')
        # 输入变化后运行过期：不可调整、不可确认
        inv = MaterialInventory.objects.get(data_version=self.dv, material_code='MAT-PACK-450')
        inv.available_qty = Decimal('100')
        inv.save()
        self.assertTrue(is_stale(daily))
        self.assertTrue(is_stale(child3))
        with self.assertRaises(PlanStateError):
            apply_adjustment(child3, new_row3, '调整数量', '1', '过期测试')
        with self.assertRaises(PlanStateError):
            confirm_run(child3)
        # 上游 MPS 过期时拒绝生成日计划
        with self.assertRaises(PlanStateError):
            run_plan('日计划', data_version=self.dv, source_run=mps)

    def test_snapshot_immutable_confirm_and_page_export_consistency(self):
        sop, mps, daily = self.run_all()
        snapshot_before = dict(daily.snapshot)
        result_before = dict(daily.result)
        suggestion = daily.plan_results.filter(status='日计划建议').first()
        adj = apply_adjustment(daily, suggestion, '调整数量', str(suggestion.quantity - Decimal('5')), '导出一致性测试')
        latest = adj.plan_run
        # 原运行快照与历史输出保持不变
        daily.refresh_from_db()
        self.assertEqual(daily.result, result_before)
        self.assertEqual(daily.snapshot, snapshot_before)
        self.assertEqual(daily.plan_results.get(pk=suggestion.pk).quantity, suggestion.quantity)
        # 页面（默认最新调整版本）与导出计划结果行一致
        page = self.client.get(reverse('platform:daily_plan') + f'?version={self.dv.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '日计划建议')
        self.assertContains(page, suggestion.sku.code)
        resp = self.client.get(reverse('platform:run_export', args=[latest.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], XLSX)
        wb = load_workbook(BytesIO(resp.content), read_only=True)
        ws = wb['计划结果']
        data = list(ws.iter_rows(values_only=True))
        headers = list(data[0])
        self.assertEqual(headers, ['计划日期', '工厂', '产线', '班次', 'SKU', '计划数量', '单位', '状态', '说明'])
        rows = list(latest.plan_results.select_related('factory', 'line', 'sku', 'uom').order_by(
            'plan_date', 'line__code', 'shift_code', 'sku__code'))
        self.assertEqual(len(data) - 1, len(rows))
        for excel_row, obj in zip(data[1:], rows):
            self.assertEqual(excel_row[4], obj.sku.code)
            self.assertEqual(Decimal(str(excel_row[5])), obj.quantity)
            self.assertEqual(excel_row[7], obj.status)
        self.assertIn('调整记录', wb.sheetnames)
        adj_ws = wb['调整记录']
        adj_data = list(adj_ws.iter_rows(values_only=True))
        self.assertEqual(len(adj_data) - 1, latest.adjustments.count())
        wb.close()
        # 确认最新调整版本后冻结，不允许再调整；快照与结果 JSON 不被修改
        child_snapshot = dict(latest.snapshot)
        confirm_run(latest)
        latest.refresh_from_db()
        self.assertEqual(latest.status, '已确认')
        self.assertIsNotNone(latest.confirmed_at)
        with self.assertRaises(PlanStateError):
            apply_adjustment(latest, latest.plan_results.get(pk=adj.plan_result_id), '调整数量', '1', '已确认后调整')
        self.assertEqual(latest.snapshot, child_snapshot)
        self.assertEqual(daily.snapshot, snapshot_before)
        self.assertEqual(daily.result, result_before)
        # 输入变化后，旧导出返回 409
        inv = FinishedInventorySupply.objects.filter(data_version=self.dv).first()
        inv.quantity = inv.quantity + Decimal('1')
        inv.save()
        self.assertTrue(is_stale(latest))
        self.assertTrue(is_stale(daily))
        self.assertEqual(self.client.get(reverse('platform:run_export', args=[latest.pk])).status_code, 409)
        self.assertEqual(self.client.get(reverse('platform:run_export', args=[daily.pk])).status_code, 409)
        self.assertEqual(self.client.get(reverse('platform:run_export', args=[mps.pk])).status_code, 409)

    def test_pages_work_with_dev02_data_and_post_flows(self):
        for group in NAV:
            for item in group['items']:
                name, *args = item['url']
                if name == 'platform:pending':
                    continue
                url = reverse(name, args=args)
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200, f'{item["label"]} {url}')
        # POST 流程：S&OP → MPS → 日计划 → 调整 → 确认
        resp = self.client.post(reverse('platform:sop_run'), {'version': self.dv.pk})
        self.assertEqual(resp.status_code, 302)
        self.assertContains(self.client.get(reverse('platform:sop_balance') + f'?version={self.dv.pk}'), '供需平衡明细')
        self.client.post(reverse('platform:mps_run'), {'version': self.dv.pk})
        self.assertContains(self.client.get(reverse('platform:mps_plan') + f'?version={self.dv.pk}'), 'SKU-125-A')
        self.assertContains(self.client.get(reverse('platform:mps_allocation') + f'?version={self.dv.pk}'), '工厂分配汇总')
        self.assertContains(self.client.get(reverse('platform:mps_capacity') + f'?version={self.dv.pk}'), 'L01')
        self.assertContains(self.client.get(reverse('platform:mps_material') + f'?version={self.dv.pk}'), 'MAT-PACK-125')
        self.assertContains(self.client.get(reverse('platform:sop_guarantee') + f'?version={self.dv.pk}'), '保供缺口分级')
        self.client.post(reverse('platform:daily_run'), {'version': self.dv.pk})
        daily = latest_run(self.dv, '日计划')
        self.assertIsNotNone(daily)
        page = self.client.get(reverse('platform:plan_adjust') + f'?version={self.dv.pk}&run={daily.pk}')
        self.assertEqual(page.status_code, 200)
        row = daily.plan_results.filter(status='日计划建议').first()
        resp = self.client.post(reverse('platform:plan_adjust_submit'), {
            'version': self.dv.pk, 'run_id': daily.pk, 'row_id': row.pk, 'action': '调整数量',
            'new_qty': str(row.quantity - Decimal('1')), 'reason': '页面提交测试'})
        self.assertEqual(resp.status_code, 302)
        adjusted = latest_run(self.dv, '日计划')
        self.assertNotEqual(adjusted.pk, daily.pk)
        self.assertEqual(adjusted.parent_run_id, daily.pk)
        self.assertEqual(PlanAdjustment.objects.filter(plan_run=adjusted).count(), 1)
        self.assertEqual(PlanAdjustment.objects.filter(plan_run=daily).count(), 0)
        resp = self.client.post(reverse('platform:daily_confirm'), {'version': self.dv.pk, 'run_id': adjusted.pk})
        self.assertEqual(resp.status_code, 302)
        adjusted.refresh_from_db()
        daily.refresh_from_db()
        self.assertEqual(adjusted.status, '已确认')
        self.assertEqual(daily.status, '草稿')
        # 需求差异页面
        page = self.client.get(reverse('platform:sop_diff') + f'?version={self.dv.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'DV-2026-12-V2')

    def test_scenario_clone_isolation(self):
        source_dv = self.dv
        sop_source, _ = run_plan('S&OP', data_version=source_dv)
        new_scn = Scenario.objects.create(chain='A', title='DEV02 克隆场景', inputs={})
        clone_dv = clone_scenario_data(self.scenario, new_scn)
        self.assertTrue(clone_dv.demo_rules_enabled)
        self.assertNotEqual(clone_dv.pk, source_dv.pk)
        inputs = load_scenario_inputs(data_version=clone_dv)
        self.assertEqual(len(inputs['demand_lines']), len(load_scenario_inputs(data_version=source_dv)['demand_lines']))
        sop_clone, created = run_plan('S&OP', data_version=clone_dv)
        self.assertTrue(created)
        self.assertNotEqual(sop_clone.pk, sop_source.pk)
        self.assertEqual(sop_clone.result['raw']['total_gap'], sop_source.result['raw']['total_gap'])
        # 修改克隆场景数据不影响源场景及其运行有效性
        clone_inv = FinishedInventorySupply.objects.filter(data_version=clone_dv).first()
        clone_inv.quantity = Decimal('0')
        clone_inv.save()
        self.assertTrue(is_stale(sop_clone))
        self.assertFalse(is_stale(sop_source))
        # 克隆后上游规则/输入改变不影响已确认源运行快照
        self.assertEqual(sop_source.result['raw']['total_demand'], '1780')

    def test_reference_demand_cannot_influence_scenario_plan(self):
        # 参考版本的 100 箱需求不计入任何场景版本
        ref = ensure_reference_version()
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=ref).count(), 1)
        new_scn = Scenario.objects.create(chain='A', title='空场景 DEV02', inputs={})
        empty_dv = get_or_create_version(new_scn)
        empty_dv.demo_rules_enabled = True  # 本测试场景显式启用演示假设规则
        empty_dv.save(update_fields=['demo_rules_enabled'])
        inputs = load_scenario_inputs(data_version=empty_dv)
        self.assertEqual(len(inputs['demand_lines']), 0)
        sop, _ = run_plan('S&OP', data_version=empty_dv)
        self.assertEqual(sop.result['raw']['total_demand'], '0')
        self.assertEqual(sop.result['gap_rows'], [])
