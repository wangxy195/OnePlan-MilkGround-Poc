"""初始化 DEV-01 合成主数据、演示业务规则与历史参考版本。

全部数据明确标记为合成数据/演示假设，不代表客户真实数据或正式规则。
命令幂等：重复执行不会覆盖已有编辑，也不会删除已有业务数据。
"""
from datetime import date
from decimal import Decimal
from django.core.management.base import BaseCommand
from django.db import transaction

from platform_core.models import (
    Uom, ProductFamily, SKU, SemiFinished, Factory, ProductionLine, Warehouse, Zone,
    SupplyNode, SupplyRelation, SkuSemiRelation, BusinessRule, TempZoneCompatibility,
    DemandVersion, DemandLine,
)
from platform_core.services.versioning import ensure_reference_version

SOURCE = 'DEV-01 合成样例'


class Command(BaseCommand):
    help = 'Initialize DEV-01 synthetic master data, demo rules and reference version (idempotent).'

    @transaction.atomic
    def handle(self, *args, **options):
        self.uoms()
        self.master()
        self.rules()
        self.temp_zones()
        self.reference()
        self.stdout.write(self.style.SUCCESS('DEV-01 synthetic master data ready. Existing data kept.'))

    def uoms(self):
        data = [
            ('BOX', '箱', '数量', True, None, Decimal('1')),
            ('SET', '套', '数量', True, None, Decimal('1')),
            ('KG', '千克', '重量', True, None, Decimal('1')),
            ('TON', '吨', '重量', False, 'KG', Decimal('1000')),
            ('M3', '立方米', '体积', True, None, Decimal('1')),
            ('HOUR', '小时', '时间', True, None, Decimal('1')),
        ]
        for code, name, dim, base, base_code, factor in data:
            u, _ = Uom.objects.get_or_create(code=code, defaults={
                'name': name, 'dimension': dim, 'is_base': base,
                'base_uom': Uom.objects.filter(code=base_code).first() if base_code else None,
                'factor': factor, 'note': '合成主数据'})
            if _:
                self.stdout.write(f'+ UOM {code}')

    def master(self):
        fam125, _ = ProductFamily.objects.get_or_create(code='FAM-125', defaults={'name': '125g 系列', 'description': '合成产品族'})
        fam450, _ = ProductFamily.objects.get_or_create(code='FAM-450', defaults={'name': '450g 系列', 'description': '合成产品族'})
        box = Uom.objects.get(code='BOX')
        skus = [
            ('SKU-125-A', '125g 原味酸奶（合成）', fam125, '125g×16', Decimal('2000'), 21, '冷藏'),
            ('SKU-125-B', '125g 草莓酸奶（合成）', fam125, '125g×16', Decimal('2000'), 21, '冷藏'),
            ('SKU-450-A', '450g 家庭装原味（合成）', fam450, '450g×8', Decimal('3600'), 21, '冷藏'),
        ]
        for code, name, fam, spec, weight, shelf, tz in skus:
            SKU.objects.get_or_create(code=code, defaults={
                'name': name, 'product_family': fam, 'spec': spec, 'net_weight_g': weight, 'base_uom': box,
                'shelf_life_days': shelf, 'temp_zone': tz, 'data_nature': '合成数据', 'source': SOURCE})
        semi, _ = SemiFinished.objects.get_or_create(code='SF-001', defaults={
            'name': '发酵乳基料（合成）', 'spec': '散装', 'uom': Uom.objects.get(code='KG'),
            'shelf_life_days': 3, 'data_nature': '合成数据', 'source': SOURCE})
        SkuSemiRelation.objects.get_or_create(sku=SKU.objects.get(code='SKU-125-A'), semi_finished=semi, defaults={
            'qty_per_unit': Decimal('2.0'), 'uom': Uom.objects.get(code='KG'), 'data_nature': '演示假设'})

        f1, _ = Factory.objects.get_or_create(code='F01', defaults={'name': '合成工厂一', 'region': '华东', 'data_nature': '合成数据'})
        f2, _ = Factory.objects.get_or_create(code='F02', defaults={'name': '合成工厂二', 'region': '华北', 'data_nature': '合成数据'})
        ProductionLine.objects.get_or_create(code='L01', defaults={
            'factory': f1, 'name': '灌装一线（合成）', 'line_type': '灌装', 'rated_boxes_per_hour': Decimal('106.5'),
            'shift_hours': Decimal('8'), 'temp_zone': '冷藏', 'data_nature': '合成数据'})
        ProductionLine.objects.get_or_create(code='L02', defaults={
            'factory': f1, 'name': '灌装二线（合成）', 'line_type': '灌装', 'rated_boxes_per_hour': Decimal('120'),
            'shift_hours': Decimal('8'), 'temp_zone': '冷藏', 'data_nature': '合成数据'})
        ProductionLine.objects.get_or_create(code='L03', defaults={
            'factory': f2, 'name': '分装一线（合成）', 'line_type': '分装', 'rated_boxes_per_hour': Decimal('80'),
            'shift_hours': Decimal('8'), 'temp_zone': '冷藏', 'data_nature': '合成数据'})

        wh1, _ = Warehouse.objects.get_or_create(code='WH01', defaults={
            'name': '合成工厂仓', 'factory': f1, 'node_type': '工厂仓', 'temp_zones': '冷藏', 'data_nature': '合成数据'})
        wh2, _ = Warehouse.objects.get_or_create(code='WH02', defaults={
            'name': '合成中心仓', 'node_type': '中心仓', 'temp_zones': '冷藏', 'data_nature': '合成数据'})
        wh3, _ = Warehouse.objects.get_or_create(code='WH03', defaults={
            'name': '华东区域仓（合成）', 'node_type': '区域仓', 'temp_zones': '冷藏', 'data_nature': '合成数据'})
        z_a, _ = Zone.objects.get_or_create(code='Z-A', defaults={'name': '战区A（合成）', 'region': '华东', 'data_nature': '合成数据'})
        z_b, _ = Zone.objects.get_or_create(code='Z-B', defaults={'name': '战区B（合成）', 'region': '华南', 'data_nature': '合成数据'})
        nodes = [
            ('N-F01', '合成工厂一节点', '工厂', f1, None, None),
            ('N-WH01', '合成工厂仓节点', '仓库', None, wh1, None),
            ('N-WH02', '合成中心仓节点', '中心仓', None, wh2, None),
            ('N-WH03', '华东区域仓节点', '仓库', None, wh3, None),
            ('N-ZA', '战区A节点', '战区', None, None, z_a),
            ('N-ZB', '战区B节点', '战区', None, None, z_b),
        ]
        for code, name, ntype, fac, wh, zn in nodes:
            SupplyNode.objects.get_or_create(code=code, defaults={
                'name': name, 'node_type': ntype, 'factory': fac, 'warehouse': wh, 'zone': zn, 'data_nature': '合成数据'})
        relations = [
            ('N-F01', 'N-WH01', '调拨', 10, Decimal('1')),
            ('N-WH01', 'N-WH02', '调拨', 20, Decimal('2')),
            ('N-WH02', 'N-WH03', '调拨', 30, Decimal('3')),
            ('N-WH03', 'N-ZA', '调拨', 40, Decimal('2')),
            ('N-WH02', 'N-ZB', '调拨', 50, Decimal('4')),
        ]
        for src, dst, stype, priority, lead in relations:
            SupplyRelation.objects.get_or_create(
                source=SupplyNode.objects.get(code=src), target=SupplyNode.objects.get(code=dst), supply_type=stype,
                defaults={'priority': priority, 'lead_time_hours': lead, 'data_nature': '演示假设'})

    def rules(self):
        data = [
            ('R-A-001', '增量产能折算', '计划工作台', 'A-125 增量产线 Z07', '106.5', '箱/小时', 10, '硬约束', '演示假设',
             '按 10kg/箱与 1065kg/小时折算，向下取整（v0.1 演示口径）。'),
            ('R-A-002', '冻结生产数量', '计划工作台', 'A-125 冻结产出', '60', '箱', 20, '硬约束', '演示假设',
             '冻结 60 箱独立预留包材，不占用可用现货。'),
            ('R-A-003', '包材可用时间截点', '计划工作台', 'A-125 增量开工截点', '开工时点', '—', 30, '硬约束', '演示假设',
             '包材可用时间晚于开工截点则不可用于本次增量。'),
            ('R-A-004', '第二SKU现货覆盖上限', '计划工作台', 'A-450 仅现货覆盖', '25', '箱', 40, '硬约束', '演示假设',
             'A-450 仅展示现货覆盖上限 25 箱，不做增量生产。'),
            ('R-B-001', '到仓剩余保质期下限', '低温调拨', '候选路线到达后货龄', '7', '天', 10, '硬约束', '演示假设',
             '到仓时剩余保质期不足 7 天的路径被过滤。'),
            ('R-B-002', '每箱重量与体积折算', '低温调拨', '车次装载能力', '3kg/箱；0.01612m3/箱', '—', 20, '硬约束', '演示假设',
             '候选车次可装载箱数取载重与容积折算的较小值。'),
            ('R-B-003', '战区B独立现货覆盖', '低温调拨', '战区B', '20', '箱', 30, '硬约束', '演示假设',
             '战区B仅展示独立现货覆盖，不共享战区A候选车次。'),
            ('R-B-004', '中转处理时长', '低温调拨', 'P-C 中心仓中转', '2', '小时', 25, '硬约束', '演示假设',
             '中转处理 2 小时后若晚于可用发车时点则判定衔接不足。'),
            ('R-P-001', '空白数据不得视为0', '公共', '全部导入模板', '强制', '—', 1, '硬约束', '演示假设',
             '空单元格在预校验阶段按缺失处理，不自动填充为 0。'),
            ('R-P-002', '正式客户模板字段映射', '公共', '13 张数据收集模板', '待提供获批脱敏模板', '—', 2, '硬约束', '待确认',
             '当前模板为合成测试结构，正式字段映射与客户口径待业务方确认。'),
        ]
        for code, name, domain, scope, value, unit, priority, ctype, status, desc in data:
            BusinessRule.objects.get_or_create(code=code, rule_version='DEMO-0.1', defaults={
                'name': name, 'domain': domain, 'scope': scope, 'param_value': value, 'unit': unit,
                'priority': priority, 'constraint_type': ctype, 'enabled': True, 'source': 'DEV-01 演示规则',
                'confirmation_status': status, 'description': desc})

    def temp_zones(self):
        zones = ['常温', '冷藏', '冷冻']
        for a in zones:
            for b in zones:
                TempZoneCompatibility.objects.get_or_create(from_zone=a, to_zone=b, defaults={
                    'compatible': a == b, 'data_nature': '演示假设'})

    def reference(self):
        ref = ensure_reference_version()
        ver, _ = DemandVersion.objects.get_or_create(data_version=ref, code='REF-DV1', defaults={
            'name': '历史参考需求版本（合成，不参与场景计算）', 'status': '已归档', 'version_no': 'REF',
            'source': '合成参考数据', 'data_nature': '合成数据', 'notes': '不得自动参与场景计算'})
        sku = SKU.objects.filter(code='SKU-125-A').first()
        node = SupplyNode.objects.filter(code='N-ZA').first()
        if sku and node:
            DemandLine.objects.get_or_create(demand_version=ver, sku=sku, node=node, demand_date=date(2026, 12, 10), defaults={
                'quantity': Decimal('100'), 'uom': Uom.objects.get(code='BOX'), 'source': '合成参考数据', 'data_nature': '合成数据'})
