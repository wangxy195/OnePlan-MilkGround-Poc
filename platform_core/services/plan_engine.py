"""DEV-02 结构化计划计算引擎（规则版本 DEV02-1.0，GAP 补齐版）。

所有数量、产能、清洗换线、包材与冻结占用均来自场景专属数据版本中的结构化业务数据，
参数口径来自 `BusinessRule(rule_version='DEV02-1.0')`；不读取 `poc.Scenario.inputs`，
不使用旧引擎 `poc.engine` 的硬编码常量，也不使用隐藏默认值：
缺少必需规则/必需业务数据时直接报错（PlanInputError），不冒充计算结果。

GAP 补齐能力：
- 日/周/月需求显式拆分（DemandSplitProfile/Weight），不默认平均拆分；周期重叠报错，
  互斥版本只选一个；预测与已包含订单去重。
- S&OP 日/周时间序列净算：期初库存、确认供给、计划供给、期末库存、净需求、按期满足、
  按期缺口与满足率；库存余额跨周期结转。
- 物料按工厂隔离、支持供应单据行/批次/可用时间；同厂共享余额，禁止跨厂共享与负库存。
- 产能支持箱/h、kg/h、t/h；多 SKU 共享产线按统一工时扣减；区分额定产能与班次实际可用工时。
- 半成品组批（起做量/最大组批量/连续生产/收率/数量守恒）与多规格分装比例约束，
  半成品生产占用同一产线工时，禁止两个 SKU 分别计算共享半成品后相加。
- 质量放行：区分生产完成时间、预计放行时间、可用供给时间与需求交期，输出按期/延期/未满足。
- 全量复校：人工调整与确认前校验冻结锁定、班次产能、物料不超分、半成品比例与组批约束。
"""
from calendar import monthrange
import copy
import hashlib
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING, ROUND_HALF_UP
import math

from django.db import transaction
from django.utils import timezone

from .run_selection import active_first, reactivate

from ..models import (
    PlanRun, PlanResult, SupplyGap, PlanAdjustment, SemiBatchPlan, DemandVersion, DemandLine,
    Uom, SKU, ProductionLine, Factory, DataVersion,
)
from .plan_inputs import (
    RULE_VERSION, PlanInputError, load_rules, load_scenario_inputs, snapshot_payload,
    master_payload, payload_hash,
)

ZERO = Decimal('0')
HOURS = Decimal('3600')
EPS = Decimal('0.0001')
EPS_RATIO = Decimal('0.005')


class PlanStateError(ValueError):
    """计划运行状态不允许当前操作（过期/已确认/违反硬约束等）。"""


def dstr(value):
    if value is None:
        return ''
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    text = format(value.normalize(), 'f')
    if text in ('-0', ''):
        return '0'
    return text


