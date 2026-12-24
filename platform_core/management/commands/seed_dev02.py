"""初始化 DEV-02 合成演示数据与 DEV02-1.0 演示假设规则。

- 仅创建/保留合成数据与独立演示场景（不触碰参考版本 REF-BASE，不修改旧 v0.1 场景数据）。
- 规则均为“演示假设”或“待确认”，不代表客户正式口径。
- 幂等：重复执行不覆盖已有编辑，不删除已有计划运行结果。
"""
from datetime import date, datetime, time
from decimal import Decimal
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from platform_core.models import (
    Uom, SKU, Factory, ProductionLine, SupplyNode, BusinessRule, DemandVersion, DemandLine,
    FinishedInventorySupply, LineSkuQualification, LineCapacity, MinBatchRule, ProductionCalendar,
    ChangeoverRule, FrozenProductionPlan, KeyMaterialUsage, MaterialInventory, ReleaseParameter,
)
from platform_core.services.plan_inputs import RULE_VERSION
from platform_core.services.versioning import get_or_create_version

SOURCE = 'DEV-02 合成演示数据'
SCENARIO_TITLE = 'DEV-02 结构化计划演示（合成）'


def _dt(day, hour, minute=0):
    return timezone.make_aware(datetime.combine(day, time(hour, minute)), timezone.get_current_timezone())


