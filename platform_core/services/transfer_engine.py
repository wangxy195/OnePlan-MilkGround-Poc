"""DEV-03 低温动态保供与调拨引擎（规则版本 DEV03-1.0）。

只读取场景专属 DataVersion 的结构化低温调拨数据；不读取参考版本；不修改 DEV-02 口径。
确定性、规则驱动启发式：双来源/多战区分货与运输可行性联合校验；不宣称全局最优，不虚构成本。
"""
from copy import deepcopy
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_FLOOR
import hashlib
import json

from django.db import transaction
from django.utils import timezone

from .run_selection import active_first, reactivate

from ..models import (
    DataVersion, DemandVersion, ZoneDemandTarget, WarehouseBatchInventory, SupplyShipment,
    SourcePriority, TransportRoute, RouteLeg, Vehicle, TransportTrip, TempZoneCompatibility,
    SkuTransportProfile, ScenarioVehicleOverride, TransferRun, TransferSuggestion,
    TransferException, TransferAdjustment, SKU, Zone, SupplyNode, Uom,
)
from .plan_inputs import serialize_instance as _raw_serialize


def serialize_instance(obj):
    d = _raw_serialize(obj)
    for k, v in list(d.items()):
        if isinstance(v, str) and 'T' in v and (v.endswith('+00:00') or v.endswith('+08:00') or v.endswith('Z')):
            try:
                dtv = datetime.fromisoformat(v.replace('Z', '+00:00'))
                if timezone.is_aware(dtv):
                    d[k] = timezone.localtime(dtv).isoformat()
            except Exception:
                pass
    return d

RULE_VERSION = 'DEV03-1.0'
ZERO = Decimal('0')
EPS = Decimal('0.0001')


class TransferInputError(ValueError):
    pass


class TransferStateError(ValueError):
    pass


def dstr(v):
    if v is None:
        return ''
    if not isinstance(v, Decimal):
        v = Decimal(str(v))
    t = format(v.normalize(), 'f')
    return '0' if t in ('', '-0') else t


def to_dec(v):
    return v if isinstance(v, Decimal) else Decimal(str(v))


def _dt(v):
    if v is None:
        return None
    if isinstance(v, str):
        try:
            v = datetime.strptime(v, '%Y-%m-%d %H:%M')
        except Exception:
            v = datetime.fromisoformat(v)
    if timezone.is_naive(v):
        v = timezone.make_aware(v, timezone.get_current_timezone())
    return v


def _ls(v):
    if v is None:
        return ''
    try:
        return timezone.localtime(v).strftime('%Y-%m-%d %H:%M')
    except Exception:
        return v.isoformat()


def _eod(day, t=None):
    t = t or time(23, 59, 59)
    return timezone.make_aware(datetime.combine(day, t), timezone.get_current_timezone())


class TransferRules:
    def __init__(self, rules, pending, demo_enabled=False):
        self.by_code = {r.code: r for r in rules}
        self.pending = list(pending)
        self.demo_enabled = bool(demo_enabled)
        self.used = {}
        self.warnings = [f'规则 {r.code}「{r.name}」为待确认，未作为硬约束使用' for r in pending]

    def require(self, code):
        r = self.by_code.get(code)
        if not r:
            raise TransferInputError(f'缺少必需规则 {code}（规则版本 {RULE_VERSION}）')
        if r.confirmation_status == '演示假设' and not self.demo_enabled:
            raise TransferInputError(f'规则 {code}「{r.name}」为演示假设，仅可在显式启用的演示场景使用')
        self.used[code] = {'code': r.code, 'name': r.name, 'param': r.param_value, 'unit': r.unit,
                           'status': r.confirmation_status, 'constraint_type': r.constraint_type,
                           'is_assumption': r.confirmation_status != '已确认', 'description': r.description}
        return r


def load_transfer_rules(demo_enabled=False):
    from ..models import BusinessRule
    usable, pending = [], []
    for r in BusinessRule.objects.filter(enabled=True, rule_version=RULE_VERSION).order_by('priority', 'code'):
        (usable if r.confirmation_status in ('已确认', '演示假设') else pending).append(r)
    return TransferRules(usable, pending, demo_enabled)


def load_transfer_inputs(scenario=None, data_version=None):
    from .versioning import get_or_create_version
    if data_version is None:
        if scenario is None:
            raise TransferInputError('必须指定场景或数据版本')
        data_version = get_or_create_version(scenario)
    if data_version.is_reference:
        raise TransferInputError(f'数据版本 {data_version.code} 为历史参考版本，禁止参与计算')
    rules = load_transfer_rules(bool(data_version.demo_rules_enabled))
    trips = list(TransportTrip.objects.filter(data_version=data_version).select_related('route', 'vehicle'))
    targets = list(ZoneDemandTarget.objects.filter(data_version=data_version).select_related('demand_version', 'zone', 'target_node', 'sku', 'uom'))
    batches = list(WarehouseBatchInventory.objects.filter(data_version=data_version).select_related('node', 'sku'))
    overrides = list(ScenarioVehicleOverride.objects.filter(data_version=data_version).select_related('vehicle'))
    route_ids = {t.route_id for t in trips}
    vehicle_ids = {t.vehicle_id for t in trips} | {o.vehicle_id for o in overrides}
    sku_ids = {t.sku_id for t in targets} | {b.sku_id for b in batches}
    return {
        'version': data_version,
        'demand_versions': list(DemandVersion.objects.filter(data_version=data_version).order_by('pk')),
        'targets': targets,
        'batches': batches,
        'shipments': list(SupplyShipment.objects.filter(data_version=data_version)
                          .select_related('source_node', 'target_node', 'sku', 'zone')),
        'sources': list(SourcePriority.objects.filter(data_version=data_version)
                        .select_related('zone', 'source_node', 'sku')),
        'routes': list(TransportRoute.objects.filter(pk__in=route_ids).select_related('origin', 'destination')),
        'legs': list(RouteLeg.objects.filter(route_id__in=route_ids).select_related('route', 'origin', 'destination')),
        'vehicles': list(Vehicle.objects.filter(pk__in=vehicle_ids)),
        'trips': trips,
        'temp_compat': list(TempZoneCompatibility.objects.all()),
        'profiles': {p.sku_id: p for p in SkuTransportProfile.objects.filter(sku_id__in=sku_ids).select_related('sku')},
        'vehicle_overrides': overrides,
        'rules': rules,
        'pending_rules': rules.pending,
        'demo_rules_enabled': bool(data_version.demo_rules_enabled),
    }


def _snapshot_payload(inputs):
    p = {'data_version': {'id': inputs['version'].pk, 'code': inputs['version'].code,
                          'revision': inputs['version'].revision,
                          'decision_cutoff': (timezone.localtime(_dt(inputs['version'].decision_cutoff)).isoformat() if inputs['version'].decision_cutoff else '')}}
    for key in ['demand_versions', 'targets', 'batches', 'shipments', 'sources', 'routes', 'legs', 'vehicles',
                'trips', 'temp_compat', 'vehicle_overrides']:
        p[key] = [serialize_instance(o) for o in sorted(inputs.get(key) or [], key=lambda x: x.pk)]
    p['profiles'] = [serialize_instance(o) for o in sorted(inputs['profiles'].values(), key=lambda x: x.pk)]
    p['rules'] = [serialize_instance(r) for r in sorted(inputs['rules'].by_code.values(), key=lambda r: r.code)]
    p['pending_rules'] = [serialize_instance(r) for r in sorted(inputs['pending_rules'], key=lambda r: r.code)]
    return p


def _master_snapshot(inputs):
    return {
        'skus': [serialize_instance(o) for o in SKU.objects.all().order_by('pk')],
        'zones': [serialize_instance(o) for o in Zone.objects.all().order_by('pk')],
        'nodes': [serialize_instance(o) for o in SupplyNode.objects.all().order_by('pk')],
        'profiles': [serialize_instance(o) for o in sorted(inputs.get('profiles', {}).values(), key=lambda x: x.pk)],
        'vehicles': [serialize_instance(o) for o in sorted(inputs.get('vehicles', []), key=lambda x: x.pk)],
        'routes': [serialize_instance(o) for o in sorted(inputs.get('routes', []), key=lambda x: x.pk)],
        'legs': [serialize_instance(o) for o in sorted(inputs.get('legs', []), key=lambda x: x.pk)],
        'temp_compat': [serialize_instance(o) for o in TempZoneCompatibility.objects.all().order_by('pk')],
    }