def to_dec(value):
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def fmt_pct(numerator, denominator):
    if denominator == 0:
        return Decimal('0')
    return (numerator / denominator * 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def _local_str(value):
    if value is None:
        return ''
    try:
        return timezone.localtime(value).strftime('%Y-%m-%d %H:%M')
    except Exception:  # noqa: BLE001
        return value.isoformat()


def _aware(dt):
    if dt is None:
        return None
    if timezone.is_naive(dt):
        return timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def dedupe_key(doc_no, line_no, batch_no, sku_id):
    """冻结产出与确认供给去重键：单据号 + 单据行 + 批次 + SKU；仅空白键完全相同才视为同一产出。"""
    doc = (doc_no or '').strip()
    if not doc:
        return None
    return (doc, (line_no or '').strip(), (batch_no or '').strip(), sku_id)


def _end_of_day(day):
    return timezone.make_aware(datetime.combine(day, time(23, 59, 59)), timezone.get_current_timezone())


def _day_start(day):
    return timezone.make_aware(datetime.combine(day, time(0, 0, 0)), timezone.get_current_timezone())


def convert_qty(qty, from_uom, to_uom):
    """按 Uom 主数据换算数量；量纲/基准单位不一致时抛出 PlanInputError。"""
    qty = to_dec(qty)
    if from_uom.pk == to_uom.pk:
        return qty
    base_from = from_uom if from_uom.is_base else from_uom.base_uom
    base_to = to_uom if to_uom.is_base else to_uom.base_uom
    if base_from is None or base_to is None or base_from.pk != base_to.pk:
        raise PlanInputError(f'计量单位不可换算：{from_uom.code} → {to_uom.code}')
    value = qty * (Decimal('1') if from_uom.is_base else from_uom.factor)
    target_factor = Decimal('1') if to_uom.is_base else to_uom.factor
    if target_factor == 0:
        raise PlanInputError(f'计量单位 {to_uom.code} 换算系数为 0。')
    return value / target_factor


class Rules:
    """DEV02-1.0 规则集：必需规则缺失即报错；待确认规则不参与硬约束；
    演示假设规则仅在显式启用的演示场景（DataVersion.demo_rules_enabled）中可用。"""

    def __init__(self, rules, pending, demo_enabled=False):
        self.by_code = {r.code: r for r in rules}
        self.pending = list(pending)
        self.demo_enabled = bool(demo_enabled)
        self.used = {}
        self.warnings = [f'规则 {r.code}「{r.name}」状态为“待确认”，未作为硬约束使用。' for r in self.pending]

    def require(self, code):
        rule = self.by_code.get(code)
        if not rule:
            raise PlanInputError(f'缺少必需规则 {code}（规则版本 {RULE_VERSION}）；禁止使用隐藏默认值。')
        if rule.confirmation_status == '演示假设' and not self.demo_enabled:
            raise PlanInputError(
                f'规则 {code}「{rule.name}」为演示假设，仅可在显式启用演示规则的演示场景中使用；'
                f'已确认规则才可用于正式场景。')
        self.used[code] = {
            'code': rule.code, 'name': rule.name, 'param': rule.param_value, 'unit': rule.unit,
            'status': rule.confirmation_status, 'constraint_type': rule.constraint_type,
            'is_assumption': rule.confirmation_status != '已确认',
            'description': rule.description,
        }
        return rule

    def dec(self, code):
        rule = self.require(code)
        try:
            return Decimal(rule.param_value.strip())
        except Exception as exc:  # noqa: BLE001
            raise PlanInputError(f'规则 {code} 参数值“{rule.param_value}”不是有效数值。') from exc

    def assumptions(self):
        return [self.used[k] for k in sorted(self.used)]


def load_rule_set(demo_enabled=False):
    rules, pending = load_rules(RULE_VERSION)
    return Rules(rules, pending, demo_enabled=demo_enabled)


def _kg_uom():
    u = Uom.objects.filter(code='KG').first()
    if u is None:
        raise PlanInputError('缺少 KG 计量单位，无法进行重量产能换算。')
    return u


def cap_rate_boxes(cap, sku):
    """将 LineCapacity 额定产能换算为该 SKU 的箱/小时。

    支持产能单位：箱/h（数量量纲）以及 kg/h、t/h（重量量纲，通过 SKU.net_weight_g 换算箱重）。
    未配置 capacity_rate/rate_uom 时使用显式 rated_boxes_per_hour；均为空/0 时返回 0。
    """
    if cap.capacity_rate is not None and cap.rate_uom is not None:
        rate_uom = cap.rate_uom
        if rate_uom.dimension == '数量':
            return convert_qty(cap.capacity_rate, rate_uom, sku.base_uom)
        if rate_uom.dimension == '重量':
            kg = convert_qty(cap.capacity_rate, rate_uom, _kg_uom())
            if not sku.net_weight_g or sku.net_weight_g <= 0:
                raise PlanInputError(f'SKU {sku.code} 缺少净含量，无法按重量产能（{rate_uom.code}/h）折算箱/小时。')
            return kg * Decimal('1000') / sku.net_weight_g
        raise PlanInputError(f'产能单位量纲不受支持：{rate_uom.code}')
    if cap.rated_boxes_per_hour and cap.rated_boxes_per_hour > 0:
        return cap.rated_boxes_per_hour
    return ZERO


def _active_release_params(inputs, rules):
    """返回 (生效放行参数列表, 全部展示行)。已确认始终生效；演示假设仅演示场景生效；待确认不生效。"""
    demo = bool(inputs.get('demo_rules_enabled'))
    active, display = [], []
    for p in inputs['release_params']:
        is_active = p.confirmation_status == '已确认' or (demo and p.confirmation_status == '演示假设')
        row = {
            'param_name': p.param_name, 'param_value': p.param_value, 'unit': p.unit,
            'confirmation_status': p.confirmation_status, 'sku': p.sku.code if p.sku else '全部',
            'sku_id': p.sku_id, 'applied_as_hard_constraint': p.confirmation_status == '已确认',
            'active_in_calc': is_active,
        }
        display.append(row)
        if is_active:
            active.append((p, row))
    return active, display


def _release_lag_hours(inputs, rules, sku_id):
    active, _display = _active_release_params(inputs, rules)
    candidates = [p for p, _ in active if p.param_name == '放行检验时长' and p.sku_id in (sku_id, None)]
    if not candidates:
        return None, None
    candidates.sort(key=lambda p: 0 if p.sku_id == sku_id else 1)
    p = candidates[0]
    try:
        hours = Decimal(p.param_value.strip())
    except Exception as exc:  # noqa: BLE001
        raise PlanInputError(f'放行参数 {p.param_name} 的值“{p.param_value}”不是有效小时数。') from exc
    if hours < 0:
        raise PlanInputError(f'放行参数 {p.param_name} 不能为负。')
    return hours, p


# ---------------------------------------------------------------------------
# 需求规范化（月/周/日、拆分、去重、互斥版本）
# ---------------------------------------------------------------------------
def resolve_demand_version(inputs, selected_demand_version_id=None):
    published = sorted([v for v in inputs['demand_versions'] if v.status == '已发布'],
                       key=lambda v: (v.version_no, v.pk))
    if selected_demand_version_id:
        wanted = next((v for v in inputs['demand_versions'] if str(v.pk) == str(selected_demand_version_id)), None)
        if wanted is None:
            raise PlanInputError('选定需求版本不存在或不属于当前数据版本。')
        return wanted, published
    return (published[-1] if published else None), published


def _version_weights(inputs, profile):
    weights = {}
    for w in inputs['split_weights']:
        if w.profile_id == profile.pk:
            weights[w.bucket] = Decimal(w.weight)
    return weights


def _expand_line(line, profile_lookup, warnings, cycle_start, cycle_end):
    """将单条需求行展开为 {date: qty} 日需求。月/周粒度必须配置显式拆分规则，不默认平均拆分。"""
    start = line.demand_date
    granularity = line.granularity
    if granularity == '日':
        if line.period_end and line.period_end != start:
            raise PlanInputError(f'日需求行 {line.pk} 的周期结束日期与需求日期不一致。')
        periods = [(start, start)]
    elif granularity in ('周', '月'):
        if line.period_end:
            end = line.period_end
        elif granularity == '周':
            end = start + timedelta(days=6)
        else:
            end = date(start.year, start.month, monthrange(start.year, start.month)[1])
        if end < start:
            raise PlanInputError(f'需求行 {line.pk} 周期结束早于开始日期。')
        periods = [(start, end)]
    else:
        raise PlanInputError(f'未知需求粒度：{granularity}')

    result = {}
    for p_start, p_end in periods:
        if granularity == '日':
            result[p_start] = result.get(p_start, ZERO) + to_dec(line.quantity)
            continue
        profile = line.split_profile or line.demand_version.split_profile
        if profile is None:
            raise PlanInputError(
                f'需求行 {line.pk} 为{granularity}粒度但没有显式拆分规则（DemandSplitProfile），禁止默认平均拆分。')
        expected_basis = '周' if granularity == '周' else '月'
        if profile.basis != expected_basis:
            raise PlanInputError(f'需求行 {line.pk} 粒度 {granularity} 与拆分规则基准 {profile.basis} 不一致。')
        weights = _version_weights(profile_lookup['inputs'], profile)
        day_weights = []
        days = (p_end - p_start).days + 1
        for offset in range(days):
            day = p_start + timedelta(days=offset)
            bucket = day.isoweekday() if granularity == '周' else day.day
            if bucket not in weights:
                raise PlanInputError(f'拆分规则 {profile.code} 缺少第 {bucket} 个权重（需求行 {line.pk}）。')
            w = weights[bucket]
            if w < 0:
                raise PlanInputError(f'拆分规则 {profile.code} 权重不能为负。')
            day_weights.append((day, w))
        total_weight = sum((w for _d, w in day_weights), ZERO)
        if total_weight <= 0:
            raise PlanInputError(f'拆分规则 {profile.code} 在周期内权重合计为 0，无法拆分需求行 {line.pk}。')
        total_qty = to_dec(line.quantity)
        nonzero = [(d, w) for d, w in day_weights if w > 0]
        if line.sku.base_uom.code == 'BOX':
            # 整箱不可拆分：按 R-S-005 最大余数法取整，保持总需求守恒
            if total_qty != total_qty.to_integral_value():
                raise PlanInputError(f'整箱 SKU 需求行 {line.pk} 数量 {dstr(total_qty)} 必须为整数箱才能按显式规则拆分。')
            raw = [(day, total_qty * w / total_weight) for day, w in nonzero]
            floors = [(day, q.to_integral_value(rounding=ROUND_FLOOR), q - q.to_integral_value(rounding=ROUND_FLOOR)) for day, q in raw]
            units = int(total_qty - sum((f for _d, f, _r in floors), ZERO))
            ranked = sorted(range(len(floors)), key=lambda i: (-floors[i][2], floors[i][0]))
            add = {i: 0 for i in range(len(floors))}
            for i in ranked[:max(0, units)]:
                add[i] = 1
            for i, (day, base, _rem) in enumerate(floors):
                result[day] = result.get(day, ZERO) + base + add[i]
        else:
            remaining_qty = total_qty
            allocated = ZERO
            for idx, (day, w) in enumerate(nonzero):
                if idx == len(nonzero) - 1:
                    qty = remaining_qty - allocated
                else:
                    qty = (total_qty * w / total_weight).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                    allocated += qty
                result[day] = result.get(day, ZERO) + qty
    # 计划周期裁剪（仅统计周期内日期，周期外不重复计入）
    if cycle_start or cycle_end:
        clipped = ZERO
        for day in list(result):
            if (cycle_start and day < cycle_start) or (cycle_end and day > cycle_end):
                clipped += result.pop(day)
        if clipped > 0:
            warnings.append(
                f'需求行 {line.pk}（SKU {line.sku.code}）有 {dstr(clipped)} 落在计划周期外，已按周期裁剪且不计入需求。')
    return result


def normalize_demand(inputs, rules, selected_demand_version_id=None):
    rules.require('R-S-004')
    rules.require('R-S-005')
    selected, published = resolve_demand_version(inputs, selected_demand_version_id)
    warnings = []
    if selected and selected_demand_version_id and selected.status != '已发布':
        warnings.append(f'按指定版本计算：{selected.code} 状态为“{selected.status}”，不采用默认最新已发布版本。')
    if not selected_demand_version_id and len(published) > 1:
        skipped = ', '.join(v.code for v in published[:-1])
        warnings.append(f'存在多个已发布需求版本，按 R-S-004 仅采用最新版本 {selected.code}；未参与计算：{skipped}。')
    if selected is None:
        warnings.append('当前数据版本没有“已发布”的需求版本，需求按 0 处理（不读取草稿/归档/参考版本）。')
        return {
            'selected': None, 'rows': [], 'warnings': warnings, 'daily_by_key': {}, 'line_periods': [],
        }
    version = inputs['version']
    lines = [l for l in inputs['demand_lines'] if l.demand_version_id == selected.pk]
    # 周期重叠检查（禁止月/周/日需求重复累计）
    periods_by_key = {}
    active_lines = []
    for line in lines:
        if line.order_included_in_forecast and line.demand_kind in ('订单', '急单'):
            warnings.append(f'需求行 {line.pk}（{line.demand_kind}）已包含在预测中，不重复累计。')
            continue
        if line.sku.base_uom.code == 'BOX' and to_dec(line.quantity) != to_dec(line.quantity).to_integral_value():
            raise PlanInputError(f'整箱 SKU {line.sku.code} 需求行 {line.pk} 数量 {dstr(line.quantity)} 必须为整数箱（R-S-005）。')
        start = line.demand_date
        if line.granularity == '日':
            end = start
        elif line.period_end:
            end = line.period_end
        elif line.granularity == '周':
            end = start + timedelta(days=6)
        else:
            end = date(start.year, start.month, monthrange(start.year, start.month)[1])
        periods_by_key.setdefault((line.sku_id, line.node_id), []).append((start, end, line))
        active_lines.append(line)
    for key, periods in periods_by_key.items():
        periods_sorted = sorted(periods, key=lambda x: (x[0], x[1], x[2].pk))
        for i in range(1, len(periods_sorted)):
            prev_start, prev_end, prev_line = periods_sorted[i - 1]
            cur_start, cur_end, cur_line = periods_sorted[i]
            if cur_start <= prev_end:
                raise PlanInputError(
                    f'需求重复：需求行 {prev_line.pk} 与 {cur_line.pk} 周期重叠'
                    f'（{prev_start}~{prev_end} 与 {cur_start}~{cur_end}），禁止月/周/日重复累计。')
    lookup = {'inputs': inputs}
    aggregated = {}
    daily_rows = []
    cycle_start = version.cycle_start
    cycle_end = version.cycle_end
    for line in sorted(active_lines, key=lambda l: l.pk):
        daily = _expand_line(line, lookup, warnings, cycle_start, cycle_end)
        base_uom = line.sku.base_uom
        for day in sorted(daily):
            qty = daily[day]
            if qty == 0:
                continue
            qty_base = convert_qty(qty, line.uom, base_uom)
            if line.due_time and line.granularity == '日':
                due_dt = _aware(line.due_time)
            else:
                due_dt = _end_of_day(day)
            key = (line.sku_id, line.node_id, day)
            if key in aggregated:
                aggregated[key]['quantity'] += qty_base
                aggregated[key]['priority'] = min(aggregated[key]['priority'], line.priority)
            else:
                aggregated[key] = {
                    'sku': line.sku, 'node': line.node, 'day': day, 'quantity': qty_base,
                    'uom': base_uom, 'priority': line.priority, 'due_dt': due_dt,
                }
            daily_rows.append({
                'sku_code': line.sku.code, 'node_code': line.node.code, 'demand_date': day.isoformat(),
                'quantity': dstr(qty_base), 'uom': base_uom.code, 'source': line.source,
                'data_nature': line.data_nature, 'demand_kind': line.demand_kind,
                'adjust_type': line.adjust_type, 'granularity': line.granularity,
                'priority': line.priority, 'due_time': _local_str(due_dt),
            })
    return {
        'selected': selected, 'rows': daily_rows, 'warnings': warnings,
        'daily_by_key': aggregated,
    }


# ---------------------------------------------------------------------------
# S&OP 供需平衡（日明细 + 周度时间序列）
# ---------------------------------------------------------------------------
def compute_sop(inputs, rules, selected_demand_version_id=None):
    rules.require('R-S-001')
    rules.require('R-S-002')
    rules.require('R-S-003')
    rules.require('R-S-004')
    warnings = list(rules.warnings)
    norm = normalize_demand(inputs, rules, selected_demand_version_id)
    warnings.extend(norm['warnings'])
    selected = norm['selected']
    daily_by_key = norm['daily_by_key']

    version = inputs['version']
    supply_by_key = {}
    supply_detail = []
    frozen_keys = {dedupe_key(f.source_doc_no, f.source_line_no, f.batch_no, f.sku_id)
                   for f in inputs['frozen'] if dedupe_key(f.source_doc_no, f.source_line_no, f.batch_no, f.sku_id)}
    for item in inputs['inventory']:
        if item.release_status != '已放行':
            warnings.append(f'成品供给 {item.sku.code}@{item.node.code} {item.supply_type} 状态为“{item.release_status}”，未计入可用供给。')
            continue
        if version.decision_cutoff and item.decision_cutoff and _aware(item.decision_cutoff) > _aware(version.decision_cutoff):
            warnings.append(f'成品供给 {item.sku.code}@{item.node.code} 的决策截点晚于场景决策截点，已忽略。')
            continue
        base_uom = item.sku.base_uom
        qty = convert_qty(item.quantity, item.uom, base_uom)
        item_key = dedupe_key(item.source_doc_no, item.source_line_no, item.batch_no, item.sku_id)
        dedup = bool(item_key and item_key in frozen_keys)
        entry = {
            'pk': item.pk, 'sku_id': item.sku_id, 'node_id': item.node_id, 'sku_code': item.sku.code,
            'node_code': item.node.code, 'supply_type': item.supply_type, 'available_date': item.available_date,
            'quantity': qty, 'remaining': qty, 'priority': 0 if item.supply_type == '现货' else 1,
            'uom': base_uom.code, 'source_doc_no': item.source_doc_no,
            'source_line_no': item.source_line_no, 'batch_no': item.batch_no,
            'available_at': _aware(item.available_at) if item.available_at else None,
            'available_dt': _aware(item.available_at) if item.available_at else _end_of_day(item.available_date),
        }
        supply_by_key.setdefault((item.sku_id, item.node_id), []).append(entry)
        supply_detail.append({
            'sku_code': item.sku.code, 'node_code': item.node.code, 'supply_type': item.supply_type,
            'available_date': item.available_date.isoformat(), 'quantity': dstr(qty), 'uom': base_uom.code,
            'data_nature': item.data_nature, 'source_doc_no': item.source_doc_no,
            'source_line_no': item.source_line_no, 'batch_no': item.batch_no,
            'release_status': item.release_status, 'dedup_with_frozen': dedup,
        })

    keys = sorted(set(daily_by_key.keys()) | {(k[0], k[1], None) for k in []})
    key_pairs = sorted({(k[0], k[1]) for k in daily_by_key} | set(supply_by_key), key=lambda x: x)
    sku_map = {}
    node_map = {}
    for row in daily_by_key.values():
        sku_map[row['sku'].pk] = row['sku']
        node_map[row['node'].pk] = row['node']
    for item in inputs['inventory']:
        sku_map.setdefault(item.sku_id, item.sku)
        node_map.setdefault(item.node_id, item.node)

    balance_rows, gap_rows, weekly_rows = [], [], []
    total_demand = total_covered = ZERO
    spot_covered = confirmed_covered = ZERO
    for key in key_pairs:
        sku = sku_map.get(key[0])
        node = node_map.get(key[1])
        demands = {}
        priorities = {}
        due_map = {}
        for (sku_id, node_id, day), row in daily_by_key.items():
            if (sku_id, node_id) == key:
                demands[day] = row['quantity']
                priorities[day] = row['priority']
                due_map[day] = row['due_dt']
        supplies = supply_by_key.get(key, [])
        day_covered = {}
        for day in sorted(demands):
            need = demands[day]
            eligible = [s for s in supplies if s['available_dt'] <= due_map[day] and s['remaining'] > 0]
            eligible.sort(key=lambda s: (s['priority'], s['available_date'], s['pk']))
            available = sum((s['remaining'] for s in eligible), ZERO)
            covered = min(need, available)
            gap = need - covered
            left = covered
            for s in eligible:
                if left <= 0:
                    break
                take = min(s['remaining'], left)
                s['remaining'] -= take
                left -= take
                if s['supply_type'] == '现货':
                    spot_covered += take
                else:
                    confirmed_covered += take
            total_demand += need
            total_covered += covered
            day_covered[day] = covered
            uom_code = sku.base_uom.code if sku else 'BOX'
            balance_rows.append({
                'sku_id': key[0], 'sku_code': sku.code if sku else str(key[0]),
                'sku_name': sku.name if sku else '',
                'node_id': key[1], 'node_code': node.code if node else str(key[1]),
                'node_name': node.name if node else '',
                'gap_date': day.isoformat(), 'demand_qty': dstr(need), 'covered_qty': dstr(covered),
                'gap_qty': dstr(gap), 'uom': uom_code,
            })
            if gap > 0:
                reason = f'R-S-003：需求 {dstr(need)}，可用供给 {dstr(available)}，缺口 {dstr(gap)} {uom_code}'
                gap_rows.append({
                    'sku_id': key[0], 'sku_code': sku.code if sku else str(key[0]),
                    'node_id': key[1], 'node_code': node.code if node else str(key[1]),
                    'gap_date': day.isoformat(), 'gap_qty': dstr(gap), 'uom': uom_code,
                    'uom_id': sku.base_uom_id if sku else None, 'reason': reason,
                    'priority': priorities[day], 'due_time': _local_str(due_map[day]),
                })
        # 周度时间序列（周一为一周起点），库存余额跨周正确结转
        event_days = set(demands.keys()) | {s['available_date'] for s in supplies}
        if event_days:
            week_starts = sorted({d - timedelta(days=d.isoweekday() - 1) for d in event_days})
            # 按周模拟结转：用原始 supply rows（重新构造一份），按需求日期顺序消耗
            sim_supplies = []
            for s in supplies:
                sim_supplies.append({**s, 'remaining': s['quantity']})
            pool = []
            for wk in week_starts:
                wk_end = wk + timedelta(days=6)
                opening = sum((s['remaining'] for s in pool), ZERO)
                week_supplies = [s for s in sim_supplies if wk <= s['available_date'] <= wk_end]
                for s in week_supplies:
                    pool.append(s)
                spot_week = sum((s['quantity'] for s in week_supplies if s['supply_type'] == '现货'), ZERO)
                confirmed_week = sum((s['quantity'] for s in week_supplies if s['supply_type'] != '现货'), ZERO)
                week_supply_total = spot_week + confirmed_week
                week_days = [d for d in sorted(demands) if wk <= d <= wk_end]
                demand_week = sum((demands[d] for d in week_days), ZERO)
                satisfied_week = ZERO
                for d in week_days:
                    need = demands[d]
                    eligible = [s for s in pool if s.get('available_dt', _end_of_day(s['available_date'])) <= due_map[d] and s['remaining'] > 0]
                    eligible.sort(key=lambda s: (s['priority'], s['available_date'], s['pk']))
                    avail = sum((s['remaining'] for s in eligible), ZERO)
                    take = min(need, avail)
                    left = take
                    for s in eligible:
                        if left <= 0:
                            break
                        m = min(s['remaining'], left)
                        s['remaining'] -= m
                        left -= m
                    satisfied_week += take
                ending = opening + week_supply_total - satisfied_week
                net_req = max(ZERO, demand_week - opening - week_supply_total)
                on_time_gap = demand_week - satisfied_week
                weekly_rows.append({
                    'sku_code': sku.code if sku else str(key[0]), 'sku_name': sku.name if sku else '',
                    'node_code': node.code if node else str(key[1]),
                    'week_start': wk.isoformat(), 'week_end': wk_end.isoformat(),
                    'opening_inventory': dstr(opening), 'demand_qty': dstr(demand_week),
                    'spot_supply': dstr(spot_week), 'confirmed_supply': dstr(confirmed_week), 'planned_supply': '0',
                    'ending_inventory': dstr(max(ZERO, ending)), 'net_requirement': dstr(net_req),
                    'on_time_satisfied': dstr(satisfied_week), 'on_time_gap': dstr(on_time_gap),
                    'satisfaction_rate': dstr(fmt_pct(satisfied_week, demand_week)),
                    'uom': sku.base_uom.code if sku else 'BOX',
                })

    total_gap = total_demand - total_covered
    metrics = [
        {'label': '总需求', 'value': dstr(total_demand)},
        {'label': '按期覆盖', 'value': dstr(total_covered)},
        {'label': '缺口合计', 'value': dstr(total_gap)},
        {'label': '缺口行数', 'value': str(len(gap_rows))},
        {'label': '覆盖率(%)', 'value': dstr(fmt_pct(total_covered, total_demand))},
    ]
    result = {
        'selected_demand_version': ({
            'id': selected.pk, 'code': selected.code, 'name': selected.name, 'version_no': selected.version_no,
            'granularity': selected.granularity, 'demand_type': selected.demand_type,
        } if selected else None),
        'demand_rows': norm['rows'],
        'supply_detail': supply_detail,
        'balance_rows': balance_rows,
        'gap_rows': gap_rows,
        'weekly_rows': weekly_rows,
        'metrics': metrics,
        'coverage_breakdown': {
            'spot_covered': dstr(spot_covered), 'confirmed_covered': dstr(confirmed_covered),
            'total_covered': dstr(total_covered),
        },
        'raw': {'total_demand': dstr(total_demand), 'total_covered': dstr(total_covered), 'total_gap': dstr(total_gap)},
    }
    return result, warnings


def diff_demand_versions(version_a, version_b):
    """比较同一数据版本内两个需求版本（仅用于差异分析，不参与计划计算）。
    支持日/周/月粒度：通过显式拆分规则展开到日；差异按日汇总，并识别提前/延期。"""
    inputs = load_scenario_inputs(data_version=version_a.data_version)

    def load(version):
        rules = Rules([], [], demo_enabled=True)
        aggregated = {}
        warnings = []
        lines = list(version.lines.select_related('sku', 'node', 'uom', 'split_profile'))
        for line in lines:
            if line.order_included_in_forecast and line.demand_kind in ('订单', '急单'):
                continue
            daily = _expand_line(line, {'inputs': inputs}, warnings, None, None)
            for day, qty in daily.items():
                qty_base = convert_qty(qty, line.uom, line.sku.base_uom)
                key = (line.sku.code, line.node.code, day.isoformat())
                aggregated[key] = aggregated.get(key, ZERO) + qty_base
        return aggregated

    a, b = load(version_a), load(version_b)
    rows = []
    for key in sorted(set(a) | set(b)):
        qa, qb = a.get(key, ZERO), b.get(key, ZERO)
        delta = qb - qa
        if key not in a:
            change = '新增'
        elif key not in b:
            change = '取消'
        elif delta > 0:
            change = '增加'
        elif delta < 0:
            change = '减少'
        else:
            change = '不变'
        rows.append({'sku_code': key[0], 'node_code': key[1], 'demand_date': key[2],
                     'qty_a': dstr(qa), 'qty_b': dstr(qb), 'delta': dstr(delta), 'change': change})
    total_a = sum(a.values(), ZERO)
    total_b = sum(b.values(), ZERO)
    adjust_summary = {}
    for line in list(version_b.lines.all()):
        adjust_summary[line.adjust_type] = adjust_summary.get(line.adjust_type, 0) + 1
    return {
        'rows': rows,
        'total_a': dstr(total_a), 'total_b': dstr(total_b), 'delta': dstr(total_b - total_a),
        'changed_rows': sum(1 for r in rows if r['change'] != '不变'),
        'adjust_summary': adjust_summary,
    }


# ---------------------------------------------------------------------------
# MPS 主生产计划
# ---------------------------------------------------------------------------
def _index_capacities(capacities):
    def get_cap(line_id, sku_id, plan_date):
        specific = [c for c in capacities if c.line_id == line_id and c.sku_id == sku_id
                    and c.effective_from <= plan_date <= c.effective_to]
        if specific:
            return sorted(specific, key=lambda c: c.effective_from)[-1]
        generic = [c for c in capacities if c.line_id == line_id and c.sku_id is None
                   and c.effective_from <= plan_date <= c.effective_to]
        if generic:
            return sorted(generic, key=lambda c: c.effective_from)[-1]
        return None
    return get_cap


def _changeover_minutes(changeover_rows, line_id, from_sku_id, to_sku_id, rules):
    def pick(f, t):
        for row in changeover_rows:
            if row.line_id == line_id and row.from_sku_id == f and row.to_sku_id == t:
                return row
        return None
    for f, t in [(from_sku_id, to_sku_id), (None, to_sku_id), (from_sku_id, None), (None, None)]:
        row = pick(f, t)
        if row is not None:
            return (row.cleaning_minutes or 0) + (row.changeover_minutes or 0), 'ChangeoverRule'
    if from_sku_id is None or to_sku_id is None or from_sku_id == to_sku_id:
        return 0, '同SKU无换线'
    minutes = rules.dec('R-M-006')
    return int(minutes), 'R-M-006 默认清洗换线分钟'


def _min_batch_for(min_batch_rows, sku_id, line_id):
    specific = [r for r in min_batch_rows if r.sku_id == sku_id and r.line_id == line_id]
    if specific:
        return specific[0]
    generic = [r for r in min_batch_rows if r.sku_id == sku_id and r.line_id is None]
    if generic:
        return generic[0]
    return None


class MaterialLedger:
    """按工厂隔离的关键物料批次台账：同厂多 SKU 共享余额，跨厂不共享；按可用时间生效。"""

    def __init__(self, inputs, skus, usage_by_sku, warnings):
        self.warnings = warnings
        self.usage_by_sku = usage_by_sku
        self.batches = {}   # (factory_id, material_code) -> list of batch dict
        self.names = {}
        self.usage_uom = {}
        for usage in inputs['material_usage']:
            self.usage_uom.setdefault(usage.material_code, usage.uom)
            self.names[usage.material_code] = usage.material_name
        self.missing_inventory = set()
        for inv in inputs['material_inventory']:
            if inv.factory_id is None:
                warnings.append(f'物料库存 {inv.material_code} 批次 {inv.batch_no or inv.pk} 未指定工厂，按规则不参与任何工厂共享余额。')
                continue
            target_uom = self.usage_uom.get(inv.material_code)
            if target_uom is None:
                qty = to_dec(inv.available_qty)
            else:
                qty = convert_qty(inv.available_qty, inv.uom, target_uom)
            at = inv.available_at or inv.expected_arrival
            at = _aware(at) if at else None
            self.batches.setdefault((inv.factory_id, inv.material_code), []).append({
                'pk': inv.pk, 'factory_id': inv.factory_id, 'factory_code': inv.factory.code if inv.factory else '',
                'material_code': inv.material_code, 'batch_no': inv.batch_no or f'B{inv.pk}',
                'doc_no': inv.doc_no, 'line_no': inv.line_no, 'available_at': at,
                'available': qty, 'remaining': qty, 'frozen_used': ZERO, 'planned_used': ZERO,
            })
            self.available_from_start = True

    def _eligible(self, factory_id, code, at_time):
        rows = self.batches.get((factory_id, code), [])
        return [b for b in rows if b['available_at'] is None or b['available_at'] <= at_time]

    def limit_for(self, factory_id, sku_id, at_time):
        usages = self.usage_by_sku.get(sku_id, [])
        if not usages:
            return None
        limits = []
        for usage in usages:
            if usage.qty_per_unit <= 0:
                continue
            total = sum((b['remaining'] for b in self._eligible(factory_id, usage.material_code, at_time)), ZERO)
            limits.append((total / usage.qty_per_unit).to_integral_value(rounding=ROUND_FLOOR))
        if not limits:
            return None
        return min(limits)

    def consume(self, factory_id, sku_id, qty, at_time):
        used = []
        shortfall = ZERO
        for usage in self.usage_by_sku.get(sku_id, []):
            need = qty * usage.qty_per_unit
            if need <= 0:
                continue
            batches = [b for b in self._eligible(factory_id, usage.material_code, at_time) if b['remaining'] > 0]
            batches.sort(key=lambda b: (b['available_at'] is None, b['available_at'] or at_time, b['pk']))
            for b in batches:
                if need <= 0:
                    break
                take = min(b['remaining'], need)
                b['remaining'] -= take
                b['planned_used'] += take
                used.append((b, take, 'planned_used'))
                need -= take
            if need > 0:
                shortfall += need
        return used, shortfall

    def consume_frozen(self, factory_id, sku_id, qty, at_time):
        used = []
        shortfall = ZERO
        for usage in self.usage_by_sku.get(sku_id, []):
            need = qty * usage.qty_per_unit
            if need <= 0:
                continue
            batches = [b for b in self._eligible(factory_id, usage.material_code, at_time) if b['remaining'] > 0]
            batches.sort(key=lambda b: (b['available_at'] is None, b['available_at'] or at_time, b['pk']))
            for b in batches:
                if need <= 0:
                    break
                take = min(b['remaining'], need)
                b['remaining'] -= take
                b['frozen_used'] += take
                used.append((b, take, 'frozen_used'))
                need -= take
            if need > 0:
                shortfall += need
                self.warnings.append(
                    f'冻结排产使工厂缺料：{usage.material_code} 缺口 {dstr(need)} {usage.uom.code}（SKU {sku_id}）。')
        return used, shortfall

    def undo(self, used):
        for b, take, bucket in used:
            b['remaining'] += take
            b[bucket] -= take

    def summary(self, factory_codes):
        rows = []
        for (factory_id, code), batches in sorted(self.batches.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            available = sum((b['available'] for b in batches), ZERO)
            frozen = sum((b['frozen_used'] for b in batches), ZERO)
            planned = sum((b['planned_used'] for b in batches), ZERO)
            rows.append({
                'factory_id': factory_id, 'factory_code': factory_codes.get(factory_id, str(factory_id)),
                'material_code': code, 'material_name': self.names.get(code, ''),
                'uom': self.usage_uom.get(code).code if self.usage_uom.get(code) else '',
                'available': dstr(available), 'frozen_used': dstr(frozen), 'planned_used': dstr(planned),
                'remaining': dstr(available - frozen - planned),
                'batches': [{
                    'batch_no': b['batch_no'], 'doc_no': b['doc_no'], 'line_no': b['line_no'],
                    'available_at': _local_str(b['available_at']) if b['available_at'] else '期初可用',
                    'available': dstr(b['available']), 'frozen_used': dstr(b['frozen_used']),
                    'planned_used': dstr(b['planned_used']), 'remaining': dstr(b['remaining']),
                } for b in batches],
            })
        return rows


def _semi_relations_enabled(relations):
    grouped = {}
    for rel in relations:
        if not rel.batch_planning_enabled:
            continue
        grouped.setdefault(rel.semi_finished_id, []).append(rel)
    return grouped


def _frozen_supply_entries(inputs, rules, slots, get_cap, warnings, skus):
    """冻结产出去重与放行/可用时间解析。去重键：单据号+单据行+批次+SKU。"""
    confirmed_keys = set()
    for item in inputs['inventory']:
        if item.release_status != '已放行':
            continue
        k = dedupe_key(item.source_doc_no, item.source_line_no, item.batch_no, item.sku_id)
        if k:
            confirmed_keys.add(k)
    cal_map = {(c.line_id, c.plan_date, c.shift_code): c for c in inputs['calendars']}
    entries = []
    for f in sorted(inputs['frozen'], key=lambda x: (x.plan_date, x.line_id, x.shift_code, x.pk)):
        sku = f.sku
        qty = convert_qty(f.frozen_qty, f.uom, sku.base_uom)
        cal = cal_map.get((f.line_id, f.plan_date, f.shift_code))
        completion = _aware(f.completion_time) if f.completion_time else (_aware(cal.end_time) if cal else None)
        lag, _p = _release_lag_hours(inputs, rules, sku.pk)
        if f.release_time:
            release_dt = _aware(f.release_time)
            release_source = '冻结排产预计放行时间'
        elif completion and lag is not None:
            release_dt = completion + timedelta(hours=float(lag))
            release_source = '完成时间+放行检验时长'
        else:
            release_dt = None
            release_source = '缺少预计放行时间/放行参数'
        k = dedupe_key(f.source_doc_no, f.source_line_no, f.batch_no, f.sku_id)
        deduped = bool(k and k in confirmed_keys)
        if deduped:
            counted = False
            reason = '与已放行确认供给同单同行同批次同SKU，去重不重复计入供给'
        elif release_dt is None:
            counted = False
            reason = '未放行/放行时间未确认，不贡献供给'
        else:
            counted = True
            reason = '去重后有效冻结供给'
        entries.append({
            'pk': f.pk, 'sku_id': f.sku_id, 'sku_code': sku.code, 'qty': qty, 'uom_id': sku.base_uom_id,
            'uom': sku.base_uom.code, 'release_dt': release_dt, 'release_source': release_source,
            'deduped': deduped, 'counted': counted, 'reason': reason,
            'supply_node_id': f.supply_node_id,
            'supply_node_code': f.supply_node.code if f.supply_node_id else '',
            'used_in_requirement': ZERO, 'remaining_unused': qty if counted else ZERO,
            'source_doc_no': f.source_doc_no, 'source_line_no': f.source_line_no, 'batch_no': f.batch_no,
            'frozen': f,
        })
    return entries


def _effective_ratios(inputs, rels):
    """返回 {relation_id: (effective_ratio, has_override)}。场景级覆盖优先于全局主数据。"""
    overrides = {o.relation_id: o.split_ratio for o in inputs.get('ratio_overrides', [])}
    result = {}
    for rel in rels:
        if rel.pk in overrides:
            result[rel.pk] = (to_dec(overrides[rel.pk]), True)
        else:
            result[rel.pk] = (to_dec(rel.split_ratio) if rel.split_ratio is not None else None, False)
    return result


def _effective_target_ratios(eff, rels):
    """场景存在覆盖比例时，计算整组目标比例；未覆盖的关联SKU按标准比例分享剩余比例。"""
    overridden = {rel.sku_id: eff[rel.pk][0] for rel in rels if eff[rel.pk][1]}
    if not overridden:
        return None
    total_override = sum(overridden.values(), ZERO)
    if total_override > 1 + EPS:
        raise PlanInputError(f'场景分装比例覆盖合计 {dstr(total_override)} 超过 1。')
    others = [rel for rel in rels if rel.sku_id not in overridden]
    remaining = max(ZERO, Decimal('1') - total_override)
    targets = dict(overridden)
    if others:
        base_sum = sum((to_dec(r.split_ratio) for r in others if r.split_ratio is not None), ZERO)
        if base_sum <= 0:
            for r in others:
                targets[r.sku_id] = remaining / Decimal(len(others))
        else:
            for r in others:
                targets[r.sku_id] = remaining * to_dec(r.split_ratio or 0) / base_sum
    return targets


def compute_mps(inputs, rules, selected_demand_version_id=None):
    sop_result, warnings = compute_sop(inputs, rules, selected_demand_version_id)
    for code in ('R-M-001', 'R-M-002', 'R-M-003', 'R-M-004', 'R-M-005'):
        rules.require(code)
    warnings = list(dict.fromkeys(warnings + rules.warnings))

    lines = {ln.pk: ln for ln in ProductionLine.objects.select_related('factory').all()}
    factories = {f.pk: f for f in Factory.objects.all()}
    factory_codes = {f.pk: f.code for f in factories.values()}
    skus = {s.pk: s for s in SKU.objects.select_related('base_uom').all()}
    frozen_rows = sorted(inputs['frozen'], key=lambda f: (f.plan_date, f.line_id, f.shift_code, f.pk))

    usage_by_sku = {}
    for usage in inputs['material_usage']:
        usage_by_sku.setdefault(usage.sku_id, []).append(usage)
    ledger = MaterialLedger(inputs, skus, usage_by_sku, warnings)

    get_cap = _index_capacities(inputs['capacities'])
    qual = {(q.line_id, q.sku_id) for q in inputs['qualifications']
            if q.qualified and q.line.factory_id == q.factory_id}

    # 生产班次槽位（区分额定工时与减去计划停机后的实际可用工时）
    slots = []
    for cal in inputs['calendars']:
        if cal.calendar_type != '生产':
            continue
        duration = Decimal(str((cal.end_time - cal.start_time).total_seconds())) / HOURS
        downtime = Decimal(cal.downtime_minutes or 0) / Decimal('60')
        effective = max(ZERO, duration - downtime)
        line = cal.line
        slots.append({
            'calendar': cal, 'line_id': cal.line_id, 'line_code': line.code,
            'factory_id': line.factory_id, 'factory_code': line.factory.code,
            'plan_date': cal.plan_date, 'shift_code': cal.shift_code,
            'start': _aware(cal.start_time), 'end': _aware(cal.end_time),
            'window_end': _aware(cal.start_time) + timedelta(hours=float(effective)),
            'duration': duration, 'downtime': downtime, 'effective_hours': effective,
            'remaining_hours': effective, 'current_sku_id': None,
            'frozen_qty': ZERO, 'planned_qty': ZERO,
        })
    slots.sort(key=lambda s: (s['line_code'], s['start']))
    slot_index = {(s['line_id'], s['plan_date'], s['shift_code']): i for i, s in enumerate(slots)}

    # 冻结排产占用产线班次（R-M-004）并按换线规则处理班次内 SKU 切换
    frozen_supply_entries = _frozen_supply_entries(inputs, rules, slots, get_cap, warnings, skus)
    frozen_entry_by_pk = {e['pk']: e for e in frozen_supply_entries}
    for frozen in frozen_rows:
        slot_idx = slot_index.get((frozen.line_id, frozen.plan_date, frozen.shift_code))
        if slot_idx is None:
            warnings.append(f'冻结排产 {frozen.sku.code} {frozen.plan_date} {frozen.shift_code} 未匹配到“生产”日历班次，未占用产能。')
            continue
        slot = slots[slot_idx]
        sku = frozen.sku
        qty = convert_qty(frozen.frozen_qty, frozen.uom, sku.base_uom)
        cap = get_cap(slot['line_id'], sku.pk, slot['plan_date'])
        rate = cap_rate_boxes(cap, sku) if cap else ZERO
        if cap is None or rate <= 0:
            warnings.append(f'冻结排产 {slot["line_code"]} {sku.code} {slot["plan_date"]} 缺少有效额定产能，无法折算占用小时。')
            continue
        if slot['current_sku_id'] is not None and slot['current_sku_id'] != sku.pk:
            minutes, _src = _changeover_minutes(inputs['changeover'], slot['line_id'], slot['current_sku_id'], sku.pk, rules)
            slot['remaining_hours'] -= Decimal(minutes) / Decimal('60')
        hours = qty / rate
        slot['remaining_hours'] -= hours
        slot['current_sku_id'] = sku.pk
        slot['frozen_qty'] += qty
        if slot['remaining_hours'] < 0:
            warnings.append(f'冻结排产使班次 {slot["line_code"]} {slot["plan_date"]} {slot["shift_code"]} 超出额定产能。')
        used, short = ledger.consume_frozen(slot['factory_id'], sku.pk, qty, slot['start'])
        entry = frozen_entry_by_pk.get(frozen.pk)
        if entry is not None:
            entry['slot_idx'] = slot_idx
            entry['start'] = slot['start']
            entry['end'] = slot['start'] + timedelta(hours=float(hours))

    # 需求缺口（排产前净需求）：S&OP 缺口
    pre_gaps = []
    for row in sop_result['gap_rows']:
        pre_gaps.append({
            'sku_id': row['sku_id'], 'sku_code': row['sku_code'], 'node_id': row['node_id'],
            'node_code': row['node_code'], 'gap_date': row['gap_date'], 'gap_qty': to_dec(row['gap_qty']),
            'uom_id': row['uom_id'], 'uom': row['uom'], 'priority': row.get('priority', 100),
            'due_time': row.get('due_time', ''),
        })
    pre_gaps.sort(key=lambda g: (g.get('priority', 100), g['gap_date'], g['sku_code'], g['node_code']))
    total_gap = sum((g['gap_qty'] for g in pre_gaps), ZERO)

    # 去重后冻结产出贡献供给：按 SKU 与供给范围抵扣待安排生产需求（不重复抵扣，不无故遗漏）
    residual = [dict(g) for g in pre_gaps]
    for entry in sorted([e for e in frozen_supply_entries if e['counted']], key=lambda e: (e['release_dt'], e['pk'])):
        remain = entry['qty']
        for g in residual:
            if remain <= 0:
                break
            if g['sku_id'] != entry['sku_id'] or g['gap_qty'] <= 0:
                continue
            if entry['supply_node_id'] and g['node_id'] != entry['supply_node_id']:
                continue
            take = min(remain, g['gap_qty'])
            g['gap_qty'] -= take
            remain -= take
            entry['used_in_requirement'] += take
        entry['remaining_unused'] = remain
    gaps = [g for g in residual if g['gap_qty'] > 0]
    requirement_after_frozen = sum((g['gap_qty'] for g in gaps), ZERO)
    frozen_counted_total = sum((e['qty'] for e in frozen_supply_entries if e['counted']), ZERO)
    frozen_applied_total = sum((e['used_in_requirement'] for e in frozen_supply_entries), ZERO)

    allocations = []   # internal entries
    remaining_gaps = []
    min_batch_extra = ZERO
    min_batch_extra_by_sku = {}

    for gap_idx, gap in enumerate(gaps):
        sku_id = gap['sku_id']
        sku = skus[sku_id]
        need_date = gap['gap_date']
        remaining = gap['gap_qty']
        reasons = []
        candidates = []
        for slot_idx, slot in enumerate(slots):
            if slot['plan_date'].isoformat() > need_date:
                continue
            if (slot['line_id'], sku_id) not in qual:
                continue
            cap = get_cap(slot['line_id'], sku_id, slot['plan_date'])
            rate = cap_rate_boxes(cap, sku) if cap else ZERO
            if cap is None or rate <= 0:
                continue
            candidates.append((slot_idx, slot, cap, rate))
        candidates.sort(key=lambda c: (c[1]['plan_date'], c[1]['start'], c[1]['factory_code'], c[1]['line_code'], c[1]['shift_code']))
        if not candidates:
            reasons.append('无具备资格且配置有效产能的产线班次')
        for slot_idx, slot, cap, rate in candidates:
            if remaining <= 0:
                break
            sim_hours = slot['remaining_hours']
            if sim_hours <= 0:
                reasons.append(f'{slot["line_code"]} {slot["plan_date"]} {slot["shift_code"]} 产能已占满')
                continue
            changeover_min = 0
            co_note = ''
            if slot['current_sku_id'] is not None and slot['current_sku_id'] != sku_id:
                changeover_min, co_src = _changeover_minutes(
                    inputs['changeover'], slot['line_id'], slot['current_sku_id'], sku_id, rules)
                co_hours = Decimal(changeover_min) / Decimal('60')
                if co_hours >= sim_hours:
                    reasons.append(f'{slot["line_code"]} {slot["plan_date"]} {slot["shift_code"]} 清洗换线后无剩余工时')
                    continue
                sim_hours -= co_hours
                co_note = f'换线扣减 {changeover_min} 分钟（{co_src}）'
            max_by_hours = (sim_hours * rate).to_integral_value(rounding=ROUND_FLOOR)
            mat_limit = ledger.limit_for(slot['factory_id'], sku_id, slot['start'])
            if mat_limit is not None and mat_limit <= 0:
                reasons.append(f'{sku.code} 在工厂 {slot["factory_code"]} 包材不足')
                continue
            limit = max_by_hours if mat_limit is None else min(max_by_hours, mat_limit)
            qty = min(remaining, limit)
            if qty <= 0:
                reasons.append(f'{slot["line_code"]} {slot["plan_date"]} {slot["shift_code"]} 可用数量为 0')
                continue
            note_bits = []
            if co_note:
                note_bits.append(co_note)
            batch_rule = _min_batch_for(inputs['min_batch'], sku_id, slot['line_id'])
            raised_extra = ZERO
            if batch_rule is not None:
                batch_uom_qty = convert_qty(batch_rule.min_batch_qty, batch_rule.uom, sku.base_uom)
                continuous_qty = ZERO
                if batch_rule.continuous_hours and batch_rule.continuous_hours > 0:
                    continuous_qty = (batch_rule.continuous_hours * rate).to_integral_value(rounding=ROUND_CEILING)
                effective_min = max(batch_uom_qty, continuous_qty)
                if effective_min > 0 and qty < effective_min:
                    if effective_min <= limit:
                        raised_extra = max(ZERO, effective_min - qty)
                        qty = effective_min
                        note_bits.append(f'R-M-002 最小起做量提升至 {dstr(effective_min)} {sku.base_uom.code}')
                    else:
                        reasons.append(f'{sku.code} 在 {slot["line_code"]} {slot["plan_date"]} 可安排量 {dstr(qty)} 低于起做量 {dstr(effective_min)}')
                        continue
            hours_used = qty / rate
            used, shortfall = ledger.consume(slot['factory_id'], sku_id, qty, slot['start'])
            if shortfall > 0:
                ledger.undo(used)
                reasons.append(f'{sku.code} 在工厂 {slot["factory_code"]} 包材不足')
                continue
            slot['remaining_hours'] = sim_hours - hours_used
            slot['current_sku_id'] = sku_id
            slot['planned_qty'] += qty
            remaining -= qty
            min_batch_extra += raised_extra
            if raised_extra > 0:
                min_batch_extra_by_sku[sku_id] = min_batch_extra_by_sku.get(sku_id, ZERO) + raised_extra
            allocations.append({
                'slot_idx': slot_idx, 'slot': slot,
                'sku_id': sku_id, 'sku_code': sku.code, 'factory_id': slot['factory_id'],
                'factory_code': slot['factory_code'], 'line_id': slot['line_id'], 'line_code': slot['line_code'],
                'plan_date': slot['plan_date'].isoformat(), 'shift_code': slot['shift_code'],
                'qty': qty, 'rate': rate, 'changeover_minutes': changeover_min,
                'notes': note_bits, 'material_used': used, 'gap_idx': gap_idx,
                'source_gap_date': need_date, 'source_node_code': gap['node_code'],
                'source_priority': gap.get('priority', 100), 'gap': gap,
                'start_time': None, 'end_time': None,
            })
            if mat_limit is not None and limit == mat_limit and remaining > 0:
                reasons.append(f'{sku.code} 包材可用量限制本次安排 {dstr(qty)}')
        if remaining > 0:
            reason_text = '；'.join(dict.fromkeys(reasons)) or '产能或包材不足'
            remaining_gaps.append({
                'sku_id': sku_id, 'sku_code': sku.code, 'node_id': gap['node_id'], 'node_code': gap['node_code'],
                'gap_date': need_date, 'gap_qty': dstr(remaining), 'uom_id': sku.base_uom_id,
                'uom': sku.base_uom.code, 'reason': reason_text[:200],
            })

    # ---------------- 半成品组批与多规格分装约束 ----------------
    def _trim_allocation(alloc, delta, reason_text):
        if delta <= 0:
            return
        delta = min(delta, alloc['qty'])
        if delta <= 0:
            return
        slot = alloc['slot']
        ledger.undo(alloc['material_used'])
        alloc['qty'] -= delta
        slot['remaining_hours'] += delta / alloc['rate']
        slot['planned_qty'] -= delta
        used, short = ledger.consume(slot['factory_id'], alloc['sku_id'], alloc['qty'], slot['start'])
        alloc['material_used'] = used
        gap = alloc['gap']
        remaining_gaps.append({
            'sku_id': alloc['sku_id'], 'sku_code': alloc['sku_code'], 'node_id': gap['node_id'],
            'node_code': gap['node_code'], 'gap_date': alloc['source_gap_date'],
            'gap_qty': dstr(delta), 'uom_id': skus[alloc['sku_id']].base_uom_id,
            'uom': skus[alloc['sku_id']].base_uom.code, 'reason': reason_text[:200],
        })

    def _trim_sku(sku_id, delta_boxes, reason_text, semi_id=None):
        left = delta_boxes
        sku_allocs = [a for a in allocations if a['sku_id'] == sku_id and a['qty'] > 0]
        if semi_id is not None:
            rel_skus = {r.sku_id for r in semi_groups.get(semi_id, [])}
            sku_allocs = [a for a in sku_allocs if a['sku_id'] in rel_skus]
        sku_allocs.sort(key=lambda a: (a['plan_date'], a['line_code'], a['shift_code'], a['qty']))
        for a in reversed(sku_allocs):
            if left <= 0:
                break
            take = min(left, a['qty'])
            _trim_allocation(a, take, reason_text)
            left -= take
        return delta_boxes - left

    semi_groups = _semi_relations_enabled(inputs['semi_relations'])
    semi_by_id = {s.pk: s for s in inputs['semi_finished']}
    semi_batches = []
    if semi_groups:
        rules.require('R-M-007')
        rules.require('R-M-008')
        batch_seq = 1
        semi_plan_specs = []
        for semi_id, rels in sorted(semi_groups.items()):
            rel_by_sku = {r.sku_id: r for r in rels}
            eff = _effective_ratios(inputs, rels)
            any_override = any(v[1] for v in eff.values())
            # 比例约束（场景级覆盖时按目标比例强制裁剪；否则固定比例或可调上下限）
            for _iteration in range(12):
                planned_semi = {}
                planned_boxes = {}
                for sku_id in rel_by_sku:
                    boxes = sum((a['qty'] for a in allocations if a['sku_id'] == sku_id and a['qty'] > 0), ZERO)
                    planned_boxes[sku_id] = boxes
                    planned_semi[sku_id] = boxes * rel_by_sku[sku_id].qty_per_unit
                total_semi = sum(planned_semi.values(), ZERO)
                if total_semi <= 0:
                    break
                trims = {}
                adjustable = all(r.ratio_adjustable for r in rels)
                if any_override:
                    target_by_sku = _effective_target_ratios(eff, rels)
                    targets = {}
                    for sku_id, rel in rel_by_sku.items():
                        ratio = target_by_sku.get(sku_id, eff[rel.pk][0])
                        if ratio is None:
                            raise PlanInputError(f'半成品 {semi_by_id[semi_id].code} 缺少分装比例。')
                        targets[sku_id] = ratio
                    feasible = None
                    for sku_id, ratio in targets.items():
                        if planned_semi[sku_id] <= 0:
                            continue
                        if ratio <= 0:
                            trims[sku_id] = planned_boxes[sku_id]
                            continue
                        cap_total = planned_semi[sku_id] / ratio
                        feasible = cap_total if feasible is None else min(feasible, cap_total)
                    if feasible is not None:
                        for sku_id, ratio in targets.items():
                            target_boxes = (feasible * ratio / rel_by_sku[sku_id].qty_per_unit).to_integral_value(rounding=ROUND_FLOOR)
                            delta = planned_boxes[sku_id] - target_boxes
                            if delta > 0:
                                trims[sku_id] = max(trims.get(sku_id, ZERO), delta)
                elif adjustable:
                    for sku_id, rel in rel_by_sku.items():
                        s_i = planned_semi[sku_id]
                        if s_i <= 0:
                            continue
                        share = s_i / total_semi
                        if rel.max_ratio is not None and share > rel.max_ratio + EPS:
                            others = total_semi - s_i
                            max_s = (rel.max_ratio * others / (Decimal('1') - rel.max_ratio)) if rel.max_ratio < 1 else others
                            target_boxes = (max_s / rel.qty_per_unit).to_integral_value(rounding=ROUND_FLOOR)
                            delta = planned_boxes[sku_id] - target_boxes
                            if delta > 0:
                                trims[sku_id] = max(trims.get(sku_id, ZERO), delta)
                        elif rel.min_ratio is not None and share < rel.min_ratio - EPS:
                            reduce_total = total_semi - (s_i / rel.min_ratio)
                            if reduce_total > 0:
                                for other_id, other_rel in rel_by_sku.items():
                                    if other_id == sku_id or planned_semi[other_id] <= 0:
                                        continue
                                    other_s = planned_semi[other_id]
                                    cut_semi = reduce_total * other_s / (total_semi - s_i)
                                    delta = (cut_semi / other_rel.qty_per_unit).to_integral_value(rounding=ROUND_CEILING)
                                    delta = min(delta, planned_boxes[other_id])
                                    if delta > 0:
                                        trims[other_id] = max(trims.get(other_id, ZERO), delta)
                else:
                    for sku_id, rel in rel_by_sku.items():
                        ratio, _ov = eff[rel.pk]
                        if ratio is None:
                            raise PlanInputError(f'半成品 {semi_by_id[semi_id].code} 的固定分装关系缺少 split_ratio。')
                    feasible = None
                    for sku_id, rel in rel_by_sku.items():
                        ratio, _ov = eff[rel.pk]
                        if planned_semi[sku_id] <= 0:
                            continue
                        if ratio <= 0:
                            trims[sku_id] = planned_boxes[sku_id]
                            continue
                        cap_total = planned_semi[sku_id] / ratio
                        feasible = cap_total if feasible is None else min(feasible, cap_total)
                    if feasible is not None:
                        for sku_id, rel in rel_by_sku.items():
                            ratio, _ov = eff[rel.pk]
                            target_boxes = (feasible * ratio / rel.qty_per_unit).to_integral_value(rounding=ROUND_FLOOR)
                            delta = planned_boxes[sku_id] - target_boxes
                            if delta > 0:
                                trims[sku_id] = max(trims.get(sku_id, ZERO), delta)
                applied = False
                for sku_id, delta in trims.items():
                    if delta > 0:
                        before = sum((a['qty'] for a in allocations if a['sku_id'] == sku_id), ZERO)
                        _trim_sku(sku_id, delta, f'半成品 {semi_by_id[semi_id].code} 分装比例约束（R-M-007）', semi_id=semi_id)
                        after = sum((a['qty'] for a in allocations if a['sku_id'] == sku_id), ZERO)
                        if after < before:
                            applied = True
                if not applied:
                    break
            planned_boxes = {}
            planned_semi = {}
            for sku_id, rel in rel_by_sku.items():
                boxes = sum((a['qty'] for a in allocations if a['sku_id'] == sku_id and a['qty'] > 0), ZERO)
                planned_boxes[sku_id] = boxes
                planned_semi[sku_id] = boxes * rel.qty_per_unit
            need_good = sum(planned_semi.values(), ZERO)
            if need_good <= 0:
                continue
            semi = semi_by_id.get(semi_id)
            if semi is None:
                raise PlanInputError(f'找不到半成品 {semi_id} 的组批主数据。')
            if (semi.min_batch_qty is None or semi.max_batch_qty is None or not semi.production_rate
                    or semi.production_line_id is None or not semi.yield_rate or semi.yield_rate <= 0 or semi.yield_rate > 1):
                raise PlanInputError(
                    f'半成品 {semi.code} 已启用组批与分装约束，但缺少最小/最大组批量、生产速率、产线或有效收率。')
            effective_min = max(to_dec(semi.min_batch_qty), to_dec(semi.continuous_hours or 0) * to_dec(semi.production_rate))
            max_batch = to_dec(semi.max_batch_qty)
            if effective_min > max_batch:
                raise PlanInputError(f'半成品 {semi.code} 连续生产折算最小批量 {dstr(effective_min)} 超过最大组批量 {dstr(max_batch)}。')
            batch_sizes = []
            remaining_good = need_good
            while remaining_good > 0:
                if remaining_good > max_batch:
                    size = max_batch
                    remaining_good -= size
                    extra = ZERO
                else:
                    size = max(remaining_good, effective_min)
                    extra = size - remaining_good
                    remaining_good = ZERO
                batch_sizes.append((size, extra))
            semi_plan_specs.append({
                'semi_id': semi_id, 'semi': semi, 'rels': rels, 'rel_by_sku': rel_by_sku,
                'planned_boxes': planned_boxes, 'need_good': need_good, 'batch_sizes': batch_sizes,
            })

        # ---- 最小时间排程：半成品生产完成后成品分装才能开始；共享产线活动不重叠 ----
        # 各产线/班次已占用区间（冻结、半成品、已排成品）
        occupied = {idx: [] for idx in range(len(slots))}
        frozen_last_sku = {}
        # 1) 放置冻结固定活动（班次开始，按变更规则顺序）
        for f in frozen_rows:
            slot_idx = slot_index.get((f.line_id, f.plan_date, f.shift_code))
            if slot_idx is None:
                continue
            slot = slots[slot_idx]
            cap = get_cap(slot['line_id'], f.sku_id, f.plan_date)
            rate = cap_rate_boxes(cap, f.sku) if cap else ZERO
            if cap is None or rate <= 0:
                continue
            qty = convert_qty(f.frozen_qty, f.uom, f.sku.base_uom)
            start = slot['start']
            if slot_idx in frozen_last_sku and frozen_last_sku[slot_idx] != f.sku_id:
                minutes, _src = _changeover_minutes(inputs['changeover'], slot['line_id'], frozen_last_sku[slot_idx], f.sku_id, rules)
                start = start + timedelta(minutes=minutes)
            end = start + timedelta(hours=float(qty / rate))
            occupied[slot_idx].append((start, end))
            frozen_last_sku[slot_idx] = f.sku_id

        def _free_gap(slot_idx, duration_h, earliest=None, latest=None):
            slot = slots[slot_idx]
            ws = slot['start']
            we = slot['window_end']
            if earliest and earliest > ws:
                ws = earliest
            if latest and latest < we:
                we = latest
            if we <= ws:
                return None
            intervals = sorted(occupied[slot_idx])
            cur = ws
            for a, b in intervals:
                if b <= cur:
                    continue
                if a > cur:
                    gap_end = min(a, we)
                    if gap_end - cur >= timedelta(hours=float(duration_h)):
                        return cur, cur + timedelta(hours=float(duration_h))
                if b > cur:
                    cur = b
                if cur >= we:
                    return None
            # final gap
            if we - cur >= timedelta(hours=float(duration_h)):
                return cur, cur + timedelta(hours=float(duration_h))
            return None

        semi_infeasible = set()
        semi_batches_internal = []
        for spec in semi_plan_specs:
            semi = spec['semi']
            line_slots = [idx for idx, sl in enumerate(slots) if sl['line_id'] == semi.production_line_id]
            dep_dates = [a['plan_date'] for a in allocations if a['sku_id'] in spec['rel_by_sku'] and a['qty'] > 0]
            latest_date = max(dep_dates) if dep_dates else None
            spec_batches = []
            ok = True
            for size, extra in spec['batch_sizes']:
                raw_input = (size / to_dec(semi.yield_rate)).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)
                hours = max(to_dec(semi.continuous_hours or 0), size / to_dec(semi.production_rate))
                placed = None
                for slot_idx in line_slots:
                    slot = slots[slot_idx]
                    if latest_date and slot['plan_date'].isoformat() > latest_date:
                        continue
                    gap = _free_gap(slot_idx, hours)
                    if gap is None:
                        continue
                    placed = (slot_idx, slot, gap[0], gap[1])
                    break
                if placed is None:
                    ok = False
                    break
                slot_idx, slot, start, end = placed
                occupied[slot_idx].append((start, end))
                spec_batches.append({
                    'semi_id': semi.pk, 'semi_code': semi.code, 'semi_name': semi.name,
                    'factory_id': slot['factory_id'], 'factory_code': slot['factory_code'],
                    'line_id': slot['line_id'], 'line_code': slot['line_code'],
                    'plan_date': slot['plan_date'].isoformat(), 'shift_code': slot['shift_code'],
                    'batch_code': f'{semi.code}-B{batch_seq:03d}', 'good_qty': size, 'raw_input_qty': raw_input,
                    'yield_rate': to_dec(semi.yield_rate), 'hours_used': hours, 'extra_qty': extra,
                    'uom_id': semi.uom_id, 'uom_code': semi.uom.code,
                    'start_time': start, 'end_time': end, 'available_time': end,
                    'remaining_semi': size, 'dependent_skus': [skus[s].code for s in spec['rel_by_sku'] if spec['planned_boxes'].get(s, ZERO) > 0],
                    'slot_idx': slot_idx,
                })
                batch_seq += 1
            if not ok:
                semi_infeasible.add(spec['semi_id'])
            else:
                semi_batches_internal.extend(spec_batches)

        if semi_infeasible:
            for semi_id in semi_infeasible:
                spec = next(sp for sp in semi_plan_specs if sp['semi_id'] == semi_id)
                warnings.append(f'半成品 {spec["semi"].code} 产线班次时间窗不足，依赖该半成品的计划已回退为缺口。')
                for sku_id in spec['rel_by_sku']:
                    boxes = sum((a['qty'] for a in allocations if a['sku_id'] == sku_id), ZERO)
                    if boxes > 0:
                        _trim_sku(sku_id, boxes, f'半成品 {spec["semi"].code} 产线时间窗不足', semi_id=semi_id)
            semi_batches_internal = [b for b in semi_batches_internal if b['semi_id'] not in semi_infeasible]

        # 2) 成品分装排程：仅对涉及半成品的产线重新按时间排程（含同线非半成品 SKU 防止重叠）
        semi_sku_rel = {}
        for spec in semi_plan_specs:
            if spec['semi_id'] in semi_infeasible:
                continue
            for sku_id, rel in spec['rel_by_sku'].items():
                semi_sku_rel[sku_id] = rel
        affected_lines = {slots[a['slot_idx']]['line_id'] for a in allocations
                          if a['sku_id'] in semi_sku_rel and a['qty'] > 0}
        affected_lines |= {slots[b['slot_idx']]['line_id'] for b in semi_batches_internal}
        if affected_lines:
            box_allocs = [a for a in allocations if a['qty'] > 0 and a['line_id'] in affected_lines]
            others = [a for a in allocations if not (a['qty'] > 0 and a['line_id'] in affected_lines)]
            box_allocs.sort(key=lambda a: (a['sku_code'], a['source_gap_date'], a['plan_date'], a['shift_code'], a['slot_idx']))
            # 半成品批次池（按半成品分组，按可用时间排序）
            batch_pool = {}
            for b in semi_batches_internal:
                batch_pool.setdefault(b['semi_id'], []).append(b)
            for lst in batch_pool.values():
                lst.sort(key=lambda b: (b['available_time'], b['batch_code']))
            line_last_sku = {}
            for k, v in frozen_last_sku.items():
                line_last_sku[(slots[k]['line_id'], k)] = v
            new_allocs = []
            for a in box_allocs:
                sku_id = a['sku_id']
                sku = skus[sku_id]
                rel = semi_sku_rel.get(sku_id)
                remaining_qty = a['qty']
                due_date = a['source_gap_date']
                orig_day = date.fromisoformat(a['plan_date'])
                line_slots = [idx for idx, sl in enumerate(slots) if sl['line_id'] == a['line_id'] and sl['plan_date'] == orig_day and sl['plan_date'].isoformat() <= due_date]
                line_slots.sort(key=lambda idx: slots[idx]['start'])
                changeover_done = set()
                while remaining_qty > 0:
                    placed_chunk = False
                    for slot_idx in line_slots:
                        slot = slots[slot_idx]
                        # 寻找空闲间隔（可能需要跳过半成品未可用时间）
                        while remaining_qty > 0:
                            intervals = sorted(occupied[slot_idx])
                            ws = slot['start']
                            if rel is not None:
                                _semi_batches_for_rel = batch_pool.get(rel.semi_finished_id, [])
                                _ready_times = [b['available_time'] for b in _semi_batches_for_rel if b.get('available_time')]
                                if _ready_times:
                                    _ready = max(_ready_times)
                                    if _ready > ws:
                                        ws = _ready
                            we = slot['window_end']
                            # 找下一个空闲起点（半成品完成可用后才允许成品分装开始）
                            cur = ws
                            gap_start = None
                            gap_end = we
                            for ia, ib in intervals:
                                if ib <= cur:
                                    continue
                                if ia > cur:
                                    gap_start = cur
                                    gap_end = min(ia, we)
                                    break
                                if ib > cur:
                                    cur = ib
                            if gap_start is None:
                                if cur < we:
                                    gap_start = cur
                                    gap_end = we
                                else:
                                    gap_start = None
                            if gap_start is None or gap_end <= gap_start:
                                break
                            # 换线时间
                            co_minutes = 0
                            t = gap_start
                            last_sku = line_last_sku.get((a['line_id'], slot_idx))
                            if last_sku is not None and last_sku != sku_id and slot_idx not in changeover_done:
                                co_minutes, _src = _changeover_minutes(inputs['changeover'], a['line_id'], last_sku, sku_id, rules)
                                co_h = Decimal(co_minutes) / Decimal('60')
                                co_start = t
                                t = t + timedelta(hours=float(co_h))
                                if t >= gap_end:
                                    break
                                occupied[slot_idx].append((co_start, t))
                            # 半成品可用量约束
                            if rel is not None:
                                batches = batch_pool.get(rel.semi_finished_id, [])
                                if not batches:
                                    break
                                # 确保至少有 1 箱所需半成品在 t 时可用
                                needed_one = rel.qty_per_unit
                                avail_now = sum((b['remaining_semi'] for b in batches if b['available_time'] <= t and b['remaining_semi'] > 0), ZERO)
                                if avail_now < needed_one:
                                    future_times = sorted({b['available_time'] for b in batches if b['remaining_semi'] > 0 and b['available_time'] > t})
                                    jumped = False
                                    for ft in future_times:
                                        avail_at = sum((b['remaining_semi'] for b in batches if b['available_time'] <= ft and b['remaining_semi'] > 0), ZERO)
                                        if avail_at >= needed_one:
                                            t = ft
                                            jumped = True
                                            break
                                    if not jumped or t >= gap_end:
                                        break
                                avail_now = sum((b['remaining_semi'] for b in batches if b['available_time'] <= t and b['remaining_semi'] > 0), ZERO)
                                max_semi_boxes = (avail_now / rel.qty_per_unit).to_integral_value(rounding=ROUND_FLOOR)
                            else:
                                max_semi_boxes = None
                            hours_cap = Decimal(str((gap_end - t).total_seconds())) / HOURS
                            max_time_boxes = (hours_cap * a['rate']).to_integral_value(rounding=ROUND_FLOOR)
                            take = min(remaining_qty, max_time_boxes)
                            if max_semi_boxes is not None:
                                take = min(take, max_semi_boxes)
                            if take <= 0:
                                break
                            # 最小起做量：整笔分配拆批时不产生低于起做量的尾批（无起做量规则时允许拆分）
                            batch_rule = _min_batch_for(inputs['min_batch'], sku_id, a['line_id'])
                            if batch_rule is not None and take < remaining_qty:
                                batch_uom_qty = convert_qty(batch_rule.min_batch_qty, batch_rule.uom, sku.base_uom)
                                cont_qty = ZERO
                                if batch_rule.continuous_hours and batch_rule.continuous_hours > 0:
                                    cont_qty = (batch_rule.continuous_hours * a['rate']).to_integral_value(rounding=ROUND_CEILING)
                                eff_min = max(batch_uom_qty, cont_qty)
                                if remaining_qty < eff_min:
                                    # 剩余不足起做量：整笔回退而不是拆出尾批
                                    take = 0
                                    break
                                if take < eff_min:
                                    break
                                if remaining_qty - take < eff_min:
                                    # 尾批不足起做量：不拆，留待后续班次整批安排
                                    take = 0
                                    break
                            end_t = t + timedelta(hours=float(Decimal(take) / a['rate']))
                            used_semi = []
                            if rel is not None:
                                need_semi = Decimal(take) * rel.qty_per_unit
                                for b in batch_pool.get(rel.semi_finished_id, []):
                                    if need_semi <= 0:
                                        break
                                    if b['available_time'] <= t and b['remaining_semi'] > 0:
                                        c = min(b['remaining_semi'], need_semi)
                                        b['remaining_semi'] -= c
                                        b['consumed'] = b.get('consumed', ZERO) + c
                                        used_semi.append((b['batch_code'], dstr(c)))
                                        need_semi -= c
                                if need_semi > 0:
                                    raise PlanInputError('半成品消耗超过可用量（内部排程错误）。')
                            occupied[slot_idx].append((t, end_t))
                            line_last_sku[(a['line_id'], slot_idx)] = sku_id
                            changeover_done.add(slot_idx)
                            chunk = dict(a)
                            chunk['slot_idx'] = slot_idx
                            chunk['slot'] = slot
                            chunk['plan_date'] = slot['plan_date'].isoformat()
                            chunk['shift_code'] = slot['shift_code']
                            chunk['qty'] = Decimal(take)
                            chunk['start_time'] = t
                            chunk['end_time'] = end_t
                            chunk['changeover_minutes'] = co_minutes if (co_minutes and slot_idx not in {c.get('_co_slot') for c in new_allocs}) else 0
                            chunk['_co_slot'] = slot_idx if co_minutes else None
                            chunk['notes'] = list(a['notes']) + ([f'半成品先后排程：{used_semi}'] if used_semi else [])
                            new_allocs.append(chunk)
                            remaining_qty -= Decimal(take)
                            placed_chunk = True
                            if co_minutes:
                                break  # 本班次已应用换线，继续从当前时间后找下一间隔
                        if remaining_qty <= 0:
                            break
                    if not placed_chunk:
                        break
                if remaining_qty > 0:
                    gap = a['gap']
                    remaining_gaps.append({
                        'sku_id': sku_id, 'sku_code': sku.code, 'node_id': gap['node_id'],
                        'node_code': gap['node_code'], 'gap_date': due_date,
                        'gap_qty': dstr(remaining_qty), 'uom_id': sku.base_uom_id,
                        'uom': sku.base_uom.code,
                        'reason': '半成品先后约束/共享产线可用时间窗不足',
                    })
                    # 半成品先后排程未能落地的部分必须回退包材占用并释放对应工时，避免“未排产却已消耗包材”
                    placed_qty = a['qty'] - remaining_qty
                    ledger.undo(a['material_used'])
                    if placed_qty > 0:
                        used, shortfall = ledger.consume(a['factory_id'], sku_id, placed_qty, a['slot']['start'])
                        if shortfall > 0:
                            raise PlanInputError('半成品排程回退后包材不足（内部排程错误）。')
                        a['material_used'] = used
                    else:
                        a['material_used'] = []
                    a['slot']['remaining_hours'] += remaining_qty / a['rate']
                    a['slot']['planned_qty'] -= remaining_qty
            # 更新原 allocations 中被替换的部分
            allocations = others + new_allocs
            # 计算半成品批次消耗与剩余
            for b in semi_batches_internal:
                consumed = b.get('consumed', ZERO)
                b['consumed_qty'] = consumed
                b['remaining_qty'] = b['remaining_semi']
                # update slot remaining_hours for downstream capacity display consistency
                slot = slots[b['slot_idx']]
                slot['remaining_hours'] = max(ZERO, slot['remaining_hours'] - b['hours_used'])
            for a in new_allocs:
                slot = slots[a['slot_idx']]
                slot['remaining_hours'] = max(ZERO, slot['remaining_hours'] - (a['qty'] / a['rate']))
            # 半成品组批按最终实际分装消耗回执重整：未落地分装不得残留无主半成品产出
            by_semi = {}
            for b in semi_batches_internal:
                by_semi.setdefault(b['semi_id'], []).append(b)
            trimmed_batches = []
            for semi_id, group in by_semi.items():
                group.sort(key=lambda b: b['start_time'])
                consumed_total = sum((b.get('consumed', ZERO) for b in group), ZERO)
                if consumed_total <= 0:
                    continue
                semi = semi_by_id.get(semi_id)
                if semi is None:
                    trimmed_batches.extend(group)
                    continue
                effective_min = max(to_dec(semi.min_batch_qty), to_dec(semi.continuous_hours or 0) * to_dec(semi.production_rate))
                max_batch = to_dec(semi.max_batch_qty)
                sizes = []
                rem = consumed_total
                while rem > 0:
                    if rem > max_batch:
                        sizes.append((max_batch, ZERO)); rem -= max_batch
                    else:
                        size = max(rem, effective_min); sizes.append((size, size - rem)); rem = ZERO
                for idx, b in enumerate(group[:len(sizes)]):
                    size, extra = sizes[idx]
                    raw_input = (size / to_dec(semi.yield_rate)).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)
                    hours = max(to_dec(semi.continuous_hours or 0), size / to_dec(semi.production_rate))
                    b['good_qty'] = size; b['raw_input_qty'] = raw_input; b['extra_qty'] = extra
                    b['hours_used'] = hours; b['end_time'] = b['start_time'] + timedelta(hours=float(hours))
                    b['available_time'] = b['end_time']
                    b['remaining_semi'] = max(ZERO, size - b.get('consumed', ZERO))
                    b['remaining_qty'] = b['remaining_semi']
                    trimmed_batches.append(b)
            semi_batches_internal = trimmed_batches
            semi_batches = [{
                'semi_id': b['semi_id'], 'semi_code': b['semi_code'], 'semi_name': b['semi_name'],
                'factory_id': b['factory_id'], 'factory_code': b['factory_code'],
                'line_id': b['line_id'], 'line_code': b['line_code'],
                'plan_date': b['plan_date'], 'shift_code': b['shift_code'], 'batch_code': b['batch_code'],
                'good_qty': dstr(b['good_qty']), 'raw_input_qty': dstr(b['raw_input_qty']),
                'yield_rate': dstr(b['yield_rate']), 'hours_used': dstr(b['hours_used']),
                'extra_qty': dstr(b['extra_qty']), 'uom_id': b['uom_id'], 'uom': b['uom_code'],
                'start_time': _local_str(b['start_time']), 'end_time': _local_str(b['end_time']),
                'available_time': _local_str(b['available_time']),
                'consumed_qty': dstr(b.get('consumed_qty', ZERO)), 'remaining_qty': dstr(b.get('remaining_qty', b['good_qty'])),
                'dependent_skus': b['dependent_skus'],
                'note': f'R-M-008 组批：连续生产≥{dstr(b["hours_used"])}h（含速率约束），收率 {dstr(b["yield_rate"])}，'
                        f'投料 {dstr(b["raw_input_qty"])} = 合格产出 {dstr(b["good_qty"])} / 收率；'
                        f'半成品完成并可用后才开始成品分装，批次消耗 {dstr(b.get("consumed_qty", ZERO))}，剩余 {dstr(b.get("remaining_qty", b["good_qty"]))}',
            } for b in semi_batches_internal]
        else:
            semi_batches = []

    # 合并同一班次、同一 SKU 的多笔分配
    merged = {}
    for a in allocations:
        if a['qty'] <= 0:
            continue
        key = (a['plan_date'], a['line_id'], a['shift_code'], a['sku_id'])
        if key not in merged:
            merged[key] = {
                'sku_id': a['sku_id'], 'sku_code': a['sku_code'], 'factory_id': a['factory_id'],
                'factory_code': a['factory_code'], 'line_id': a['line_id'], 'line_code': a['line_code'],
                'plan_date': a['plan_date'], 'shift_code': a['shift_code'], 'quantity': a['qty'],
                'uom_id': a['gap']['uom_id'] if a.get('gap') else skus[a['sku_id']].base_uom_id,
                'uom': skus[a['sku_id']].base_uom.code, 'rate': a['rate'], 'hours_used': a['qty'] / a['rate'],
                'changeover_minutes': a['changeover_minutes'], 'source_gap_date': a['source_gap_date'],
                'source_node_code': a['source_node_code'], 'source_priority': a['source_priority'],
                'notes': list(a['notes']) if a['notes'] else [],
                'start_time': a.get('start_time'), 'end_time': a.get('end_time'),
            }
        else:
            row = merged[key]
            row['quantity'] += a['qty']
            row['hours_used'] += a['qty'] / a['rate']
            row['changeover_minutes'] += a['changeover_minutes']
            if a.get('start_time') and (row['start_time'] is None or a['start_time'] < row['start_time']):
                row['start_time'] = a['start_time']
            if a.get('end_time') and (row['end_time'] is None or a['end_time'] > row['end_time']):
                row['end_time'] = a['end_time']
            for n in a['notes']:
                if n not in row['notes']:
                    row['notes'].append(n)
    public_allocs = []
    for key in sorted(merged, key=lambda k: (k[0], merged[k]['line_code'], k[2], merged[k]['sku_code'])):
        row = merged[key]
        notes = row.pop('notes')
        row['quantity'] = dstr(row['quantity'])
        row['hours_used'] = dstr(row['hours_used'])
        row['rate'] = dstr(row['rate'])
        row['note'] = '；'.join(notes) if notes else '按期可安排'
        row['start_time'] = _local_str(row['start_time']) if row.get('start_time') else ''
        row['end_time'] = _local_str(row['end_time']) if row.get('end_time') else ''
        public_allocs.append(row)

    # 最小起做量提升产生的额外产出优先冲抵同 SKU 后续未安排需求，避免同一数量既计额外库存又计缺口
    unused_extra = ZERO
    if min_batch_extra_by_sku and remaining_gaps:
        remaining_gaps.sort(key=lambda g: (g['gap_date'], g['sku_code']))
        for g in remaining_gaps:
            extra_avail = min_batch_extra_by_sku.get(g['sku_id'], ZERO)
            if extra_avail <= 0:
                continue
            take = min(extra_avail, to_dec(g['gap_qty']))
            g['gap_qty'] = dstr(to_dec(g['gap_qty']) - take)
            min_batch_extra_by_sku[g['sku_id']] = extra_avail - take
        unused_extra = sum(min_batch_extra_by_sku.values(), ZERO)
        remaining_gaps = [g for g in remaining_gaps if to_dec(g['gap_qty']) > 0]
    else:
        unused_extra = sum(min_batch_extra_by_sku.values(), ZERO)
    # 合并同一 SKU/节点/日期的未安排缺口行，避免多次裁剪产生碎片化缺口记录
    rem_agg = {}
    for g in remaining_gaps:
        qty = to_dec(g['gap_qty'])
        if qty <= 0:
            continue
        key = (g['sku_id'], g.get('node_id'), g['gap_date'], g['uom_id'])
        if key not in rem_agg:
            rem_agg[key] = {**g, 'gap_qty_dec': qty, 'reasons': [g['reason']] if g.get('reason') else []}
        else:
            row = rem_agg[key]
            row['gap_qty_dec'] += qty
            if g.get('reason') and g['reason'] not in row['reasons']:
                row['reasons'].append(g['reason'])
    remaining_gaps = []
    for key in sorted(rem_agg, key=lambda k: (rem_agg[k]['gap_date'], rem_agg[k]['sku_code'], rem_agg[k]['node_code'])):
        row = rem_agg[key]
        row['gap_qty'] = dstr(row.pop('gap_qty_dec'))
        reasons_list = row.pop('reasons')
        row['reason'] = '；'.join(reasons_list)[:200]
        remaining_gaps.append(row)

    planned_total = sum((to_dec(a['quantity']) for a in public_allocs), ZERO)
    remaining_total = sum((to_dec(g['gap_qty']) for g in remaining_gaps), ZERO)

    factory_agg = {}
    for a in public_allocs:
        key = (a['factory_code'], a['sku_code'])
        factory_agg[key] = factory_agg.get(key, ZERO) + to_dec(a['quantity'])
    factory_summary = [{'factory_code': k[0], 'sku_code': k[1], 'quantity': dstr(v),
                        'uom': next(a['uom'] for a in public_allocs if a['factory_code'] == k[0] and a['sku_code'] == k[1])}
                       for k, v in sorted(factory_agg.items())]
    material_summary = ledger.summary(factory_codes)

    frozen_rows_public = [{
        'pk': e['pk'], 'sku_code': e['sku_code'], 'qty': dstr(e['qty']), 'uom': e['uom'],
        'release_time': _local_str(e['release_dt']) if e['release_dt'] else '',
        'release_source': e['release_source'], 'deduped': e['deduped'], 'counted': e['counted'],
        'reason': e['reason'], 'supply_node': e['supply_node_code'],
        'source_doc_no': e['source_doc_no'], 'source_line_no': e['source_line_no'], 'batch_no': e['batch_no'],
        'used_in_requirement': dstr(e['used_in_requirement']), 'remaining_unused': dstr(e['remaining_unused']),
    } for e in frozen_supply_entries]
    extra_production = max(ZERO, planned_total - max(ZERO, requirement_after_frozen - remaining_total))
    if min_batch_extra > 0:
        extra_production = max(unused_extra, max(ZERO, planned_total - (requirement_after_frozen - remaining_total)))
    coverage = sop_result.get('coverage_breakdown', {})
    reconciliation = {
        'total_demand': sop_result['raw']['total_demand'],
        'spot_covered_on_time': coverage.get('spot_covered', '0'),
        'confirmed_covered_on_time': coverage.get('confirmed_covered', '0'),
        'stock_confirmed_covered_on_time': sop_result['raw']['total_covered'],
        'pre_production_net_requirement': sop_result['raw']['total_gap'],
        'frozen_counted_supply': dstr(frozen_counted_total),
        'frozen_applied_to_requirement': dstr(frozen_applied_total),
        'requirement_after_frozen': dstr(requirement_after_frozen),
        'new_planned_total': dstr(planned_total),
        'mps_remaining_unplanned': dstr(remaining_total),
        'min_batch_extra': dstr(min_batch_extra),
        'extra_production_inventory': dstr(extra_production),
    }
    metrics = [
        {'label': 'S&OP 排产前净需求', 'value': dstr(total_gap)},
        {'label': 'MPS 新增排产量', 'value': dstr(planned_total)},
        {'label': 'MPS 未安排生产量', 'value': dstr(remaining_total)},
        {'label': 'MPS 缺口覆盖率(%)', 'value': dstr(min(Decimal('100'), fmt_pct(planned_total, total_gap)))},
        {'label': '额外库存（最小起做量等）', 'value': dstr(extra_production)},
    ]
    result = {
        'allocations': public_allocs,
        'remaining_gaps': remaining_gaps,
        'semi_batches': semi_batches,
        'frozen_supply': frozen_rows_public,
        'sop_gaps': sop_result['gap_rows'],
        'factory_summary': factory_summary,
        'material_summary': material_summary,
        'metrics': metrics,
        'sop_metrics': sop_result['metrics'],
        'reconciliation': reconciliation,
        'selected_demand_version': sop_result['selected_demand_version'],
        'raw': {'total_gap': dstr(total_gap), 'planned_total': dstr(planned_total), 'remaining_total': dstr(remaining_total),
                'requirement_after_frozen': dstr(requirement_after_frozen), 'extra_production': dstr(extra_production)},
    }
    return result, list(dict.fromkeys(warnings))


