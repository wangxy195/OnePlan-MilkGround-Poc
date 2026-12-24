from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, Client
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from poc.models import Scenario, Run
from poc.views import create_run
from poc.engine import RULE_VERSION
from platform_core.models import (
    DataVersion, Uom, ProductFamily, SKU, SemiFinished, Factory, ProductionLine, Warehouse, Zone,
    SupplyNode, SupplyRelation, BusinessRule, DemandVersion, DemandLine, FinishedInventorySupply,
    LineSkuQualification, LineCapacity, MinBatchRule, ProductionCalendar, ChangeoverRule,
    FrozenProductionPlan, KeyMaterialUsage, MaterialInventory, CaseScope, ZoneDemandTarget,
    WarehouseBatchInventory, SupplyShipment, TransportRoute, RouteLeg, Vehicle, TransportTrip,
    ManualResultComparison, ImportJob,
)
from platform_core.navigation import NAV, PENDING
from platform_core.registry import CRUD, DATASETS, cell
from platform_core.services.versioning import get_or_create_version, ensure_reference_version, clone_scenario_data
from platform_core.services import importer
from platform_core.services.importer import TEMPLATES, preview_upload, confirm_import

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def make_workbook(rows_by_code, sheet_codes=None):
    wb = Workbook()
    wb.remove(wb.active)
    codes = sheet_codes or list(rows_by_code.keys())
    for code in codes:
        spec = TEMPLATES[code]
        ws = wb.create_sheet(spec['sheet'])
        headers = [c['h'] for c in spec['columns']]
        ws.append(headers)
        for row in rows_by_code.get(code, []):
            if isinstance(row, dict):
                ws.append([row.get(c['h']) for c in spec['columns']])
            else:
                ws.append(row)
    stream = BytesIO()
    wb.save(stream)
    return stream.getvalue()


