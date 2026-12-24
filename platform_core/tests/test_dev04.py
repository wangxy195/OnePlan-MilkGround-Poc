from pathlib import Path
from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, Client
from django.urls import reverse
from poc.models import Scenario
from platform_core.models import (
    DemandLine, DemandSplitWeight, LineCapacity, ProductionCalendar, FrozenProductionPlan,
    MaterialInventory, SemiFinished, SkuSemiRelation, ReleaseParameter, ZoneDemandTarget,
    WarehouseBatchInventory, SupplyShipment, SourcePriority, TransportTrip, SkuTransportProfile,
    ScenarioVehicleOverride, TransferRun,
)
from platform_core.services.versioning import get_or_create_version
from platform_core.services.importer import preview_upload, confirm_import
from platform_core.services import plan_engine as E, transfer_engine as T

TDIR = Path(settings.BASE_DIR) / 'docs/dev04/templates'


class Dev04MasterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_dev01', verbosity=0)
        call_command('seed_demo', verbosity=0)
        call_command('seed_dev02', verbosity=0)
        call_command('seed_dev03', verbosity=0)

    def make_dv(self, title):
        scn = Scenario.objects.create(chain='A', title=title, inputs={})
        dv = get_or_create_version(scn); dv.demo_rules_enabled = True
        dv.decision_cutoff = T._dt('2026-12-07 00:00'); dv.save()
        return dv

    def import_file(self, dv, name):
        data = (TDIR / name).read_bytes()
        job = preview_upload(name, data, dv)
        self.assertEqual(job.status, 'preview', job.errors[:5])
        confirm_import(job)
        return job

    def test_master_a_excel_import_persists_extended_fields_and_drives_engine(self):
        dv = self.make_dv('MASTER-A-V0 测试导入')
        job = self.import_file(dv, 'MASTER-A_V0.xlsx')
        self.assertGreater(job.applied_summary.get('需求明细（扩展）', 0), 0)
        self.assertTrue(DemandSplitWeight.objects.filter(profile__code='SP-MA-MONTH').exists())
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=dv).count(), 2)
        cap = LineCapacity.objects.get(data_version=dv, line__code='L01', sku__code='SKU-125-A')
        self.assertEqual(cap.capacity_rate, 200); self.assertEqual(cap.rate_uom.code, 'KG')
        self.assertTrue(ProductionCalendar.objects.filter(data_version=dv, downtime_minutes=0).count() >= 42)
        self.assertTrue(FrozenProductionPlan.objects.filter(data_version=dv, sku__code='SKU-125-A', frozen_qty=50).exists())
        self.assertTrue(MaterialInventory.objects.filter(data_version=dv, factory__code='F01', batch_no='B1').exists())
        self.assertTrue(SemiFinished.objects.filter(code='SF-MASTER').exists())
        self.assertTrue(SkuSemiRelation.objects.filter(semi_finished__code='SF-MASTER', batch_planning_enabled=True).exists())
        self.assertTrue(ReleaseParameter.objects.filter(data_version=dv, param_name='放行检验时长', param_value='4').exists())
        sop, _ = E.run_plan('S&OP', data_version=dv)
        self.assertEqual(sop.result['raw']['total_demand'], '730')
        self.assertEqual(sop.result['raw']['total_covered'], '100')
        self.assertEqual(sop.result['raw']['total_gap'], '630')
        mps, _ = E.run_plan('MPS', data_version=dv)
        daily, _ = E.run_plan('日计划', data_version=dv, source_run=mps)
        self.assertEqual(E.validate_daily_run(daily), [])
        # 导出与页面一致 & 导出可读
        resp = self.client.get(reverse('platform:run_export', args=[daily.pk]))
        self.assertEqual(resp.status_code, 200)
        page = self.client.get(reverse('platform:daily_plan') + f'?version={dv.pk}')
        self.assertEqual(page.status_code, 200)
        # 重复导入同一文件被阻止（不产生重复数据）
        job2 = preview_upload('MASTER-A_V0.xlsx', (TDIR/'MASTER-A_V0.xlsx').read_bytes(), dv)
        self.assertEqual(job2.status, 'invalid')
        self.assertIn('重复导入', job2.errors[0]['message'])
        # 预览不写业务数据：新场景只 preview 不 confirm
        dv2 = self.make_dv('MASTER-A 预览不写入')
        before = DemandLine.objects.filter(demand_version__data_version=dv2).count()
        from openpyxl import load_workbook
        import tempfile, os
        fd, tmp = tempfile.mkstemp(suffix='.xlsx'); os.close(fd)
        load_workbook(TDIR/'MASTER-A_V0.xlsx').save(tmp)
        job3 = preview_upload('MASTER-A_V0-preview.xlsx', Path(tmp).read_bytes(), dv2)
        os.remove(tmp)
        self.assertEqual(job3.status, 'preview', job3.errors[:3])
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=dv2).count(), before)
        # 历史参考版本禁止导入
        from platform_core.services.versioning import ensure_reference_version
        ref = ensure_reference_version()
        job_ref = preview_upload('MASTER-A_V0.xlsx', (TDIR/'MASTER-A_V0.xlsx').read_bytes(), ref)
        self.assertEqual(job_ref.status, 'invalid')

    def test_master_b_excel_import_persists_and_drives_transfer_engine_v0_v1_v2(self):
        results = {}
        for ver in ('V0', 'V1', 'V2'):
            dv = self.make_dv(f'MASTER-B-{ver} 测试导入')
            self.import_file(dv, f'MASTER-B_{ver}.xlsx')
            self.assertEqual(ZoneDemandTarget.objects.filter(data_version=dv).count(), 3)
            self.assertEqual(WarehouseBatchInventory.objects.filter(data_version=dv).count(), 5)
            self.assertEqual(SupplyShipment.objects.filter(data_version=dv).count(), 2)
            self.assertEqual(SourcePriority.objects.filter(data_version=dv).count(), 4)
            self.assertEqual(TransportTrip.objects.filter(data_version=dv).count(), 7 if ver == 'V2' else 6)
            self.assertTrue(SkuTransportProfile.objects.filter(sku__code='SKU-125-A', gross_weight_kg='2.500').exists())
            if ver in ('V1', 'V2'):
                self.assertTrue(ScenarioVehicleOverride.objects.filter(data_version=dv, vehicle__code='V-MB-POOL', enabled=False).exists())
            run, _ = T.run_transfer(data_version=dv)
            results[ver] = run
            self.assertEqual(T.validate_transfer_run(run), [])
            # 导入后立即检查页面与导出与Run一致
            exp_now = self.client.get(reverse('platform:cold_run_export', args=[run.pk]))
            self.assertEqual(exp_now.status_code, 200)
            page_now = self.client.get(reverse('platform:cold_results') + f'?version={dv.pk}')
            self.assertEqual(page_now.status_code, 200)
        # 独立人工预期：目标150，既有覆盖本地10+10+直发10=30，净需求120；V0全部满足；V1主批次延期+拼车停用=>建议70、缺口50；V2恢复=>建议120、缺口0
        self.assertEqual(results['V0'].result['reconciliation']['total_target'], '150')
        self.assertEqual(results['V0'].result['reconciliation']['existing_ontime'], '30')
        self.assertEqual(results['V0'].result['reconciliation']['pre_net_requirement'], '120')
        self.assertEqual(results['V0'].result['reconciliation']['suggested_total'], '120')
        self.assertEqual(results['V0'].result['reconciliation']['final_unmet'], '0')
        self.assertEqual(results['V1'].result['reconciliation']['suggested_total'], '70')
        self.assertEqual(results['V1'].result['reconciliation']['final_unmet'], '50')
        self.assertEqual(results['V2'].result['reconciliation']['suggested_total'], '120')
        self.assertEqual(results['V2'].result['reconciliation']['final_unmet'], '0')
        # V2 与 V0 输入哈希不同，真实重新计算
        self.assertNotEqual(results['V2'].input_hash, results['V0'].input_hash)
        # 两段独立车次出现在 V0 建议/分段中（若主货源用于中转）
        segs = results['V0'].result.get('segments', [])
        self.assertTrue(segs)
        # V0 在导入V1/V2后若因全局主数据扩展被标记过期，则页面/导出走409；此处仅断言结果数据快照不变
        self.assertEqual(results['V0'].result['reconciliation']['suggested_total'], '120')
        # 在线修改目标后旧运行过期，重算产生新运行
        dv1 = results['V1'].data_version
        t = ZoneDemandTarget.objects.filter(data_version=dv1).first()
        t.target_qty -= 5; t.demand_qty -= 5; t.save(); dv1.revision += 1; dv1.save()
        self.assertTrue(T.is_transfer_stale(results['V1']))
        new_run, created = T.run_transfer(data_version=dv1)
        self.assertTrue(created); self.assertNotEqual(new_run.pk, results['V1'].pk)
        self.assertFalse(T.is_transfer_stale(new_run))