# ---------------------------------------------------------------------------
# 产能负荷（只读展示）
# ---------------------------------------------------------------------------
def compute_capacity_load(inputs, rules, mps_rows=None, semi_batches=None):
    rules.require('R-M-001')
    rules.require('R-M-003')
    rules.require('R-M-004')
    warnings = list(rules.warnings)
    mps_rows = mps_rows or []
    semi_batches = semi_batches or []
    get_cap = _index_capacities(inputs['capacities'])
    slots = sorted([c for c in inputs['calendars']], key=lambda c: (c.line.code, c.start_time))
    frozen_by_slot = {}
    for f in inputs['frozen']:
        frozen_by_slot.setdefault((f.line_id, f.plan_date, f.shift_code), []).append(f)
    mps_by_slot = {}
    for row in mps_rows:
        key = (row['line_id'], row['plan_date'], row['shift_code'])
        mps_by_slot.setdefault(key, []).append(row)
    semi_by_slot = {}
    for b in semi_batches:
        b_date = date.fromisoformat(b['plan_date']) if isinstance(b['plan_date'], str) else b['plan_date']
        key = (b['line_id'], b_date, b['shift_code'])
        semi_by_slot.setdefault(key, []).append(b)

    rows = []
    total_avail = total_load = total_rated = ZERO
    for cal in slots:
        duration = Decimal(str((cal.end_time - cal.start_time).total_seconds())) / HOURS
        downtime = Decimal(cal.downtime_minutes or 0) / Decimal('60')
        effective = max(ZERO, duration - downtime)
        if cal.calendar_type != '生产':
            rows.append({
                'line_code': cal.line.code, 'factory_code': cal.line.factory.code,
                'plan_date': cal.plan_date.isoformat(), 'shift_code': cal.shift_code,
                'start': _local_str(cal.start_time), 'end': _local_str(cal.end_time), 'calendar_type': cal.calendar_type,
                'available_hours': '0', 'downtime_hours': '0', 'frozen_hours': '0', 'planned_hours': '0',
                'semi_hours': '0', 'changeover_hours': '0', 'load_hours': '0', 'load_pct': '0', 'status': cal.calendar_type,
                'rated_capacity': '0', 'actual_available_capacity': '0',
                'detail': f'日历类型为“{cal.calendar_type}”，不可排产',
            })
            continue
        frozen_hours = planned_hours = semi_hours = ZERO
        items = []
        rated_text = ''
        for f in frozen_by_slot.get((cal.line_id, cal.plan_date, cal.shift_code), []):
            qty = convert_qty(f.frozen_qty, f.uom, f.sku.base_uom)
            cap = get_cap(cal.line_id, f.sku_id, cal.plan_date)
            rate = cap_rate_boxes(cap, f.sku) if cap else ZERO
            if cap is None or rate <= 0:
                warnings.append(f'冻结排产 {cal.line.code} {cal.plan_date} {cal.shift_code} {f.sku.code} 缺少额定产能。')
                continue
            h = qty / rate
            frozen_hours += h
            items.append((f.sku_id, h, f'冻结 {f.sku.code}'))
            rated_text = f'{dstr(rate)} 箱/h'
        for r in mps_by_slot.get((cal.line_id, cal.plan_date, cal.shift_code), []):
            qty = to_dec(r['quantity'])
            sku = r.get('sku')
            if sku is None:
                sku = SKU.objects.filter(pk=r['sku_id']).select_related('base_uom').first()
            cap = get_cap(cal.line_id, r['sku_id'], cal.plan_date)
            rate = cap_rate_boxes(cap, sku) if cap else ZERO
            if cap is None or rate <= 0:
                warnings.append(f'MPS 计划 {cal.line.code} {cal.plan_date} {cal.shift_code} {r["sku_code"]} 缺少额定产能。')
                continue
            h = qty / rate
            planned_hours += h
            items.append((r['sku_id'], h, f'MPS {r["sku_code"]}'))
            rated_text = f'{dstr(rate)} 箱/h'
        for b in semi_by_slot.get((cal.line_id, cal.plan_date, cal.shift_code), []):
            h = to_dec(b['hours_used'])
            semi_hours += h
            items.append((None, h, f'半成品 {b["semi_code"]} {b["batch_code"]}'))
        co_hours = ZERO
        detail_bits = []
        prev_sku = None
        for sku_id, _h, _label in items:
            if sku_id is None:
                continue  # 半成品组批不参与成品 SKU 清洗换线
            if prev_sku is not None and sku_id != prev_sku:
                minutes, src = _changeover_minutes(inputs['changeover'], cal.line_id, prev_sku, sku_id, rules)
                co_hours += Decimal(minutes) / Decimal('60')
                detail_bits.append(f'换线 {minutes} 分钟（{src}）')
            prev_sku = sku_id
        load = frozen_hours + planned_hours + semi_hours + co_hours
        if effective <= 0:
            pct = ZERO
            status = '不可排产'
        elif load > effective:
            pct = fmt_pct(load, effective); status = '超负荷'
        else:
            pct = fmt_pct(load, effective)
            status = '高负荷' if pct >= 85 else '正常'
        total_avail += effective
        total_load += load
        total_rated += duration
        rows.append({
            'line_code': cal.line.code, 'factory_code': cal.line.factory.code,
            'plan_date': cal.plan_date.isoformat(), 'shift_code': cal.shift_code,
            'start': _local_str(cal.start_time), 'end': _local_str(cal.end_time), 'calendar_type': cal.calendar_type,
            'available_hours': dstr(effective), 'downtime_hours': dstr(downtime), 'frozen_hours': dstr(frozen_hours),
            'planned_hours': dstr(planned_hours), 'semi_hours': dstr(semi_hours), 'changeover_hours': dstr(co_hours),
            'load_hours': dstr(load), 'load_pct': dstr(pct), 'status': status,
            'rated_capacity': rated_text or '—',
            'actual_available_capacity': f'{dstr((effective * (Decimal(rated_text.split()[0]) if rated_text else ZERO)).to_integral_value(rounding=ROUND_FLOOR))} 箱' if rated_text else '—',
            'detail': '；'.join(detail_bits) if detail_bits else '无换线',
        })
    metrics = [
        {'label': '可用工时(小时)', 'value': dstr(total_avail)},
        {'label': '已负荷工时(小时)', 'value': dstr(total_load)},
        {'label': '平均负荷率(%)', 'value': dstr(fmt_pct(total_load, total_avail))},
        {'label': '班次数', 'value': str(len(rows))},
        {'label': '额定工时(小时)', 'value': dstr(total_rated)},
    ]
    return {'rows': rows, 'metrics': metrics}, warnings