def sample_rows():
    sc = 'IMP-SCN-01'
    nat = '合成数据'
    return {
        'C01': [{'场景编码': sc, '场景名称': '合成导入案例', '链路': '计划', '案例类型': '基准', '案例说明': 'DEV-01 合成', '数据性质': nat}],
        'C02': [{'产品族编码': 'FAM-IMP', '产品族名称': '导入产品族', 'SKU编码': 'SKU-IMP-125', 'SKU名称': '导入125g酸奶',
                 '规格': '125g×16', '净含量_g': 2000, '计量单位': 'BOX', '节点编码': 'N-IMP-DC', '节点名称': '导入中心仓节点',
                 '节点类型': '中心仓', '温区': '冷藏', '保质期天': 21, '数据性质': nat}],
        'C03': [{'规则编号': 'IMP-R01', '规则名称': '导入合成规则', '业务域': '公共', '适用范围': '导入测试', '参数值': '10',
                 '单位': '箱', '优先级': 50, '约束类型': '硬约束', '启用状态': '是', '规则版本': 'IMP-1.0',
                 '数据来源': '合成样例', '业务确认状态': '演示假设', '规则说明': '仅用于 DEV-01 测试'}],
        'A01': [{'场景编码': sc, '需求版本编码': 'DV-IMP-1', '需求版本名称': '合成需求版本', 'SKU编码': 'SKU-IMP-125',
                 '节点编码': 'N-WH03', '需求日期': '2026-12-10', '需求数量': 120, '计量单位': 'BOX',
                 '数据来源': '合成样例', '数据性质': nat}],
        'A02': [{'场景编码': sc, 'SKU编码': 'SKU-IMP-125', '节点编码': 'N-WH03', '供给类型': '现货', '数量': 30,
                 '可用日期': '2026-12-10', '计量单位': 'BOX', '数据来源': '合成样例', '数据性质': nat}],
        'A03': [{'场景编码': sc, '工厂编码': 'F01', '产线编码': 'L01', 'SKU编码': 'SKU-IMP-125', '具备生产资格': '是',
                 '班次有效小时': 8, '额定产能_箱每小时': 106.5, '生效日期': '2026-12-01', '失效日期': '2027-01-31',
                 '最小起做量': 50, '连续生产小时': 4, '数据性质': nat, '数据来源': '合成样例'}],
        'A04': [{'场景编码': sc, '工厂编码': 'F01', '产线编码': 'L01', 'SKU编码': 'SKU-IMP-125', '计划日期': '2026-12-10',
                 '班次编码': 'D1', '开始时间': '2026-12-10 08:00', '结束时间': '2026-12-10 16:00', '日历类型': '生产',
                 '清洗分钟': 15, '换线分钟': 20, '冻结数量': 60, '冻结放行时间': '2026-12-10 09:00', '数据性质': nat}],
        'A05': [{'场景编码': sc, 'SKU编码': 'SKU-IMP-125', '物料编码': 'MAT-IMP-01', '物料名称': '合成包材',
                 '单耗': 1, '计量单位': 'SET', '可用库存数量': 200, '预计到货时间': '2026-12-10 08:00', '数据性质': nat}],
        'B01': [{'场景编码': sc, '战区编码': 'Z-A', '需求日期': '2026-12-10', '需求数量': 140, '保供阶段': '常规',
                 '目标数量': 100, '计量单位': 'BOX', '数据性质': nat}],
        'B02': [{'场景编码': sc, '节点编码': 'N-WH03', 'SKU编码': 'SKU-IMP-125', '批次号': 'BATCH-IMP-01',
                 '生产日期': '2026-12-05', '有效期至': '2026-12-26', '数量': 100, '预占数量': 20,
                 '预计放行时间': '2026-12-10 09:00', '实际放行时间': None, '温区': '冷藏', '数据性质': nat}],
        'B03': [{'场景编码': sc, '记录类型': '调拨在途', '单据号': 'DOC-IMP-01', '来源节点': 'N-WH02', '目标节点': 'N-WH03',
                 'SKU编码': 'SKU-IMP-125', '批次号': 'BATCH-IMP-01', '数量': 30, '发运时间': '2026-12-09 10:00',
                 '到达时间': '2026-12-10 12:00', '是否已计入现货': '否', '温区': '冷藏', '数据性质': nat}],
        'B04': [{'场景编码': sc, '路线编码': 'R-IMP-01', '路线名称': '合成中转路线', '路线类型': '中转', '分段号': 1,
                 '起点节点': 'N-WH02', '终点节点': 'N-IMP-DC', '车辆编码': 'V-IMP-01', '车辆名称': '合成冷藏车',
                 '车辆类型': '冷藏车', '车次编码': 'TRIP-IMP-01', '发车时间': '2026-12-10 08:00', '到达时间': '2026-12-10 14:00',
                 '载重上限_kg': 500, '容积上限_m3': 3, '已占载重_kg': 100, '已占容积_m3': 0.5,
                 '发车时窗起': '2026-12-10 07:00', '发车时窗止': '2026-12-10 09:00',
                 '收货时窗起': '2026-12-10 12:00', '收货时窗止': '2026-12-10 16:00',
                 '中转时长_小时': 2, '温区': '冷藏', '数据性质': nat}],
        'C04': [{'场景编码': sc, '案例编号': 'CASE-IMP-01', '指标名称': '按期缺口', '人工值': 30, '系统值': 40,
                 '差异': 10, '异常原因': '人工与系统差异说明（合成）', '数据性质': nat}],
    }


class Dev01Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_dev01', verbosity=0)
        call_command('seed_demo', verbosity=0)

    def make_version(self):
        s = Scenario.objects.create(chain='A', title='DEV01 演练场景', inputs={'demand': 120, 'demand_other': 20, 'stock': 30,
                                                                          'line_hours': 8, 'packs': 30, 'pack_date': '2026-12-09T08:00'})
        return s, get_or_create_version(s)

    def upload(self, data, dv=None, name='sample.xlsx'):
        from django.core.files.uploadedfile import SimpleUploadedFile
        payload = {'file': SimpleUploadedFile(name, data, content_type=XLSX)}
        if dv is not None:
            payload['data_version'] = str(dv.pk)
        return self.client.post(reverse('platform:import_preview_upload'), payload)

    def confirm(self, job):
        return self.client.post(reverse('platform:import_confirm', args=[job.pk]))


