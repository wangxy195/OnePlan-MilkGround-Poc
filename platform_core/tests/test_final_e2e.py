"""POC-FINAL-ACCEPTANCE：MASTER-A / MASTER-B 隔离端到端业务操作闭环测试。"""
from datetime import datetime
from decimal import Decimal
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from poc.models import Scenario
from platform_core.models import (
    DataVersion, DemandLine, ImportJob, MaterialInventory, ScenarioVehicleOverride,
    ZoneDemandTarget, WarehouseBatchInventory, PlanRun, TransferRun, ScenarioRatioOverride,
    SkuSemiRelation,
)
from platform_core.services.versioning import get_or_create_version
from platform_core.services.plan_engine import latest_run, is_stale
from platform_core.services.transfer_engine import latest_transfer_run, is_transfer_stale

from pathlib import Path
from django.conf import settings
TDIR = Path(settings.BASE_DIR) / 'docs/dev04/templates'


class FinalE2EBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        for name in ('seed_dev01', 'seed_demo', 'seed_dev02', 'seed_dev03'):
            call_command(name, verbosity=0)

    def http_import(self, dv, filename):
        c = Client()
        up = SimpleUploadedFile(filename, (TDIR / filename).read_bytes(),
                                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        r = c.post(reverse('platform:import_preview_upload'), {'data_version': dv.pk, 'file': up})
        self.assertEqual(r.status_code, 302)
        job = ImportJob.objects.filter(data_version=dv).order_by('-pk').first()
        self.assertEqual(job.status, 'preview', job.errors[:3])
        # 预览阶段不写业务数据
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=dv).count(), 0)
        r = c.post(reverse('platform:import_confirm', args=[job.pk]))
        self.assertEqual(r.status_code, 302)
        job.refresh_from_db()
        self.assertEqual(job.status, 'imported')
        return c, job

    def http_copy(self, c, src_dv, title, expected_workspace):
        resp = c.post(reverse('platform:scenario_copy'), {'source_version': src_dv.pk, 'new_title': title})
        self.assertEqual(resp.status_code, 302)
        new_dv = DataVersion.objects.select_related('scenario', 'source').get(scenario__title=title)
        self.assertEqual(resp['Location'], reverse(expected_workspace) + f'?version={new_dv.pk}')
        return new_dv