# ---------------------------------------------------------------------------
# 工厂日计划 + 质量放行 + 按期保供
# ---------------------------------------------------------------------------
def _release_lag_or_none(inputs, rules, sku_id):
    lag, _p = _release_lag_hours(inputs, rules, sku_id)
    return lag


def _allocate_demand(demand_items, supplies):
    """两阶段分配：按期（可用/放行时间 ≤ 交期）→ 延期（剩余晚到/未放行供给）。
    demand_items: [{key, sku_id, node_id, qty, priority, due_dt}]
    supplies: [{key, sku_id, node_id(可选供给范围), qty, remaining, available_dt, source_type, source_priority, ...}]"""
    states = []
    for d in sorted(demand_items, key=lambda x: (x.get('priority', 100), x['due_dt'], x.get('sku_sort', ''), x.get('node_sort', ''))):
        states.append({
            'demand': d, 'qty': to_dec(d['qty']), 'due_dt': d['due_dt'],
            'on_time': ZERO, 'delayed': ZERO, 'on_time_by_source': {}, 'delayed_by_source': {},
        })
    # 第一阶段：按期
    for st in states:
        d = st['demand']
        need = st['qty']
        if d['qty'] <= 0:
            continue
        eligible = []
        for s in supplies:
            if s['sku_id'] != d['sku_id'] or s['remaining'] <= 0:
                continue
            if s.get('node_id') and s['node_id'] != d['node_id']:
                continue
            if s['available_dt'] is not None and s['available_dt'] <= st['due_dt']:
                eligible.append(s)
        eligible.sort(key=lambda s: (s.get('source_priority', 9), s['available_dt'], s.get('plan_date', ''), s.get('batch_code', '')))
        for s in eligible:
            if need <= 0:
                break
            take = min(s['remaining'], need)
            s['remaining'] -= take
            st['on_time'] += take
            st['on_time_by_source'][s['source_type']] = st['on_time_by_source'].get(s['source_type'], ZERO) + take
            need -= take
    # 第二阶段：延期（按可用时间由早到晚；未放行/未知放行时间放最后）
    for st in states:
        d = st['demand']
        need = st['qty'] - st['on_time']
        if need <= 0:
            continue
        late = []
        for s in supplies:
            if s['sku_id'] != d['sku_id'] or s['remaining'] <= 0:
                continue
            if s.get('node_id') and s['node_id'] != d['node_id']:
                continue
            late.append(s)
        late.sort(key=lambda s: (s['available_dt'] is None, s['available_dt'] or st['due_dt'],
                                 s.get('source_priority', 9), s.get('plan_date', ''), s.get('batch_code', '')))
        for s in late:
            if need <= 0:
                break
            take = min(s['remaining'], need)
            s['remaining'] -= take
            st['delayed'] += take
            st['delayed_by_source'][s['source_type']] = st['delayed_by_source'].get(s['source_type'], ZERO) + take
            need -= take
    return states