def _hash(selection, p, master):
    doc = {'rule_version': RULE_VERSION, 'selection': selection, 'inputs': p, 'master': master}
    if any(t.get('transit_group') for t in p.get('trips', [])):
        doc['relay_windows'] = 2
    return hashlib.sha256(json.dumps(doc, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def _resolve_version(inputs, demand_version_id=None):
    published = sorted([v for v in inputs['demand_versions'] if v.status == '已发布'], key=lambda v: (v.version_no, v.pk))
    if demand_version_id:
        v = next((x for x in inputs['demand_versions'] if str(x.pk) == str(demand_version_id)), None)
        if v is None:
            raise TransferInputError('选定需求版本不存在或不属于当前数据版本')
        return v, published
    return (published[-1] if published else None), published


def _resolve_stage(inputs, selected_version, stage=None):
    targets = [t for t in inputs['targets'] if (selected_version is not None and t.demand_version_id == selected_version.pk)]
    stages = sorted({t.stage for t in targets})
    if stage:
        if stages and stage not in stages:
            raise TransferInputError(f'保供阶段“{stage}”不存在于选定需求版本的目标中')
        return stage
    if not stages:
        return '常规'
    if len(stages) > 1:
        raise TransferInputError(f'存在多个互斥保供阶段 {stages}，必须指定单一阶段口径')
    return stages[0]


def _compat(compat, a, b):
    for c in compat:
        if c.from_zone == a and c.to_zone == b:
            return c.compatible
    return False


def _batch_available(batch):
    if batch.release_status == '已放行':
        at = batch.actual_release_time or batch.expected_release_time
        return (_dt(at), '已放行') if at else (None, '已放行')
    at = batch.expected_release_time
    return (_dt(at), '预计供给') if at else (None, batch.release_status)


def _profile(inputs, sku_id):
    p = inputs['profiles'].get(sku_id)
    if p is None or p.gross_weight_kg is None or p.gross_weight_kg <= 0 or p.box_volume_m3 is None or p.box_volume_m3 <= 0:
        raise TransferInputError(f'SKU {sku_id} 缺少整箱毛重/体积运输属性')
    return p


def _vehicle_state(inputs, vehicle):
    ov = next((o for o in inputs['vehicle_overrides'] if o.vehicle_id == vehicle.pk), None)
    enabled = ov.enabled if ov else vehicle.enabled
    status = vehicle.status
    max_kg = ov.max_weight_kg if (ov and ov.max_weight_kg is not None) else vehicle.max_weight_kg
    max_m3 = ov.max_volume_m3 if (ov and ov.max_volume_m3 is not None) else vehicle.max_volume_m3
    return enabled, status, max_kg, max_m3


def _leg_info(inputs, route):
    return sorted([l for l in inputs['legs'] if l.route_id == route.pk], key=lambda l: l.leg_no)


def _relay_windows(first, second):
    if not first.receive_window_start <= _dt(first.arrival_time) <= first.receive_window_end:
        yield 'EX_RECEIVE_WINDOW', f'首程 {first.trip_code} 到达时间不在收货时窗内'
    if not second.depart_window_start <= _dt(second.depart_time) <= second.depart_window_end:
        yield 'EX_DEPART_WINDOW', f'二程 {second.trip_code} 发车时间不在发车时窗内'


def _eval_trip(inputs, batch, target, trip, remaining_kg, remaining_m3, allowed_types=None,
               second=None, remaining2_kg=None, remaining2_m3=None):
    """评估单车次（直送/等车合发/旧单车次两段中转）或两段独立车次（first+second）。"""
    reasons = []
    route = trip.route
    if allowed_types is not None and route.route_type not in allowed_types:
        return False, [('EX_ROUTE_TYPE_SKIPPED', f'策略未包含路线类型 {route.route_type}')], '', None, ZERO, route
    trips_to_check = [(trip, remaining_kg, remaining_m3)] + ([(second, remaining2_kg, remaining2_m3)] if second is not None else [])
    for tp, _rkg, _rm3 in trips_to_check:
        if not tp.enabled or tp.status != '正常':
            reasons.append(('EX_TRIP_DISABLED', f'车次 {tp.trip_code} 已停用/状态 {tp.status}'))
        enabled, vstatus, _, _ = _vehicle_state(inputs, tp.vehicle)
        if not enabled or vstatus != '可用':
            reasons.append(('EX_VEHICLE_DISABLED', f'车辆 {tp.vehicle.code} 已停用/状态 {vstatus}（车次 {tp.trip_code}）'))
        if tp.route_id != route.pk:
            reasons.append(('EX_ROUTE_SCOPE', f'第二段车次 {tp.trip_code} 路线与中转路线不一致'))
    if not route.enabled:
        reasons.append(('EX_ROUTE_DISABLED', f'路线 {route.code} 未启用'))
    if route.origin_id != batch.node_id or route.destination_id != target['target_node_id']:
        reasons.append(('EX_ROUTE_SCOPE', f'路线 {route.code} 不覆盖 {batch.node.code}→{target["target_node_code"]}'))
    depart = _dt(trip.depart_time)
    if not (trip.depart_window_start <= depart <= trip.depart_window_end):
        reasons.append(('EX_DEPART_WINDOW', f'车次 {trip.trip_code} 发车时间不在发车时窗内'))
    if second is not None:
        # 两段独立车次：第一段到达 + 中转处理 ≤ 第二段发车；最终到达为第二段到达
        arrival = _dt(second.arrival_time)
        leg2_dep = _dt(second.depart_time)
        reasons.extend(_relay_windows(trip, second))
        leg1_arr = _dt(trip.arrival_time)
        if leg2_dep < leg1_arr:
            reasons.append(('EX_TRANSIT_CONNECTION', f'第二段车次 {second.trip_code} 发车早于第一段到达'))
        if leg1_arr + timedelta(hours=float(trip.transit_hours or 0)) > leg2_dep:
            reasons.append(('EX_TRANSIT_CONNECTION', f'第一段到达 {_ls(leg1_arr)} + 中转处理 {dstr(trip.transit_hours)}h > 第二段 {second.trip_code} 发车 {_ls(leg2_dep)}'))
        if not (second.receive_window_start <= arrival <= second.receive_window_end):
            reasons.append(('EX_RECEIVE_WINDOW', f'预计到达 {_ls(arrival)} 不在第二段车次 {second.trip_code} 收货时窗内'))
        if batch.temp_zone not in [z.strip() for z in (second.temp_zones or '').split(',')]:
            reasons.append(('EX_TEMP_ZONE', f'批次温区 {batch.temp_zone} 与第二段车次温区 {second.temp_zones} 不兼容'))
        for leg in _leg_info(inputs, route):
            if batch.temp_zone not in [z.strip() for z in (leg.temp_zones or '').split(',')]:
                reasons.append(('EX_TEMP_ZONE', f'路线分段温区 {leg.temp_zones} 不兼容 {batch.temp_zone}'))
    else:
        arrival = _dt(trip.arrival_time)
        if route.route_type == '中转':
            legs = _leg_info(inputs, route)
            if len(legs) != 2 or legs[0].origin_id != batch.node_id or legs[0].destination_id != legs[1].origin_id or legs[1].destination_id != target['target_node_id']:
                reasons.append(('EX_ROUTE_LEGS', f'路线 {route.code} 分段不连续或缺失'))
            else:
                if legs[0].transit_hours is None or legs[0].transit_hours <= 0 or legs[1].transit_hours is None or legs[1].transit_hours <= 0:
                    raise TransferInputError(f'路线 {route.code} 分段运输时长缺失')
                leg1_arr = _dt(trip.leg1_arrival_time) if trip.leg1_arrival_time else (depart + timedelta(hours=float(legs[0].transit_hours)))
                if not trip.leg1_arrival_time or not trip.leg2_depart_time:
                    reasons.append(('EX_TRANSIT_CONNECTION', f'车次 {trip.trip_code} 缺少中转两段衔接时间'))
                else:
                    leg2_dep = _dt(trip.leg2_depart_time)
                    if abs((leg1_arr - depart).total_seconds() - float(legs[0].transit_hours) * 3600) > 60:
                        reasons.append(('EX_TRANSIT_CONNECTION', f'车次 {trip.trip_code} 第一段到达时间与分段时长不一致'))
                    if leg1_arr + timedelta(hours=float(trip.transit_hours or 0)) > leg2_dep:
                        reasons.append(('EX_TRANSIT_CONNECTION', f'第一段到达 {_ls(leg1_arr)} + 中转处理 {dstr(trip.transit_hours)}h > 第二段发车 {_ls(leg2_dep)}'))
                    expected_arr = leg2_dep + timedelta(hours=float(legs[1].transit_hours))
                    if abs((arrival - expected_arr).total_seconds()) > 60:
                        reasons.append(('EX_TRANSIT_CONNECTION', f'车次 {trip.trip_code} 最终到达时间与分段时长不一致'))
        if not (trip.receive_window_start <= arrival <= trip.receive_window_end):
            reasons.append(('EX_RECEIVE_WINDOW', f'预计到达 {_ls(arrival)} 不在收货时窗 {_ls(trip.receive_window_start)}~{_ls(trip.receive_window_end)}'))
        if batch.temp_zone not in [z.strip() for z in (trip.temp_zones or '').split(',')]:
            reasons.append(('EX_TEMP_ZONE', f'批次温区 {batch.temp_zone} 与车次温区 {trip.temp_zones} 不兼容'))
        if route.route_type == '中转':
            for leg in _leg_info(inputs, route):
                if batch.temp_zone not in [z.strip() for z in (leg.temp_zones or '').split(',')]:
                    reasons.append(('EX_TEMP_ZONE', f'路线分段温区 {leg.temp_zones} 不兼容 {batch.temp_zone}'))
    if not _compat(inputs['temp_compat'], batch.temp_zone, target['sku'].temp_zone):
        reasons.append(('EX_TEMP_ZONE', f'批次温区 {batch.temp_zone} 与 SKU 温区 {target["sku"].temp_zone} 不兼容'))
    avail_dt, supply_status = _batch_available(batch)
    if avail_dt is None:
        reasons.append(('EX_BATCH_NOT_RELEASED', f'批次 {batch.batch_no} 未放行且无预计放行时间'))
    elif batch.release_status != '已放行':
        if avail_dt > depart:
            reasons.append(('EX_BATCH_NOT_RELEASED', f'批次 {batch.batch_no} {batch.release_status}，预计放行 {_ls(avail_dt)} 晚于发车 {_ls(depart)}'))
    elif avail_dt > depart:
        reasons.append(('EX_BATCH_NOT_RELEASED', f'批次 {batch.batch_no} 放行时间 {_ls(avail_dt)} 晚于发车 {_ls(depart)}'))
    prof = _profile(inputs, batch.sku_id)
    remain_days = (batch.expiry_date - timezone.localtime(arrival).date()).days
    if remain_days < prof.min_remaining_shelf_life_days:
        reasons.append(('EX_SHELF_LIFE', f'到仓剩余保质期 {remain_days} 天 < 要求 {prof.min_remaining_shelf_life_days} 天'))
    boxes = ZERO
    for tp, rkg, rm3 in trips_to_check:
        enabled, _, vmax_kg, vmax_m3 = _vehicle_state(inputs, tp.vehicle)
        eff_kg = min(rkg, vmax_kg); eff_m3 = min(rm3, vmax_m3)
        if eff_kg <= 0 or eff_m3 <= 0:
            reasons.append(('EX_CAPACITY', f'车次 {tp.trip_code} 剩余容量不足'))
            continue
        b = min((eff_kg / prof.gross_weight_kg).to_integral_value(rounding=ROUND_FLOOR),
                (eff_m3 / prof.box_volume_m3).to_integral_value(rounding=ROUND_FLOOR))
        if b <= 0:
            reasons.append(('EX_CAPACITY', f'车次 {tp.trip_code} 剩余载重/容积不足以装 1 箱'))
            continue
        boxes = b if boxes == ZERO else min(boxes, b)
    if reasons:
        return False, reasons, supply_status, arrival, ZERO, route
    return True, [], supply_status, arrival, boxes, route


def _allocate_core(inputs, rules, target_states, batch_remaining, trip_states, allowed_types=None, collect_exceptions=True):
    prof_by_sku = inputs['profiles']
    exceptions = []
    suggestions = []
    vehicle_intervals = {}
    sources = [s for s in inputs['sources'] if s.enabled]
    trips = sorted(inputs['trips'], key=lambda t: (t.arrival_time, t.depart_time, t.trip_code))
    ctx = inputs['version'].decision_cutoff
    def ex(code, text, obj_type='', obj_key='', qty=None, action='', trip=None, sku='', zone='', batch_no=''):
        if collect_exceptions:
            exceptions.append({'reason_code': code, 'reason_text': text[:200], 'object_type': obj_type, 'object_key': obj_key[:120],
                               'business_qty': dstr(qty) if qty is not None else '', 'adjustment_action': action[:200],
                               'trip_code': trip.trip_code if trip else '', 'sku_code': sku, 'zone_code': zone, 'batch_no': batch_no, 'severity': '警告'})
    # 构建车次单元：两段独立车次（route_type=中转 且 transit_group 非空）按组配对 leg_no=1/2；其余为单车次单元
    paired_groups = {}
    for tp in trips:
        if tp.route.route_type == '中转' and tp.transit_group:
            paired_groups.setdefault((tp.route_id, tp.transit_group), {})[tp.leg_no] = tp
    trip_units = []
    for _gkey, grp in sorted(paired_groups.items()):
        if 1 in grp and 2 in grp:
            trip_units.append((grp[1], grp[2]))
    for tp in trips:
        if tp.route.route_type == '中转' and tp.transit_group:
            continue
        trip_units.append((tp, None))
    trip_units.sort(key=lambda u: (_dt((u[1] or u[0]).arrival_time), _dt(u[0].depart_time), u[0].trip_code))
    for target in sorted(target_states, key=lambda t: (t['priority'], t['due_time'], t['zone'].code, t['sku'].code, t['due_key'])):
        remaining = max(ZERO, target['remaining'])
        if remaining <= 0:
            continue
        zone = target['zone']; sku = target['sku']
        src_list = [s for s in sources if s.zone_id == zone.pk and (s.sku_id is None or s.sku_id == sku.pk)
                    and (s.effective_from is None or s.effective_from <= date.fromisoformat(target['target_date']))]
        src_list.sort(key=lambda s: (s.priority, s.source_node.code))
        if not src_list:
            ex('EX_SOURCE_NOT_ALLOWED', f'战区 {zone.code} SKU {sku.code} 无启用的货源关系', 'target', f'{zone.code}/{sku.code}', remaining, '维护主备货源关系', sku=sku.code, zone=zone.code)
        for phase in ('ontime', 'delayed'):
            if remaining <= 0:
                break
            for sp in src_list:
                if remaining <= 0:
                    break
                source = sp.source_node
                batches = [b for b in inputs['batches'] if b.node_id == source.pk and b.sku_id == sku.pk
                           and batch_remaining.get(b.pk, ZERO) > 0]
                if ctx and any(b.data_cutoff and b.data_cutoff > ctx for b in batches):
                    for b in [b for b in batches if b.data_cutoff and b.data_cutoff > ctx]:
                        ex('EX_DECISION_CUTOFF', f'批次 {b.batch_no} 数据截点晚于决策截点，不可见', 'batch', f'{b.node.code}/{b.batch_no}', batch_remaining.get(b.pk), '等待数据截点更新', sku=sku.code, zone=zone.code, batch_no=b.batch_no)
                    batches = [b for b in batches if not (b.data_cutoff and b.data_cutoff > ctx)]
                batches.sort(key=lambda b: (0 if _batch_available(b)[1] == '已放行' else 1, b.expiry_date, b.batch_no))
                if not batches:
                    ex('EX_SOURCE_NO_STOCK', f'货源 {source.code} 无可用批次库存', 'source', f'{source.code}/{sku.code}', remaining, '启用备选货源或补充库存', sku=sku.code, zone=zone.code)
                    continue
                for b in batches:
                    if remaining <= 0 or batch_remaining.get(b.pk, ZERO) <= 0:
                        continue
                    avail_qty = batch_remaining[b.pk]
                    feasible_found = False
                    for trip, second_trip in trip_units:
                        if remaining <= 0 or batch_remaining.get(b.pk, ZERO) <= 0:
                            break
                        if second_trip is None and trip.route.route_type == '中转' and len(_leg_info(inputs, trip.route)) < 2:
                            continue
                        st = trip_states[trip.pk]
                        st2 = trip_states[second_trip.pk] if second_trip is not None else None
                        unit_key = trip.trip_code + ('+' + second_trip.trip_code if second_trip else '')
                        depart_t = _dt(trip.depart_time); arrive_t = _dt(trip.arrival_time)
                        check_intervals = [(trip.vehicle_id, depart_t, arrive_t)] + ([(second_trip.vehicle_id, _dt(second_trip.depart_time), _dt(second_trip.arrival_time))] if second_trip else [])
                        conflict = False
                        for vid, d_t, a_t in check_intervals:
                            if any(_ck != unit_key and not (a_t <= a_dep or d_t >= a_arr) for a_dep, a_arr, _ck in vehicle_intervals.get(vid, [])):
                                conflict = True
                        if conflict:
                            if collect_exceptions and allowed_types is None:
                                ex('EX_VEHICLE_OVERLAP', f'车辆 {trip.vehicle.code} 车次 {trip.trip_code}{"+"+second_trip.trip_code if second_trip else ""} 与已选任务时间重叠', 'trip', unit_key, remaining, '改用其他车辆或错开车次时间', trip=trip, sku=sku.code, zone=zone.code, batch_no=b.batch_no)
                            continue
                        ok, reasons, supply_status, arrival, max_boxes, route = _eval_trip(
                            inputs, b, target, trip, st['kg'], st['m3'], allowed_types,
                            second=second_trip, remaining2_kg=(st2['kg'] if st2 else None), remaining2_m3=(st2['m3'] if st2 else None))
                        if not ok:
                            if collect_exceptions and allowed_types is None:
                                for code, text in reasons:
                                    ex(code, text, 'trip', f'{unit_key}/{source.code}/{b.batch_no}', remaining, '切换合法车次/路线或调整时窗', trip=trip, sku=sku.code, zone=zone.code, batch_no=b.batch_no)
                            continue
                        if (phase == 'ontime') != (arrival <= target['due_time']):
                            continue
                        qty = min(remaining, batch_remaining[b.pk], max_boxes)
                        qty = qty.to_integral_value(rounding=ROUND_FLOOR)
                        if qty <= 0:
                            continue
                        prof = prof_by_sku[sku.pk]
                        w = qty * prof.gross_weight_kg
                        v = qty * prof.box_volume_m3
                        st['kg'] -= w; st['m3'] -= v
                        st['used_by'].append({'trip_code': trip.trip_code, 'sku_code': sku.code, 'qty': dstr(qty)})
                        vehicle_intervals.setdefault(trip.vehicle_id, []).append((depart_t, arrive_t, unit_key))
                        if second_trip is not None:
                            st2['kg'] -= w; st2['m3'] -= v
                            st2['used_by'].append({'trip_code': second_trip.trip_code, 'sku_code': sku.code, 'qty': dstr(qty)})
                            vehicle_intervals.setdefault(second_trip.vehicle_id, []).append((_dt(second_trip.depart_time), _dt(second_trip.arrival_time), unit_key))
                        batch_remaining[b.pk] -= qty
                        remaining -= qty
                        target['remaining'] = remaining
                        on_time = arrival <= target['due_time']
                        suggestions.append({
                            'zone_id': zone.pk, 'zone_code': zone.code, 'sku_id': sku.pk, 'sku_code': sku.code,
                            'target_node_id': target['target_node_id'], 'target_node_code': target['target_node_code'],
                            'source_node_id': source.pk, 'source_code': source.code, 'batch_pk': b.pk, 'batch_no': b.batch_no,
                            'route_id': route.pk, 'route_code': route.code, 'route_type': route.route_type,
                            'trip_id': trip.pk, 'trip_code': trip.trip_code,
                            'second_trip_id': second_trip.pk if second_trip else None,
                            'second_trip_code': second_trip.trip_code if second_trip else '',
                            'qty': qty, 'weight_kg': w, 'volume_m3': v, 'arrival_dt': arrival, 'is_on_time': on_time,
                            'supply_status': supply_status, 'source_priority': sp.priority,
                            'target_date': target['target_date'], 'due_time': target['due_time'],
                            'status': '建议', 'reason': ('主/备货源按期满足' if on_time else '合法运输方案延期到达') + (f'；两段独立车次 {trip.trip_code}→{second_trip.trip_code}' if second_trip else ''),
                            'segments': _segments(inputs, route, trip, b, target, qty, w, v, second_trip=second_trip),
                        })
                        feasible_found = True
                        if supply_status != '已放行':
                            ex('INFO_EXPECTED_SUPPLY', f'批次 {b.batch_no} 为{supply_status}（预计放行 {_ls(_batch_available(b)[0])} ≤ 发车）', 'batch', f'{b.node.code}/{b.batch_no}', qty, '预计供给仅作模拟建议，发运前需确认实际放行', trip=trip, sku=sku.code, zone=zone.code, batch_no=b.batch_no)
                        if remaining <= 0:
                            break
                    if not feasible_found and remaining > 0:
                        # record no feasible trip summary if not already recorded per trip
                        ex('EX_NO_FEASIBLE_TRIP', f'货源 {source.code} 批次 {b.batch_no} 无满足约束的可执行车次', 'source', f'{source.code}/{b.batch_no}', min(remaining, batch_remaining.get(b.pk, ZERO)), '调整车次/时窗/温区或启用备选车次', sku=sku.code, zone=zone.code, batch_no=b.batch_no)
        if remaining > 0:
            ex('EX_INSUFFICIENT_SUPPLY', f'战区 {zone.code} SKU {sku.code} 剩余 {dstr(remaining)} 箱无可执行供给', 'target', f'{zone.code}/{sku.code}/{target["target_date"]}', remaining, '补充库存/备用车次或延后交期', sku=sku.code, zone=zone.code)
    return suggestions, exceptions


def _segments(inputs, route, trip, batch, target, qty, weight, volume, second_trip=None):
    legs = _leg_info(inputs, route)
    rows = []
    if route.route_type == '中转' and second_trip is not None:
        rows.append({'leg_no': 1, 'from_node': batch.node.code, 'to_node': (legs[0].destination.code if legs else trip.destination.code),
                     'depart': _ls(trip.depart_time), 'arrival': _ls(trip.arrival_time),
                     'trip_code': trip.trip_code, 'route_code': route.code, 'qty': dstr(qty),
                     'weight_kg': dstr(weight), 'volume_m3': dstr(volume), 'temp_zone': batch.temp_zone})
        rows.append({'leg_no': 2, 'from_node': (legs[1].origin.code if len(legs) > 1 else trip.destination.code), 'to_node': target['target_node_code'],
                     'depart': _ls(second_trip.depart_time), 'arrival': _ls(second_trip.arrival_time),
                     'trip_code': second_trip.trip_code, 'route_code': route.code, 'qty': dstr(qty),
                     'weight_kg': dstr(weight), 'volume_m3': dstr(volume), 'temp_zone': batch.temp_zone})
    elif route.route_type == '中转' and len(legs) == 2:
        rows.append({'leg_no': 1, 'from_node': batch.node.code, 'to_node': legs[0].destination.code,
                     'depart': _ls(trip.depart_time), 'arrival': _ls(trip.leg1_arrival_time or trip.depart_time),
                     'trip_code': trip.trip_code, 'route_code': route.code, 'qty': dstr(qty),
                     'weight_kg': dstr(weight), 'volume_m3': dstr(volume), 'temp_zone': batch.temp_zone})
        rows.append({'leg_no': 2, 'from_node': legs[1].origin.code, 'to_node': legs[1].destination.code,
                     'depart': _ls(trip.leg2_depart_time or trip.arrival_time), 'arrival': _ls(trip.arrival_time),
                     'trip_code': trip.trip_code, 'route_code': route.code, 'qty': dstr(qty),
                     'weight_kg': dstr(weight), 'volume_m3': dstr(volume), 'temp_zone': batch.temp_zone})
    else:
        rows.append({'leg_no': 1, 'from_node': batch.node.code, 'to_node': target['target_node_code'],
                     'depart': _ls(trip.depart_time), 'arrival': _ls(trip.arrival_time), 'trip_code': trip.trip_code,
                     'route_code': route.code, 'qty': dstr(qty), 'weight_kg': dstr(weight),
                     'volume_m3': dstr(volume), 'temp_zone': batch.temp_zone})
    return rows


def compute_transfer(inputs, rules, demand_version_id=None, stage=None):
    for code in ('R-T-001', 'R-T-002', 'R-T-003', 'R-T-004', 'R-T-005', 'R-T-006', 'R-T-007', 'R-T-008', 'R-T-009'):
        rules.require(code)
    warnings = list(rules.warnings)
    selected, published = _resolve_version(inputs, demand_version_id)
    stage = _resolve_stage(inputs, selected, stage)
    targets_raw = [t for t in inputs['targets'] if selected and t.demand_version_id == selected.pk and t.stage == stage]
    for t in targets_raw:
        if t.target_node_id is None or t.sku_id is None:
            raise TransferInputError('战区目标缺少目标节点或 SKU')
    profiles = inputs['profiles']
    ctx = inputs['version'].decision_cutoff
    exceptions = []
    def ex(code, text, obj_type='', obj_key='', qty=None, action='', trip=None, sku='', zone='', batch_no=''):
        exceptions.append({'reason_code': code, 'reason_text': text[:200], 'object_type': obj_type, 'object_key': obj_key[:120],
                           'business_qty': dstr(qty) if qty is not None else '', 'adjustment_action': action[:200],
                           'trip_code': trip.trip_code if trip else '', 'sku_code': sku, 'zone_code': zone,
                           'batch_no': batch_no, 'severity': '信息' if code.startswith('INFO_') else '警告'})
    # batch states
    batch_state = {}
    batch_rows = []
    for b in sorted(inputs['batches'], key=lambda x: (x.node.code, x.sku.code, x.expiry_date, x.batch_no)):
        net = max(ZERO, b.qty - b.reserved_qty - b.frozen_qty)
        avail_dt, supply_status = _batch_available(b)
        risk = []
        if ctx and b.data_cutoff and b.data_cutoff > ctx:
            risk.append('决策截点后数据')
        if b.release_status != '已放行':
            risk.append('未放行（预计供给）' if b.expected_release_time else '未放行且无预计放行时间')
        if b.expiry_date < timezone.localtime(_dt(ctx)).date() if ctx else False:
            risk.append('已过期')
        prof = profiles.get(b.sku_id)
        if prof and avail_dt and (b.expiry_date - timezone.localtime(avail_dt).date()).days < prof.min_remaining_shelf_life_days:
            risk.append('剩余保质期不足')
        batch_state[b.pk] = net
        batch_rows.append({'batch_pk': b.pk, 'node_code': b.node.code, 'node_id': b.node_id, 'sku_code': b.sku.code,
                           'batch_no': b.batch_no, 'qty': dstr(b.qty), 'reserved_qty': dstr(b.reserved_qty),
                           'frozen_qty': dstr(b.frozen_qty), 'net_available': dstr(net), 'release_status': b.release_status,
                           'available_time': _ls(avail_dt) if avail_dt else '', 'supply_status': supply_status,
                           'expiry_date': b.expiry_date.isoformat(), 'temp_zone': b.temp_zone, 'risk': '；'.join(risk) or '正常'})
    # target rows & existing supply
    target_states = []
    for t in sorted(targets_raw, key=lambda x: (x.priority, x.due_time or _eod(x.demand_date), x.zone.code, x.sku.code)):
        due = _dt(t.due_time) if t.due_time else _eod(t.demand_date)
        target_states.append({
            'pk': t.pk, 'zone': t.zone, 'zone_id': t.zone_id, 'sku': t.sku, 'sku_id': t.sku_id,
            'target_node_id': t.target_node_id, 'target_node_code': t.target_node.code,
            'target_date': t.demand_date.isoformat(), 'due_time': due, 'due_key': due.isoformat(),
            'priority': t.priority, 'demand_qty': t.demand_qty, 'target_qty': t.target_qty,
            'existing_ontime': ZERO, 'existing_delayed': ZERO, 'existing_detail': [],
        })
    existing_used_batches = {}
    shipment_seen = set()
    shipment_balance = {}
    # local batches at target nodes + in-transit/direct shipments
    shipments = sorted(inputs['shipments'], key=lambda s: (s.arrival_time, s.doc_no, s.doc_line, s.pk))
    for ts in target_states:
        # local stock at target node
        local = [b for b in inputs['batches'] if b.node_id == ts['target_node_id'] and b.sku_id == ts['sku_id'] and batch_state.get(b.pk, ZERO) > 0]
        local.sort(key=lambda b: (0 if _batch_available(b)[1] == '已放行' else 1, b.expiry_date, b.batch_no))
        for b in local:
            if ts['existing_ontime'] >= ts['target_qty']:
                break
            if ctx and b.data_cutoff and b.data_cutoff > ctx:
                ex('EX_DECISION_CUTOFF', f'本地批次 {b.batch_no} 数据截点晚于决策截点', 'batch', f'{b.node.code}/{b.batch_no}', batch_state[b.pk], '等待数据更新', sku=ts['sku'].code, zone=ts['zone'].code, batch_no=b.batch_no)
                continue
            avail_dt, supply_status = _batch_available(b)
            if avail_dt is None or avail_dt > ts['due_time'] or batch_state[b.pk] <= 0:
                continue
            if not _compat(inputs['temp_compat'], b.temp_zone, ts['sku'].temp_zone):
                ex('EX_TEMP_ZONE', f'本地批次 {b.batch_no} 温区不兼容', 'batch', f'{b.node.code}/{b.batch_no}', batch_state[b.pk], '更换兼容温区库存', sku=ts['sku'].code, zone=ts['zone'].code, batch_no=b.batch_no)
                continue
            prof_local = profiles.get(b.sku_id)
            if prof_local is not None and (b.expiry_date - ts['due_time'].date()).days < prof_local.min_remaining_shelf_life_days:
                ex('EX_SHELF_LIFE', f'本地批次 {b.batch_no} 到交期剩余保质期不足', 'batch', f'{b.node.code}/{b.batch_no}', batch_state[b.pk], '更换合格批次', sku=ts['sku'].code, zone=ts['zone'].code, batch_no=b.batch_no)
                continue
            take = min(ts['target_qty'] - ts['existing_ontime'], batch_state[b.pk])
            if take <= 0:
                continue
            ts['existing_ontime'] += take
            batch_state[b.pk] -= take
            existing_used_batches[b.pk] = existing_used_batches.get(b.pk, ZERO) + take
            ts['existing_detail'].append({'source_type': '本地库存', 'batch_no': b.batch_no, 'node_code': b.node.code,
                                          'qty': dstr(take), 'arrival_time': _ls(avail_dt), 'supply_status': supply_status,
                                          'is_on_time': True})
        # shipments to target
        for s in shipments:
            if ts['existing_ontime'] + ts['existing_delayed'] >= ts['target_qty']:
                break
            if s.sku_id != ts['sku_id'] or s.target_node_id != ts['target_node_id'] or not s.deduct_target:
                continue
            if s.business_status in ('取消', '已取消'):
                continue
            if ctx and s.data_cutoff and s.data_cutoff > ctx:
                ex('EX_DECISION_CUTOFF', f'单据 {s.doc_no}/{s.doc_line} 数据截点晚于决策截点', 'shipment', f'{s.doc_no}/{s.doc_line}', s.qty, '等待数据更新', sku=ts['sku'].code, zone=ts['zone'].code)
                continue
            ident = (s.doc_no, s.doc_line, s.sku_id, s.batch_no, s.source_node_id, s.target_node_id)
            if s.is_in_stock:
                if ident not in shipment_seen:
                    shipment_seen.add(ident)
                    ex('EX_DEDUPE_IN_STOCK', f'单据 {s.doc_no}/{s.doc_line} 已计入现货，不重复抵扣', 'shipment', f'{s.doc_no}/{s.doc_line}', s.qty, '已计入现货无需重复计入', sku=ts['sku'].code, zone=ts['zone'].code)
                continue
            if ident in shipment_seen or (s.zone_id and s.zone_id != ts['zone'].pk):
                continue
            owner, remaining = shipment_balance.setdefault(ident, (s.pk, s.qty))
            if owner != s.pk or remaining <= 0:
                continue
            arrival = _dt(s.actual_arrival_time or s.arrival_time)
            if not _compat(inputs['temp_compat'], s.temp_zone, ts['sku'].temp_zone):
                ex('EX_TEMP_ZONE', f'单据 {s.doc_no} 温区不兼容', 'shipment', f'{s.doc_no}/{s.doc_line}', s.qty, '更换温区供给', sku=ts['sku'].code, zone=ts['zone'].code)
                continue
            room = ts['target_qty'] - ts['existing_ontime'] - ts['existing_delayed']
            take = min(remaining, room)
            if take <= 0:
                continue
            shipment_balance[ident] = (owner, remaining - take)
            if arrival <= ts['due_time']:
                ts['existing_ontime'] += take
                kind = '按期在途' if s.record_type == '调拨在途' else '按期直发'
                ontime = True
            else:
                ts['existing_delayed'] += take
                kind = '延期在途' if s.record_type == '调拨在途' else '延期直发'
                ontime = False
            ts['existing_detail'].append({'source_type': kind, 'doc_no': s.doc_no, 'doc_line': s.doc_line,
                                          'batch_no': s.batch_no, 'qty': dstr(take), 'arrival_time': _ls(arrival),
                                          'supply_status': '已放行', 'is_on_time': ontime})
    total_target = sum((to_dec(t['target_qty']) for t in target_states), ZERO)
    existing_ontime_total = sum((t['existing_ontime'] for t in target_states), ZERO)
    existing_delayed_total = sum((t['existing_delayed'] for t in target_states), ZERO)
    base_batch_state = deepcopy(batch_state)
    base_trip_states = {}
    for trip in inputs['trips']:
        enabled, vstatus, vmax_kg, vmax_m3 = _vehicle_state(inputs, trip.vehicle)
        cap_kg = min(trip.capacity_kg, vmax_kg); cap_m3 = min(trip.capacity_m3, vmax_m3)
        base_trip_states[trip.pk] = {'kg': max(ZERO, cap_kg - trip.occupied_kg), 'm3': max(ZERO, cap_m3 - trip.occupied_m3),
                                     'cap_kg': cap_kg, 'cap_m3': cap_m3, 'used_by': []}
    # residual target states for allocation
    def residual_states():
        out = []
        for t in target_states:
            rem = max(ZERO, t['target_qty'] - t['existing_ontime'] - t['existing_delayed'])
            out.append({**t, 'remaining': rem})
        return out
    main_targets = residual_states()
    trip_states = deepcopy(base_trip_states)
    suggestions, alloc_exc = _allocate_core(inputs, rules, main_targets, deepcopy(base_batch_state), trip_states, allowed_types=None)
    exceptions.extend(alloc_exc)
    # metrics
    new_ontime = sum((s['qty'] for s in suggestions if s['is_on_time']), ZERO)
    new_delayed = sum((s['qty'] for s in suggestions if not s['is_on_time']), ZERO)
    suggested = new_ontime + new_delayed
    final_unmet = max(ZERO, total_target - existing_ontime_total - existing_delayed_total - suggested)
    pre_net = total_target - existing_ontime_total
    on_time_satisfied = existing_ontime_total + new_ontime
    delayed_satisfied = existing_delayed_total + new_delayed
    rate = (on_time_satisfied / total_target * 100) if total_target > 0 else ZERO
    reconciliation = {
        'total_target': dstr(total_target), 'existing_ontime': dstr(existing_ontime_total),
        'existing_delayed': dstr(existing_delayed_total), 'pre_net_requirement': dstr(pre_net),
        'suggested_total': dstr(suggested), 'executable_total': dstr(suggested),
        'new_ontime': dstr(new_ontime), 'new_delayed': dstr(new_delayed),
        'on_time_satisfied': dstr(on_time_satisfied), 'delayed_satisfied': dstr(delayed_satisfied),
        'final_unmet': dstr(final_unmet), 'satisfaction_rate': dstr(rate.quantize(Decimal('0.01'))),
        'equation_ok': (on_time_satisfied + delayed_satisfied + final_unmet) == total_target,
    }
    metrics = [
        {'label': '总需求/阶段目标', 'value': dstr(total_target)},
        {'label': '既有供给按期覆盖', 'value': dstr(existing_ontime_total)},
        {'label': '调拨前净需求', 'value': dstr(pre_net)},
        {'label': '建议调拨量', 'value': dstr(suggested)},
        {'label': '可执行调拨量', 'value': dstr(suggested)},
        {'label': '按期新增覆盖', 'value': dstr(new_ontime)},
        {'label': '延期新增覆盖', 'value': dstr(new_delayed)},
        {'label': '最终未满足量', 'value': dstr(final_unmet)},
        {'label': '按期满足率(%)', 'value': dstr(rate.quantize(Decimal('0.01')))},
    ]
    # alternatives independent snapshots
    alt_defs = [('推荐组合(P1+P2+P3)', None), ('仅P1等车合发', {'等车合发'}), ('仅P2小车直发', {'直送'}), ('仅P3中心仓中转', {'中转'})]
    alternatives = []
    for name, allowed in alt_defs:
        at = residual_states()
        st = deepcopy(base_trip_states)
        sugs, _ex = _allocate_core(inputs, rules, at, deepcopy(base_batch_state), st, allowed_types=allowed, collect_exceptions=False)
        a_on = sum((s['qty'] for s in sugs if s['is_on_time']), ZERO)
        a_del = sum((s['qty'] for s in sugs if not s['is_on_time']), ZERO)
        a_unmet = max(ZERO, total_target - existing_ontime_total - existing_delayed_total - a_on - a_del)
        by_mode = {}
        for s in sugs:
            by_mode[s['route_type']] = by_mode.get(s['route_type'], ZERO) + s['qty']
        alternatives.append({'name': name, 'ontime': dstr(a_on), 'delayed': dstr(a_del), 'unmet': dstr(a_unmet),
                             'suggested': dstr(a_on + a_del), 'trips': sorted({s['trip_code'] for s in sugs}),
                             'by_route_type': {k: dstr(v) for k, v in by_mode.items()},
                             'solution_count': len(sugs)})
    # trip loads & segments
    segments = []
    for s in suggestions:
        segments.extend(s.get('segments', []))
    trip_loads = []
    for trip in sorted(inputs['trips'], key=lambda t: (t.depart_time, t.trip_code)):
        st = trip_states[trip.pk]
        cap_kg = st['cap_kg']; cap_m3 = st['cap_m3']
        rem_kg = max(ZERO, st['kg']); rem_m3 = max(ZERO, st['m3'])
        used_kg = cap_kg - rem_kg; used_m3 = cap_m3 - rem_m3
        pct = ((used_kg / cap_kg * 100) if cap_kg > 0 else ZERO)
        trip_loads.append({'trip_code': trip.trip_code, 'route_code': trip.route.code, 'route_type': trip.route.route_type,
                           'vehicle_code': trip.vehicle.code, 'depart': _ls(trip.depart_time), 'arrival': _ls(trip.arrival_time),
                           'capacity_kg': dstr(cap_kg), 'capacity_m3': dstr(cap_m3),
                           'occupied_existing_kg': dstr(trip.occupied_kg), 'occupied_existing_m3': dstr(trip.occupied_m3),
                           'used_kg': dstr(used_kg), 'used_m3': dstr(used_m3),
                           'remaining_kg': dstr(rem_kg), 'remaining_m3': dstr(rem_m3),
                           'weight_load_pct': dstr(pct.quantize(Decimal('0.01'))), 'tasks': st['used_by']})
    result = {
        'selected_demand_version': {'id': selected.pk, 'code': selected.code, 'name': selected.name} if selected else None,
        'stage': stage, 'targets': [{
            'pk': t['pk'], 'zone_code': t['zone'].code, 'sku_code': t['sku'].code,
            'target_node_code': t['target_node_code'], 'target_date': t['target_date'], 'due_time': _ls(t['due_time']),
            'priority': t['priority'], 'demand_qty': dstr(t['demand_qty']), 'target_qty': dstr(t['target_qty']),
            'existing_ontime': dstr(t['existing_ontime']), 'existing_delayed': dstr(t['existing_delayed']),
            'pre_net_requirement': dstr(max(ZERO, t['target_qty'] - t['existing_ontime'])),
            'existing_detail': t['existing_detail'],
        } for t in target_states],
        'batches': batch_rows,
        'suggestions': [{
            'zone_code': s['zone_code'], 'sku_code': s['sku_code'], 'batch_no': s['batch_no'],
            'source_code': s['source_code'], 'target_node_code': s['target_node_code'],
            'route_code': s['route_code'], 'route_type': s['route_type'], 'trip_code': s['trip_code'],
            'qty': dstr(s['qty']), 'weight_kg': dstr(s['weight_kg']), 'volume_m3': dstr(s['volume_m3']),
            'second_trip_code': s.get('second_trip_code', ''),
            'arrival_time': _ls(s['arrival_dt']), 'is_on_time': s['is_on_time'], 'supply_status': s['supply_status'],
            'source_priority': s['source_priority'], 'target_date': s['target_date'], 'due_time': _ls(s['due_time']),
            'status': s['status'], 'reason': s['reason'],
        } for s in suggestions],
        'segments': segments,
        'trip_loads': trip_loads,
        'exceptions': exceptions,
        'alternatives': alternatives,
        'metrics': metrics,
        'reconciliation': reconciliation,
        'existing_batch_usage': {str(k): dstr(v) for k, v in existing_used_batches.items()},
        'rule_version': RULE_VERSION,
    }
    return result, warnings


@transaction.atomic
def run_transfer(scenario=None, data_version=None, demand_version_id=None, stage=None):
    from .versioning import get_or_create_version
    if data_version is None:
        if scenario is None:
            raise TransferInputError('必须指定场景或数据版本')
        data_version = get_or_create_version(scenario)
    inputs = load_transfer_inputs(data_version=data_version)
    rules = inputs['rules']
    selected, _pub = _resolve_version(inputs, demand_version_id)
    stage_res = _resolve_stage(inputs, selected, stage)
    selection = {'demand_version_id': selected.pk if selected else None, 'stage': stage_res}
    payload = _snapshot_payload(inputs)
    master = _master_snapshot(inputs)
    h = _hash(selection, payload, master)
    existing = TransferRun.objects.filter(data_version=data_version, stage=stage_res, rule_version=RULE_VERSION, input_hash=h).first()
    if existing:
        return reactivate(existing, TransferRun.objects.filter(data_version=data_version)), False
    result, warnings = compute_transfer(inputs, rules, selected.pk if selected else None, stage_res)
    with transaction.atomic():
        run = TransferRun.objects.create(
            data_version=data_version, scenario_id=data_version.scenario_id, stage=stage_res,
            input_revision=data_version.revision, selected_demand_version=selected, rule_version=RULE_VERSION,
            input_hash=h, snapshot=payload, master_snapshot=master, result=result,
            assumptions=rules.used and list(rules.used.values()) or [], warnings=warnings)
        _persist_transfer_outputs(run, data_version, result)
    return run, True


def _persist_transfer_outputs(run, data_version, result):
    # suggestions from result JSON
    for s in result.get('suggestions', []):
        zone = Zone.objects.get(code=s['zone_code'])
        sku = SKU.objects.get(code=s['sku_code'])
        trip = TransportTrip.objects.filter(data_version=data_version, trip_code=s['trip_code']).first()
        second_trip = TransportTrip.objects.filter(data_version=data_version, trip_code=s.get('second_trip_code')).first() if s.get('second_trip_code') else None
        route = trip.route if trip else None
        src = SupplyNode.objects.filter(code=s['source_code']).first()
        tgt = SupplyNode.objects.filter(code=s['target_node_code']).first()
        sug = TransferSuggestion.objects.create(
            data_version=data_version, run=run, zone=zone, target_node=tgt, source_node=src, route=route, trip=trip,
            second_trip=second_trip,
            sku=sku, batch_no=s['batch_no'], target_date=date.fromisoformat(s['target_date']),
            due_time=_dt(s['due_time']), qty=Decimal(s['qty']), weight_kg=Decimal(s['weight_kg']),
            volume_m3=Decimal(s['volume_m3']), is_on_time=bool(s['is_on_time']), supply_status=s['supply_status'],
            source_priority=s.get('source_priority', 100), arrival_time=_dt(s['arrival_time']),
            status=s.get('status', '建议'), reason=s.get('reason', ''), rule_version=RULE_VERSION)
    for e in result.get('exceptions', []):
        trip = TransportTrip.objects.filter(data_version=data_version, trip_code=e.get('trip_code')).first() if e.get('trip_code') else None
        biz = e.get('business_qty')
        TransferException.objects.create(
            data_version=data_version, run=run, object_type=e.get('object_type', '')[:30],
            object_key=e.get('object_key', '')[:120], business_qty=Decimal(biz) if biz not in ('', None) else None,
            adjustment_action=e.get('adjustment_action', '')[:200], trip=trip, reason_code=e.get('reason_code', '')[:40],
            reason_text=e.get('reason_text', '')[:200], severity=e.get('severity', '警告'), data_nature='演示假设')


def latest_transfer_run(data_version):
    return active_first(TransferRun.objects.filter(data_version=data_version).select_related(
        'data_version', 'selected_demand_version', 'parent_run')).first()


def _selection_hash(run):
    inputs = load_transfer_inputs(data_version=run.data_version)
    selection = {'demand_version_id': run.selected_demand_version_id, 'stage': run.stage}
    return _hash(selection, _snapshot_payload(inputs), _master_snapshot(inputs))


def is_transfer_stale(run):
    if run.parent_run_id:
        return is_transfer_stale(run.parent_run)
    try:
        return _selection_hash(run) != run.input_hash
    except TransferInputError:
        return True


def validate_transfer_run(run):
    inputs = load_transfer_inputs(data_version=run.data_version)
    rules = inputs['rules']
    violations = []
    ctx = inputs['version'].decision_cutoff
    batches = {b.pk: b for b in inputs['batches']}
    batch_by_key = {(b.node_id, b.sku_id, b.batch_no): b for b in inputs['batches']}
    trips = {t.pk: t for t in inputs['trips']}
    routes = {r.pk: r for r in inputs['routes']}
    profiles = inputs['profiles']
    existing_used = {int(k): to_dec(v) for k, v in (run.result or {}).get('existing_batch_usage', {}).items()}
    # rebuild target baseline from stored run targets
    targets_map = {}
    for t in (run.result or {}).get('targets', []):
        targets_map[(t['zone_code'], t['sku_code'], t['target_date'])] = t
    suggestions = list(run.suggestions.select_related('zone', 'sku', 'source_node', 'target_node', 'route', 'trip', 'second_trip'))
    batch_use = {}
    trip_use = {}
    target_use = {}
    for sug in suggestions:
        label = f'{sug.zone.code}/{sug.sku.code}/{sug.batch_no}/{sug.trip.trip_code if sug.trip else "-"}'
        if sug.qty <= 0 or sug.qty != sug.qty.to_integral_value():
            violations.append(f'{label} 数量必须为正整数箱')
            continue
        trip = sug.trip
        second_trip = sug.second_trip
        final_trip = second_trip or trip
        route = sug.route or (trip.route if trip else None)
        if trip is None or route is None:
            violations.append(f'{label} 缺少车次/路线')
            continue
        if sug.source_node is None or sug.target_node is None:
            violations.append(f'{label} 缺少来源/目标节点')
            continue
        batch = batch_by_key.get((sug.source_node_id, sug.sku_id, sug.batch_no))
        if batch is None:
            violations.append(f'{label} 批次不属于该来源节点/SKU')
            continue
        if ctx and batch.data_cutoff and batch.data_cutoff > ctx:
            violations.append(f'{label} 使用了决策截点后批次数据')
        prof = profiles.get(sug.sku_id)
        if prof is None or prof.gross_weight_kg <= 0 or prof.box_volume_m3 <= 0:
            violations.append(f'SKU {sug.sku.code} 缺少运输毛重/体积属性')
            continue
        # target baseline
        tkey = (sug.zone.code, sug.sku.code, sug.target_date.isoformat())
        tbase = targets_map.get(tkey)
        if tbase is None:
            violations.append(f'{label} 目标 {tkey} 不存在于运行快照')
            continue
        # batch release / decision / release time
        avail_dt, supply_status = _batch_available(batch)
        if avail_dt is None:
            violations.append(f'{label} 批次未放行且无预计放行时间')
        elif batch.release_status != '已放行' and avail_dt > _dt(trip.depart_time):
            violations.append(f'{label} 批次预计放行晚于发车（未放行不得提前发运）')
        elif avail_dt > _dt(trip.depart_time):
            violations.append(f'{label} 批次放行时间晚于发车')
        if batch.release_status != '已放行' and sug.supply_status != '预计供给':
            violations.append(f'{label} 未放行批次必须标记为预计供给')
        # trip/vehicle/route enabled etc; use eval-like checks
        if not trip.enabled or trip.status != '正常':
            violations.append(f'{label} 车次已停用/取消')
        enabled, vstatus, vmax_kg, vmax_m3 = _vehicle_state(inputs, trip.vehicle)
        if not enabled or vstatus != '可用':
            violations.append(f'{label} 车辆已停用')
        if not route.enabled:
            violations.append(f'{label} 路线未启用')
        if route.origin_id != sug.source_node_id or route.destination_id != sug.target_node_id:
            violations.append(f'{label} 路线与来源/目标不一致')
        depart = _dt(trip.depart_time); arrival = _dt(final_trip.arrival_time)
        if not (trip.depart_window_start <= depart <= trip.depart_window_end):
            violations.append(f'{label} 发车时间不在发车时窗')
        if batch.temp_zone not in [z.strip() for z in (trip.temp_zones or '').split(',')] or not _compat(inputs['temp_compat'], batch.temp_zone, sug.sku.temp_zone):
            violations.append(f'{label} 温区不兼容')
        remain_days = (batch.expiry_date - timezone.localtime(arrival).date()).days
        if remain_days < prof.min_remaining_shelf_life_days:
            violations.append(f'{label} 到仓剩余保质期 {remain_days} 天不足')
        if second_trip is not None:
            violations.extend(f'{label} {msg}' for _, msg in _relay_windows(trip, second_trip))
            if not second_trip.enabled or second_trip.status != '正常':
                violations.append(f'{label} 第二段车次已停用/取消')
            en2, st2, _, _ = _vehicle_state(inputs, second_trip.vehicle)
            if not en2 or st2 != '可用':
                violations.append(f'{label} 第二段车辆已停用')
            if second_trip.route_id != route.pk:
                violations.append(f'{label} 第二段车次路线不一致')
            if _dt(trip.arrival_time) + timedelta(hours=float(trip.transit_hours or 0)) > _dt(second_trip.depart_time):
                violations.append(f'{label} 两段独立车次中转衔接不足（第一段到达+处理>第二段发车）')
            if batch.temp_zone not in [z.strip() for z in (second_trip.temp_zones or '').split(',')]:
                violations.append(f'{label} 第二段车次温区不兼容')
            if not (second_trip.receive_window_start <= arrival <= second_trip.receive_window_end):
                violations.append(f'{label} 第二段车次收货时窗不满足')
        if not (final_trip.receive_window_start <= arrival <= final_trip.receive_window_end):
            violations.append(f'{label} 到达时间不在收货时窗')
        if route.route_type == '中转' and second_trip is None:
            legs = _leg_info(inputs, route)
            if len(legs) != 2 or not trip.leg1_arrival_time or not trip.leg2_depart_time:
                violations.append(f'{label} 中转路线分段/衔接时间缺失')
            else:
                if _dt(trip.leg1_arrival_time) + timedelta(hours=float(trip.transit_hours or 0)) > _dt(trip.leg2_depart_time):
                    violations.append(f'{label} 中转衔接不足（第一段到达+中转处理>第二段发车）')
                exp_arr = _dt(trip.leg2_depart_time) + timedelta(hours=float(legs[1].transit_hours))
                if abs((arrival - exp_arr).total_seconds()) > 60:
                    violations.append(f'{label} 中转最终到达与分段时长不一致')
        # capacities
        w = sug.qty * prof.gross_weight_kg; v = sug.qty * prof.box_volume_m3
        if abs(w - sug.weight_kg) > Decimal('0.01') or abs(v - sug.volume_m3) > Decimal('0.001'):
            violations.append(f'{label} 载重/容积与数量×单箱属性不一致')
        prev = trip_use.setdefault(trip.pk, {'kg': ZERO, 'm3': ZERO})
        prev['kg'] += w; prev['m3'] += v
        if second_trip is not None:
            prev2 = trip_use.setdefault(second_trip.pk, {'kg': ZERO, 'm3': ZERO})
            prev2['kg'] += w; prev2['m3'] += v
        batch_use[batch.pk] = batch_use.get(batch.pk, ZERO) + sug.qty
        tuse = target_use.setdefault(tkey, ZERO); target_use[tkey] = tuse + sug.qty
        # arrival time on suggestion should match trip arrival and on-time flag
        if abs((_dt(sug.arrival_time) - arrival).total_seconds()) > 60:
            violations.append(f'{label} 建议到达时间与车次到达时间不一致')
        if bool(sug.is_on_time) != (arrival <= _dt(tbase['due_time'])):
            violations.append(f'{label} 按期/延期状态与到达/交期不一致')
    for tkey, used in target_use.items():
        tb = targets_map[tkey]
        covered = to_dec(tb['target_qty']) - to_dec(tb['existing_ontime']) - to_dec(tb['existing_delayed'])
        if used > covered + EPS:
            violations.append(f'目标 {tkey} 建议量 {dstr(used)} 超过剩余可覆盖量 {dstr(covered)}')
    veh_trips = {}
    for sug in suggestions:
        for tp in [sug.trip, sug.second_trip]:
            if tp:
                veh_trips.setdefault(tp.vehicle_id, {})[tp.pk] = tp
    for vid, tmap in veh_trips.items():
        tl = sorted(tmap.values(), key=lambda t: t.depart_time)
        for i in range(1, len(tl)):
            if tl[i].depart_time < tl[i - 1].arrival_time:
                violations.append(f'车辆 {tl[i].vehicle.code} 任务时间重叠：{tl[i-1].trip_code} 与 {tl[i].trip_code}')
    for trip_pk, use in trip_use.items():
        trip = trips.get(trip_pk)
        if trip is None:
            violations.append('建议引用的车次不存在')
            continue
        enabled, vstatus, vmax_kg, vmax_m3 = _vehicle_state(inputs, trip.vehicle)
        cap_kg = min(trip.capacity_kg, vmax_kg); cap_m3 = min(trip.capacity_m3, vmax_m3)
        if trip.occupied_kg + use['kg'] > cap_kg + EPS:
            violations.append(f'车次 {trip.trip_code} 载重超限：{dstr(trip.occupied_kg + use["kg"])} > {dstr(cap_kg)}')
        if trip.occupied_m3 + use['m3'] > cap_m3 + EPS:
            violations.append(f'车次 {trip.trip_code} 容积超限：{dstr(trip.occupied_m3 + use["m3"])} > {dstr(cap_m3)}')
    for batch_pk, used in batch_use.items():
        b = batches.get(batch_pk)
        if b is None:
            violations.append('建议引用的批次不存在')
            continue
        net = b.qty - b.reserved_qty - b.frozen_qty
        total = used + existing_used.get(batch_pk, ZERO)
        if total > net + EPS:
            violations.append(f'批次 {b.batch_no} 超分配：{dstr(total)} > 净可分 {dstr(net)}')
    return violations


def _refresh_transfer_result(run, inputs, rules):
    """基于当前建议行重算子运行结果 JSON 指标/明细（保留目标/既有覆盖等基线）。"""
    result = deepcopy(run.result)
    targets_base = result.get('targets', [])
    suggestions = list(run.suggestions.select_related('zone', 'sku', 'source_node', 'target_node', 'route', 'trip', 'second_trip').order_by('pk'))
    sug_rows = []
    segments = []
    trip_agg = {}
    for sug in suggestions:
        qty = sug.qty
        src_batch = next((b for b in inputs['batches'] if b.node_id == sug.source_node_id and b.sku_id == sug.sku_id and b.batch_no == sug.batch_no), None)
        if src_batch is None:
            src_batch = type('B', (), {'node': sug.source_node, 'temp_zone': sug.sku.temp_zone})()
        segs = _segments(inputs, sug.route or sug.trip.route, sug.trip, src_batch,
                         {'target_node_code': sug.target_node.code}, qty, sug.weight_kg, sug.volume_m3, second_trip=sug.second_trip)
        segments.extend(segs)
        sug_rows.append({'pk': sug.pk, 'zone_code': sug.zone.code, 'sku_code': sug.sku.code, 'batch_no': sug.batch_no,
                         'source_code': sug.source_node.code, 'target_node_code': sug.target_node.code,
                         'route_code': sug.route.code if sug.route else '', 'route_type': sug.route.route_type if sug.route else '',
                         'trip_code': sug.trip.trip_code, 'second_trip_code': sug.second_trip.trip_code if sug.second_trip else '',
                         'qty': dstr(qty), 'weight_kg': dstr(sug.weight_kg),
                         'volume_m3': dstr(sug.volume_m3), 'arrival_time': _ls(sug.arrival_time),
                         'is_on_time': sug.is_on_time, 'supply_status': sug.supply_status,
                         'source_priority': sug.source_priority, 'target_date': sug.target_date.isoformat() if sug.target_date else '',
                         'due_time': _ls(sug.due_time), 'status': sug.status, 'reason': sug.reason})
        ta = trip_agg.setdefault(sug.trip_id, {'kg': ZERO, 'm3': ZERO, 'tasks': []})
        ta['kg'] += sug.weight_kg; ta['m3'] += sug.volume_m3
        ta['tasks'].append({'trip_code': sug.trip.trip_code, 'sku_code': sug.sku.code, 'qty': dstr(qty)})
        if sug.second_trip_id:
            tb = trip_agg.setdefault(sug.second_trip_id, {'kg': ZERO, 'm3': ZERO, 'tasks': []})
            tb['kg'] += sug.weight_kg; tb['m3'] += sug.volume_m3
            tb['tasks'].append({'trip_code': sug.second_trip.trip_code, 'sku_code': sug.sku.code, 'qty': dstr(qty)})
    total_target = sum((to_dec(t['target_qty']) for t in targets_base), ZERO)
    existing_on = sum((to_dec(t['existing_ontime']) for t in targets_base), ZERO)
    existing_del = sum((to_dec(t['existing_delayed']) for t in targets_base), ZERO)
    new_on = sum((s.qty for s in suggestions if s.is_on_time), ZERO)
    new_del = sum((s.qty for s in suggestions if not s.is_on_time), ZERO)
    suggested = new_on + new_del
    unmet = max(ZERO, total_target - existing_on - existing_del - suggested)
    rate = ((existing_on + new_on) / total_target * 100) if total_target > 0 else ZERO
    result['suggestions'] = sug_rows
    result['segments'] = segments
    trip_loads = []
    for trip in sorted(inputs['trips'], key=lambda t: (t.depart_time, t.trip_code)):
        enabled, vstatus, vmax_kg, vmax_m3 = _vehicle_state(inputs, trip.vehicle)
        cap_kg = min(trip.capacity_kg, vmax_kg); cap_m3 = min(trip.capacity_m3, vmax_m3)
        ta = trip_agg.get(trip.pk, {'kg': ZERO, 'm3': ZERO, 'tasks': []})
        used_kg = trip.occupied_kg + ta['kg']; used_m3 = trip.occupied_m3 + ta['m3']
        trip_loads.append({'trip_code': trip.trip_code, 'route_code': trip.route.code, 'route_type': trip.route.route_type,
                           'vehicle_code': trip.vehicle.code, 'depart': _ls(trip.depart_time), 'arrival': _ls(trip.arrival_time),
                           'capacity_kg': dstr(cap_kg), 'capacity_m3': dstr(cap_m3),
                           'occupied_existing_kg': dstr(trip.occupied_kg), 'occupied_existing_m3': dstr(trip.occupied_m3),
                           'used_kg': dstr(used_kg), 'used_m3': dstr(used_m3),
                           'remaining_kg': dstr(max(ZERO, cap_kg - used_kg)), 'remaining_m3': dstr(max(ZERO, cap_m3 - used_m3)),
                           'weight_load_pct': dstr(((used_kg / cap_kg * 100) if cap_kg > 0 else ZERO).quantize(Decimal('0.01'))),
                           'tasks': ta['tasks']})
    result['trip_loads'] = trip_loads
    result['reconciliation'] = {
        'total_target': dstr(total_target), 'existing_ontime': dstr(existing_on), 'existing_delayed': dstr(existing_del),
        'pre_net_requirement': dstr(total_target - existing_on), 'suggested_total': dstr(suggested),
        'executable_total': dstr(suggested), 'new_ontime': dstr(new_on), 'new_delayed': dstr(new_del),
        'on_time_satisfied': dstr(existing_on + new_on), 'delayed_satisfied': dstr(existing_del + new_del),
        'final_unmet': dstr(unmet), 'satisfaction_rate': dstr(rate.quantize(Decimal('0.01'))),
        'equation_ok': (existing_on + new_on + existing_del + new_del + unmet) == total_target,
    }
    result['metrics'] = [
        {'label': '总需求/阶段目标', 'value': dstr(total_target)}, {'label': '既有供给按期覆盖', 'value': dstr(existing_on)},
        {'label': '调拨前净需求', 'value': dstr(total_target - existing_on)}, {'label': '建议调拨量', 'value': dstr(suggested)},
        {'label': '可执行调拨量', 'value': dstr(suggested)}, {'label': '按期新增覆盖', 'value': dstr(new_on)},
        {'label': '延期新增覆盖', 'value': dstr(new_del)}, {'label': '最终未满足量', 'value': dstr(unmet)},
        {'label': '按期满足率(%)', 'value': dstr(rate.quantize(Decimal('0.01')))},
    ]
    # target existing detail rows remain; exceptions freeze added exceptions from run DB? keep JSON exceptions plus DB exceptions later
    ex_rows = []
    for e in run.exceptions.select_related('trip'):
        ex_rows.append({'reason_code': e.reason_code, 'reason_text': e.reason_text, 'object_type': e.object_type,
                        'object_key': e.object_key, 'business_qty': dstr(e.business_qty) if e.business_qty is not None else '',
                        'adjustment_action': e.adjustment_action, 'trip_code': e.trip.trip_code if e.trip else '',
                        'sku_code': '', 'zone_code': '', 'batch_no': '', 'severity': e.severity})
    result['exceptions'] = ex_rows
    return result


@transaction.atomic
def confirm_transfer_run(run):
    if is_transfer_stale(run):
        raise TransferStateError('调拨运行已过期，不允许确认')
    if TransferRun.objects.filter(parent_run=run).exists():
        raise TransferStateError('该调拨运行已被调整版本替代，不允许确认旧版本')
    if run.status == '已确认':
        return run
    violations = validate_transfer_run(run)
    if violations:
        raise TransferStateError('调拨方案未通过全量硬校验，不允许确认：' + '；'.join(violations[:3]))
    run.status = '已确认'
    run.confirmed_at = timezone.now()
    run.save(update_fields=['status', 'confirmed_at'])
    return run


@transaction.atomic
def apply_transfer_adjustment(run, suggestion, data, reason, operator='计划员（本地演示）'):
    if is_transfer_stale(run):
        raise TransferStateError('调拨运行已过期，请重新生成后再调整')
    if run.status == '已确认':
        raise TransferStateError('调拨运行已确认，不允许再调整')
    if run.adjusted_runs.exists():
        raise TransferStateError('该运行已有后续调整版本，请在最新版本上继续调整')
    if suggestion.run_id != run.pk:
        raise TransferStateError('建议不属于该调拨运行')
    reason = (reason or '').strip()
    if not reason:
        raise TransferStateError('必须填写调整原因')
    inputs = load_transfer_inputs(data_version=run.data_version)
    rules = inputs['rules']
    parent_sugs = list(run.suggestions.select_related('zone', 'sku', 'source_node', 'target_node', 'route', 'trip', 'second_trip').order_by('pk'))
    parent_idx = next((i for i, s in enumerate(parent_sugs) if s.pk == suggestion.pk), None)
    if parent_idx is None:
        raise TransferStateError('建议不属于该调拨运行')
    seq = run.adjusted_runs.count() + 1
    child_hash = hashlib.sha256(f'{run.input_hash}|adj:{run.pk}:{seq}'.encode()).hexdigest()
    child = TransferRun.objects.create(
        data_version=run.data_version, scenario_id=run.scenario_id, run_type='调拨', stage=run.stage,
        input_revision=run.input_revision, selected_demand_version_id=run.selected_demand_version_id,
        rule_version=run.rule_version, input_hash=child_hash, snapshot=run.snapshot,
        master_snapshot=run.master_snapshot, result=deepcopy(run.result), assumptions=run.assumptions,
        warnings=run.warnings, status='草稿', parent_run=run)
    child_sugs = []
    pk_map = {}
    for s in parent_sugs:
        ns = TransferSuggestion.objects.create(
            data_version=s.data_version, run=child, zone=s.zone, target_node=s.target_node, source_node=s.source_node,
            route=s.route, trip=s.trip, second_trip=s.second_trip, sku=s.sku, batch_no=s.batch_no, target_date=s.target_date, due_time=s.due_time,
            qty=s.qty, weight_kg=s.weight_kg, volume_m3=s.volume_m3, is_on_time=s.is_on_time,
            supply_status=s.supply_status, source_priority=s.source_priority, arrival_time=s.arrival_time,
            status=s.status, reason=s.reason, rule_version=s.rule_version)
        child_sugs.append(ns); pk_map[s.pk] = ns
    # clone exceptions (without suggestion link mapping complexity)
    for e in run.exceptions.all():
        TransferException.objects.create(
            data_version=e.data_version, run=child, object_type=e.object_type, object_key=e.object_key,
            business_qty=e.business_qty, adjustment_action=e.adjustment_action, trip=e.trip,
            reason_code=e.reason_code, reason_text=e.reason_text, severity=e.severity, data_nature=e.data_nature)
    for adj in run.adjustments.select_related('suggestion').order_by('pk'):
        TransferAdjustment.objects.create(
            run=child, suggestion=pk_map.get(adj.suggestion_id) if adj.suggestion_id else None, action=adj.action,
            before_data=adj.before_data, after_data=adj.after_data, reason=adj.reason, created_by=adj.created_by)
    target = child_sugs[parent_idx]
    before_data = {'qty': dstr(target.qty), 'batch_no': target.batch_no,
                   'trip_code': target.trip.trip_code if target.trip else '',
                   'route_code': target.route.code if target.route else ''}
    action = data.get('action') or '调整方案'
    if action == '取消建议':
        target.qty = ZERO
        target.status = '已取消'
    else:
        if 'qty' in data and data.get('qty') not in (None, ''):
            q = Decimal(str(data['qty']))
            if q <= 0 or q != q.to_integral_value():
                raise TransferStateError('调整数量必须为正整数箱')
            target.qty = q
        if data.get('batch_no'):
            target.batch_no = str(data['batch_no']).strip()
        if data.get('trip_id'):
            trip = TransportTrip.objects.select_related('route', 'vehicle').filter(pk=data['trip_id'], data_version=run.data_version).first()
            if trip is None:
                raise TransferStateError('调整车次不存在')
            target.trip = trip
            target.route = trip.route
            target.second_trip = None
        if data.get('route_id'):
            route = TransportRoute.objects.filter(pk=data['route_id']).first()
            if route is None:
                raise TransferStateError('调整路线不存在')
            if target.trip and target.trip.route_id != route.pk:
                raise TransferStateError('调整路线与所选车次路线不一致')
            target.route = route
        target.status = '已调整'
        # recompute derived
        trip = target.trip
        if trip:
            final_trip = target.second_trip or trip
            target.arrival_time = _dt(final_trip.arrival_time)
            if target.due_time:
                target.is_on_time = target.arrival_time <= _dt(target.due_time)
        prof = _profile(inputs, target.sku_id)
        target.weight_kg = target.qty * prof.gross_weight_kg
        target.volume_m3 = target.qty * prof.box_volume_m3
        batch = next((b for b in inputs['batches'] if b.node_id == target.source_node_id and b.sku_id == target.sku_id and b.batch_no == target.batch_no), None)
        if batch is not None:
            _av, sup = _batch_available(batch)
            target.supply_status = sup
    target.reason = (target.reason + f'；调整：{reason}')[:200]
    target.save()
    after_data = {'qty': dstr(target.qty), 'batch_no': target.batch_no,
                  'trip_code': target.trip.trip_code if target.trip else '',
                  'route_code': target.route.code if target.route else ''}
    result = _refresh_transfer_result(child, inputs, rules)
    child.result = result
    child.save(update_fields=['result'])
    violations = validate_transfer_run(child)
    if violations:
        raise TransferStateError('调拨调整违反硬约束，已拒绝：' + '；'.join(violations[:3]))
    return TransferAdjustment.objects.create(
        run=child, suggestion=target, action=action, before_data=before_data, after_data=after_data,
        reason=reason[:300], created_by=operator)