class MasterAFinalE2ETests(FinalE2EBase):
    def test_master_a_import_copy_edit_stale_recompute_recovery_confirm_export(self):
        c = Client()
        # 1. 基准场景 Excel 导入（HTTP 上传 → 预览 → 确认）
        base_scn = Scenario.objects.create(chain='A', title='E2E MASTER-A 基准', baseline=True, inputs={})
        base_dv = get_or_create_version(base_scn)
        base_dv.code = 'E2E-A-BASE'
        base_dv.simulation_code = 'MASTER-A'
        base_dv.simulation_version = 'V0'
        base_dv.demo_rules_enabled = True
        base_dv.decision_cutoff = timezone.make_aware(datetime(2026, 12, 7, 0, 0))
        base_dv.save()
        c, job = self.http_import(base_dv, 'MASTER-A_V2.xlsx')
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=base_dv).count(), 2)
        # 基准 V0 只读：工作区编辑被拒绝且不改变修订号
        rev0 = base_dv.revision
        line_base = DemandLine.objects.filter(demand_version__data_version=base_dv, sku__code='SKU-125-A').first()
        c.post(reverse('platform:scenario_workspace_apply'), {
            'version': base_dv.pk, 'action': 'demand_edit', 'line_id': line_base.pk, 'quantity': '999'})
        base_dv.refresh_from_db(); line_base.refresh_from_db()
        self.assertEqual(base_dv.revision, rev0)
        self.assertEqual(line_base.quantity, Decimal('780'))
        # 基准运行（HTTP 表单提交）
        c.post(reverse('platform:sop_run'), {'version': base_dv.pk})
        c.post(reverse('platform:mps_run'), {'version': base_dv.pk})
        c.post(reverse('platform:daily_run'), {'version': base_dv.pk})
        base_mps = latest_run(base_dv, 'MPS'); base_daily = latest_run(base_dv, '日计划')
        self.assertEqual(base_mps.result['raw']['planned_total'], '620')
        self.assertEqual(base_mps.result['raw']['remaining_total'], '130')
        # 2. 浏览器等价 HTTP 复制入口：副本与基准数据/历史 Run 隔离
        base_runs_before = list(PlanRun.objects.filter(data_version=base_dv).values_list('pk', 'input_hash', 'status'))
        ws_base = c.get(reverse('platform:scenario_workspace') + f'?version={base_dv.pk}')
        self.assertContains(ws_base, '创建模拟方案'); self.assertContains(ws_base, 'name="csrfmiddlewaretoken"')
        ws_before = c.get(reverse('platform:scenario_workspace') + f'?version={base_dv.pk}')
        dv = self.http_copy(c, base_dv, 'E2E 集成生产计划 模拟方案', 'platform:scenario_workspace')
        self.assertNotEqual(dv.pk, base_dv.pk)
        self.assertEqual(dv.scenario.chain, 'A'); self.assertFalse(dv.scenario.baseline)
        self.assertEqual(dv.scenario.source_id, base_scn.pk); self.assertEqual(dv.source_id, base_dv.pk)
        self.assertEqual((dv.simulation_code, dv.simulation_version), ('', ''))
        self.assertTrue(dv.code.startswith('DRILL-')); self.assertTrue(dv.demo_rules_enabled); self.assertEqual(dv.revision, base_dv.revision)
        self.assertIn('由 E2E-A-BASE', dv.notes); self.assertIn('不复制旧Run', dv.notes)
        self.assertEqual(list(PlanRun.objects.filter(data_version=base_dv).values_list('pk', 'input_hash', 'status')), base_runs_before)
        self.assertFalse(PlanRun.objects.filter(data_version=dv).exists())
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=dv).count(), 2)
        self.assertNotEqual(DemandLine.objects.get(demand_version__data_version=dv, sku__code='SKU-125-A').pk, line_base.pk)
        ws_new = c.get(reverse('platform:scenario_workspace') + f'?version={dv.pk}')
        self.assertEqual(ws_new.status_code, 200); self.assertContains(ws_new, 'E2E 集成生产计划 模拟方案'); self.assertContains(ws_new, '可编辑')
        # 演练副本不进入默认 MASTER 组/默认工作台/默认对比
        default_wb = c.get(reverse('platform:insights_workbench'))
        self.assertNotContains(default_wb, dv.code)
        self.assertEqual(default_wb.context['dv'].pk, base_dv.pk)
        default_cmp = c.get(reverse('platform:insights_decision_compare') + '?chain=A&case=MASTER-A')
        self.assertNotContains(default_cmp, dv.code)
        self.assertNotIn(dv.pk, [e['dv'].pk for e in default_cmp.context['entries']])
        # 3. 副本初始计算
        c.post(reverse('platform:scenario_workspace_recompute'), {'version': dv.pk})
        r0 = latest_run(dv, '日计划'); m0 = latest_run(dv, 'MPS')
        self.assertEqual(m0.result['raw']['planned_total'], '620'); self.assertEqual(m0.result['raw']['remaining_total'], '130')
        gm0 = {m['label']: m['value'] for m in r0.result['gross_fulfillment_metrics']}
        self.assertEqual((gm0['总需求'], gm0['按期满足量（全需求口径）'], gm0['最终未满足量（全需求口径）']), ('900', '770', '130'))
        # 4. 修改结构化业务输入（需求 780→790）保存
        line = DemandLine.objects.get(demand_version__data_version=dv, sku__code='SKU-125-A')
        resp = c.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv.pk, 'action': 'demand_edit', 'line_id': line.pk,
            'quantity': '790', 'demand_date': str(line.demand_date)})
        self.assertEqual(resp.status_code, 302)
        line.refresh_from_db(); dv.refresh_from_db()
        self.assertEqual(line.quantity, Decimal('790'))
        self.assertTrue(is_stale(r0))
        base_dv.refresh_from_db(); base_line = DemandLine.objects.get(pk=line_base.pk)
        self.assertEqual(base_line.quantity, Decimal('780'))  # 源场景不受影响
        # 5. 旧 Run 不可导出；后端重算生成新运行
        self.assertEqual(c.get(reverse('platform:run_export', args=[r0.pk])).status_code, 409)
        resp = c.post(reverse('platform:scenario_workspace_recompute'), {'version': dv.pk})
        self.assertEqual(resp.status_code, 302)
        r1 = latest_run(dv, '日计划'); m1 = latest_run(dv, 'MPS')
        self.assertNotEqual(r1.pk, r0.pk); self.assertTrue(is_stale(r0)); self.assertFalse(is_stale(r1))
        self.assertEqual(m1.result['raw']['total_gap'], '810')
        self.assertEqual(m1.result['raw']['planned_total'], '595')
        self.assertEqual(m1.result['raw']['remaining_total'], '165')
        gm1 = {m['label']: m['value'] for m in r1.result['gross_fulfillment_metrics']}
        self.assertEqual((gm1['总需求'], gm1['按期满足量（全需求口径）'], gm1['最终未满足量（全需求口径）']), ('910', '745', '165'))
        # 6. 查看业务结果页面真实变化
        page = c.get(reverse('platform:insights_workbench') + f'?version={dv.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '910'); self.assertContains(page, '595'); self.assertContains(page, '165')
        # 7. 调整恢复参数：增加 F01 MAT-MA-A B2 包材 250→450，重新计算
        mat = MaterialInventory.objects.get(data_version=dv, factory__code='F01', material_code='MAT-MA-A', batch_no='B2')
        resp = c.post(reverse('platform:scenario_workspace_apply'), {
            'version': dv.pk, 'action': 'material_edit', 'material_id': mat.pk,
            'available_qty': '450', 'available_at': '2026-12-10 08:00'})
        self.assertEqual(resp.status_code, 302)
        mat.refresh_from_db(); self.assertEqual(mat.available_qty, Decimal('450'))
        self.assertTrue(is_stale(r1))
        c.post(reverse('platform:scenario_workspace_recompute'), {'version': dv.pk})
        r2 = latest_run(dv, '日计划'); m2 = latest_run(dv, 'MPS')
        self.assertNotEqual(r2.pk, r1.pk); self.assertTrue(is_stale(r1)); self.assertFalse(is_stale(r2))
        self.assertEqual(m2.result['raw']['planned_total'], '745')
        self.assertEqual(m2.result['raw']['remaining_total'], '15')
        gm2 = {m['label']: m['value'] for m in r2.result['gross_fulfillment_metrics']}
        self.assertEqual((gm2['总需求'], gm2['按期满足量（全需求口径）'], gm2['延期可满足量（全需求口径）'], gm2['最终未满足量（全需求口径）']), ('910', '845', '50', '15'))
        page = c.get(reverse('platform:insights_workbench') + f'?version={dv.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '910'); self.assertContains(page, '745'); self.assertContains(page, '15')
        # 8. 对比页体现两版本真实差异
        cmp_page = c.get(reverse('platform:insights_decision_compare') + f'?chain=A&case=MASTER-A&drill={dv.pk}')
        self.assertEqual(cmp_page.status_code, 200)
        self.assertContains(cmp_page, '900'); self.assertContains(cmp_page, '910'); self.assertContains(cmp_page, '模拟方案')
        ws_link = c.get(reverse('platform:scenario_workspace') + f'?version={dv.pk}')
        self.assertContains(ws_link, f'&amp;drill={dv.pk}')
        # 9. 模拟确认（日计划最新运行）
        resp = c.post(reverse('platform:daily_confirm'), {'version': dv.pk, 'run_id': r2.pk})
        self.assertEqual(resp.status_code, 302)
        r2.refresh_from_db(); self.assertEqual(r2.status, '已确认'); self.assertIsNotNone(r2.confirmed_at)
        # 10. Excel 导出对账（页面/Run/导出同源）
        exp = c.get(reverse('platform:run_export', args=[r2.pk]))
        self.assertEqual(exp.status_code, 200)
        wb = load_workbook(BytesIO(exp.content), read_only=True)
        for sh in ('运行摘要', '计划结果', '供需缺口', '质量放行与组批', '半成品组批', '全需求口径保供', '调整记录'):
            self.assertIn(sh, wb.sheetnames)
        summary = {str(r[0]): r[1] for r in wb['运行摘要'].iter_rows(min_row=2, values_only=True)}
        self.assertEqual(summary['计划类型'], '工厂日计划'); self.assertEqual(summary['数据版本'], dv.code)
        self.assertEqual(summary['状态'], '已确认')
        self.assertEqual(str(summary.get('总需求', '')), '910')
        plan_rows = list(wb['计划结果'].iter_rows(min_row=2, values_only=True))
        self.assertEqual(len(plan_rows), r2.plan_results.count())
        self.assertEqual(sum(Decimal(str(x[5])) for x in plan_rows), sum(x.quantity for x in r2.plan_results.all()))
        rel_rows = list(wb['质量放行与组批'].iter_rows(min_row=2, values_only=True))
        frozen_exp = [x for x in rel_rows if x[3] == 'SKU-125-A' and x[5] == '冻结锁定']
        self.assertTrue(frozen_exp); self.assertEqual(frozen_exp[0][8], '2026-12-10 20:00')  # 本地时区与页面一致
        semi_rows = list(wb['半成品组批'].iter_rows(min_row=2, values_only=True))
        self.assertEqual(len(semi_rows), r2.semi_batches.count())
        for row, b in zip(sorted(semi_rows, key=lambda x: x[0]), r2.semi_batches.order_by('batch_code')):
            self.assertEqual(row[0], b.batch_code); self.assertEqual(Decimal(str(row[6])), b.good_qty)
            self.assertEqual(Decimal(str(row[7])), b.raw_input_qty)
            self.assertEqual(b.consumed_qty + b.remaining_qty, b.good_qty)
            self.assertAlmostEqual(float(b.raw_input_qty * b.yield_rate), float(b.good_qty), delta=0.01)
        wb.close()


class MasterBFinalE2ETests(FinalE2EBase):
    def test_master_b_import_copy_edit_stale_recompute_recovery_confirm_export(self):
        c = Client()
        base_scn = Scenario.objects.create(chain='B', title='E2E MASTER-B 基准', baseline=True, inputs={})
        base_dv = get_or_create_version(base_scn)
        base_dv.code = 'E2E-B-BASE'; base_dv.simulation_code = 'MASTER-B'; base_dv.simulation_version = 'V0'
        base_dv.demo_rules_enabled = True
        base_dv.decision_cutoff = timezone.make_aware(datetime(2026, 12, 7, 0, 0))
        base_dv.save()
        c, job = self.http_import(base_dv, 'MASTER-B_V2.xlsx')
        self.assertEqual(ZoneDemandTarget.objects.filter(data_version=base_dv).count(), 3)
        # 基准 V0 只读
        t_base = ZoneDemandTarget.objects.filter(data_version=base_dv, zone__code='Z-B', sku__code='SKU-125-A').first()
        rev0 = base_dv.revision
        c.post(reverse('platform:cold_workspace_apply'), {
            'version': base_dv.pk, 'action': 'target_edit', 'target_id': t_base.pk, 'target_qty': '99', 'priority': '10'})
        base_dv.refresh_from_db(); t_base.refresh_from_db()
        self.assertEqual(base_dv.revision, rev0); self.assertEqual(t_base.target_qty, Decimal('40'))
        c.post(reverse('platform:cold_run'), {'version': base_dv.pk, 'data_version_id': base_dv.pk})
        base_run = latest_transfer_run(base_dv)
        self.assertEqual(base_run.result['reconciliation']['total_target'], '150')
        # 浏览器等价 HTTP 复制入口（B 链）
        base_runs_before = list(TransferRun.objects.filter(data_version=base_dv).values_list('pk', 'input_hash', 'status'))
        ws_base = c.get(reverse('platform:cold_workspace') + f'?version={base_dv.pk}')
        self.assertContains(ws_base, '创建模拟方案'); self.assertContains(ws_base, 'name="csrfmiddlewaretoken"')
        dv = self.http_copy(c, base_dv, 'E2E 低温供应计划 模拟方案', 'platform:cold_workspace')
        self.assertNotEqual(dv.pk, base_dv.pk)
        self.assertEqual(dv.scenario.chain, 'B'); self.assertFalse(dv.scenario.baseline)
        self.assertEqual(dv.scenario.source_id, base_scn.pk); self.assertEqual(dv.source_id, base_dv.pk)
        self.assertEqual((dv.simulation_code, dv.simulation_version), ('', ''))
        self.assertTrue(dv.code.startswith('DRILL-')); self.assertTrue(dv.demo_rules_enabled)
        self.assertEqual(list(TransferRun.objects.filter(data_version=base_dv).values_list('pk', 'input_hash', 'status')), base_runs_before)
        self.assertFalse(TransferRun.objects.filter(data_version=dv).exists())
        self.assertEqual(ZoneDemandTarget.objects.filter(data_version=dv).count(), 3)
        self.assertTrue(ScenarioVehicleOverride.objects.filter(data_version=dv, vehicle__code='V-MB-POOL', enabled=False).exists())
        ws_new = c.get(reverse('platform:cold_workspace') + f'?version={dv.pk}')
        self.assertEqual(ws_new.status_code, 200); self.assertContains(ws_new, 'E2E 低温供应计划 模拟方案'); self.assertContains(ws_new, '可编辑')
        default_wb = c.get(reverse('platform:insights_workbench'))
        self.assertNotContains(default_wb, dv.code)
        self.assertNotEqual(getattr(default_wb.context.get('dv'), 'pk', None), dv.pk)
        default_cmp = c.get(reverse('platform:insights_decision_compare') + '?chain=B&case=MASTER-B')
        self.assertNotContains(default_cmp, dv.code)
        self.assertNotIn(dv.pk, [e['dv'].pk for e in default_cmp.context['entries']])
        c.post(reverse('platform:cold_workspace_recompute'), {'version': dv.pk})
        r0 = latest_transfer_run(dv)
        rec0 = r0.result['reconciliation']
        self.assertEqual((rec0['total_target'], rec0['existing_ontime'], rec0['pre_net_requirement'], rec0['suggested_total'], rec0['final_unmet']), ('150', '30', '120', '120', '0'))
        # 修改结构化输入：Z-B SKU-A 目标 40→60（净需求 +20）
        t = ZoneDemandTarget.objects.get(data_version=dv, zone__code='Z-B', sku__code='SKU-125-A')
        resp = c.post(reverse('platform:cold_workspace_apply'), {
            'version': dv.pk, 'action': 'target_edit', 'target_id': t.pk, 'target_qty': '60',
            'due_time': '2026-12-10 17:00', 'priority': '10'})
        self.assertEqual(resp.status_code, 302)
        dv.refresh_from_db(); t.refresh_from_db()
        self.assertEqual(t.target_qty, Decimal('60')); self.assertEqual(dv.revision, 2)
        self.assertTrue(is_transfer_stale(r0)); self.assertEqual(c.get(reverse('platform:cold_run_export', args=[r0.pk])).status_code, 409)
        # 旧 Run 失效 → 重算
        c.post(reverse('platform:cold_workspace_recompute'), {'version': dv.pk})
        r1 = latest_transfer_run(dv); rec1 = r1.result['reconciliation']
        self.assertNotEqual(r1.pk, r0.pk); self.assertFalse(is_transfer_stale(r1)); self.assertTrue(is_transfer_stale(r0))
        self.assertEqual((rec1['total_target'], rec1['pre_net_requirement'], rec1['suggested_total'], rec1['final_unmet'], rec1['satisfaction_rate']), ('170', '140', '120', '20', '88.24'))
        page = c.get(reverse('platform:insights_workbench') + f'?version={dv.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '170'); self.assertContains(page, '140'); self.assertContains(page, '20')
        # 调整恢复参数：MB-BAK-A 批次 30→60，重算恢复全部满足
        b = WarehouseBatchInventory.objects.get(data_version=dv, batch_no='MB-BAK-A')
        resp = c.post(reverse('platform:cold_workspace_apply'), {
            'version': dv.pk, 'action': 'batch_edit', 'batch_id': b.pk, 'qty': '60',
            'reserved_qty': '0', 'frozen_qty': '0', 'release_status': '已放行'})
        self.assertEqual(resp.status_code, 302)
        b.refresh_from_db(); self.assertEqual(b.qty, Decimal('60')); self.assertTrue(is_transfer_stale(r1))
        c.post(reverse('platform:cold_workspace_recompute'), {'version': dv.pk})
        r2 = latest_transfer_run(dv); rec2 = r2.result['reconciliation']
        self.assertNotEqual(r2.pk, r1.pk); self.assertFalse(is_transfer_stale(r2)); self.assertTrue(is_transfer_stale(r1))
        self.assertEqual((rec2['total_target'], rec2['suggested_total'], rec2['new_ontime'], rec2['final_unmet'], rec2['satisfaction_rate']), ('170', '140', '140', '0', '100'))
        cm = c.get(reverse('platform:insights_cold_matrix') + f'?version={dv.pk}')
        self.assertEqual(cm.status_code, 200); self.assertContains(cm, '170'); self.assertContains(cm, '140'); self.assertContains(cm, '100')
        # 对比页：基准 V0 150 与修改后 V1 170 并列
        cmp_page = c.get(reverse('platform:insights_decision_compare') + f'?chain=B&case=MASTER-B&drill={dv.pk}')
        self.assertEqual(cmp_page.status_code, 200); self.assertContains(cmp_page, '150'); self.assertContains(cmp_page, '170'); self.assertContains(cmp_page, '模拟方案')
        ws_link = c.get(reverse('platform:cold_workspace') + f'?version={dv.pk}')
        self.assertContains(ws_link, f'&amp;drill={dv.pk}')
        # 模拟确认
        resp = c.post(reverse('platform:cold_confirm'), {'run_id': r2.pk})
        self.assertEqual(resp.status_code, 302); r2.refresh_from_db(); self.assertEqual(r2.status, '已确认')
        # Excel 导出对账
        exp = c.get(reverse('platform:cold_run_export', args=[r2.pk]))
        self.assertEqual(exp.status_code, 200)
        wb = load_workbook(BytesIO(exp.content), read_only=True)
        for sh in ('运行摘要', '战区保供', '批次分货', '车次及装载', '运输分段', '调整记录'):
            self.assertIn(sh, wb.sheetnames)
        summary = {str(r[0]): r[1] for r in wb['运行摘要'].iter_rows(min_row=2, values_only=True)}
        self.assertEqual(summary['数据版本'], dv.code); self.assertEqual(summary['状态'], '已确认')
        self.assertEqual(str(summary.get('总需求/阶段目标', '')), '170')
        sugs = list(r2.suggestions.order_by('pk'))
        rows = list(wb['批次分货'].iter_rows(min_row=2, values_only=True))
        self.assertEqual(len(rows), len(sugs))
        self.assertEqual(sum(Decimal(str(x[9])) for x in rows), sum(s.qty for s in sugs))
        self.assertEqual(sum(Decimal(str(x[9])) for x in rows), Decimal(rec2['suggested_total']))
        trips = list(wb['车次及装载'].iter_rows(min_row=2, values_only=True))
        self.assertEqual(len(trips), len(r2.result['trip_loads']))
        for t in r2.result['trip_loads']:
            self.assertLessEqual(Decimal(str(t['used_kg'])), Decimal(str(t['capacity_kg'])))
            self.assertLessEqual(Decimal(str(t['used_m3'])), Decimal(str(t['capacity_m3'])))
        segs = list(wb['运输分段'].iter_rows(min_row=2, values_only=True))
        self.assertEqual(len(segs), len(r2.result['segments']))
        # 两段中转数量只计一次：leg1 与 leg2 都 30，但建议仅 30
        l1 = [x for x in segs if x[1] == 'TR-MB-L1']; l2 = [x for x in segs if x[1] == 'TR-MB-L2']
        if l1 and l2:
            self.assertEqual(sum(Decimal(str(x[7])) for x in l1), sum(Decimal(str(x[7])) for x in l2))
            transit_sug = sum(s.qty for s in sugs if s.second_trip_id)
            self.assertEqual(sum(Decimal(str(x[7])) for x in l1), transit_sug)
        wb.close()


class ScenarioCopyHttpSafetyTests(FinalE2EBase):
    def test_copy_requires_post_csrf_and_rolls_back_on_failure(self):
        src_dv = Scenario.objects.get(title__startswith='CASE-A03 V0 ').data_version
        url = reverse('platform:scenario_copy')
        # GET 不允许
        self.assertEqual(Client().get(url).status_code, 405)
        # 无 CSRF token 被拒绝
        csrf_client = Client(enforce_csrf_checks=True)
        r = csrf_client.post(url, {'source_version': src_dv.pk, 'new_title': '无CSRF副本'})
        self.assertEqual(r.status_code, 403)
        # 带 CSRF token 成功
        page = csrf_client.get(reverse('platform:scenario_workspace') + f'?version={src_dv.pk}')
        self.assertEqual(page.status_code, 200)
        token = csrf_client.cookies[settings.CSRF_COOKIE_NAME].value
        self.assertContains(page, '创建模拟方案')
        r = csrf_client.post(url, {'source_version': src_dv.pk, 'new_title': 'CSRF校验模拟方案', 'csrfmiddlewaretoken': token})
        self.assertEqual(r.status_code, 302)
        clone = DataVersion.objects.select_related('scenario', 'source').get(scenario__title='CSRF校验模拟方案')
        self.assertEqual(clone.scenario.chain, 'A'); self.assertEqual(clone.source_id, src_dv.pk)
        self.assertNotIn(clone.pk, [src_dv.pk])
        # 空名称校验
        before = Scenario.objects.count()
        r = Client().post(url, {'source_version': src_dv.pk, 'new_title': '   '})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Scenario.objects.count(), before)
        # 复制过程异常 -> 整体事务回滚，不产生不完整场景/版本/结构化数据
        from unittest import mock
        before_scn = Scenario.objects.count(); before_dv = DataVersion.objects.count()
        with mock.patch('platform_core.views.planning.clone_scenario_data', side_effect=RuntimeError('模拟复制失败')):
            r = Client().post(url, {'source_version': src_dv.pk, 'new_title': '失败回滚模拟方案'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Scenario.objects.count(), before_scn)
        self.assertEqual(DataVersion.objects.count(), before_dv)
        self.assertFalse(Scenario.objects.filter(title='失败回滚模拟方案').exists())
        # 非演练/参考版本等非法来源拒绝
        r = Client().post(url, {'source_version': '999999', 'new_title': '不存在来源'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Scenario.objects.count(), before_scn)

    def test_copy_preserves_ratio_overrides_and_does_not_copy_runs(self):
        src_dv = Scenario.objects.get(title__startswith='CASE-A03 V0 ').data_version
        rel = SkuSemiRelation.objects.filter(batch_planning_enabled=True).order_by('pk').first()
        self.assertIsNotNone(rel)
        ScenarioRatioOverride.objects.update_or_create(
            data_version=src_dv, relation=rel, defaults={'split_ratio': Decimal('0.5500'), 'note': '源场景覆盖'})
        before_src = ScenarioRatioOverride.objects.filter(data_version=src_dv).count()
        r = Client().post(reverse('platform:scenario_copy'), {'source_version': src_dv.pk, 'new_title': '规则覆盖复制演练'})
        self.assertEqual(r.status_code, 302)
        clone = DataVersion.objects.select_related('scenario').get(scenario__title='规则覆盖复制演练')
        self.assertEqual(ScenarioRatioOverride.objects.filter(data_version=src_dv).count(), before_src)
        ov = ScenarioRatioOverride.objects.get(data_version=clone, relation=rel)
        self.assertEqual(ov.split_ratio, Decimal('0.5500'))
        self.assertEqual(ov.note, '源场景覆盖')
        # 不复制旧 Run 及调拨建议/异常等输出
        self.assertFalse(PlanRun.objects.filter(data_version=clone).exists())
        self.assertFalse(TransferRun.objects.filter(data_version=clone).exists())
        self.assertEqual(clone.transfer_suggestions.count(), 0)
        self.assertEqual(clone.transfer_exceptions.count(), 0)
        self.assertEqual(clone.transfer_runs.count(), 0)
        self.assertEqual(clone.scenario.chain, 'A')