def compute_daily(inputs, rules, mps_run):
    rules.require('R-D-001')
    rules.require('R-D-002')
    rules.require('R-D-003')
    warnings = list(rules.warnings)
    mps_result = mps_run.result or {}
    allocations = mps_result.get('allocations') or []
    semi_batches = mps_result.get('semi_batches') or []
    version = inputs['version']
    active_params, display_params = _active_release_params(inputs, rules)
    if not active_params:
        warnings.append('没有生效的质量放行参数（已确认或演示场景演示假设），产出预计放行时间无法确定，未放行产出一律不可提前抵扣需求。')

    cal_by_slot = {}
    for cal in inputs['calendars']:
        cal_by_slot[(cal.line_id, cal.plan_date, cal.shift_code)] = cal
    confirmed_keys = set()
    for i in inputs['inventory']:
        if i.release_status != '已放行':
            continue
        k = dedupe_key(i.source_doc_no, i.source_line_no, i.batch_no, i.sku_id)
        if k:
            confirmed_keys.add(k)

    rows = []
    batch_counters = {}
    for f in sorted(inputs['frozen'], key=lambda x: (x.plan_date, x.line.code, x.shift_code, x.pk)):
        qty = convert_qty(f.frozen_qty, f.uom, f.sku.base_uom)
        cal = cal_by_slot.get((f.line_id, f.plan_date, f.shift_code))
        completion = _aware(f.completion_time) if f.completion_time else None  # 未提供完成时间时保持未知，不以班次结束冒充
        if f.release_time:
            expected_release = _aware(f.release_time)
        else:
            lag = _release_lag_or_none(inputs, rules, f.sku_id)
            expected_release = (completion + timedelta(hours=float(lag))) if (completion and lag is not None) else None
        k = dedupe_key(f.source_doc_no, f.source_line_no, f.batch_no, f.sku_id)
        deduped = bool(k and k in confirmed_keys)
        note = f'R-D-001 冻结排产锁定；预计放行 {_local_str(expected_release) if expected_release else "未确认"}'
        if deduped:
            note += f'；与确认供给同单同行同批次（{f.source_doc_no}/{f.source_line_no}/{f.batch_no}）已去重'
        rows.append({
            'plan_date': f.plan_date.isoformat(), 'factory_id': f.factory_id, 'factory_code': f.factory.code,
            'line_id': f.line_id, 'line_code': f.line.code, 'shift_code': f.shift_code,
            'sku_id': f.sku_id, 'sku_code': f.sku.code, 'quantity': dstr(qty), 'original_qty': dstr(qty),
            'uom_id': f.sku.base_uom_id, 'uom': f.sku.base_uom.code, 'status': '冻结锁定',
            'note': note, 'frozen': True, 'deduped': deduped,
            'supply_node_id': f.supply_node_id,
            'start_time': '', 'completion_time': _local_str(completion) if completion else '',
            'expected_release_time': _local_str(expected_release) if expected_release else '',
            'available_time': _local_str(expected_release) if expected_release else '',
            'release_status': '预计放行' if expected_release else '未放行',
            '_expected_release_sort': expected_release.isoformat() if expected_release else '',
        })
    for a in allocations:
        plan_day = date.fromisoformat(a['plan_date'])
        cal = cal_by_slot.get((a['line_id'], plan_day, a['shift_code']))
        start_dt = None
        if a.get('start_time'):
            start_dt = _aware(datetime.strptime(a['start_time'], '%Y-%m-%d %H:%M'))
        if a.get('end_time'):
            completion = _aware(datetime.strptime(a['end_time'], '%Y-%m-%d %H:%M'))
        else:
            completion = _aware(cal.end_time) if cal else None
        lag = _release_lag_or_none(inputs, rules, a['sku_id'])
        expected_release = (completion + timedelta(hours=float(lag))) if (completion and lag is not None) else None
        rows.append({
            'plan_date': a['plan_date'], 'factory_id': a['factory_id'], 'factory_code': a['factory_code'],
            'line_id': a['line_id'], 'line_code': a['line_code'], 'shift_code': a['shift_code'],
            'sku_id': a['sku_id'], 'sku_code': a['sku_code'], 'quantity': a['quantity'],
            'original_qty': a['quantity'], 'uom_id': a['uom_id'], 'uom': a['uom'],
            'status': '日计划建议', 'note': a.get('note', ''), 'frozen': False, 'deduped': False,
            'supply_node_id': None,
            'start_time': _local_str(start_dt) if start_dt else '',
            'completion_time': _local_str(completion) if completion else '',
            'expected_release_time': _local_str(expected_release) if expected_release else '',
            'available_time': _local_str(expected_release) if expected_release else '',
            'release_status': '预计放行' if expected_release else '未放行',
            '_expected_release_sort': expected_release.isoformat() if expected_release else '',
        })
    rows.sort(key=lambda r: (r['plan_date'], r['line_code'], r['shift_code'], 0 if r['frozen'] else 1, r['sku_code'], r.get('start_time', '')))
    for r in rows:
        key = (r['line_code'], r['plan_date'], r['shift_code'], r['sku_code'])
        batch_counters[key] = batch_counters.get(key, 0) + 1
        r['batch_code'] = f'{r["line_code"]}-{r["plan_date"].replace("-", "")}-{r["shift_code"]}-{r["sku_code"]}-B{batch_counters[key]:02d}'

    # 班次产能校验（R-D-002）：包含冻结、MPS 建议、半成品与换线
    load, load_warnings = compute_capacity_load(inputs, rules, [{
        'line_id': a['line_id'], 'plan_date': date.fromisoformat(a['plan_date']),
        'shift_code': a['shift_code'], 'sku_id': a['sku_id'], 'sku_code': a['sku_code'], 'quantity': a['quantity'],
    } for a in allocations], semi_batches)
    warnings.extend(load_warnings)
    slot_checks = load['rows']
    for chk in slot_checks:
        if chk['status'] == '超负荷':
            warnings.append(f'{chk["line_code"]} {chk["plan_date"]} {chk["shift_code"]} 负荷 {chk["load_pct"]}% 超过 100%。')

    # A06 净需求口径（排产前净需求缺口 vs 冻结/新增生产产出）
    net_ff, net_leftover = _compute_net_fulfillment(rows, mps_result.get('sop_gaps') or [])
    # 全需求口径：总需求（含现货/确认供给抵扣部分）vs 全部已放行供给 + 冻结 + 新增排产
    norm = normalize_demand(inputs, rules, mps_run.selected_demand_version_id)
    gross_demands = []
    for (sku_id, node_id, day), item in norm['daily_by_key'].items():
        if item['quantity'] <= 0:
            continue
        gross_demands.append({
            'key': (sku_id, node_id, day.isoformat()), 'sku_id': sku_id, 'node_id': node_id,
            'day': day.isoformat(), 'qty': to_dec(item['quantity']), 'priority': item['priority'],
            'due_dt': item['due_dt'], 'sku_sort': item['sku'].code, 'node_sort': item['node'].code,
        })
    supplies = []
    for i, item in enumerate(inputs['inventory']):
        if item.release_status != '已放行':
            continue
        if version.decision_cutoff and item.decision_cutoff and _aware(item.decision_cutoff) > _aware(version.decision_cutoff):
            continue
        qty = convert_qty(item.quantity, item.uom, item.sku.base_uom)
        avail_dt = _aware(item.available_at) if item.available_at else _end_of_day(item.available_date)
        supplies.append({
            'key': f'SUP-{item.pk}', 'sku_id': item.sku_id, 'node_id': item.node_id, 'qty': qty, 'remaining': qty,
            'available_dt': avail_dt, 'source_type': item.supply_type,
            'source_priority': 0 if item.supply_type == '现货' else 1, 'plan_date': item.available_date.isoformat(),
            'batch_code': item.batch_no or f'SUP-{item.pk}', 'release_status': item.release_status,
        })
    for row in rows:
        qty = to_dec(row['quantity'])
        if qty <= 0 or row.get('deduped'):
            continue
        exp = row.get('_expected_release_sort') or ''
        avail_dt = _aware(datetime.fromisoformat(exp)) if exp else None
        supplies.append({
            'key': f'PROD-{row["batch_code"]}', 'sku_id': row['sku_id'], 'node_id': row.get('supply_node_id'),
            'qty': qty, 'remaining': qty, 'available_dt': avail_dt,
            'source_type': '冻结产出' if row.get('frozen') else '新增排产',
            'source_priority': 2 if row.get('frozen') else 3,
            'plan_date': row['plan_date'], 'batch_code': row['batch_code'], 'release_status': row.get('release_status', ''),
        })
    gross_states = _allocate_demand(gross_demands, supplies)
    gross_rows = []
    _gross_sku_codes = dict(SKU.objects.filter(pk__in={d['sku_id'] for d in gross_demands}).values_list('pk', 'code'))
    for st in gross_states:
        d = st['demand']
        on_time, delayed = st['on_time'], st['delayed']
        unmet = st['qty'] - on_time - delayed
        gross_rows.append({
            'sku_code': next((r['sku_code'] for r in rows if r['sku_id'] == d['sku_id']), _gross_sku_codes.get(d['sku_id'], str(d['sku_id']))),
            'node_code': d['node_sort'], 'demand_date': d['day'], 'due_time': _local_str(d['due_dt']),
            'demand_qty': dstr(st['qty']), 'on_time_qty': dstr(on_time), 'delayed_qty': dstr(delayed),
            'unmet_qty': dstr(unmet),
            'on_time_sources': {k: dstr(v) for k, v in st['on_time_by_source'].items()},
            'delayed_sources': {k: dstr(v) for k, v in st['delayed_by_source'].items()},
            'reason': '按期满足' if (delayed <= 0 and unmet <= 0) else (
                '延期满足（放行晚于交期/未放行）' if unmet <= 0 else
                ('部分满足：按期 %s，延期 %s，未满足 %s' % (dstr(on_time), dstr(delayed), dstr(unmet)))),
        })
    leftover_by_type = {}
    for s in supplies:
        if s['remaining'] > 0:
            leftover_by_type[s['source_type']] = leftover_by_type.get(s['source_type'], ZERO) + s['remaining']
    prod_extra = leftover_by_type.get('冻结产出', ZERO) + leftover_by_type.get('新增排产', ZERO)
    inv_leftover = leftover_by_type.get('现货', ZERO) + leftover_by_type.get('确认供给', ZERO)
    gross_on_time = sum((st['on_time'] for st in gross_states), ZERO)
    gross_delayed = sum((st['delayed'] for st in gross_states), ZERO)
    gross_unmet = sum((st['qty'] - st['on_time'] - st['delayed'] for st in gross_states), ZERO)
    gross_total = sum((st['qty'] for st in gross_states), ZERO)
    fm = {
        'on_time': sum((to_dec(r['on_time_qty']) for r in net_ff), ZERO),
        'delayed': sum((to_dec(r['delayed_qty']) for r in net_ff), ZERO),
        'unmet': sum((to_dec(r['unmet_qty']) for r in net_ff), ZERO),
        'extra': sum(net_leftover.values(), ZERO),
    }
    mps_rec = dict(mps_result.get('reconciliation') or {})
    reconciliation = {
        'demand_scope': {
            'total_demand': dstr(gross_total),
            'on_time_satisfied': dstr(gross_on_time),
            'delayed_satisfied': dstr(gross_delayed),
            'final_unmet': dstr(gross_unmet),
            'equation_ok': (gross_on_time + gross_delayed + gross_unmet) == gross_total,
            'extra_inventory_total': dstr(prod_extra + inv_leftover),
            'extra_production_inventory': dstr(prod_extra),
            'remaining_inventory_supply': dstr(inv_leftover),
            'leftover_by_source': {k: dstr(v) for k, v in leftover_by_type.items()},
        },
        'net_demand_scope': {
            'pre_production_net_requirement': dstr(sum((to_dec(r['demand_gap']) for r in net_ff), ZERO)),
            'on_time_production_satisfied': dstr(fm['on_time']),
            'delayed_production_satisfied': dstr(fm['delayed']),
            'final_unmet': dstr(fm['unmet']),
            'extra_production_inventory': dstr(fm['extra']),
        },
        'mps_reconciliation': mps_rec,
    }
    metrics = [
        {'label': '冻结锁定行数', 'value': str(sum(1 for r in rows if r['frozen']))},
        {'label': '日计划建议行数', 'value': str(sum(1 for r in rows if not r['frozen']))},
        {'label': '冻结数量合计', 'value': dstr(sum((to_dec(r['quantity']) for r in rows if r['frozen']), ZERO))},
        {'label': '建议数量合计', 'value': dstr(sum((to_dec(r['quantity']) for r in rows if not r['frozen']), ZERO))},
    ]
    result = {
        'rows': rows, 'slot_checks': slot_checks, 'metrics': metrics,
        'semi_batches': semi_batches,
        'fulfillment': net_ff,
        'fulfillment_metrics': [
            {'label': '按期满足量', 'value': dstr(fm['on_time'])},
            {'label': '延期可满足量', 'value': dstr(fm['delayed'])},
            {'label': '未满足量', 'value': dstr(fm['unmet'])},
        ],
        'gross_fulfillment': gross_rows,
        'gross_fulfillment_metrics': [
            {'label': '总需求', 'value': dstr(gross_total)},
            {'label': '按期满足量（全需求口径）', 'value': dstr(gross_on_time)},
            {'label': '延期可满足量（全需求口径）', 'value': dstr(gross_delayed)},
            {'label': '最终未满足量（全需求口径）', 'value': dstr(gross_unmet)},
            {'label': '额外库存（生产）', 'value': dstr(prod_extra)},
            {'label': '剩余库存供给', 'value': dstr(inv_leftover)},
        ],
        'reconciliation': reconciliation,
        'source_mps_run': {'id': mps_run.pk, 'input_hash': mps_run.input_hash, 'rule_version': mps_run.rule_version},
        'release_params': display_params,
    }
    return result, list(dict.fromkeys(warnings))