class Command(BaseCommand):
    help = 'Initialize DEV-02 synthetic structured demo data and DEV02-1.0 rules (idempotent).'

    @transaction.atomic
    def handle(self, *args, **options):
        self.rules()
        scenario = self.scenario()
        version = get_or_create_version(scenario)
        if not version.demo_rules_enabled:
            version.demo_rules_enabled = True
            version.save(update_fields=['demo_rules_enabled'])
        self.demand(version)
        self.supply(version)
        self.capacity(version)
        self.calendars(version)
        self.frozen(version)
        self.materials(version)
        self.release(version)
        from platform_core.services.demo_cases import seed_cases
        seed_cases()
        self.stdout.write(self.style.SUCCESS('DEV-02 synthetic demo data, DEV02-1.0 rules and CASE-A01~A04 ready. Existing data kept.'))

    def rules(self):
        data = [
            ('R-S-001', '现货优先抵扣', 'S&OP', '节点需求抵扣', '现货优先', '—', 10, '硬约束', '演示假设',
             '同一节点存在现货与确认供给时，先抵扣现货，再抵扣确认供给。'),
            ('R-S-002', '确认供给按可用日期纳入', 'S&OP', '节点需求抵扣', '可用日期≤需求日期', '—', 20, '硬约束', '演示假设',
             '可用日期晚于需求日期的供给不得用于抵扣该需求日。'),
            ('R-S-003', '供需缺口公式', 'S&OP', '节点×SKU×日期', 'max(0,需求-可用供给)', '—', 30, '硬约束', '演示假设',
             '逐日期累计可用供给与需求，缺口为需求减可用供给的下限 0 值。'),
            ('R-S-004', '计算需求版本口径', 'S&OP', '需求版本', '最新已发布', '—', 40, '硬约束', '演示假设',
             '仅采用状态为“已发布”的最新需求版本；草稿、归档与参考版本不参与计算。'),
            ('R-S-005', '需求拆分与生产数量取整口径', 'S&OP', '月/周拆分及产出数量', '整箱最大余数法（总量守恒）', '箱', 45, '硬约束', '演示假设',
             '月/周需求日拆分按整箱取整（最大余数法）并保持总需求守恒；生产安排数量按整箱向下取整，不得出现不可拆分的零箱小数。'),
            ('R-M-001', '产能取整口径', 'MPS', '班次可用数量', '向下取整', '—', 10, '硬约束', '演示假设',
             '班次可用数量按有效工时×额定产能后向下取整。'),
            ('R-M-002', '最小起做量处理', 'MPS', '组批', '低于起做量提升至起做量', '—', 20, '硬约束', '演示假设',
             '建议量低于最小起做量（含连续生产小时折算量）且产能包材允许时提升至起做量，否则不安排并记录原因。'),
            ('R-M-003', '共享产线换线规则', 'MPS', '共享产能', '同班次跨SKU扣减清洗+换线分钟', '—', 30, '硬约束', '演示假设',
             '同一产线班次切换 SKU 时扣减 ChangeoverRule 的清洗分钟与换线分钟。'),
            ('R-M-004', '冻结排产资源占用', 'MPS', '冻结排产', '先占用产线与包材', '—', 40, '硬约束', '演示假设',
             '冻结排产先占用其班次产能与关键包材，再分配新增计划。'),
            ('R-M-005', '跨厂分配优先级', 'MPS', '跨厂分配', '资格→最早可交付班次→工厂编码', '—', 50, '硬约束', '演示假设',
             '仅合格产线参与分配；优先选择需求日期前最早的可交付班次，再按工厂/产线编码排序。'),
            ('R-M-006', '默认清洗换线分钟', 'MPS', '换线约束', '30', '分钟', 60, '硬约束', '演示假设',
             '当 ChangeoverRule 未配置对应产线/SKU 组合时的演示默认换线时长。'),
            ('R-M-007', '半成品分装比例约束', 'MPS', '多规格分装', '固定比例或可调上下限', '—', 70, '硬约束', '演示假设',
             '共享半成品按分装关系比例分配；不可调比例必须精确满足，可调比例必须位于最小/最大比例之间，违反时裁剪超限 SKU 并保留缺口。'),
            ('R-M-008', '半成品组批与收率守恒', 'MPS', '半成品组批', '起做量/连续生产/收率守恒', '—', 80, '硬约束', '演示假设',
             '半成品按组批范围与连续生产小时组批，投料 × 收率 = 合格产出，组批与成品生产共享产线工时。'),
            ('R-D-001', '冻结计划锁定', '工厂日计划', '冻结排产', '锁定不可调整', '—', 10, '硬约束', '演示假设',
             '日计划中冻结排产行为锁定状态，不允许人工调整。'),
            ('R-D-002', '日计划产能校验', '工厂日计划', '班次', '班次产能上限', '—', 20, '硬约束', '演示假设',
             '人工调整后的班次负荷不得超过生产日历班次有效工时（含冻结与换线占用）。'),
            ('R-D-003', '质量放行参数适用口径', '工厂日计划', 'ReleaseParameter', '仅已确认参数可作硬约束', '—', 30, '硬约束', '演示假设',
             'ReleaseParameter 仅在 confirmation_status=已确认 时作为硬约束参与计算；待确认/演示假设仅展示提示。'),
            ('R-D-004', '最小连续生产组批比例', '工厂日计划', '组批比例', '1.0', '—', 40, '硬约束', '待确认',
             '组批比例口径待业务方确认，当前不作为硬约束使用。'),
        ]
        for code, name, domain, scope, value, unit, priority, ctype, status, desc in data:
            BusinessRule.objects.get_or_create(code=code, rule_version=RULE_VERSION, defaults={
                'name': name, 'domain': domain, 'scope': scope, 'param_value': value, 'unit': unit,
                'priority': priority, 'constraint_type': ctype, 'enabled': True,
                'source': 'DEV-02 合成规则（演示假设）', 'confirmation_status': status, 'description': desc})

    def scenario(self):
        from poc.models import Scenario
        scenario = Scenario.objects.filter(title=SCENARIO_TITLE).first()
        if scenario is None:
            scenario = Scenario.objects.create(
                chain='A', title=SCENARIO_TITLE, baseline=False,
                inputs={'demand': 120, 'demand_other': 20, 'stock': 30, 'line_hours': 8,
                        'packs': 30, 'pack_date': '2026-12-09T08:00'})
        return scenario

    def demand(self, version):
        uom = Uom.objects.get(code='BOX')
        sku_a = SKU.objects.get(code='SKU-125-A')
        sku_b = SKU.objects.get(code='SKU-125-B')
        sku_c = SKU.objects.get(code='SKU-450-A')
        n_za = SupplyNode.objects.get(code='N-ZA')
        n_zb = SupplyNode.objects.get(code='N-ZB')
        v1, _ = DemandVersion.objects.get_or_create(data_version=version, code='DV-2026-12-V1', defaults={
            'name': '2026-12 需求版本 V1（已发布，合成）', 'status': '已发布', 'version_no': 'V1',
            'source': SOURCE, 'data_nature': '合成数据', 'notes': 'S&OP 计算唯一采用的已发布需求版本'})
        v2, _ = DemandVersion.objects.get_or_create(data_version=version, code='DV-2026-12-V2', defaults={
            'name': '2026-12 需求版本 V2（草稿，合成）', 'status': '草稿', 'version_no': 'V2',
            'source': SOURCE, 'data_nature': '合成数据', 'notes': '仅用于需求差异对比，不参与正式计算'})
        v1_lines = [
            (sku_a, n_za, date(2026, 12, 10), 600), (sku_a, n_za, date(2026, 12, 11), 300),
            (sku_a, n_za, date(2026, 12, 12), 200), (sku_b, n_za, date(2026, 12, 10), 300),
            (sku_b, n_za, date(2026, 12, 11), 200), (sku_c, n_zb, date(2026, 12, 11), 120),
            (sku_c, n_zb, date(2026, 12, 12), 60),
        ]
        v2_lines = [
            (sku_a, n_za, date(2026, 12, 10), 640), (sku_a, n_za, date(2026, 12, 11), 300),
            (sku_a, n_za, date(2026, 12, 12), 160), (sku_b, n_za, date(2026, 12, 10), 300),
            (sku_b, n_za, date(2026, 12, 11), 240), (sku_c, n_zb, date(2026, 12, 11), 120),
            (sku_c, n_zb, date(2026, 12, 12), 60), (sku_b, n_zb, date(2026, 12, 12), 40),
        ]
        for dv, rows in ((v1, v1_lines), (v2, v2_lines)):
            for sku, node, day, qty in rows:
                DemandLine.objects.get_or_create(demand_version=dv, sku=sku, node=node, demand_date=day, defaults={
                    'quantity': Decimal(qty), 'uom': uom, 'source': SOURCE, 'data_nature': '合成数据'})

    def supply(self, version):
        uom = Uom.objects.get(code='BOX')
        sku_a = SKU.objects.get(code='SKU-125-A')
        sku_b = SKU.objects.get(code='SKU-125-B')
        sku_c = SKU.objects.get(code='SKU-450-A')
        n_za = SupplyNode.objects.get(code='N-ZA')
        n_zb = SupplyNode.objects.get(code='N-ZB')
        rows = [
            (sku_a, n_za, '现货', 120, date(2026, 12, 9)),
            (sku_a, n_za, '确认供给', 80, date(2026, 12, 11)),
            (sku_b, n_za, '现货', 60, date(2026, 12, 9)),
            (sku_b, n_za, '确认供给', 40, date(2026, 12, 10)),
            (sku_c, n_zb, '现货', 50, date(2026, 12, 9)),
        ]
        for sku, node, stype, qty, avail in rows:
            FinishedInventorySupply.objects.get_or_create(
                data_version=version, sku=sku, node=node, supply_type=stype, available_date=avail,
                defaults={'quantity': Decimal(qty), 'uom': uom, 'source': SOURCE, 'data_nature': '合成数据'})

    def capacity(self, version):
        box = Uom.objects.get(code='BOX')
        f1 = Factory.objects.get(code='F01')
        f2 = Factory.objects.get(code='F02')
        l1 = ProductionLine.objects.get(code='L01')
        l2 = ProductionLine.objects.get(code='L02')
        l3 = ProductionLine.objects.get(code='L03')
        sku_a = SKU.objects.get(code='SKU-125-A')
        sku_b = SKU.objects.get(code='SKU-125-B')
        sku_c = SKU.objects.get(code='SKU-450-A')
        quals = [
            (f1, l1, sku_a, True), (f1, l1, sku_b, True), (f1, l1, sku_c, False),
            (f1, l2, sku_b, True), (f1, l2, sku_a, False), (f2, l3, sku_c, True),
        ]
        for factory, line, sku, ok in quals:
            LineSkuQualification.objects.get_or_create(data_version=version, line=line, sku=sku, defaults={
                'factory': factory, 'qualified': ok, 'data_nature': '合成数据', 'source': SOURCE})
        caps = [
            (l1, sku_a, '106.5'), (l1, sku_b, '106.5'), (l2, sku_b, '120'), (l3, sku_c, '80'),
        ]
        for line, sku, rate in caps:
            LineCapacity.objects.get_or_create(
                data_version=version, line=line, sku=sku, effective_from=date(2026, 12, 1), defaults={
                    'rated_boxes_per_hour': Decimal(rate), 'shift_hours': Decimal('8'),
                    'effective_to': date(2027, 1, 31), 'data_nature': '合成数据'})
        batches = [
            (sku_a, None, '50', '0.5'), (sku_b, None, '50', '0.25'), (sku_c, None, '40', '0.25'),
        ]
        for sku, line, qty, cont in batches:
            MinBatchRule.objects.get_or_create(data_version=version, sku=sku, line=line, defaults={
                'min_batch_qty': Decimal(qty), 'continuous_hours': Decimal(cont), 'uom': box,
                'data_nature': '演示假设'})
        co_rows = [
            (l1, sku_a, sku_b, 15, 20), (l1, sku_b, sku_a, 15, 20),
            (l3, None, None, 10, 10),
        ]
        for line, fsku, tsku, clean, co in co_rows:
            ChangeoverRule.objects.get_or_create(data_version=version, line=line, from_sku=fsku, to_sku=tsku, defaults={
                'cleaning_minutes': clean, 'changeover_minutes': co, 'data_nature': '演示假设'})

    def calendars(self, version):
        f1 = Factory.objects.get(code='F01')
        f2 = Factory.objects.get(code='F02')
        lines = {c: ProductionLine.objects.get(code=c) for c in ('L01', 'L02', 'L03')}
        days = [date(2026, 12, 9), date(2026, 12, 10), date(2026, 12, 11), date(2026, 12, 12)]
        for day in days:
            for code in ('L01', 'L02', 'L03'):
                line = lines[code]
                ctype = '维护' if (code == 'L02' and day == date(2026, 12, 12)) else '生产'
                ProductionCalendar.objects.get_or_create(data_version=version, line=line, plan_date=day,
                    shift_code='D1', defaults={
                        'factory': f2 if code == 'L03' else f1, 'sku': None,
                        'start_time': _dt(day, 8), 'end_time': _dt(day, 16), 'calendar_type': ctype,
                        'data_nature': '合成数据'})

    def frozen(self, version):
        box = Uom.objects.get(code='BOX')
        f1 = Factory.objects.get(code='F01')
        f2 = Factory.objects.get(code='F02')
        l1 = ProductionLine.objects.get(code='L01')
        l3 = ProductionLine.objects.get(code='L03')
        sku_a = SKU.objects.get(code='SKU-125-A')
        sku_c = SKU.objects.get(code='SKU-450-A')
        rows = [
            (f1, l1, sku_a, date(2026, 12, 10), 'D1', 60, _dt(date(2026, 12, 10), 9)),
            (f2, l3, sku_c, date(2026, 12, 10), 'D1', 20, _dt(date(2026, 12, 10), 9)),
        ]
        for factory, line, sku, day, shift, qty, release in rows:
            FrozenProductionPlan.objects.get_or_create(
                data_version=version, line=line, sku=sku, plan_date=day, shift_code=shift, defaults={
                    'factory': factory, 'frozen_qty': Decimal(qty), 'release_time': release, 'uom': box,
                    'data_nature': '合成数据'})

    def materials(self, version):
        sku_a = SKU.objects.get(code='SKU-125-A')
        sku_b = SKU.objects.get(code='SKU-125-B')
        sku_c = SKU.objects.get(code='SKU-450-A')
        set_uom = Uom.objects.get(code='SET')
        usages = [
            (sku_a, 'MAT-PACK-125', '125g 杯装包材（合成）', '1'),
            (sku_b, 'MAT-PACK-125B', '125g 草莓包材（合成）', '1'),
            (sku_c, 'MAT-PACK-450', '450g 盒装包材（合成）', '1'),
            (sku_c, 'MAT-LABEL-450', '450g 标签（合成）', '0.5'),
        ]
        for sku, code, name, per in usages:
            KeyMaterialUsage.objects.get_or_create(data_version=version, sku=sku, material_code=code, defaults={
                'material_name': name, 'qty_per_unit': Decimal(per), 'uom': set_uom, 'data_nature': '演示假设'})
        f1 = Factory.objects.get(code='F01')
        f2 = Factory.objects.get(code='F02')
        invs = [
            ('MAT-PACK-125', '125g 杯装包材（合成）', 900, f1, 'PUR-2026-1201-01', 'B-125-01'),
            ('MAT-PACK-125B', '125g 草莓包材（合成）', 500, f1, 'PUR-2026-1201-02', 'B-125B-01'),
            ('MAT-PACK-450', '450g 盒装包材（合成）', 80, f2, 'PUR-2026-1201-03', 'B-450-01'),
            ('MAT-LABEL-450', '450g 标签（合成）', 100, f2, 'PUR-2026-1201-04', 'B-LABEL-01'),
        ]
        for code, name, qty, factory, doc_no, batch_no in invs:
            existing = list(MaterialInventory.objects.filter(data_version=version, material_code=code))
            if existing:
                for inv in existing:
                    inv.factory = factory
                    inv.doc_no = doc_no
                    inv.batch_no = batch_no
                    inv.available_at = inv.available_at or inv.expected_arrival or _dt(date(2026, 12, 1), 8)
                    inv.node = None
                    inv.save()
            else:
                MaterialInventory.objects.create(
                    data_version=version, factory=factory, material_code=code, material_name=name,
                    available_qty=Decimal(qty), uom=set_uom,
                    expected_arrival=_dt(date(2026, 12, 1), 8), available_at=_dt(date(2026, 12, 1), 8),
                    doc_no=doc_no, batch_no=batch_no, data_nature='合成数据')

    def release(self, version):
        sku_a = SKU.objects.get(code='SKU-125-A')
        sku_b = SKU.objects.get(code='SKU-125-B')
        ReleaseParameter.objects.get_or_create(data_version=version, sku=sku_a, param_name='放行检验时长', defaults={
            'param_value': '4', 'unit': '小时', 'effective_from': date(2026, 12, 1),
            'confirmation_status': '演示假设', 'data_nature': '演示假设'})
        ReleaseParameter.objects.get_or_create(data_version=version, sku=sku_b, param_name='冷链放行确认', defaults={
            'param_value': '需质检员确认', 'unit': '', 'effective_from': date(2026, 12, 1),
            'confirmation_status': '待确认', 'data_nature': '待确认'})
