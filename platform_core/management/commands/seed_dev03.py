"""初始化 DEV-03 低温动态保供与调拨合成演示数据与 DEV03-1.0 规则（幂等）。"""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from platform_core.models import (
    Uom, SKU, Zone, SupplyNode, DemandVersion, ZoneDemandTarget, WarehouseBatchInventory,
    SupplyShipment, SourcePriority, TransportRoute, RouteLeg, Vehicle, TransportTrip,
    SkuTransportProfile, ScenarioVehicleOverride, BusinessRule,
)
from platform_core.services.transfer_engine import RULE_VERSION
from platform_core.services.versioning import get_or_create_version

SOURCE = 'DEV-03 低温合成演示数据'


def D(n):
    return date(2026, 12, n)


def dt(day, h, m=0):
    return timezone.make_aware(datetime.combine(day, time(h, m)), timezone.get_current_timezone())


DEMO_INPUTS = {'demand': 120, 'demand_other': 20, 'stock': 30, 'line_hours': 8,
               'packs': 30, 'pack_date': '2026-12-09T08:00'}
CUTOFF = date(2026, 12, 7)


class Command(BaseCommand):
    help = 'Initialize DEV-03 cold-chain synthetic demo cases and DEV03-1.0 rules (idempotent).'

    @transaction.atomic
    def handle(self, *args, **options):
        self.rules()
        self.profiles()
        self.case_b01()
        self.case_b02()
        self.case_b03()
        self.case_b04()
        self.case_b05()
        self.master_b_vehicles()
        self.stdout.write(self.style.SUCCESS('DEV-03 synthetic cold-chain cases and DEV03-1.0 rules ready. Existing data kept.'))

    def master_b_vehicles(self):
        """MASTER-B 合成 Excel 导入所需的车辆主数据（与 B04X 车次车辆编码一致）。"""
        for code, name, kg, m3 in (
            ('V-MB-POOL', 'MASTER-B拼车', 180, 1.4), ('V-MB-BIG', 'MASTER-B第一段大车', 200, 2.0),
            ('V-MB-SMALL', 'MASTER-B小车', 100, 0.6), ('V-MB-SMALL2', 'MASTER-B第二段小车', 75, 0.75),
            ('V-MB-SMALL3', 'MASTER-B新增小车', 100, 0.6), ('V-MB-BAK', 'MASTER-B备选车', 150, 1.5),
            ('V-MB-BAKB', 'MASTER-B备选车B', 150, 1.5),
        ):
            self._vehicle(code, name, kg, m3, '冷藏')

    def rules(self):
        data = [
            ('R-T-001', '单一需求版本与阶段口径', '低温调拨', '需求版本/阶段', '指定单一版本与单一阶段，不累加互斥阶段', '—', 10, '硬约束', '演示假设', '一次计算只读取一个已发布需求版本的一个保供阶段。'),
            ('R-T-002', '既有供给去重口径', '低温调拨', '现货/在途/直发', '已计入现货不重复；唯一供给身份只计一次；直发不双重冲减', '—', 20, '硬约束', '演示假设', '调拨在途/直发按单据号+行+SKU+批次+来源+目标唯一身份计数；is_in_stock=True 不再叠加。'),
            ('R-T-003', '决策截点口径', '低温调拨', '输入可见性', '仅使用决策截点前已知数据', '—', 30, '硬约束', '演示假设', '数据截点晚于场景决策截点的批次/单据/车次不可见并记异常。'),
            ('R-T-004', '批次可用性与排序', '低温调拨', '批次分配', '已放行优先→FEFO；预计放行仅作预计供给', '—', 40, '硬约束', '演示假设', '已放行按实际/预计放行时间可用；未放行批次仅当预计放行≤发车时作为“预计供给”模拟建议并显式标记。'),
            ('R-T-005', '货龄与温区约束', '低温调拨', '批次/温区', '到仓剩余保质期≥SKU要求；温区兼容', '—', 50, '硬约束', '演示假设', '按到达时间计算剩余保质期；车辆/车次/路线分段温区与批次、SKU 温区需兼容。'),
            ('R-T-006', '车辆车次装载容量', '低温调拨', '装载', '同车次共享载重/容积剩余；车辆启用状态校验；同车任务不重叠', '—', 60, '硬约束', '演示假设', '单箱毛重×箱数≤剩余载重；单箱体积×箱数≤剩余容积；车辆停用/车次停用/车辆任务时间重叠淘汰。'),
            ('R-T-007', '发车时窗与放行', '低温调拨', '发运', '批次放行时间≤发车时间；发车在时窗内；收货在时窗内', '—', 70, '硬约束', '演示假设', '未放行且预计放行晚于发车的批次不得提前发运。'),
            ('R-T-008', '多模式与中转衔接', '低温调拨', '运输方案', 'P1等车合发/P2小车直发/P3中心仓中转；中转第一段到达+处理时长≤第二段发车', '—', 80, '硬约束', '演示假设', '多SKU同温区可拼车；同一笔中转只在最终交付计需求满足一次；候选方案使用独立资源快照比较。'),
            ('R-T-009', '成本口径', '低温调拨', '指标', '无可靠费用数据不展示成本或节省比例', '—', 90, '硬约束', '演示假设', '演示数据无费用字段，不计算虚构成本。'),
            ('R-T-010', '温区豁免规则', '低温调拨', '温区', '禁止跨温区混装', '—', 100, '硬约束', '待确认', '待业务确认，当前不作为硬约束使用。'),
        ]
        for code, name, domain, scope, val, unit, pri, ctype, status, desc in data:
            BusinessRule.objects.get_or_create(code=code, rule_version=RULE_VERSION, defaults={
                'name': name, 'domain': domain, 'scope': scope, 'param_value': val, 'unit': unit,
                'priority': pri, 'constraint_type': ctype, 'enabled': True,
                'source': 'DEV-03 合成规则（演示假设）', 'confirmation_status': status, 'description': desc})

    def profiles(self):
        rows = [('SKU-125-A', '2.500', '0.0200', 7), ('SKU-125-B', '2.400', '0.0190', 7), ('SKU-450-A', '4.200', '0.0250', 5)]
        for code, w, v, days in rows:
            sku = SKU.objects.get(code=code)
            SkuTransportProfile.objects.get_or_create(sku=sku, defaults={
                'gross_weight_kg': Decimal(w), 'box_volume_m3': Decimal(v),
                'min_remaining_shelf_life_days': days, 'data_nature': '演示假设'})

    def _route(self, code, name, origin, dest, rtype, legs=None):
        o = SupplyNode.objects.get(code=origin); d = SupplyNode.objects.get(code=dest)
        route, _ = TransportRoute.objects.get_or_create(code=code, defaults={
            'name': name, 'origin': o, 'destination': d, 'route_type': rtype, 'enabled': True, 'data_nature': '演示假设'})
        for leg_no, lo, ld, hours, tz in (legs or []):
            RouteLeg.objects.get_or_create(route=route, leg_no=leg_no, defaults={
                'origin': SupplyNode.objects.get(code=lo), 'destination': SupplyNode.objects.get(code=ld),
                'transit_hours': Decimal(hours), 'temp_zones': tz, 'data_nature': '演示假设'})
        return route

    def _vehicle(self, code, name, kg, m3, tz='冷藏', enabled=True, vtype='冷藏车'):
        v, _ = Vehicle.objects.get_or_create(code=code, defaults={
            'name': name, 'vehicle_type': vtype, 'max_weight_kg': Decimal(kg), 'max_volume_m3': Decimal(m3),
            'temp_zones': tz, 'enabled': enabled, 'status': '可用', 'data_nature': '演示假设'})
        return v

    def _case_version(self, code, ver, suffix):
        title = f'{code}-{ver} {suffix}（合成）'
        from poc.models import Scenario
        scenario, _ = Scenario.objects.get_or_create(title=title, defaults={'chain': 'A', 'baseline': False, 'inputs': DEMO_INPUTS})
        dv = get_or_create_version(scenario)
        dv.simulation_code = code; dv.simulation_version = ver
        dv.demo_rules_enabled = True; dv.decision_cutoff = dt(CUTOFF, 0); dv.revision = 1
        dv.save()
        if ZoneDemandTarget.objects.filter(data_version=dv).exists():
            return dv, None
        dversion = DemandVersion.objects.create(
            data_version=dv, code=f'DV-{code}-{ver}', name=f'{code}-{ver} 需求（已发布，合成）', status='已发布',
            version_no=ver, granularity='日', demand_type='预测', source=SOURCE, data_nature='合成数据')
        return dv, dversion

    def _target(self, dv, dversion, zone, node, sku, qty, due_h, priority=10, stage='常规', day=10):
        return ZoneDemandTarget.objects.create(
            data_version=dv, demand_version=dversion, zone=Zone.objects.get(code=zone),
            target_node=SupplyNode.objects.get(code=node), sku=SKU.objects.get(code=sku),
            demand_date=D(day), due_time=dt(D(day), due_h), demand_qty=Decimal(qty), target_qty=Decimal(qty),
            stage=stage, priority=priority, uom=Uom.objects.get(code='BOX'), data_nature='合成数据')

    def _batch(self, dv, node, sku, batch_no, qty, reserved=0, frozen=0, release_status='已放行',
               expected=None, actual=None, production_day=5, expiry_day=25, tz='冷藏', cutoff=True, qty_dec=True):
        return WarehouseBatchInventory.objects.create(
            data_version=dv, node=SupplyNode.objects.get(code=node), sku=SKU.objects.get(code=sku),
            batch_no=batch_no, production_date=D(production_day), expiry_date=D(expiry_day),
            qty=Decimal(qty), reserved_qty=Decimal(reserved), frozen_qty=Decimal(frozen),
            release_status=release_status, expected_release_time=expected, actual_release_time=actual,
            temp_zone=tz, data_cutoff=dt(CUTOFF, 0) if cutoff else None, data_nature='合成数据')

    def _source(self, dv, zone, source_node, sku_code=None, priority=10, effective=D(1)):
        return SourcePriority.objects.create(
            data_version=dv, zone=Zone.objects.get(code=zone), source_node=SupplyNode.objects.get(code=source_node),
            sku=SKU.objects.get(code=sku_code) if sku_code else None, priority=priority,
            effective_from=effective, enabled=True, data_nature='演示假设')

    def _trip(self, dv, trip_code, route_code, vehicle_code, depart, arrive, recv, kg=300, m3=3.0,
              occupied_kg=0, occupied_m3=0, temp='冷藏', leg1_arrival=None, leg2_depart=None,
              transit_hours=0, enabled=True, status='正常', cutoff=True):
        route = TransportRoute.objects.get(code=route_code); veh = Vehicle.objects.get(code=vehicle_code)
        return TransportTrip.objects.create(
            data_version=dv, route=route, vehicle=veh, trip_code=trip_code, depart_time=depart,
            arrival_time=arrive, capacity_kg=Decimal(kg), capacity_m3=Decimal(m3),
            occupied_kg=Decimal(occupied_kg), occupied_m3=Decimal(occupied_m3),
            depart_window_start=depart - timedelta(minutes=60),
            depart_window_end=depart + timedelta(minutes=60),
            receive_window_start=recv[0], receive_window_end=recv[1], temp_zones=temp,
            leg1_arrival_time=leg1_arrival, leg2_depart_time=leg2_depart,
            transit_hours=Decimal(transit_hours), enabled=enabled, status=status,
            data_cutoff=dt(CUTOFF, 0) if cutoff else None, data_nature='合成数据')

    def _override(self, dv, vehicle_code, enabled=True, max_kg=None, max_m3=None, note=''):
        ScenarioVehicleOverride.objects.update_or_create(
            data_version=dv, vehicle=Vehicle.objects.get(code=vehicle_code),
            defaults={'enabled': enabled, 'max_weight_kg': Decimal(max_kg) if max_kg is not None else None,
                      'max_volume_m3': Decimal(max_m3) if max_m3 is not None else None, 'note': note})

    def _global_routes_vehicles(self):
        self._route('R-B01-MAIN', 'B01 主中心仓→战区A', 'N-WH02', 'N-ZA', '直送')
        self._route('R-B01-MAINB', 'B01 主中心仓→战区B', 'N-WH02', 'N-ZB', '直送')
        self._route('R-B01-BAK', 'B01 备选仓→战区A', 'N-WH01', 'N-ZA', '直送')
        self._route('R-B01-BAKB', 'B01 备选仓→战区B', 'N-WH01', 'N-ZB', '直送')
        self._route('R-B02-MAIN', 'B02 主货源→战区A', 'N-WH02', 'N-ZA', '直送')
        self._route('R-B02-BAK', 'B02 备选货源→战区A', 'N-WH01', 'N-ZA', '直送')
        self._route('R-B03-POOL', 'B03 P1等车合发', 'N-WH02', 'N-ZA', '等车合发')
        self._route('R-B03-SMALL', 'B03 P2小车直发', 'N-WH02', 'N-ZA', '直送')
        self._route('R-B03-TRANSIT', 'B03 P3中心仓中转', 'N-WH02', 'N-ZA', '中转', legs=[
            (1, 'N-WH02', 'N-WH03', '1.5', '冷藏'), (2, 'N-WH03', 'N-ZA', '1.0', '冷藏')])
        self._route('R-B03-AMBIENT', 'B03 常温车淘汰案例', 'N-WH02', 'N-ZA', '直送')
        self._route('R-B04-MAIN', 'B04 原主车', 'N-WH02', 'N-ZA', '直送')
        self._route('R-B04-BACKUP', 'B04 备选车辆', 'N-WH02', 'N-ZA', '直送')
        self._route('R-B04-RECOVER', 'B04 恢复车辆', 'N-WH02', 'N-ZA', '直送')
        for code, name, kg, m3, tz in [
            ('V-B01-MAIN-A', 'B01主车A', 300, 3, '冷藏'), ('V-B01-MAIN-B', 'B01主车B', 300, 3, '冷藏'),
            ('V-B01-BAK-A', 'B01备选车A', 300, 3, '冷藏'), ('V-B01-BAK-B', 'B01备选车B', 300, 3, '冷藏'),
            ('V-B02-MAIN', 'B02主车', 300, 3, '冷藏'), ('V-B02-BAK', 'B02备选车', 150, 1.5, '冷藏'),
            ('V-B03-POOL', 'B03拼车', 180, 1.4, '冷藏'), ('V-B03-SMALL', 'B03小车1', 100, 0.6, '冷藏'),
            ('V-B03-SMALL2', 'B03小车2', 100, 0.6, '冷藏'), ('V-B03-TRANSIT', 'B03中转车', 200, 1.5, '冷藏'),
            ('V-B03-TRANSIT2', 'B03中转坏衔接车', 200, 1.5, '冷藏'),
            ('V-B03-AMBIENT', 'B03常温车', 500, 5, '常温'),
            ('V-B04-MAIN', 'B04主车', 300, 3, '冷藏'), ('V-B04-BACKUP', 'B04备选车', 150, 1.5, '冷藏'),
            ('V-B04-RECOVER', 'B04恢复车', 75, 0.75, '冷藏'),
        ]:
            self._vehicle(code, name, kg, m3, tz)

    def case_b01(self):
        self._global_routes_vehicles()
        for ver, main_qty, main_res, backup_qty in [('V0', 150, 20, 0), ('V1', 120, 30, 20), ('V2', 150, 20, 30)]:
            dv, dver = self._case_version('CASE-B01', ver, '两战区竞争主备货源')
            if dver is None:
                continue
            self._target(dv, dver, 'Z-A', 'N-ZA', 'SKU-125-A', 140, 18, priority=10)
            self._target(dv, dver, 'Z-B', 'N-ZB', 'SKU-125-A', 120, 18, priority=20)
            self._batch(dv, 'N-WH02', 'SKU-125-A', f'B01-MAIN-{ver}', main_qty, reserved=main_res, actual=dt(D(8), 8))
            if backup_qty:
                self._batch(dv, 'N-WH01', 'SKU-125-A', f'B01-BAK-{ver}', backup_qty, actual=dt(D(8), 8), expiry_day=26)
            self._batch(dv, 'N-ZA', 'SKU-125-A', 'B01-LOCAL-A', 40, actual=dt(D(8), 8), expiry_day=24)
            self._batch(dv, 'N-ZB', 'SKU-125-A', 'B01-LOCAL-B', 60, actual=dt(D(8), 8), expiry_day=24)
            self._source(dv, 'Z-A', 'N-WH02', priority=10); self._source(dv, 'Z-A', 'N-WH01', priority=20)
            self._source(dv, 'Z-B', 'N-WH02', priority=10); self._source(dv, 'Z-B', 'N-WH01', priority=20)
            for code, route, veh, dest_time in [('TR-B01-MAIN-A', 'R-B01-MAIN', 'V-B01-MAIN-A', (14, 0)), ('TR-B01-MAIN-B', 'R-B01-MAINB', 'V-B01-MAIN-B', (14, 30))]:
                self._trip(dv, code, route, veh, dt(D(10), 9), dt(D(10), *dest_time), (dt(D(10), 12), dt(D(10), 16)))
            for code, route, veh, dest_time in [('TR-B01-BAK-A', 'R-B01-BAK', 'V-B01-BAK-A', (14, 0)), ('TR-B01-BAK-B', 'R-B01-BAKB', 'V-B01-BAK-B', (14, 30))]:
                self._trip(dv, code, route, veh, dt(D(10), 9, 30), dt(D(10), *dest_time), (dt(D(10), 12), dt(D(10), 16)))

    def case_b02(self):
        for ver, exp in [('V0', dt(D(8), 8)), ('V1', dt(D(9), 12)), ('V2', dt(D(8), 8))]:
            dv, dver = self._case_version('CASE-B02', ver, '主货源批次延迟放行')
            if dver is None:
                continue
            self._target(dv, dver, 'Z-A', 'N-ZA', 'SKU-125-A', 100, 18, priority=10, day=8)
            self._batch(dv, 'N-WH02', 'SKU-125-A', f'B02-MAIN-{ver}', 70, release_status='待放行', expected=exp)
            self._batch(dv, 'N-WH01', 'SKU-125-A', 'B02-BAK', 30, release_status='已放行', actual=dt(D(7), 8), expiry_day=26)
            self._source(dv, 'Z-A', 'N-WH02', priority=10); self._source(dv, 'Z-A', 'N-WH01', priority=20)
            self._trip(dv, 'TR-B02-MAIN', 'R-B02-MAIN', 'V-B02-MAIN', dt(D(8), 10), dt(D(8), 15), (dt(D(8), 12), dt(D(8), 18)))
            self._trip(dv, 'TR-B02-BAK', 'R-B02-BAK', 'V-B02-BAK', dt(D(8), 9), dt(D(8), 14), (dt(D(8), 12), dt(D(8), 18)), kg=150, m3=1.5)
        # T04：保持主批次放行延期，通过合法新备选批次+新车次恢复部分保供
        dv, dver = self._case_version('CASE-B02', 'V2R', '主批次延期下新车次恢复')
        if dver is not None:
            self._target(dv, dver, 'Z-A', 'N-ZA', 'SKU-125-A', 100, 18, priority=10, day=8)
            self._batch(dv, 'N-WH02', 'SKU-125-A', 'B02-MAIN-V2R', 70, release_status='待放行', expected=dt(D(9), 12))
            self._batch(dv, 'N-WH01', 'SKU-125-A', 'B02-BAK', 30, release_status='已放行', actual=dt(D(7), 8), expiry_day=26)
            self._batch(dv, 'N-WH01', 'SKU-125-A', 'B02-BAK-REC', 70, release_status='已放行', actual=dt(D(7), 8), expiry_day=26)
            self._source(dv, 'Z-A', 'N-WH02', priority=10); self._source(dv, 'Z-A', 'N-WH01', priority=20)
            self._trip(dv, 'TR-B02-MAIN', 'R-B02-MAIN', 'V-B02-MAIN', dt(D(8), 10), dt(D(8), 15), (dt(D(8), 12), dt(D(8), 18)))
            self._trip(dv, 'TR-B02-BAK', 'R-B02-BAK', 'V-B02-BAK', dt(D(8), 9), dt(D(8), 14), (dt(D(8), 12), dt(D(8), 18)), kg=150, m3=1.5)
            self._vehicle('V-B02-REC', 'B02恢复车', 300, 3, '冷藏')
            self._trip(dv, 'TR-B02-REC', 'R-B02-BAK', 'V-B02-REC', dt(D(8), 11), dt(D(8), 16), (dt(D(8), 13), dt(D(8), 18)), kg=300, m3=3)

    def case_b03(self):
        for ver in ('V0', 'V1', 'V2'):
            dv, dver = self._case_version('CASE-B03', ver, '多SKU配载与多模式方案对比')
            if dver is None:
                continue
            self._target(dv, dver, 'Z-A', 'N-ZA', 'SKU-125-A', 60, 18, priority=10)
            self._target(dv, dver, 'Z-A', 'N-ZA', 'SKU-125-B', 50, 18, priority=20)
            self._batch(dv, 'N-WH02', 'SKU-125-A', 'B03-A', 100, actual=dt(D(9), 8))
            self._batch(dv, 'N-WH02', 'SKU-125-B', 'B03-B', 100, actual=dt(D(9), 8))
            self._source(dv, 'Z-A', 'N-WH02', priority=10)
            self._trip(dv, 'TR-B03-POOL', 'R-B03-POOL', 'V-B03-POOL', dt(D(10), 8), dt(D(10), 12), (dt(D(10), 10), dt(D(10), 18)), kg=180, m3=1.4)
            self._trip(dv, 'TR-B03-SMALL', 'R-B03-SMALL', 'V-B03-SMALL', dt(D(10), 9), dt(D(10), 13), (dt(D(10), 11), dt(D(10), 18)), kg=100, m3=0.6)
            self._trip(dv, 'TR-B03-TRANSIT-OK', 'R-B03-TRANSIT', 'V-B03-TRANSIT', dt(D(10), 9, 30), dt(D(10), 13),
                       (dt(D(10), 11), dt(D(10), 18)), kg=200, m3=1.5, leg1_arrival=dt(D(10), 11), leg2_depart=dt(D(10), 12), transit_hours=1)
            self._trip(dv, 'TR-B03-TRANSIT-BAD', 'R-B03-TRANSIT', 'V-B03-TRANSIT2', dt(D(10), 9, 30), dt(D(10), 13),
                       (dt(D(10), 11), dt(D(10), 18)), kg=200, m3=1.5, leg1_arrival=dt(D(10), 11), leg2_depart=dt(D(10), 12), transit_hours=2)
            self._trip(dv, 'TR-B03-AMBIENT', 'R-B03-AMBIENT', 'V-B03-AMBIENT', dt(D(10), 9, 30), dt(D(10), 13),
                       (dt(D(10), 11), dt(D(10), 18)), kg=500, m3=5, temp='常温')
            if ver in ('V1', 'V2'):
                self._override(dv, 'V-B03-POOL', enabled=False, note='场景车辆停用')
            if ver == 'V2':
                self._trip(dv, 'TR-B03-SMALL2', 'R-B03-SMALL', 'V-B03-SMALL2', dt(D(10), 8, 30), dt(D(10), 12, 30),
                           (dt(D(10), 10), dt(D(10), 18)), kg=100, m3=0.6)

    def case_b04(self):
        for ver in ('V0', 'V1', 'V2'):
            dv, dver = self._case_version('CASE-B04', ver, '车辆停用与收货时窗动态改派')
            if dver is None:
                continue
            self._target(dv, dver, 'Z-A', 'N-ZA', 'SKU-125-A', 100, 16, priority=10)
            self._batch(dv, 'N-WH02', 'SKU-125-A', 'B04-MAIN', 100, actual=dt(D(9), 8))
            self._source(dv, 'Z-A', 'N-WH02', priority=10)
            self._trip(dv, 'TR-B04-MAIN', 'R-B04-MAIN', 'V-B04-MAIN', dt(D(10), 8), dt(D(10), 12), (dt(D(10), 10), dt(D(10), 14)))
            self._trip(dv, 'TR-B04-BACKUP', 'R-B04-BACKUP', 'V-B04-BACKUP', dt(D(10), 12), dt(D(10), 18), (dt(D(10), 16), dt(D(10), 20)), kg=150, m3=1.5)
            if ver in ('V1', 'V2'):
                self._override(dv, 'V-B04-MAIN', enabled=False, note='场景车辆停用')
            if ver == 'V2':
                self._trip(dv, 'TR-B04-RECOVER', 'R-B04-RECOVER', 'V-B04-RECOVER', dt(D(10), 9), dt(D(10), 15), (dt(D(10), 13), dt(D(10), 17)), kg=75, m3=0.75)


    def case_b05(self):
        """T01 大车转小车两段独立车次中转案例。"""
        self._route('R-B05-TRANSIT', 'B05 大车转小车两段中转', 'N-WH02', 'N-ZA', '中转', legs=[
            (1, 'N-WH02', 'N-WH03', '2.5', '冷藏'), (2, 'N-WH03', 'N-ZA', '1.5', '冷藏')])
        self._vehicle('V-B05-BIG', 'B05第一段大车', 300, 3, '冷藏')
        self._vehicle('V-B05-BIG2', 'B05第一段大车2', 300, 3, '冷藏')
        self._vehicle('V-B05-SMALL', 'B05第二段小车', 75, 0.75, '冷藏')
        self._vehicle('V-B05-SMALL2', 'B05第二段小车2', 75, 0.75, '冷藏')
        for ver in ('V0', 'V1', 'V2'):
            dv, dver = self._case_version('CASE-B05', ver, '大车转小车两段独立车次中转')
            if dver is None:
                continue
            self._target(dv, dver, 'Z-A', 'N-ZA', 'SKU-125-A', 60, 18, priority=10)
            self._batch(dv, 'N-WH02', 'SKU-125-A', 'B05-MAIN', 100, actual=dt(D(9), 8))
            self._source(dv, 'Z-A', 'N-WH02', priority=10)
            # 配对1：第一段大车300kg/3m3，第二段小车75kg/0.75m3（容量=30箱，成为瓶颈）
            TransportTrip.objects.create(
                data_version=dv, route=TransportRoute.objects.get(code='R-B05-TRANSIT'),
                vehicle=Vehicle.objects.get(code='V-B05-BIG'), trip_code='TR-B05-L1',
                depart_time=dt(D(10), 8), arrival_time=dt(D(10), 10, 30),
                capacity_kg=Decimal('300'), capacity_m3=Decimal('3'), occupied_kg=Decimal('0'), occupied_m3=Decimal('0'),
                depart_window_start=dt(D(10), 7), depart_window_end=dt(D(10), 9),
                receive_window_start=dt(D(10), 10, 30), receive_window_end=dt(D(10), 18),
                transit_hours=Decimal('1.0'), temp_zones='冷藏', transit_group='TG-B05-1', leg_no=1,
                enabled=True, status='正常', data_cutoff=dt(CUTOFF, 0), data_nature='合成数据')
            TransportTrip.objects.create(
                data_version=dv, route=TransportRoute.objects.get(code='R-B05-TRANSIT'),
                vehicle=Vehicle.objects.get(code='V-B05-SMALL'), trip_code='TR-B05-L2',
                depart_time=dt(D(10), 11, 30), arrival_time=dt(D(10), 13),
                capacity_kg=Decimal('75'), capacity_m3=Decimal('0.75'), occupied_kg=Decimal('0'), occupied_m3=Decimal('0'),
                depart_window_start=dt(D(10), 11), depart_window_end=dt(D(10), 12),
                receive_window_start=dt(D(10), 12), receive_window_end=dt(D(10), 18),
                transit_hours=Decimal('0'), temp_zones='冷藏', transit_group='TG-B05-1', leg_no=2,
                enabled=True, status='正常', data_cutoff=dt(CUTOFF, 0), data_nature='合成数据')
            if ver == 'V1':
                self._override(dv, 'V-B05-BIG', enabled=False, note='第一段大车故障停用')
            if ver == 'V2':
                self._override(dv, 'V-B05-BIG', enabled=True, note='第一段大车恢复+新增第二小车班次')
                TransportTrip.objects.create(
                    data_version=dv, route=TransportRoute.objects.get(code='R-B05-TRANSIT'),
                    vehicle=Vehicle.objects.get(code='V-B05-BIG2'), trip_code='TR-B05-L1B',
                    depart_time=dt(D(10), 8, 30), arrival_time=dt(D(10), 11),
                    capacity_kg=Decimal('300'), capacity_m3=Decimal('3'), occupied_kg=Decimal('0'), occupied_m3=Decimal('0'),
                    depart_window_start=dt(D(10), 8), depart_window_end=dt(D(10), 9),
                    receive_window_start=dt(D(10), 11), receive_window_end=dt(D(10), 18),
                    transit_hours=Decimal('0.5'), temp_zones='冷藏', transit_group='TG-B05-2', leg_no=1,
                    enabled=True, status='正常', data_cutoff=dt(CUTOFF, 0), data_nature='合成数据')
                TransportTrip.objects.create(
                    data_version=dv, route=TransportRoute.objects.get(code='R-B05-TRANSIT'),
                    vehicle=Vehicle.objects.get(code='V-B05-SMALL2'), trip_code='TR-B05-L2B',
                    depart_time=dt(D(10), 12), arrival_time=dt(D(10), 13, 30),
                    capacity_kg=Decimal('75'), capacity_m3=Decimal('0.75'), occupied_kg=Decimal('0'), occupied_m3=Decimal('0'),
                    depart_window_start=dt(D(10), 11, 30), depart_window_end=dt(D(10), 12, 30),
                    receive_window_start=dt(D(10), 13), receive_window_end=dt(D(10), 18),
                    transit_hours=Decimal('0'), temp_zones='冷藏', transit_group='TG-B05-2', leg_no=2,
                    enabled=True, status='正常', data_cutoff=dt(CUTOFF, 0), data_nature='合成数据')