class MasterDataTests(Dev01Base):
    def test_master_crud_search_filter_pagination_and_reference_protection(self):
        # 新增产品族
        fam = ProductFamily.objects.get(code='FAM-125')
        resp = self.client.post(reverse('platform:crud_create', args=['product-families']), {
            'code': 'FAM-CRUD', 'name': 'CRUD 产品族', 'description': '测试'})
        self.assertEqual(resp.status_code, 302)
        fam_new = ProductFamily.objects.get(code='FAM-CRUD')
        box = Uom.objects.get(code='BOX')
        # 新增 SKU
        resp = self.client.post(reverse('platform:crud_create', args=['skus']), {
            'code': 'SKU-CRUD-1', 'name': 'CRUD 测试SKU', 'product_family': fam_new.pk, 'spec': '100g',
            'net_weight_g': '1600', 'base_uom': box.pk, 'shelf_life_days': '21', 'temp_zone': '冷藏',
            'active': 'on', 'data_nature': '合成数据', 'source': '测试'})
        self.assertEqual(resp.status_code, 302)
        sku = SKU.objects.get(code='SKU-CRUD-1')
        # 查询与筛选
        page = self.client.get(reverse('platform:crud_list', args=['skus']) + '?q=CRUD')
        self.assertContains(page, 'SKU-CRUD-1')
        page = self.client.get(reverse('platform:crud_list', args=['skus']) + f'?product_family={fam_new.pk}')
        self.assertContains(page, 'SKU-CRUD-1')
        self.assertNotContains(page, 'SKU-125-B')
        # 分页：增加 1 条业务规则后共 11 条，每页 10 条 -> 2 页
        BusinessRule.objects.create(code='R-TEST-PAGE', name='分页测试规则', param_value='1',
                                    rule_version='TEST', source='测试')
        page1 = self.client.get(reverse('platform:crud_list', args=['business-rules']))
        self.assertContains(page1, '第 1 / 2 页')
        page2 = self.client.get(reverse('platform:crud_list', args=['business-rules']) + '?page=2')
        self.assertEqual(page2.status_code, 200)
        self.assertContains(page2, '第 2 / 2 页')
        # 修改
        resp = self.client.post(reverse('platform:crud_edit', args=['skus', sku.pk]), {
            'code': 'SKU-CRUD-1', 'name': 'CRUD 测试SKU（已修改）', 'product_family': fam_new.pk, 'spec': '100g',
            'net_weight_g': '1600', 'base_uom': box.pk, 'shelf_life_days': '21', 'temp_zone': '冷藏',
            'active': 'on', 'data_nature': '合成数据', 'source': '测试'})
        self.assertEqual(resp.status_code, 302)
        sku.refresh_from_db()
        self.assertEqual(sku.name, 'CRUD 测试SKU（已修改）')
        # 引用保护：SKU-125-A 被规格分装关系和参考需求明细引用
        protected = SKU.objects.get(code='SKU-125-A')
        resp = self.client.post(reverse('platform:crud_delete', args=['skus', protected.pk]), follow=True)
        self.assertTrue(SKU.objects.filter(pk=protected.pk).exists())
        self.assertContains(resp, '禁止级联误删')
        # 未被引用的可删除
        resp = self.client.post(reverse('platform:crud_delete', args=['skus', sku.pk]), follow=True)
        self.assertFalse(SKU.objects.filter(pk=sku.pk).exists())
        # 无效表单不落库
        resp = self.client.post(reverse('platform:crud_create', args=['uoms']), {'code': 'BADUOM', 'name': '坏单位',
                                                                               'dimension': '数量', 'factor': '1'})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Uom.objects.filter(code='BADUOM').exists())

    def test_rule_confirmation_status_distinct(self):
        statuses = set(BusinessRule.objects.values_list('confirmation_status', flat=True))
        self.assertIn('演示假设', statuses)
        self.assertIn('待确认', statuses)
        page = self.client.get(reverse('platform:crud_list', args=['business-rules']) + '?confirmation_status=待确认')
        self.assertContains(page, 'R-P-002')
        detail = self.client.get(reverse('platform:crud_list', args=['business-rules']) + '?q=R-P-002')
        self.assertContains(detail, '待确认')


