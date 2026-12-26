"""独立演示库的一次性合成输入。重复执行只核验，不重置方案。"""
import os
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from random import Random

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from poc.models import Scenario
from platform_core import models as m
from platform_core.services import plan_engine as plan, transfer_engine as cold
from . import seed_dev01, seed_dev02, seed_dev03

LABEL = '合成演示数据'
PREFIX = 'DEMO-RICH-'
START = date(2026, 12, 7)
GROUPS = {
    'A': ('月初基准', '插单与包材延期', '供需确认与跨厂补产'),
    'B': ('拼车基准', '主车停用', '备车提前'),
    'B-Q': ('待放行基准', '放行错过末班', '放行赶上备车'),
    'B-T': ('中心仓接驳', '错过接驳', '增开接驳车'),
}


def day(i):
    return START + timedelta(days=i)


def at(i, h):
    return timezone.make_aware(datetime.combine(day(i), time(h)))


def add(model, **fields):
    obj = model(**fields)
    obj.full_clean(validate_unique=False, validate_constraints=False)
    obj.save(force_insert=True)
    return obj


class Pack:
    def master(self):
        base = seed_dev01.Command()
        base.uoms()
        base.temp_zones()
        seed_dev02.Command().rules()
        seed_dev03.Command().rules()
        self.box = m.Uom.objects.get(code='BOX')
        kg = m.Uom.objects.get(code='KG')
        families = [add(m.ProductFamily, code=f'{PREFIX}P{i}', name=name, description=LABEL)
                    for i, name in enumerate(('云麦谷饮', '晴丘果饮', '雾谷冷乳'))]
        self.skus = []
        for i in range(12):
            family = families[i // 4]
            sku = add(m.SKU, code=f'{PREFIX}S{i+1:02}', name=family.name + ('原味', '桃', '梨', '莓')[i % 4],
                      product_family=family, spec='125g×16', net_weight_g=2000, base_uom=self.box,
                      shelf_life_days=30 if i >= 8 else 90, temp_zone='冷藏' if i >= 8 else '常温', source=LABEL)
            self.skus.append(sku)
            add(m.SkuTransportProfile, sku=sku, gross_weight_kg='2.2', box_volume_m3='0.012',
                min_remaining_shelf_life_days=7)
        self.lines, self.nodes, self.sources = [], [], []
        for i, name in enumerate(('星湾', '星岭', '星桥')):
            factory = add(m.Factory, code=f'{PREFIX}F{i}', name=name+'工厂')
            for j in range(2):
                line = add(m.ProductionLine, code=f'{PREFIX}L{i}{j}', factory=factory,
                               name=name+('一线', '二线')[j], rated_boxes_per_hour=100,
                               line_type='其他' if i == 0 and j == 1 else '分装', temp_zone='常温')
                self.lines.append(line)
            zone = add(m.Zone, code=f'{PREFIX}Z{i}', name=name+'战区')
            self.nodes.append(add(m.SupplyNode, code=f'{PREFIX}N{i}', name=name+'收货点', zone=zone, node_type='战区'))
            if i != 2:
                wh = add(m.Warehouse, code=f'{PREFIX}W{i}', name=name+'冷库', factory=factory, node_type='工厂仓')
                self.sources.append(add(m.SupplyNode, code=f'{PREFIX}O{i}', name=wh.name, warehouse=wh, node_type='仓库'))
        hub = add(m.Warehouse, code=PREFIX+'HUB', name='星港中心仓', node_type='中心仓')
        self.sources.append(add(m.SupplyNode, code=PREFIX+'C', name=hub.name, warehouse=hub, node_type='中心仓'))
        semi = add(m.SemiFinished, code=PREFIX+'SF', name='云麦共用基料', uom=kg,
                   min_batch_qty=100, max_batch_qty=1200, continuous_hours='0.25', yield_rate='0.95',
                   shelf_life_days=3, production_rate=400, production_line=self.lines[1], source=LABEL)
        for sku in self.skus[:2]:
            add(m.SkuSemiRelation, sku=sku, semi_finished=semi, qty_per_unit=2, uom=kg,
                split_ratio='0.5', ratio_adjustable=True, min_ratio='0.3', max_ratio='0.7', batch_planning_enabled=True)
        self.routes = {}
        for i, src in enumerate(self.sources):
            for j, dst in enumerate(self.nodes):
                add(m.SupplyRelation, source=src, target=dst, supply_type='调拨', priority=i+1, lead_time_hours=4)
                route = add(m.TransportRoute, code=f'{PREFIX}R{i}{j}', name=src.name+'至'+dst.name,
                            origin=src, destination=dst, route_type='等车合发' if i == 0 else '直送')
                add(m.RouteLeg, route=route, leg_no=1, origin=src, destination=dst, transit_hours=4)
                self.routes[i, j] = route
        self.vehicles = [add(m.Vehicle, code=f'{PREFIX}T{i:02}', name=f'星港冷车{i:02}',
                             max_weight_kg=800, max_volume_m3=5) for i in range(12)]

    def version(self, group, step, title):
        case = PREFIX + group
        code = f'{case}-V{step}'
        scenario = add(Scenario, chain=group[0], title=f'{code} {title}（{LABEL}）',
                       baseline=False, inputs={'source': LABEL})
        dv = add(m.DataVersion, code=code, name=scenario.title, scenario=scenario, demo_rules_enabled=True,
                 cycle_start=START, cycle_end=day(27 if group == 'A' else 9), decision_cutoff=at(0, 6),
                 simulation_code=case, simulation_version=f'V{step}', notes=LABEL)
        if group == 'A':
            self.planning(dv, step)
        elif group == 'B-T':
            self.transit(dv, step)
        else:
            self.logistics(dv, step, group == 'B-Q')
        return dv

    def demand(self, dv, last):
        parent = None
        for rev, name in enumerate(('月初基准', '销售修订', '急单变化', '供需确认')[:last+1]):
            version = add(m.DemandVersion, data_version=dv, code=f'{dv.code}-D{rev}', name=name,
                          status='已发布' if rev == last else '已归档', version_no=f'D{rev}',
                          demand_type='预测含订单', parent_version=parent, source=LABEL)
            parent = version
            rng = Random(1207)
            for k in range(84):
                d, slot = divmod(k, 3)
                idx = (d*3+slot) % 8
                qty = 80 + 10*rng.randrange(6)
                change = '正常'
                if rev >= 1:
                    if k == 10:
                        continue
                    if k == 2:
                        qty, change = qty+150, '增加'
                    if k == 3:
                        qty, change = qty-40, '减少'
                if rev >= 2 and k == 7:
                    d, change = 0, '提前'
                if rev == 3 and k == 15:
                    qty, change = qty-20, '减少'
                add(m.DemandLine, demand_version=version, sku=self.skus[idx], node=self.nodes[idx % 3],
                    demand_date=day(d), due_time=at(d, 10 if d % 3 == 0 else 18), quantity=qty,
                    uom=self.box, adjust_type=change, source=f'{PREFIX}D{k:03}')
            add(m.DemandLine, demand_version=version, sku=self.skus[0], node=self.nodes[0],
                demand_date=day(1), due_time=at(1, 10), quantity=20, uom=self.box,
                demand_kind='订单', order_included_in_forecast=True, source=PREFIX+'ORD')
            if rev >= 2:
                add(m.DemandLine, demand_version=version, sku=self.skus[7], node=self.nodes[1],
                    demand_date=day(1), due_time=at(1, 12), quantity=950, uom=self.box, priority=1,
                    demand_kind='急单', adjust_type='增加', source=PREFIX+'RUSH')

    def planning(self, dv, step):
        self.demand(dv, (0, 2, 3)[step])
        sets = m.Uom.objects.get(code='SET')
        for line in self.lines:
            for d in range(28):
                add(m.ProductionCalendar, data_version=dv, factory=line.factory, line=line, plan_date=day(d),
                    shift_code='D1', start_time=at(d, 8), end_time=at(d, 16))
            add(m.ChangeoverRule, data_version=dv, line=line, cleaning_minutes=10, changeover_minutes=10)
        for i, sku in enumerate(self.skus[:8]):
            node = self.nodes[i % 3]
            line_ids = [(0, 0, 2, 2, 3, 4, 5, 5)[i]]
            if i == 7 and step == 2:
                line_ids.append(3)
            for lid in line_ids:
                line = self.lines[lid]
                add(m.LineSkuQualification, data_version=dv, factory=line.factory, line=line, sku=sku, source=LABEL)
                add(m.LineCapacity, data_version=dv, line=line, sku=sku, rated_boxes_per_hour=100,
                    shift_hours=8, effective_from=START, effective_to=day(27))
                material = dict(material_code=f'{PREFIX}M{i}', material_name=sku.name+'外箱', uom=sets)
                late = i == 7 and lid == 5 and step > 0
                add(m.MaterialInventory, data_version=dv, factory=line.factory, **material,
                    available_qty=300 if late else 3000, expected_arrival=at(5 if late else 0, 6),
                    available_at=at(5 if late else 0, 6), doc_no=f'{PREFIX}MAT{lid}{i}', line_no='1')
            add(m.KeyMaterialUsage, data_version=dv, sku=sku, qty_per_unit=1, **material)
            add(m.MinBatchRule, data_version=dv, sku=sku, min_batch_qty=1 if i < 2 else 40, uom=self.box)
            add(m.ReleaseParameter, data_version=dv, sku=sku, param_name='放行检验时长',
                param_value='6', unit='小时', effective_from=START, confirmation_status='演示假设')
            for t, kind in enumerate(('现货', '确认供给')):
                add(m.FinishedInventorySupply, data_version=dv, sku=sku, node=node, supply_type=kind,
                    quantity=140 if i == 0 and not t else 30, available_date=day(t*2), available_at=at(t*2, 6),
                    decision_cutoff=dv.decision_cutoff, release_status='已放行', source_doc_no=f'{PREFIX}IN{i}{t}',
                    source_line_no='1', batch_no=f'{PREFIX}INV{i}{t}', uom=self.box, source=LABEL)
        line = self.lines[2]
        add(m.FrozenProductionPlan, data_version=dv, factory=line.factory, line=line, sku=self.skus[2],
            plan_date=START, shift_code='D1', frozen_qty=50, completion_time=at(0, 9), release_time=at(0, 15),
            source_doc_no=PREFIX+'FR', source_line_no='1', batch_no=PREFIX+'FROZEN',
            supply_node=self.nodes[2], uom=self.box)


    def transit(self, dv, step):
        src, hub, dst = self.sources[0], self.sources[-1], self.nodes[0]
        if step == 0:
            self.relay = add(m.TransportRoute, code=PREFIX+'RELAY', name='星港中心仓接驳',
                             origin=src, destination=dst, route_type='中转')
            for leg, origin, end in [(1, src, hub), (2, hub, dst)]:
                add(m.RouteLeg, route=self.relay, leg_no=leg, origin=origin, destination=end,
                    transit_hours=2, handling_hours=1 if leg == 1 else 0)
        rev = add(m.DemandVersion, data_version=dv, code=dv.code+'-T', name='星港冷藏接驳',
                  status='已发布', source=LABEL)
        add(m.SourcePriority, data_version=dv, zone=dst.zone, source_node=src,
            priority=1, effective_from=START)
        for sku in self.skus[8:10]:
            add(m.ZoneDemandTarget, data_version=dv, demand_version=rev, zone=dst.zone,
                target_node=dst, sku=sku, demand_date=day(2), due_time=at(2, 18),
                demand_qty=50, target_qty=50, priority=1, uom=self.box)
            add(m.WarehouseBatchInventory, data_version=dv, node=src, sku=sku,
                batch_no=PREFIX+'RELAY-'+sku.code[-2:], production_date=day(-1),
                expiry_date=day(28), qty=60, reserved_qty=5, frozen_qty=5,
                data_cutoff=dv.decision_cutoff, actual_release_time=at(0, 5))
        # The first truck arrives at 10. One hour of handling is required.
        departure = (12, 10, 13)[step]
        for leg, hour in [(1, 8), (2, departure)]:
            spare = step == 2 and leg == 2
            add(m.TransportTrip, data_version=dv, route=self.relay, vehicle=self.vehicles[2 if spare else leg-1],
                trip_code=PREFIX+('BACKUP' if spare else f'LEG{leg}'), transit_group='RELAY', leg_no=leg,
                depart_time=at(2, hour), arrival_time=at(2, hour+2),
                depart_window_start=at(2, hour-1), depart_window_end=at(2, hour+1),
                receive_window_start=at(2, hour+1), receive_window_end=at(2, hour+3),
                capacity_kg=600 if leg == 1 else 250, capacity_m3=4 if leg == 1 else '1.5',
                transit_hours=1 if leg == 1 else 0, data_cutoff=dv.decision_cutoff)

    def logistics(self, dv, step, quality):
        revision = add(m.DemandVersion, data_version=dv, code=dv.code+'-T', name='战区目标',
                       status='已发布', source=LABEL)
        cutoff = dv.decision_cutoff

        def batch(node, sku, qty, release=None):
            add(m.WarehouseBatchInventory, data_version=dv, node=node, sku=sku,
                batch_no=f'{PREFIX}{node.code[-2:]}-{sku.code[-2:]}', production_date=day(-2),
                expiry_date=day(28), qty=qty, reserved_qty=5, frozen_qty=5, data_cutoff=cutoff,
                release_status='待放行' if release else '已放行', expected_release_time=release,
                actual_release_time=None if release else at(-1, 8))

        for j, dst in enumerate(self.nodes):
            for i, src in enumerate(self.sources):
                add(m.SourcePriority, data_version=dv, zone=dst.zone, source_node=src,
                    priority=i+1, effective_from=START)
            for k, sku in enumerate(self.skus[8:]):
                due = (2, 3, 6, 9)[k]
                add(m.ZoneDemandTarget, data_version=dv, demand_version=revision, zone=dst.zone,
                    target_node=dst, sku=sku, demand_date=day(due), due_time=at(due, 18),
                    demand_qty=100, target_qty=100, priority=j+1, uom=self.box)
                batch(dst, sku, 30)
                if k in (1, 2):
                    add(m.SupplyShipment, data_version=dv, record_type='直发' if k == 1 else '调拨在途',
                        doc_no=f'{PREFIX}DOC{j}{k}', zone=dst.zone, source_node=self.sources[k],
                        target_node=dst, sku=sku, qty=15, ship_time=at(0, 5), arrival_time=at(0, 9),
                        data_cutoff=cutoff)
            for n, (origin, d) in enumerate(((0, 1), (0, 4), (1, 3), (2, 7))):
                disabled = not quality and step > 0 and j == n == 0
                if not quality and step == 2 and j == 0 and n == 1:
                    d = 2
                vehicle = self.vehicles[4*j+n]
                add(m.TransportTrip, data_version=dv, route=self.routes[origin, j], vehicle=vehicle,
                    trip_code=f'{PREFIX}TR{j}{n}', depart_time=at(d, 8), arrival_time=at(d, 12),
                    capacity_kg=800, capacity_m3=5, occupied_kg=50, occupied_m3='0.1',
                    depart_window_start=at(d, 7), depart_window_end=at(d, 9),
                    receive_window_start=at(d, 11), receive_window_end=at(d, 14), transit_hours=4,
                    enabled=not disabled, status='停用' if disabled else '正常', data_cutoff=cutoff)
        release = at((0, 5, 3)[step], 15) if quality else None
        batch(self.sources[0], self.skus[8], 210, release)
        for k, sku in enumerate(self.skus[9:]):
            for i, src in enumerate(self.sources):
                batch(src, sku, (100, 80, 120)[i])
            add(m.WarehouseBatchInventory, data_version=dv, node=self.sources[1], sku=sku,
                batch_no=f'{PREFIX}RES-{k}', production_date=day(-1), expiry_date=day(29),
                qty=40, data_cutoff=cutoff, actual_release_time=at(0, 4))


def verify(dv):
    if dv.scenario.chain == 'A':
        runs = [plan.latest_run(dv, kind) for kind in ('S&OP', 'MPS', '日计划')]
        if any(not r or plan.is_stale(r) for r in runs):
            raise CommandError(f'{dv.code} 缺少有效计划批次')
        sop, mps, daily = runs
        if (not sop.selected_demand_version_id or sop.selected_demand_version_id != mps.selected_demand_version_id
                or daily.source_run_id != mps.pk
                or not mps.result['semi_batches'] or not daily.result['gross_fulfillment']):
            raise CommandError(f'{dv.code} 需求、组批或上游批次不匹配')
        errors = plan.validate_daily_run(daily)
        totals = [sum(Decimal(row[k]) for row in daily.result['gross_fulfillment'])
                  for k in ('on_time_qty', 'delayed_qty', 'unmet_qty')]
        demand = Decimal(sop.result['raw']['total_demand'])
    else:
        run = cold.latest_transfer_run(dv)
        if not run or cold.is_transfer_stale(run):
            raise CommandError(f'{dv.code} 缺少有效调拨批次')
        runs = [run]
        errors = cold.validate_transfer_run(run)
        rec = run.result['reconciliation']
        totals = [Decimal(rec[k]) for k in ('on_time_satisfied', 'delayed_satisfied', 'final_unmet')]
        demand = Decimal(rec['total_target'])
    if errors or sum(totals) != demand or demand <= 0:
        raise CommandError(f'{dv.code} 校验失败，需求 {demand}，分项 {totals}，{errors[:3]}')
    return f'{dv.code} 批次 {[r.pk for r in runs]} 需求 {demand} 箱，按期/延期/缺口 ' + '/'.join(map(str, totals))


@transaction.atomic
def generate(check=False):
    versions = list(m.DataVersion.objects.filter(code__startswith=PREFIX).select_related('scenario'))
    expected = {f'{PREFIX}{group}-V{i}' for group, titles in GROUPS.items() for i in range(len(titles))}
    if not versions and not check:
        if Scenario.objects.exists() or any(model.objects.exists() for model in m.DataVersion._meta.app_config.get_models()):
            raise CommandError('首次生成仅允许空的独立演示库')
        pack = Pack()
        pack.master()
        for group, titles in GROUPS.items():
            for i, title in enumerate(titles):
                dv = pack.version(group, i, title)
                versions.append(dv)
                if group == 'A':
                    plan.run_plan('S&OP', data_version=dv)
                    mps, _ = plan.run_plan('MPS', data_version=dv)
                    plan.run_plan('日计划', data_version=dv, source_run=mps)
                else:
                    cold.run_transfer(data_version=dv)
    if len(versions) != len(expected) or {v.code for v in versions} != expected:
        raise CommandError('演示版本不完整，未覆盖已有数据')
    return [verify(v) for v in sorted(versions, key=lambda v: v.code)]


class Command(BaseCommand):
    help = '在专用空 SQLite 生成合成演示数据。已生成时仅检查有效批次。'

    def add_arguments(self, parser):
        parser.add_argument('--check', action='store_true', help='只校验已生成的数据')

    def handle(self, *args, **options):
        path = Path(os.environ.get('POC_DB_PATH', ''))
        base = Path(settings.BASE_DIR).resolve()
        team = base / '.oneplan'
        local = path.resolve()
        allowed = (local.is_relative_to(base / '.venv') or
                   (local.parent.parent == team and local == path))
        if (connection.vendor != 'sqlite' or not path.is_absolute() or not path.is_file()
                or not allowed
                or path.name != 'demo.sqlite3' or Path(connection.settings_dict['NAME']) != path):
            raise CommandError('请指定本项目 .venv 或 .oneplan/<环境> 下已迁移的独立 demo.sqlite3 绝对路径')
        with connection.cursor() as cursor:
            cursor.execute('PRAGMA database_list')
            actual = {name: file for _, name, file in cursor.fetchall()}.get('main')
            if not actual or Path(actual).resolve() != local:
                raise CommandError('实际 SQLite 连接目标不一致')
        try:
            rows = generate(options['check'])
        except Exception as exc:
            raise CommandError(f'生成或校验失败，事务已回滚。{exc}') from exc
        self.stdout.write(f'{LABEL} | {path}\n' + '\n'.join(rows))