def _parse_due(due_text, day):
    if due_text:
        try:
            return _aware(datetime.strptime(due_text, '%Y-%m-%d %H:%M'))
        except Exception:  # noqa: BLE001
            pass
    return _end_of_day(date.fromisoformat(day))


def _output_supplies_from_rows(daily_rows):
    outputs = []
    for row in daily_rows:
        if row.get('deduped'):
            continue
        qty = to_dec(row['quantity'])
        if qty <= 0:
            continue
        expected = row.get('_expected_release_sort') or ''
        available_dt = None
        if expected:
            try:
                available_dt = _aware(datetime.fromisoformat(expected))
            except Exception:  # noqa: BLE001
                available_dt = _parse_due(row.get('expected_release_time'), row['plan_date'])
        outputs.append({
            'key': f'OUT-{row.get("batch_code", "")}', 'sku_id': row['sku_id'], 'sku_code': row['sku_code'],
            'line_code': row['line_code'], 'plan_date': row['plan_date'], 'qty': qty, 'remaining': qty,
            'available_dt': available_dt, 'source_type': '冻结产出' if row.get('frozen') else '新增排产',
            'source_priority': 2 if row.get('frozen') else 3,
            'release_status': row.get('release_status', ''), 'batch_code': row.get('batch_code', ''),
            'node_id': row.get('supply_node_id'),
        })
    return outputs


def _compute_net_fulfillment(daily_rows, sop_gaps):
    demands = []
    for gap in sop_gaps:
        qty = to_dec(gap['gap_qty'])
        if qty <= 0:
            continue
        demands.append({
            'key': (gap['sku_id'], gap['node_id'], gap['gap_date']), 'sku_id': gap['sku_id'],
            'node_id': gap['node_id'], 'gap_date': gap['gap_date'], 'qty': qty,
            'priority': gap.get('priority', 100), 'due_dt': _parse_due(gap.get('due_time', ''), gap['gap_date']),
            'sku_sort': gap['sku_code'], 'node_sort': gap['node_code'],
            'gap': gap,
        })
    outputs = _output_supplies_from_rows(daily_rows)
    states = _allocate_demand(demands, outputs)
    results = []
    for st in states:
        d = st['demand']
        gap = d['gap']
        on_time, delayed = st['on_time'], st['delayed']
        unmet = st['qty'] - on_time - delayed
        if unmet <= 0 and delayed <= 0:
            reason = '按期满意'
        elif unmet <= 0:
            reason = '产出预计放行时间晚于需求交期或未放行，只能延期满足'
        elif on_time > 0 or delayed > 0:
            reason = f'部分满足：按期 {dstr(on_time)}，延期 {dstr(delayed)}，未满足 {dstr(unmet)}（产能/物料/放行约束）'
        else:
            reason = '无已放行/可用产出，未满足（产能、物料或放行约束）'
        results.append({
            'sku_code': gap['sku_code'], 'node_code': gap['node_code'], 'gap_date': gap['gap_date'],
            'due_time': _local_str(d['due_dt']), 'demand_gap': dstr(st['qty']), 'on_time_qty': dstr(on_time),
            'delayed_qty': dstr(delayed), 'unmet_qty': dstr(unmet), 'reason': reason,
        })
    leftover = {}
    for o in outputs:
        if o['remaining'] > 0:
            leftover[o['source_type']] = leftover.get(o['source_type'], ZERO) + o['remaining']
    return results, leftover


def compute_fulfillment(daily_rows, sop_gaps, warnings=None):
    """兼容入口：净需求口径保供结果（排产前净需求缺口 vs 冻结/新增生产产出）。"""
    results, _leftover = _compute_net_fulfillment(daily_rows, sop_gaps)
    return results