class ImportTests(Dev01Base):
    def test_normal_import_all_templates_preview_then_confirm_and_duplicate_guard(self):
        scenario, dv = self.make_version()
        data = make_workbook(sample_rows())
        resp = self.upload(data, dv, name='all_templates.xlsx')
        self.assertEqual(resp.status_code, 302)
        job = ImportJob.objects.order_by('-pk').first()
        self.assertEqual(job.status, 'preview', job.errors)
        self.assertEqual(job.row_count, 13)
        # 预览阶段不写业务表
        self.assertEqual(CaseScope.objects.count(), 0)
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=dv).count(), 0)
        self.assertEqual(SKU.objects.filter(code='SKU-IMP-125').count(), 0)
        preview = self.client.get(reverse('platform:import_preview_view', args=[job.pk]))
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, 'SKU-IMP-125')
        self.assertEqual(CaseScope.objects.count(), 0)
        # 确认导入
        resp = self.confirm(job)
        self.assertEqual(resp.status_code, 302)
        job.refresh_from_db()
        self.assertEqual(job.status, 'imported', job.errors)
        self.assertEqual(CaseScope.objects.filter(data_version=dv, code='IMP-SCN-01').count(), 1)
        self.assertEqual(SKU.objects.filter(code='SKU-IMP-125').count(), 1)
        self.assertEqual(SupplyNode.objects.filter(code='N-IMP-DC').count(), 1)
        self.assertEqual(DemandVersion.objects.filter(data_version=dv, code='DV-IMP-1').count(), 1)
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=dv).count(), 1)
        self.assertEqual(FinishedInventorySupply.objects.filter(data_version=dv).count(), 1)
        self.assertEqual(LineSkuQualification.objects.filter(data_version=dv).count(), 1)
        self.assertEqual(LineCapacity.objects.filter(data_version=dv).count(), 1)
        self.assertEqual(MinBatchRule.objects.filter(data_version=dv).count(), 1)
        self.assertEqual(ProductionCalendar.objects.filter(data_version=dv).count(), 1)
        self.assertEqual(FrozenProductionPlan.objects.filter(data_version=dv).count(), 1)
        self.assertEqual(ChangeoverRule.objects.filter(data_version=dv).count(), 1)
        self.assertEqual(KeyMaterialUsage.objects.filter(data_version=dv).count(), 1)
        self.assertEqual(MaterialInventory.objects.filter(data_version=dv).count(), 1)
        self.assertEqual(ZoneDemandTarget.objects.filter(data_version=dv).count(), 1)
        batch = WarehouseBatchInventory.objects.get(data_version=dv)
        self.assertEqual(batch.net_available, Decimal('80'))
        self.assertEqual(SupplyShipment.objects.filter(data_version=dv).count(), 1)
        trip = TransportTrip.objects.get(data_version=dv)
        self.assertEqual(trip.remaining_kg, Decimal('400'))
        self.assertEqual(TransportRoute.objects.filter(code='R-IMP-01').count(), 1)
        self.assertEqual(RouteLeg.objects.filter(route__code='R-IMP-01').count(), 1)
        self.assertEqual(Vehicle.objects.filter(code='V-IMP-01').count(), 1)
        self.assertEqual(ManualResultComparison.objects.filter(data_version=dv).count(), 1)
        self.assertEqual(BusinessRule.objects.filter(code='IMP-R01', rule_version='IMP-1.0').count(), 1)
        # 重复上传同一文件被阻止
        resp = self.upload(data, dv, name='all_templates_again.xlsx')
        dup_job = ImportJob.objects.order_by('-pk').first()
        self.assertEqual(dup_job.status, 'invalid')
        self.assertTrue(any('重复导入' in e['message'] for e in dup_job.errors))
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=dv).count(), 1)
        # 已导入记录再次确认也被阻止
        job.refresh_from_db()
        with self.assertRaises(ValueError):
            confirm_import(job)

    def test_invalid_cells_blank_not_zero_and_foreign_key_errors(self):
        scenario, dv = self.make_version()
        rows = {
            'C01': sample_rows()['C01'],
            'A01': [
                {'场景编码': 'IMP-SCN-01', '需求版本编码': 'DV-BAD', '需求版本名称': '坏数据', 'SKU编码': 'NO-SUCH-SKU',
                 '节点编码': 'N-WH03', '需求日期': '2026-12-10', '需求数量': 10, '计量单位': 'BOX', '数据性质': '合成数据'},
                {'场景编码': 'IMP-SCN-01', '需求版本编码': 'DV-BAD', '需求版本名称': '坏数据', 'SKU编码': 'SKU-125-A',
                 '节点编码': 'N-WH03', '需求日期': '2026-13-99', '需求数量': 10, '计量单位': 'BOX', '数据性质': '合成数据'},
                {'场景编码': 'IMP-SCN-01', '需求版本编码': 'DV-BAD', '需求版本名称': '坏数据', 'SKU编码': 'SKU-125-A',
                 '节点编码': 'N-WH03', '需求日期': '2026-12-10', '需求数量': None, '计量单位': 'BOX', '数据性质': '合成数据'},
                {'场景编码': 'IMP-SCN-01', '需求版本编码': 'DV-BAD', '需求版本名称': '坏数据', 'SKU编码': 'SKU-125-A',
                 '节点编码': 'N-WH03', '需求日期': '2026-12-10', '需求数量': 10, '计量单位': 'BOX', '数据性质': '随便填'},
                {'场景编码': 'NO-SCENARIO', '需求版本编码': 'DV-BAD', '需求版本名称': '坏数据', 'SKU编码': 'SKU-125-A',
                 '节点编码': 'N-WH03', '需求日期': '2026-12-10', '需求数量': 10, '计量单位': 'BOX', '数据性质': '合成数据'},
            ],
        }
        data = make_workbook(rows)
        resp = self.upload(data, dv, name='bad.xlsx')
        job = ImportJob.objects.order_by('-pk').first()
        self.assertEqual(job.status, 'invalid')
        messages = [f"{e['sheet']} {e['row']} {e['column']} {e['message']}" for e in job.errors]
        joined = '\n'.join(messages)
        self.assertIn('必填项为空（空白不视为 0）', joined)
        self.assertIn('日期', joined)
        self.assertIn('数据类型不合法', joined)
        self.assertIn('取值不在允许范围', joined)
        self.assertIn('SKU NO-SUCH-SKU 不存在', joined)
        self.assertIn('场景编码 NO-SCENARIO 未在案例范围', joined)
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=dv).count(), 0)
        self.assertEqual(CaseScope.objects.count(), 0)
        self.assertEqual(ImportJob.objects.filter(status='imported').count(), 0)

    def test_transaction_rollback_on_failure(self):
        scenario, dv = self.make_version()
        sample = sample_rows()
        rows = {'C02': sample['C02'], 'C01': sample['C01'], 'A01': sample['A01']}
        data = make_workbook(rows)
        self.upload(data, dv, name='rollback.xlsx')
        job = ImportJob.objects.order_by('-pk').first()
        self.assertEqual(job.status, 'preview')
        original = importer.apply_sheet

        def boom(item, data_version, summary):
            if item['code'] == 'A01':
                raise RuntimeError('simulated db failure')
            return original(item, data_version, summary)

        with mock.patch('platform_core.services.importer.apply_sheet', side_effect=boom):
            resp = self.confirm(job)
        self.assertEqual(resp.status_code, 302)
        job.refresh_from_db()
        self.assertEqual(job.status, 'failed')
        self.assertTrue(any('整体回滚' in e['message'] for e in job.errors))
        self.assertEqual(CaseScope.objects.filter(data_version=dv).count(), 0)
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=dv).count(), 0)
        self.assertEqual(DemandVersion.objects.filter(data_version=dv).count(), 0)
        self.assertEqual(SKU.objects.filter(code='SKU-IMP-125').count(), 0)

    def test_b04_cross_leg_and_window_validation(self):
        scenario, dv = self.make_version()
        base = dict(sample_rows()['B04'][0])
        base['场景编码'] = 'IMP-SCN-01'
        # 先建立案例范围（通过同一工作簿 C01）
        bad = dict(base)
        bad['到达时间'] = '2026-12-10 17:00'  # 超出收货时窗
        bad['已占载重_kg'] = 600  # 超出载重上限
        data = make_workbook({'C01': sample_rows()['C01'], 'B04': [bad]})
        self.upload(data, dv, name='b04bad.xlsx')
        job = ImportJob.objects.order_by('-pk').first()
        self.assertEqual(job.status, 'invalid')
        joined = '\n'.join(e['message'] for e in job.errors)
        self.assertIn('不在收货时窗内', joined)
        self.assertIn('已占载重超过载重上限', joined)
        self.assertEqual(TransportRoute.objects.count(), 0)

    def test_template_download_headers_match(self):
        for code, spec in TEMPLATES.items():
            resp = self.client.get(reverse('platform:template', args=[code]))
            self.assertEqual(resp.status_code, 200)
            wb = load_workbook(BytesIO(resp.content), read_only=True)
            ws = wb[spec['sheet']]
            header = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
            self.assertEqual(header, [c['h'] for c in spec['columns']])
            wb.close()


class ScenarioAndVersionTests(Dev01Base):
    def test_scenario_data_isolation_clone_and_reference_exclusion(self):
        s1, dv1 = self.make_version()
        s2, dv2 = self.make_version()
        self.assertNotEqual(dv1.pk, dv2.pk)
        sku = SKU.objects.get(code='SKU-125-A')
        node = SupplyNode.objects.get(code='N-WH03')
        CaseScope.objects.create(data_version=dv1, code='ISO-1', name='隔离1', chain='计划', case_type='基准', data_nature='合成数据')
        dv_obj = DemandVersion.objects.create(data_version=dv1, code='ISO-DV1', name='隔离需求', source='测试', data_nature='合成数据')
        line = DemandLine.objects.create(demand_version=dv_obj, sku=sku, node=node, demand_date=date(2026, 12, 10),
                                         quantity=Decimal('120'), uom=Uom.objects.get(code='BOX'), data_nature='合成数据')
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=dv2).count(), 0)
        # 修改 dv1 的需求数量不影响 dv2（dv2 无数据）与参考版本
        line.quantity = Decimal('90')
        line.save()
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=dv2).count(), 0)
        ref = ensure_reference_version()
        self.assertTrue(ref.is_reference)
        self.assertEqual(DemandLine.objects.filter(demand_version__data_version=ref).count(), 1)
        self.assertNotEqual(DemandLine.objects.get(demand_version__data_version=ref).quantity, Decimal('90'))
        # 场景复制 -> 克隆独立数据版本
        new_scn = Scenario.objects.create(chain='A', title='克隆场景', source=s1, inputs=s1.inputs)
        new_dv = clone_scenario_data(s1, new_scn)
        self.assertNotEqual(new_dv.pk, dv1.pk)
        self.assertEqual(new_dv.source_id, dv1.pk)
        cloned = DemandLine.objects.get(demand_version__data_version=new_dv)
        self.assertEqual(cloned.quantity, Decimal('90'))
        cloned.quantity = Decimal('45')
        cloned.save()
        self.assertEqual(DemandLine.objects.get(pk=line.pk).quantity, Decimal('90'))
        self.assertEqual(CaseScope.objects.filter(data_version=new_dv).count(), 1)
        # 通过界面复制场景也触发克隆
        b = Scenario.objects.get(chain='A', baseline=True)
        resp = self.client.post(reverse('action', args=[b.pk, 'copy']))
        self.assertEqual(resp.status_code, 302)
        copied = Scenario.objects.order_by('-pk').first()
        self.assertTrue(DataVersion.objects.filter(scenario=copied).exists())
        # 历史参考版本不允许导入场景业务数据
        data = make_workbook({'C01': sample_rows()['C01']})
        self.upload(data, ref, name='ref.xlsx')
        ref_job = ImportJob.objects.order_by('-pk').first()
        self.assertEqual(ref_job.status, 'invalid')
        self.assertTrue(any('历史参考版本' in e['message'] for e in ref_job.errors))
        self.assertEqual(CaseScope.objects.filter(data_version=ref).count(), 0)

    def test_snapshot_immutability_stale_control_and_export_consistency(self):
        s = Scenario.objects.get(chain='A', baseline=False)
        run = create_run(s)
        snapshot_before = run.snapshot
        result_before = run.result
        self.assertEqual(result_before['metrics']['按期缺口'], 30)
        # 修改主数据与业务规则不应改变已有 Run 快照/结果
        rule = BusinessRule.objects.get(code='R-A-002')
        rule.param_value = '999'
        rule.save()
        sku = SKU.objects.get(code='SKU-125-A')
        sku.name = '修改后的 SKU 名称'
        sku.save()
        run.refresh_from_db()
        self.assertEqual(run.snapshot, snapshot_before)
        self.assertEqual(run.result, result_before)
        # 相同场景/修订/规则版本不会因主数据变化而生成新 Run
        again = create_run(s)
        self.assertEqual(again.pk, run.pk)
        self.assertEqual(again.result, result_before)
        # 页面与导出仍反映快照
        page = self.client.get(reverse('page', args=[s.pk]) + f'?run={run.pk}')
        self.assertContains(page, '30')
        export = self.client.get(reverse('export', args=[run.pk]))
        self.assertEqual(export.status_code, 200)
        wb = load_workbook(BytesIO(export.content), read_only=True)
        rows = dict(wb['结果摘要'].values)
        self.assertEqual(str(rows['按期缺口']), '30')
        wb.close()
        # 输入变更 -> 旧 Run 过期，不可确认、不可导出
        inputs = dict(s.inputs)
        new_inputs = {**inputs, 'demand_other': 25, 'pack_date': '2026-12-12T08:00'}
        resp = self.client.post(reverse('page', args=[s.pk]), {**new_inputs, 'revision': s.revision})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.client.get(reverse('export', args=[run.pk])).status_code, 409)
        self.assertEqual(self.client.post(reverse('action', args=[s.pk, 'confirm']), {'run': run.pk}).status_code, 409)
        page_old = self.client.get(reverse('page', args=[s.pk]) + f'?run={run.pk}')
        self.assertContains(page_old, '历史结果')

    def test_long_text_not_broken_and_legacy_formula_unchanged(self):
        s = Scenario.objects.get(chain='B', baseline=False)
        run = create_run(s)
        self.assertEqual(run.result['metrics']['战区A按期缺口'], 70)
        resp = self.client.get(reverse('page', args=[s.pk]))
        self.assertContains(resp, '旧演示计算')