# ---------------------------------------------------------------------------
# 全量复校（人工调整/确认前）
# ---------------------------------------------------------------------------
def validate_daily_run(run):
    """对日计划运行做全量硬约束复校，返回违规列表（空列表=通过）。"""
    inputs = load_scenario_inputs(data_version=run.data_version)
    rules = load_rule_set(demo_enabled=inputs['demo_rules_enabled'])
    version = inputs['version']
    violations = []
    rows = list(run.plan_results.select_related('line', 'sku', 'factory', 'uom').order_by(
        'plan_date', 'line__code', 'shift_code', 'sku__code'))
    # 1) 冻结行不可被改动
    frozen_map = {}
    for f in inputs['frozen']:
        frozen_map[(f.line_id, f.plan_date, f.shift_code, f.sku_id)] = convert_qty(f.frozen_qty, f.uom, f.sku.base_uom)
    for r in rows:
        if r.status == '冻结锁定':
            expected = frozen_map.get((r.line_id, r.plan_date, r.shift_code, r.sku_id))
            if expected is None or r.quantity != expected:
                violations.append(f'冻结计划行被改动：{r.line.code} {r.plan_date} {r.shift_code} {r.sku.code}')
            if r.quantity < 0:
                violations.append(f'冻结计划数量非法：{r.line.code} {r.plan_date} {r.sku.code}')
        elif r.quantity < 0:
            violations.append(f'计划数量为负：{r.line.code} {r.sku.code}')
    # 2) 班次产能（含冻结、计划、半成品、换线、计划停机）
    get_cap = _index_capacities(inputs['capacities'])
    calendars = {(c.line_id, c.plan_date, c.shift_code): c for c in inputs['calendars']}
    by_slot = {}
    for r in rows:
        if r.quantity <= 0:
            continue
        by_slot.setdefault((r.line_id, r.plan_date, r.shift_code), []).append(r)
    for (line_id, plan_date, shift), slot_rows in by_slot.items():
        cal = calendars.get((line_id, plan_date, shift))
        if cal is None or cal.calendar_type != '生产':
            violations.append(f'非生产班次存在计划：{slot_rows[0].line.code} {plan_date} {shift}')
            continue
        duration = Decimal(str((cal.end_time - cal.start_time).total_seconds())) / HOURS
        effective = max(ZERO, duration - Decimal(cal.downtime_minutes or 0) / Decimal('60'))
        load = ZERO
        items = []
        for r in slot_rows:
            cap = get_cap(line_id, r.sku_id, plan_date)
            rate = cap_rate_boxes(cap, r.sku) if cap else ZERO
            if cap is None or rate <= 0:
                violations.append(f'缺少有效额定产能：{r.line.code} {plan_date} {r.sku.code}')
                continue
            h = r.quantity / rate
            load += h
            items.append((r.sku_id, r.sku.code, h))
        items.sort(key=lambda x: x[1])
        prev = None
        for sku_id, _code, _h in items:
            if prev is not None and sku_id != prev:
                try:
                    minutes, _src = _changeover_minutes(inputs['changeover'], line_id, prev, sku_id, rules)
                except PlanInputError:
                    minutes = 0
                load += Decimal(minutes) / Decimal('60')
            prev = sku_id
        for b in run.semi_batches.filter(line_id=line_id, plan_date=plan_date, shift_code=shift):
            load += to_dec(b.hours_used)
        if load > effective + EPS:
            violations.append(f'班次超产能：{slot_rows[0].line.code} {plan_date} {shift} 负荷 {dstr(load)}h 超过有效工时 {dstr(effective)}h')
    # 3) 物料齐套复校（按工厂批次可用时间模拟，不允许负库存/跨厂共享）
    usage_by_sku = {}
    for usage in inputs['material_usage']:
        usage_by_sku.setdefault(usage.sku_id, []).append(usage)
    try:
        warnings = []
        ledger = MaterialLedger(inputs, {}, usage_by_sku, warnings)
        events = []
        # 与 MPS 口径一致：冻结排产优先占用关键包材（R-M-004），再按时间消耗计划行
        for r in rows:
            if r.quantity <= 0:
                continue
            cal = calendars.get((r.line_id, r.plan_date, r.shift_code))
            at = _aware(cal.start_time) if cal else _day_start(r.plan_date)
            if r.status == '冻结锁定':
                _u, shortfall = ledger.consume_frozen(r.factory_id, r.sku_id, r.quantity, at)
                if shortfall > 0:
                    violations.append(f'物料不足（冻结）：工厂 {r.factory.code} {r.plan_date} {r.sku.code} 缺 {dstr(shortfall)}')
                continue
            events.append((at, r))
        events.sort(key=lambda e: (e[0], e[1].pk))
        for at, r in events:
            used, shortfall = ledger.consume(r.factory_id, r.sku_id, r.quantity, at)
            if shortfall > 0:
                violations.append(f'物料不足：工厂 {r.factory.code} 班次 {r.line.code} {r.plan_date} {r.shift_code} {r.sku.code} 缺 {dstr(shortfall)}')
    except PlanInputError as exc:
        violations.append(str(exc))
    # 4) 半成品组批与分装比例复校
    semi_groups = _semi_relations_enabled(inputs['semi_relations'])
    if semi_groups:
        planned_boxes = {}
        for r in rows:
            if r.quantity > 0 and r.status != '冻结锁定':
                planned_boxes[r.sku_id] = planned_boxes.get(r.sku_id, ZERO) + r.quantity
        for semi_id, rels in semi_groups.items():
            semi = next((s for s in inputs['semi_finished'] if s.pk == semi_id), None)
            req = {}
            for rel in rels:
                req[rel.sku_id] = planned_boxes.get(rel.sku_id, ZERO) * rel.qty_per_unit
            total = sum(req.values(), ZERO)
            if total <= 0:
                continue
            eff = _effective_ratios(inputs, rels)
            any_override = any(v[1] for v in eff.values())
            target_map = _effective_target_ratios(eff, rels) if any_override else None
            for rel in rels:
                if rel.sku_id not in req:
                    continue
                share = req[rel.sku_id] / total
                target, has_override = eff[rel.pk]
                if any_override and target_map is not None:
                    target = target_map.get(rel.sku_id, target)
                if rel.ratio_adjustable and not any_override:
                    if rel.max_ratio is not None and share > rel.max_ratio + EPS:
                        violations.append(f'半成品 {semi.code if semi else semi_id} 分装比例超上限：{rel.sku.code} 实际 {dstr(share)} > {dstr(rel.max_ratio)}')
                    if rel.min_ratio is not None and share < rel.min_ratio - EPS:
                        violations.append(f'半成品 {semi.code if semi else semi_id} 分装比例低于下限：{rel.sku.code} 实际 {dstr(share)} < {dstr(rel.min_ratio)}')
                else:
                    if rel.ratio_adjustable:
                        if rel.max_ratio is not None and share > rel.max_ratio + EPS_RATIO:
                            violations.append(f'半成品 {semi.code if semi else semi_id} 场景分装比例超上限：{rel.sku.code} 实际 {dstr(share)} > {dstr(rel.max_ratio)}')
                        if rel.min_ratio is not None and share < rel.min_ratio - EPS_RATIO:
                            violations.append(f'半成品 {semi.code if semi else semi_id} 场景分装比例低于下限：{rel.sku.code} 实际 {dstr(share)} < {dstr(rel.min_ratio)}')
                    if target is not None and abs(share - target) > EPS_RATIO:
                        kind = '场景覆盖比例' if any_override else '固定分装比例'
                        violations.append(f'半成品 {semi.code if semi else semi_id} {kind}不符：{rel.sku.code} 实际 {dstr(share)} ≠ {dstr(target)}')
            batch_good = sum((to_dec(b.good_qty) for b in run.semi_batches.filter(semi_finished_id=semi_id)), ZERO)
            if batch_good + EPS < total:
                violations.append(f'半成品 {semi.code if semi else semi_id} 组批产出 {dstr(batch_good)} 小于需求 {dstr(total)}（数量不守恒）')
            elif semi and semi.max_batch_qty is not None:
                for b in run.semi_batches.filter(semi_finished_id=semi_id):
                    if to_dec(b.good_qty) > to_dec(semi.max_batch_qty) + EPS:
                        violations.append(f'半成品组批 {b.batch_code} 超过最大组批量 {dstr(semi.max_batch_qty)}')
                    effective_min = max(to_dec(semi.min_batch_qty), to_dec(semi.continuous_hours or 0) * to_dec(semi.production_rate))
                    if to_dec(b.good_qty) + EPS < effective_min:
                        violations.append(f'半成品组批 {b.batch_code} 低于最小起做量/连续生产折算量 {dstr(effective_min)}')
                    if to_dec(b.raw_input_qty) * to_dec(b.yield_rate) + Decimal('0.01') < to_dec(b.good_qty):
                        violations.append(f'半成品组批 {b.batch_code} 收率数量不守恒')
    # 4b) 半成品完成可用 → 成品分装开始（时间先后）与共享产线时间不重叠
    if semi_groups:
        batch_map = {}
        for b in run.semi_batches.select_related('semi_finished', 'line'):
            batch_map.setdefault(b.semi_finished_id, []).append(b)
        for semi_id, rels in semi_groups.items():
            batches = batch_map.get(semi_id, [])
            if not batches:
                continue
            sku_ids = {r.sku_id for r in rels}
            dep_rows = [r for r in rows if r.sku_id in sku_ids and r.quantity > 0 and r.start_time]
            dep_rows.sort(key=lambda r: (r.start_time, r.line.code, r.sku.code))
            cumulative = {}
            req_per_box = {r.sku_id: r.qty_per_unit for r in rels}
            for r in dep_rows:
                for sku_id, need in list(cumulative.items()):
                    pass
                r_req = r.quantity * req_per_box.get(r.sku_id, ZERO)
                cumulative[r.sku_id] = cumulative.get(r.sku_id, ZERO) + r_req
                total_req = sum(cumulative.values(), ZERO)
                avail_by_start = sum((to_dec(b.good_qty) for b in batches
                                      if b.available_time and b.available_time <= r.start_time), ZERO)
                if total_req > avail_by_start + EPS:
                    violations.append(
                        f'半成品尚未完成可用即开始分装：{r.line.code} {r.sku.code} 开始 {_local_str(r.start_time)} '
                        f'累计需求 {dstr(total_req)} > 已可用 {dstr(avail_by_start)}')
    # 共享产线活动时间区间不重叠（冻结固定活动按班次起点占用）
    intervals = {}
    for r in rows:
        if r.quantity <= 0 or not r.start_time or r.status == '冻结锁定':
            continue
        cap = get_cap(r.line_id, r.sku_id, r.plan_date)
        rate = cap_rate_boxes(cap, r.sku) if cap else ZERO
        if rate <= 0:
            continue
        end = r.start_time + timedelta(hours=float(r.quantity / rate))
        intervals.setdefault(r.line_id, []).append((r.start_time, end, f'成品 {r.sku.code}'))
    for b in run.semi_batches.filter(start_time__isnull=False, end_time__isnull=False):
        intervals.setdefault(b.line_id, []).append((b.start_time, b.end_time, f'半成品 {b.batch_code}'))
    for line_id, items in intervals.items():
        items.sort(key=lambda x: (x[0], x[1]))
        for i in range(1, len(items)):
            prev_start, prev_end, prev_label = items[i - 1]
            cur_start, cur_end, cur_label = items[i]
            if cur_start < prev_end - timedelta(seconds=1):
                violations.append(
                    f'共享产线活动时间重叠：{prev_label}（至 {_local_str(prev_end)}）与 {cur_label}（自 {_local_str(cur_start)}）')
    # 5) 起做量与连续生产（成品）
    for r in rows:
        if r.quantity <= 0 or r.status == '冻结锁定':
            continue
        rule = _min_batch_for(inputs['min_batch'], r.sku_id, r.line_id)
        if rule is not None:
            cap = get_cap(r.line_id, r.sku_id, r.plan_date)
            rate = cap_rate_boxes(cap, r.sku) if cap else ZERO
            effective_min = convert_qty(rule.min_batch_qty, rule.uom, r.sku.base_uom)
            if rule.continuous_hours and rule.continuous_hours > 0 and rate > 0:
                effective_min = max(effective_min, (rule.continuous_hours * rate).to_integral_value(rounding=ROUND_CEILING))
            if r.quantity < effective_min:
                violations.append(f'低于最小起做量/连续生产要求：{r.line.code} {r.plan_date} {r.sku.code} 数量 {dstr(r.quantity)} < {dstr(effective_min)}')
    return list(dict.fromkeys(violations))


# ---------------------------------------------------------------------------
# 运行、快照、过期控制
# ---------------------------------------------------------------------------
def _source_extra(run_type, source_run):
    if run_type != '日计划':
        return None
    if source_run is None:
        raise PlanInputError('日计划必须指定上游 MPS 计划运行。')
    return {'mps_run_pk': source_run.pk, 'mps_input_hash': source_run.input_hash,
            'allocations': (source_run.result or {}).get('allocations') or [],
            'semi_batches': (source_run.result or {}).get('semi_batches') or []}


def compute_current_hash(run_type, data_version, source_run=None):
    inputs = load_scenario_inputs(data_version=data_version)
    payload = snapshot_payload(inputs)
    return payload_hash(run_type, payload, master_payload(), _source_extra(run_type, source_run))


def is_stale(run):
    if run.parent_run_id:
        return is_stale(run.parent_run)
    if run.source_run_id and is_stale(run.source_run):
        return True
    try:
        inputs = load_scenario_inputs(data_version=DataVersion.objects.get(pk=run.data_version_id))
        extra = _source_extra(run.run_type, run.source_run)
        if run.run_type in ('S&OP', 'MPS') and run.selected_demand_version_id:
            extra = {'selected_demand_version_id': run.selected_demand_version_id}
        current = payload_hash(run.run_type, snapshot_payload(inputs), master_payload(), extra)
    except PlanInputError:
        return True
    return current != run.input_hash


def latest_run(data_version, run_type):
    return active_first(PlanRun.objects.filter(data_version=data_version, run_type=run_type).select_related(
        'source_run', 'data_version', 'selected_demand_version')).first()


def stale_for_display(run):
    """Also reject results detached from the active upstream selection."""
    if is_stale(run):
        return True
    if run.run_type == 'S&OP':
        return False
    mps = run
    if run.run_type == '日计划':
        mps = latest_run(run.data_version, 'MPS')
        if not mps or run.source_run_id != mps.pk:
            return True
    sop = latest_run(run.data_version, 'S&OP')
    return bool(sop and (sop.selected_demand_version_id != mps.selected_demand_version_id
                         or is_stale(sop)))


def current_chain(dv):
    """Return the current batch of each stage with downstream validity propagated."""
    sop, mps, daily = (latest_run(dv, kind) for kind in ('S&OP', 'MPS', '日计划'))
    if sop:
        sop.stale = is_stale(sop)
    if mps:
        mps.stale = (not sop or sop.stale or
                     mps.selected_demand_version_id != sop.selected_demand_version_id or is_stale(mps))
    if daily:
        daily.stale = not mps or mps.stale or daily.source_run_id != mps.pk or is_stale(daily)
    return sop, mps, daily


@transaction.atomic
def run_plan(run_type, scenario=None, data_version=None, source_run=None, selected_demand_version_id=None):
    """生成（或幂等复用）计划运行。相同数据版本+类型+规则版本+输入/主数据/需求版本哈希只生成一次。"""
    if data_version is None:
        if scenario is None:
            raise PlanInputError('必须指定场景或数据版本。')
        from .versioning import get_or_create_version
        data_version = get_or_create_version(scenario)
    # A workspace save can advance the revision after the caller loaded the version.
    data_version = DataVersion.objects.get(pk=data_version.pk)
    inputs = load_scenario_inputs(data_version=data_version)
    rules = load_rule_set(demo_enabled=inputs['demo_rules_enabled'])
    payload = snapshot_payload(inputs)
    master = master_payload()
    extra = _source_extra(run_type, source_run)
    selected_dv_pk = None
    if run_type in ('S&OP', 'MPS'):
        selected, _published = resolve_demand_version(inputs, selected_demand_version_id)
        selected_dv_pk = selected.pk if selected else None
        extra = {'selected_demand_version_id': selected_dv_pk}
    if run_type == 'MPS':
        sop = latest_run(data_version, 'S&OP')
        if sop and sop.selected_demand_version_id == selected_dv_pk and is_stale(sop):
            run_plan('S&OP', data_version=data_version, selected_demand_version_id=selected_dv_pk)
    if run_type == '日计划':
        if source_run.run_type != 'MPS':
            raise PlanInputError('日计划的上游运行必须是 MPS 计划运行。')
        if source_run.data_version_id != data_version.pk:
            raise PlanInputError('日计划与上游 MPS 运行必须属于同一数据版本。')
        if stale_for_display(source_run) or source_run.pk != latest_run(data_version, 'MPS').pk:
            raise PlanStateError('上游 MPS 计划运行已过期，请先重新生成 MPS 后再生成日计划。')
    input_hash = payload_hash(run_type, payload, master, extra)
    existing = PlanRun.objects.filter(data_version=data_version, run_type=run_type,
                                      rule_version=RULE_VERSION, input_hash=input_hash).first()
    if existing:
        return reactivate(existing, PlanRun.objects.filter(data_version=data_version, run_type=run_type)), False
    warnings = list(rules.warnings)
    if run_type == 'S&OP':
        result, warnings = compute_sop(inputs, rules, selected_dv_pk)
    elif run_type == 'MPS':
        result, warnings = compute_mps(inputs, rules, selected_dv_pk)
    elif run_type == '日计划':
        result, warnings = compute_daily(inputs, rules, source_run)
    else:
        raise PlanInputError(f'未知计划类型：{run_type}')

    run = PlanRun.objects.create(
        data_version=data_version, scenario_id=data_version.scenario_id, input_revision=data_version.revision,
        selected_demand_version_id=selected_dv_pk, master_snapshot=master,
        run_type=run_type, rule_version=RULE_VERSION, input_hash=input_hash,
        snapshot=payload, result=result, assumptions=rules.assumptions(),
        warnings=list(dict.fromkeys(warnings)), source_run=source_run if run_type == '日计划' else None,
    )
    if run_type == 'S&OP':
        for gap in result['gap_rows']:
            SupplyGap.objects.create(
                plan_run=run, sku_id=gap['sku_id'], node_id=gap['node_id'], gap_date=gap['gap_date'],
                gap_qty=Decimal(gap['gap_qty']), uom_id=gap['uom_id'], reason=gap['reason'])
    elif run_type == 'MPS':
        for a in result['allocations']:
            start_dt = _aware(datetime.strptime(a['start_time'], '%Y-%m-%d %H:%M')) if a.get('start_time') else None
            end_dt = _aware(datetime.strptime(a['end_time'], '%Y-%m-%d %H:%M')) if a.get('end_time') else None
            PlanResult.objects.create(
                data_version=data_version, plan_run=run, plan_date=date.fromisoformat(a['plan_date']),
                sku_id=a['sku_id'], factory_id=a['factory_id'], line_id=a['line_id'], quantity=Decimal(a['quantity']),
                uom_id=a['uom_id'], rule_version=RULE_VERSION, status='MPS建议', shift_code=a['shift_code'],
                start_time=start_dt, completion_time=end_dt, note=a['note'][:300])
        for gap in result['remaining_gaps']:
            SupplyGap.objects.create(
                plan_run=run, sku_id=gap['sku_id'], node_id=gap['node_id'], gap_date=gap['gap_date'],
                gap_qty=Decimal(gap['gap_qty']), uom_id=gap['uom_id'], reason=gap['reason'])
        _create_semi_batches(run, data_version, result.get('semi_batches') or [])
    elif run_type == '日计划':
        for row in result['rows']:
            start_dt = _aware(datetime.strptime(row['start_time'], '%Y-%m-%d %H:%M')) if row.get('start_time') else None
            completion = _aware(datetime.strptime(row['completion_time'], '%Y-%m-%d %H:%M')) if row.get('completion_time') else None
            expected = _aware(datetime.strptime(row['expected_release_time'], '%Y-%m-%d %H:%M')) if row.get('expected_release_time') else None
            PlanResult.objects.create(
                data_version=data_version, plan_run=run, plan_date=date.fromisoformat(row['plan_date']),
                sku_id=row['sku_id'], factory_id=row['factory_id'], line_id=row['line_id'],
                quantity=Decimal(row['quantity']), uom_id=row['uom_id'], rule_version=RULE_VERSION,
                status=row['status'], shift_code=row['shift_code'], batch_code=row.get('batch_code', ''),
                start_time=start_dt, completion_time=completion, expected_release_time=expected, available_time=expected,
                release_status=row.get('release_status', ''),
                note=row['note'][:300])
        _create_semi_batches(run, data_version, result.get('semi_batches') or [])
    return run, True


def _create_semi_batches(run, data_version, batches):
    for b in batches:
        start_dt = _aware(datetime.strptime(b['start_time'], '%Y-%m-%d %H:%M')) if b.get('start_time') else None
        end_dt = _aware(datetime.strptime(b['end_time'], '%Y-%m-%d %H:%M')) if b.get('end_time') else None
        avail_dt = _aware(datetime.strptime(b['available_time'], '%Y-%m-%d %H:%M')) if b.get('available_time') else None
        SemiBatchPlan.objects.create(
            data_version=data_version, plan_run=run, semi_finished_id=b['semi_id'], factory_id=b['factory_id'],
            line_id=b['line_id'], plan_date=date.fromisoformat(b['plan_date']), shift_code=b['shift_code'],
            batch_code=b['batch_code'], good_qty=Decimal(b['good_qty']), raw_input_qty=Decimal(b['raw_input_qty']),
            yield_rate=Decimal(b['yield_rate']), hours_used=Decimal(b['hours_used']), extra_qty=Decimal(b['extra_qty']),
            start_time=start_dt, end_time=end_dt, available_time=avail_dt,
            consumed_qty=Decimal(b.get('consumed_qty') or '0'), remaining_qty=Decimal(b.get('remaining_qty') or b['good_qty']),
            dependent_skus=','.join(b.get('dependent_skus') or [])[:200],
            uom_id=b['uom_id'], note=b['note'][:300])


def confirm_run(run):
    if stale_for_display(run):
        raise PlanStateError('计划运行已过期，不允许确认。')
    if PlanRun.objects.filter(parent_run=run).exists():
        raise PlanStateError('该计划运行已被新的调整版本替代，不允许再将旧版本作为当前方案确认。')
    if run.status == '已确认':
        return run
    if run.run_type == '日计划':
        violations = validate_daily_run(run)
        if violations:
            raise PlanStateError('日计划未通过全量硬约束复校，不允许确认：' + '；'.join(violations[:3]))
    run.status = '已确认'
    run.confirmed_at = timezone.now()
    run.save(update_fields=['status', 'confirmed_at'])
    return run


def _slot_capacity_limit(run, result_row, exclude_pk):
    inputs = load_scenario_inputs(data_version=run.data_version)
    rules = load_rule_set(demo_enabled=inputs['demo_rules_enabled'])
    rules.require('R-D-002')
    rules.require('R-M-006')
    get_cap = _index_capacities(inputs['capacities'])
    cal = next((c for c in inputs['calendars'] if c.line_id == result_row.line_id
                and c.plan_date == result_row.plan_date and c.shift_code == result_row.shift_code), None)
    if cal is None or cal.calendar_type != '生产':
        raise PlanStateError('计划行所在班次不是可用“生产”班次，无法调整。')
    duration = Decimal(str((cal.end_time - cal.start_time).total_seconds())) / HOURS
    effective = max(ZERO, duration - Decimal(cal.downtime_minutes or 0) / Decimal('60'))
    others = PlanResult.objects.filter(plan_run=run, line_id=result_row.line_id, plan_date=result_row.plan_date,
                                       shift_code=result_row.shift_code, quantity__gt=0).exclude(pk=exclude_pk)
    used = ZERO
    other_skus = set()
    for row in others:
        cap = get_cap(row.line_id, row.sku_id, row.plan_date)
        rate = cap_rate_boxes(cap, row.sku) if cap else ZERO
        if cap is None or rate <= 0:
            raise PlanStateError('同班次存在缺少额定产能的计划行，无法校验。')
        used += row.quantity / rate
        other_skus.add(row.sku_id)
    for b in run.semi_batches.filter(line_id=result_row.line_id, plan_date=result_row.plan_date,
                                     shift_code=result_row.shift_code):
        used += to_dec(b.hours_used)
    co_hours = ZERO
    for other_id in other_skus:
        if other_id != result_row.sku_id:
            minutes, _src = _changeover_minutes(inputs['changeover'], result_row.line_id, other_id, result_row.sku_id, rules)
            co_hours += Decimal(minutes) / Decimal('60')
    remaining_hours = effective - used - co_hours
    if remaining_hours <= 0:
        return ZERO
    cap = get_cap(result_row.line_id, result_row.sku_id, result_row.plan_date)
    rate = cap_rate_boxes(cap, result_row.sku) if cap else ZERO
    if cap is None or rate <= 0:
        raise PlanStateError('该计划行缺少有效额定产能，无法调整。')
    if result_row.sku_id in other_skus:
        co_hours = ZERO
    return (remaining_hours * rate).to_integral_value(rounding=ROUND_FLOOR)