class PageAndExportTests(Dev01Base):
    def test_dashboard_menu_all_sections_and_pages(self):
        call_command('check')
        home = self.client.get('/')
        self.assertEqual(home.status_code, 200)
        from django.utils.html import escape
        for group in NAV:
            self.assertContains(home, escape(group['label']))
            for item in group['items']:
                self.assertContains(home, escape(item['label']))
        self.assertContains(home, '集成生产计划')
        self.assertContains(home, '低温供应计划')
        self.assertContains(home, '旧演示计算 DEMO-0.1')
        # 所有已实现菜单页面可访问
        for group in NAV:
            for item in group['items']:
                name, *args = item['url']
                if name == 'platform:pending':
                    continue
                url = reverse(name, args=args)
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200, f'{item["label"]} {url}')
        # 所有待开发页面明确显示待开发
        for code in PENDING:
            resp = self.client.get(reverse('platform:pending', args=[code]))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, '待开发')
        # 旧 v0.1 场景页面
        s = Scenario.objects.get(chain='A', baseline=True)
        resp = self.client.get(reverse('page', args=[s.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'datetime-local')

    def test_page_table_and_excel_export_consistency(self):
        page = self.client.get(reverse('platform:crud_list', args=['skus']))
        self.assertEqual(page.status_code, 200)
        resp = self.client.get(reverse('platform:export_dataset', args=['skus']))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], XLSX)
        wb = load_workbook(BytesIO(resp.content), read_only=True)
        ws = wb.worksheets[0]
        data = list(ws.iter_rows(values_only=True))
        headers = [label for label, _ in CRUD['skus']['columns']]
        self.assertEqual(list(data[0]), headers)
        objects = list(SKU.objects.select_related('product_family', 'base_uom').order_by('code'))
        self.assertEqual(len(data) - 1, len(objects))
        for row, obj in zip(data[1:], objects):
            expected = [cell(obj, path) for _, path in CRUD['skus']['columns']]
            self.assertEqual(list(row), expected)
            self.assertContains(page, expected[0])
            self.assertContains(page, expected[1])
        wb.close()
        # 业务规则页面与导出一致
        page_rules = self.client.get(reverse('platform:crud_list', args=['business-rules']))
        self.assertContains(page_rules, 'R-P-002')
        resp_rules = self.client.get(reverse('platform:export_dataset', args=['business-rules']))
        wb = load_workbook(BytesIO(resp_rules.content), read_only=True)
        codes = [r[0] for r in wb.worksheets[0].iter_rows(min_row=2, values_only=True)]
        wb.close()
        self.assertIn('R-P-002', codes)
        self.assertEqual(len(codes), BusinessRule.objects.count())

    def test_export_all_datasets_and_import_records_pages(self):
        for key in list(CRUD.keys()) + list(DATASETS.keys()):
            resp = self.client.get(reverse('platform:export_dataset', args=[key]))
            self.assertEqual(resp.status_code, 200, key)
            wb = load_workbook(BytesIO(resp.content), read_only=True)
            self.assertGreaterEqual(len(wb.worksheets), 1)
            wb.close()
        for name in ['platform:import_home', 'platform:import_records', 'platform:validation',
                     'platform:export_home', 'platform:scenarios', 'platform:exceptions', 'platform:runs',
                     'platform:compare', 'platform:risks']:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        # 对比页面：选择 V0 与 V1 两个 Run
        v0 = Scenario.objects.get(chain='A', baseline=True)
        v1 = Scenario.objects.get(chain='A', baseline=False)
        r0 = create_run(v0)
        r1 = create_run(v1)
        resp = self.client.get(reverse('platform:compare') + f'?a={r0.pk}&b={r1.pk}')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '按期缺口')
        self.assertContains(resp, 'A 较差')

    def test_structured_data_pages_show_imported_rows_and_filter_by_version(self):
        scenario, dv = self.make_version()
        data = make_workbook(sample_rows())
        self.upload(data, dv, name='pages.xlsx')
        job = ImportJob.objects.order_by('-pk').first()
        self.confirm(job)
        resp = self.client.get(reverse('platform:dataset', args=['demand-lines']) + f'?data_version={dv.pk}')
        self.assertContains(resp, 'DV-IMP-1')
        self.assertContains(resp, 'SKU-IMP-125')
        resp = self.client.get(reverse('platform:dataset', args=['batch-inventories']))
        self.assertContains(resp, 'BATCH-IMP-01')
        self.assertContains(resp, '80')
        resp = self.client.get(reverse('platform:dataset', args=['trips']))
        self.assertContains(resp, 'TRIP-IMP-01')
        self.assertContains(resp, '400')
        record = self.client.get(reverse('platform:import_record', args=[job.pk]))
        self.assertContains(record, '实际写入汇总')
        # 导入记录列表
        resp = self.client.get(reverse('platform:import_records') + '?status=imported')
        self.assertContains(resp, 'pages.xlsx')


class MigrationTests(SimpleTestCase):
    def _run(self, args, db_path):
        env = os.environ.copy()
        env['POC_DB_PATH'] = str(db_path)
        env['DJANGO_SETTINGS_MODULE'] = 'config.settings'
        return subprocess.run([sys.executable, 'manage.py'] + args, cwd=settings.BASE_DIR, env=env,
                              capture_output=True, text=True, timeout=120)

    def test_empty_database_migrate(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'empty.sqlite3'
            res = self._run(['migrate', '--noinput'], db)
            self.assertEqual(res.returncode, 0, res.stderr)
            con = sqlite3.connect(db)
            tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
            con.close()
            self.assertIn('poc_scenario', tables)
            self.assertIn('platform_core_demandline', tables)
            self.assertIn('platform_core_importjob', tables)

    def test_v01_database_copy_upgrade_preserves_data(self):
        backups = sorted((Path(settings.BASE_DIR) / 'backups').glob('poc_v0.1_*.sqlite3'))
        if not backups:
            self.skipTest('未找到 v0.1 备份文件')
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'upgrade.sqlite3'
            shutil.copy(backups[-1], db)
            res = self._run(['migrate', '--noinput'], db)
            self.assertEqual(res.returncode, 0, res.stderr)
            con = sqlite3.connect(db)
            scenarios = con.execute('select count(*) from poc_scenario').fetchone()[0]
            runs = con.execute('select count(*) from poc_run').fetchone()[0]
            versions = con.execute('select count(*) from platform_core_dataversion').fetchone()[0]
            con.close()
            self.assertEqual(scenarios, 4)
            self.assertEqual(runs, 4)
            self.assertEqual(versions, 0)