def _refresh_daily_result(inputs, rules, mps_run, rows, result):
    """调整后重算日计划结果 JSON 中的班次校验、净/全需求保供与对账指标（不修改 rows 列表本身）。"""
    version = inputs['version']
    allocations_like = []
    for r in rows:
        if r.get('frozen') or to_dec(r['quantity']) <= 0:
            continue
        allocations_like.append({
            'line_id': r['line_id'], 'plan_date': date.fromisoformat(r['plan_date']),
            'shift_code': r['shift_code'], 'sku_id': r['sku_id'], 'sku_code': r['sku_code'],
            'quantity': r['quantity'],
        })
    semi_batches = result.get('semi_batches') or []
    load, load_warnings = compute_capacity_load(inputs, rules, allocations_like, semi_batches)
    result['slot_checks'] = load['rows']
    result['metrics'] = [
        {'label': '冻结锁定行数', 'value': str(sum(1 for r in rows if r.get('frozen')))},
        {'label': '日计划建议行数', 'value': str(sum(1 for r in rows if not r.get('frozen')))},
        {'label': '冻结数量合计', 'value': dstr(sum((to_dec(r['quantity']) for r in rows if r.get('frozen')), ZERO))},
        {'label': '建议数量合计', 'value': dstr(sum((to_dec(r['quantity']) for r in rows if not r.get('frozen')), ZERO))},
    ]
    sop_gaps = (mps_run.result or {}).get('sop_gaps') or []
    net_ff, net_leftover = _compute_net_fulfillment(rows, sop_gaps)
    norm = normalize_demand(inputs, rules, mps_run.selected_demand_version_id)
    gross_demands = []
    for (sku_id, node_id, day), item in norm['daily_by_key'].items():
        if item['quantity'] <= 0:
            continue
        gross_demands.append({
            'key': (sku_id, node_id, day.isoformat()), 'sku_id': sku_id, 'node_id': node_id,
            'day': day.isoformat(), 'qty': to_dec(item['quantity']), 'priority': item['priority'],
            'due_dt': item['due_dt'], 'sku_sort': item['sku'].code, 'node_sort': item['node'].code,
        })
    supplies = []
    for item in inputs['inventory']:
        if item.release_status != '已放行':
            continue
        if version.decision_cutoff and item.decision_cutoff and _aware(item.decision_cutoff) > _aware(version.decision_cutoff):
            continue
        qty = convert_qty(item.quantity, item.uom, item.sku.base_uom)
        avail_dt = _aware(item.available_at) if item.available_at else _end_of_day(item.available_date)
        supplies.append({
            'key': f'SUP-{item.pk}', 'sku_id': item.sku_id, 'node_id': item.node_id, 'qty': qty, 'remaining': qty,
            'available_dt': avail_dt, 'source_type': item.supply_type,
            'source_priority': 0 if item.supply_type == '现货' else 1, 'plan_date': item.available_date.isoformat(),
            'batch_code': item.batch_no or f'SUP-{item.pk}', 'release_status': item.release_status,
        })
    for row in rows:
        qty = to_dec(row['quantity'])
        if qty <= 0 or row.get('deduped'):
            continue
        exp = row.get('_expected_release_sort') or ''
        avail_dt = _aware(datetime.fromisoformat(exp)) if exp else None
        supplies.append({
            'key': f'PROD-{row.get("batch_code", "")}', 'sku_id': row['sku_id'], 'node_id': row.get('supply_node_id'),
            'qty': qty, 'remaining': qty, 'available_dt': avail_dt,
            'source_type': '冻结产出' if row.get('frozen') else '新增排产',
            'source_priority': 2 if row.get('frozen') else 3,
            'plan_date': row['plan_date'], 'batch_code': row.get('batch_code', ''), 'release_status': row.get('release_status', ''),
        })
    gross_states = _allocate_demand(gross_demands, supplies)
    gross_rows = []
    _gross_sku_codes = dict(SKU.objects.filter(pk__in={d['sku_id'] for d in gross_demands}).values_list('pk', 'code'))
    for st in gross_states:
        d = st['demand']
        on_time, delayed = st['on_time'], st['delayed']
        unmet = st['qty'] - on_time - delayed
        gross_rows.append({
            'sku_code': next((r['sku_code'] for r in rows if r['sku_id'] == d['sku_id']), _gross_sku_codes.get(d['sku_id'], str(d['sku_id']))),
            'node_code': d['node_sort'], 'demand_date': d['day'], 'due_time': _local_str(d['due_dt']),
            'demand_qty': dstr(st['qty']), 'on_time_qty': dstr(on_time), 'delayed_qty': dstr(delayed),
            'unmet_qty': dstr(unmet),
            'on_time_sources': {k: dstr(v) for k, v in st['on_time_by_source'].items()},
            'delayed_sources': {k: dstr(v) for k, v in st['delayed_by_source'].items()},
            'reason': '按期满足' if (delayed <= 0 and unmet <= 0) else (
                '延期满足（放行晚于交期/未放行）' if unmet <= 0 else
                ('部分满足：按期 %s，延期 %s，未满足 %s' % (dstr(on_time), dstr(delayed), dstr(unmet)))),
        })
    leftover_by_type = {}
    for sp in supplies:
        if sp['remaining'] > 0:
            leftover_by_type[sp['source_type']] = leftover_by_type.get(sp['source_type'], ZERO) + sp['remaining']
    prod_extra = leftover_by_type.get('冻结产出', ZERO) + leftover_by_type.get('新增排产', ZERO)
    inv_leftover = leftover_by_type.get('现货', ZERO) + leftover_by_type.get('确认供给', ZERO)
    gross_on_time = sum((st['on_time'] for st in gross_states), ZERO)
    gross_delayed = sum((st['delayed'] for st in gross_states), ZERO)
    gross_unmet = sum((st['qty'] - st['on_time'] - st['delayed'] for st in gross_states), ZERO)
    gross_total = sum((st['qty'] for st in gross_states), ZERO)
    fm = {
        'on_time': sum((to_dec(r['on_time_qty']) for r in net_ff), ZERO),
        'delayed': sum((to_dec(r['delayed_qty']) for r in net_ff), ZERO),
        'unmet': sum((to_dec(r['unmet_qty']) for r in net_ff), ZERO),
        'extra': sum(net_leftover.values(), ZERO),
    }
    result['fulfillment'] = net_ff
    result['fulfillment_metrics'] = [
        {'label': '按期满足量', 'value': dstr(fm['on_time'])},
        {'label': '延期可满足量', 'value': dstr(fm['delayed'])},
        {'label': '未满足量', 'value': dstr(fm['unmet'])},
    ]
    result['gross_fulfillment'] = gross_rows
    result['gross_fulfillment_metrics'] = [
        {'label': '总需求', 'value': dstr(gross_total)},
        {'label': '按期满足量（全需求口径）', 'value': dstr(gross_on_time)},
        {'label': '延期可满足量（全需求口径）', 'value': dstr(gross_delayed)},
        {'label': '最终未满足量（全需求口径）', 'value': dstr(gross_unmet)},
        {'label': '额外库存（生产）', 'value': dstr(prod_extra)},
        {'label': '剩余库存供给', 'value': dstr(inv_leftover)},
    ]
    mps_rec = dict((mps_run.result or {}).get('reconciliation') or {})
    result['reconciliation'] = {
        'demand_scope': {
            'total_demand': dstr(gross_total), 'on_time_satisfied': dstr(gross_on_time),
            'delayed_satisfied': dstr(gross_delayed), 'final_unmet': dstr(gross_unmet),
            'equation_ok': (gross_on_time + gross_delayed + gross_unmet) == gross_total,
            'extra_inventory_total': dstr(prod_extra + inv_leftover),
            'extra_production_inventory': dstr(prod_extra),
            'remaining_inventory_supply': dstr(inv_leftover),
            'leftover_by_source': {k: dstr(v) for k, v in leftover_by_type.items()},
        },
        'net_demand_scope': {
            'pre_production_net_requirement': dstr(sum((to_dec(r['demand_gap']) for r in net_ff), ZERO)),
            'on_time_production_satisfied': dstr(fm['on_time']),
            'delayed_production_satisfied': dstr(fm['delayed']),
            'final_unmet': dstr(fm['unmet']),
            'extra_production_inventory': dstr(fm['extra']),
        },
        'mps_reconciliation': mps_rec,
    }
    return result




def _sync_semi_consumption(inputs, child, child_rows):
    """人工调整后按调整结果重算子版本半成品批次消耗/剩余，旧版本不变。"""
    rels = {rel.sku_id: rel for rel in inputs['semi_relations'] if rel.batch_planning_enabled}
    batches = list(child.semi_batches.order_by('available_time', 'start_time', 'batch_code'))
    for b in batches:
        b.consumed_qty = ZERO
        b.remaining_qty = b.good_qty
    rows = sorted([r for r in child_rows if r.quantity > 0 and r.sku_id in rels],
                  key=lambda r: (r.start_time or _day_start(r.plan_date), r.line_id, r.sku_id))
    for r in rows:
        rel = rels[r.sku_id]
        need = r.quantity * rel.qty_per_unit
        t = _aware(r.start_time) if r.start_time else _end_of_day(r.plan_date)
        for b in batches:
            if need <= 0:
                break
            if b.semi_finished_id != rel.semi_finished_id:
                continue
            if b.available_time and b.available_time > t:
                continue
            if b.remaining_qty <= 0:
                continue
            take = min(b.remaining_qty, need)
            b.remaining_qty -= take
            b.consumed_qty += take
            need -= take
        if need > 0:
            raise PlanStateError(f'调整后半成品供应不足：{r.sku.code} 尚缺 {dstr(need)}')
    for b in batches:
        b.save(update_fields=['consumed_qty', 'remaining_qty'])
    by_code = {b.batch_code: b for b in batches}
    for b in (child.result or {}).get('semi_batches', []):
        obj = by_code.get(b.get('batch_code'))
        if obj is not None:
            b['consumed_qty'] = dstr(obj.consumed_qty)
            b['remaining_qty'] = dstr(obj.remaining_qty)

@transaction.atomic
def apply_adjustment(run, result_row, action, new_qty, reason, operator='计划员（本地演示）'):
    """人工调整：不复写原运行，而是生成新的可追溯结果版本（子 PlanRun + 新 PlanResult 版本）。"""
    if run.run_type != '日计划':
        raise PlanStateError('仅工厂日计划支持计划调整。')
    if stale_for_display(run):
        raise PlanStateError('计划运行已过期，请重新生成后再调整。')
    if run.status == '已确认':
        raise PlanStateError('计划运行已确认，不允许再调整。')
    if run.adjusted_runs.exists():
        raise PlanStateError('该运行已有后续调整版本，请在最新调整版本上继续调整。')
    if result_row.plan_run_id != run.pk:
        raise PlanStateError('计划行不属于该计划运行。')
    if result_row.status == '冻结锁定':
        raise PlanStateError('冻结排产行不可调整（R-D-001）。')
    reason = (reason or '').strip()
    if not reason:
        raise PlanStateError('必须填写调整原因。')
    before = result_row.quantity
    parent_rows = list(run.plan_results.select_related('line', 'sku', 'factory', 'uom').order_by('pk'))
    parent_idx = next((i for i, r in enumerate(parent_rows) if r.pk == result_row.pk), None)
    if parent_idx is None:
        raise PlanStateError('计划行不属于该计划运行。')
    if action == '恢复建议':
        root = run
        while root.parent_run_id:
            root = root.parent_run
        original = next((to_dec(r['quantity']) for r in (root.result or {}).get('rows', [])
                         if not r.get('frozen') and r['line_id'] == result_row.line_id
                         and r['plan_date'] == result_row.plan_date.isoformat()
                         and r['shift_code'] == result_row.shift_code and r['sku_id'] == result_row.sku_id), None)
        if original is None:
            raise PlanStateError('未找到原始建议数量，无法恢复。')
        after = original
    elif action == '取消计划':
        after = ZERO
    elif action == '调整数量':
        try:
            after = Decimal(str(new_qty))
        except Exception as exc:  # noqa: BLE001
            raise PlanStateError('调整数量格式无效。') from exc
        if after < 0:
            raise PlanStateError('调整数量不能小于 0。')
        if after != after.quantize(Decimal('0.01')):
            raise PlanStateError('调整数量最多保留两位小数。')
    else:
        raise PlanStateError('未知调整类型。')
    if after == before:
        raise PlanStateError('调整后数量与当前数量相同。')
    max_qty = _slot_capacity_limit(run, result_row, result_row.pk)
    if after > max_qty:
        raise PlanStateError(f'调整后数量 {dstr(after)} 超过班次产能上限 {dstr(max_qty)}')

    inputs = load_scenario_inputs(data_version=run.data_version)
    rules = load_rule_set(demo_enabled=inputs['demo_rules_enabled'])
    mps_run = run.source_run
    if mps_run is None:
        raise PlanStateError('日计划缺少上游 MPS 运行，无法调整。')
    seq = run.adjusted_runs.count() + 1
    child_hash = hashlib.sha256(f'{run.input_hash}|adj:{run.pk}:{seq}'.encode('utf-8')).hexdigest()
    child = PlanRun.objects.create(
        data_version=run.data_version, scenario_id=run.scenario_id, input_revision=run.input_revision,
        selected_demand_version_id=run.selected_demand_version_id, master_snapshot=run.master_snapshot,
        run_type='日计划', rule_version=run.rule_version, input_hash=child_hash,
        snapshot=run.snapshot, result=copy.deepcopy(run.result), assumptions=run.assumptions,
        warnings=run.warnings, status='草稿', source_run=run.source_run, parent_run=run)
    child_rows = []
    row_pk_map = {}
    for i, pr in enumerate(parent_rows):
        new_pr = PlanResult.objects.create(
            data_version=pr.data_version, plan_run=child, plan_date=pr.plan_date, sku_id=pr.sku_id,
            factory_id=pr.factory_id, line_id=pr.line_id, quantity=pr.quantity, uom_id=pr.uom_id,
            rule_version=pr.rule_version, status=pr.status, shift_code=pr.shift_code, batch_code=pr.batch_code,
            start_time=pr.start_time, completion_time=pr.completion_time, expected_release_time=pr.expected_release_time,
            available_time=pr.available_time, release_status=pr.release_status, note=pr.note)
        child_rows.append(new_pr)
        row_pk_map[pr.pk] = new_pr
    # clone semi batch plans to new version
    for b in run.semi_batches.all():
        SemiBatchPlan.objects.create(
            data_version=b.data_version, plan_run=child, semi_finished_id=b.semi_finished_id,
            factory_id=b.factory_id, line_id=b.line_id, plan_date=b.plan_date, shift_code=b.shift_code,
            batch_code=b.batch_code, good_qty=b.good_qty, raw_input_qty=b.raw_input_qty, yield_rate=b.yield_rate,
            hours_used=b.hours_used, extra_qty=b.extra_qty, start_time=b.start_time, end_time=b.end_time,
            available_time=b.available_time, consumed_qty=b.consumed_qty, remaining_qty=b.remaining_qty,
            dependent_skus=b.dependent_skus, uom_id=b.uom_id, note=b.note)
    # clone prior adjustment history onto new version (traceability)
    for adj in run.adjustments.select_related('plan_result').order_by('pk'):
        mapped = row_pk_map.get(adj.plan_result_id)
        if mapped is not None:
            PlanAdjustment.objects.create(
                plan_run=child, plan_result=mapped, action=adj.action, before_qty=adj.before_qty,
                after_qty=adj.after_qty, reason=adj.reason, rule_version=adj.rule_version, created_by=adj.created_by)

    target = child_rows[parent_idx]
    target.quantity = after
    target.status = '已调整' if after > 0 else '已取消'
    target.note = (target.note + f'；调整：{dstr(before)}→{dstr(after)}（{action}，{reason}）')[:300]
    if after > 0:
        if target.start_time:
            cap = _index_capacities(inputs['capacities'])(target.line_id, target.sku_id, target.plan_date)
            rate = cap_rate_boxes(cap, target.sku) if cap else ZERO
            if rate > 0:
                target.completion_time = target.start_time + timedelta(hours=float(after / rate))
            lag = _release_lag_or_none(inputs, rules, target.sku_id)
            if target.completion_time and lag is not None:
                target.expected_release_time = target.completion_time + timedelta(hours=float(lag))
            elif target.completion_time:
                target.expected_release_time = None
            if target.expected_release_time:
                target.available_time = target.expected_release_time
                target.release_status = '预计放行'
            else:
                target.available_time = None
                target.release_status = '未放行'
        else:
            lag = _release_lag_or_none(inputs, rules, target.sku_id)
            if target.completion_time and lag is not None:
                target.expected_release_time = target.completion_time + timedelta(hours=float(lag))
                target.available_time = target.expected_release_time
                target.release_status = '预计放行'
    else:
        target.completion_time = target.start_time
        target.expected_release_time = None
        target.available_time = None
        target.release_status = '已取消'
    target.save()

    # update result JSON rows and recompute all derived outputs for the new version
    result = copy.deepcopy(run.result)
    result_rows = result.get('rows', [])
    if parent_idx < len(result_rows):
        rr = result_rows[parent_idx]
        rr['quantity'] = dstr(after)
        rr['status'] = target.status
        rr['note'] = target.note
        rr['completion_time'] = _local_str(target.completion_time) if target.completion_time else ''
        rr['expected_release_time'] = _local_str(target.expected_release_time) if target.expected_release_time else ''
        rr['available_time'] = _local_str(target.available_time) if target.available_time else ''
        rr['release_status'] = target.release_status
        rr['_expected_release_sort'] = target.expected_release_time.isoformat() if target.expected_release_time else ''
    _refresh_daily_result(inputs, rules, mps_run, result_rows, result)
    child.result = result
    _sync_semi_consumption(inputs, child, child_rows)
    child.save(update_fields=['result'])
    violations = validate_daily_run(child)
    if violations:
        raise PlanStateError('调整违反硬约束，已拒绝：' + '；'.join(violations[:3]))
    return PlanAdjustment.objects.create(
        plan_run=child, plan_result=target, action=action, before_qty=before, after_qty=after,
        reason=reason[:300], rule_version=RULE_VERSION, created_by=operator)

def copy_demand_version(version, operator='计划员（本地演示）'):
    """复制需求版本为新草稿版本（不复制计划结果；可用于需求调整后对比/指定版本计算）。"""
    from itertools import count
    base_code = version.code
    n = 1
    while DemandVersion.objects.filter(data_version=version.data_version, code=f'{base_code}-COPY{n}').exists():
        n += 1
    new_version = DemandVersion.objects.create(
        data_version=version.data_version, code=f'{base_code}-COPY{n}',
        name=f'{version.name}（复制）', status='草稿', version_no=f'{version.version_no}-C{n}',
        granularity=version.granularity, demand_type=version.demand_type,
        split_profile=version.split_profile, parent_version=version,
        source=version.source, data_nature=version.data_nature, notes=f'由 {version.code} 复制生成，草稿待确认')
    for line in version.lines.all():
        DemandLine.objects.create(
            demand_version=new_version, sku=line.sku, node=line.node, demand_date=line.demand_date,
            quantity=line.quantity, uom=line.uom, granularity=line.granularity, period_end=line.period_end,
            demand_kind=line.demand_kind, order_included_in_forecast=line.order_included_in_forecast,
            adjust_type=line.adjust_type, priority=line.priority, due_time=line.due_time,
            split_profile=line.split_profile, source=line.source, data_nature=line.data_nature)
    return new_version
