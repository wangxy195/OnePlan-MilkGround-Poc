"""DEV-02 合成演示案例（CASE-A01 ~ CASE-A04，各含 V0 基准 / V1 异常 / V2 恢复建议）。

所有数据均为合成数据/演示假设，可通过手工计算核对；不读取客户原始资料。
每个版本使用独立 Scenario + DataVersion（非参考、显式启用演示假设规则）。
"""
from datetime import date, datetime, time
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from ..models import (
    Uom, SKU, ProductFamily, SemiFinished, SkuSemiRelation, Factory, ProductionLine, SupplyNode,
    DemandVersion, DemandLine, DemandSplitProfile, DemandSplitWeight, FinishedInventorySupply,
    LineSkuQualification, LineCapacity, MinBatchRule, ProductionCalendar, ChangeoverRule,
    FrozenProductionPlan, KeyMaterialUsage, MaterialInventory, ReleaseParameter,
)
from .versioning import get_or_create_version

SOURCE = 'DEV-02 GAP 合成案例'
DEMO_INPUTS = {'demand': 120, 'demand_other': 20, 'stock': 30, 'line_hours': 8,
               'packs': 30, 'pack_date': '2026-12-09T08:00'}


def _dt(day, hour, minute=0):
    from datetime import timedelta
    if hour >= 24:
        day = day + timedelta(days=hour // 24)
        hour = hour % 24
    return timezone.make_aware(datetime.combine(day, time(hour, minute)), timezone.get_current_timezone())


def D(n):
    return date(2026, 12, n)


def ensure_master():
    box = Uom.objects.get(code='BOX')
    kg = Uom.objects.get(code='KG')
    ton = Uom.objects.get(code='TON')
    st = Uom.objects.get(code='SET')
    fam = ProductFamily.objects.get(code='FAM-125')
    f1 = Factory.objects.get(code='F01')
    f2 = Factory.objects.get(code='F02')
    l1 = ProductionLine.objects.get(code='L01')
    l2 = ProductionLine.objects.get(code='L02')
    l3 = ProductionLine.objects.get(code='L03')
    for code, name in [('SKU-CASE-A', '案例125g原味（合成）'), ('SKU-CASE-B', '案例125g草莓（合成）'),
                       ('SKU-SPLIT-A', '分装规格A（合成）'), ('SKU-SPLIT-B', '分装规格B（合成）')]:
        sku, _ = SKU.objects.get_or_create(code=code, defaults={
            'name': name, 'product_family': fam, 'spec': '125g×16', 'net_weight_g': Decimal('2000'),
            'base_uom': box, 'shelf_life_days': 21, 'temp_zone': '冷藏',
            'data_nature': '合成数据', 'source': SOURCE})
        if sku.net_weight_g != Decimal('2000'):
            sku.net_weight_g = Decimal('2000')
            sku.save(update_fields=['net_weight_g'])
    semi, _ = SemiFinished.objects.get_or_create(code='SF-SPLIT', defaults={
        'name': '分装用发酵乳基料（合成）', 'spec': '散装', 'uom': kg, 'shelf_life_days': 3,
        'min_batch_qty': Decimal('200'), 'max_batch_qty': Decimal('500'),
        'continuous_hours': Decimal('0.5'), 'yield_rate': Decimal('0.95'),
        'production_rate': Decimal('400'), 'production_line': l3,
        'data_nature': '演示假设', 'source': SOURCE})
    SemiFinished.objects.filter(pk=semi.pk).update(
        min_batch_qty=Decimal('200'), max_batch_qty=Decimal('500'), continuous_hours=Decimal('0.5'),
        yield_rate=Decimal('0.95'), production_rate=Decimal('400'), production_line=l3)
    rels = [
        ('SKU-SPLIT-A', Decimal('2.0'), Decimal('0.6'), True, Decimal('0.5'), Decimal('0.7')),
        ('SKU-SPLIT-B', Decimal('2.0'), Decimal('0.4'), True, Decimal('0.3'), Decimal('0.5')),
    ]
    for sku_code, qty, ratio, adjustable, min_r, max_r in rels:
        sku = SKU.objects.get(code=sku_code)
        obj, _ = SkuSemiRelation.objects.get_or_create(sku=sku, semi_finished=semi, defaults={
            'qty_per_unit': qty, 'uom': kg, 'split_ratio': ratio, 'ratio_adjustable': adjustable,
            'min_ratio': min_r, 'max_ratio': max_r, 'batch_planning_enabled': True,
            'data_nature': '演示假设'})
        SkuSemiRelation.objects.filter(pk=obj.pk).update(
            qty_per_unit=qty, uom=kg, split_ratio=ratio, ratio_adjustable=adjustable,
            min_ratio=min_r, max_ratio=max_r, batch_planning_enabled=True)
    return {'box': box, 'kg': kg, 'ton': ton, 'set': st, 'f1': f1, 'f2': f2, 'l1': l1, 'l2': l2, 'l3': l3}


def _case_version(code, version, suffix, cycle_start, cycle_end, decision_cutoff):
    title = f'{code} {version} {suffix}（合成）'
    scenario = Scenario_get_or_create(title)
    dv = get_or_create_version(scenario)
    dv.simulation_code = code
    dv.simulation_version = version
    dv.demo_rules_enabled = True
    dv.cycle_start = cycle_start
    dv.cycle_end = cycle_end
    dv.decision_cutoff = decision_cutoff
    dv.revision = 1
    dv.save()
    return scenario, dv


def Scenario_get_or_create(title):
    from poc.models import Scenario
    scenario, _ = Scenario.objects.get_or_create(
        title=title, defaults={'chain': 'A', 'baseline': False, 'inputs': DEMO_INPUTS})
    return scenario


def _populated(dv):
    return DemandVersion.objects.filter(data_version=dv).exists()


def _profile(dv, code, name, basis, weights):
    profile, _ = DemandSplitProfile.objects.get_or_create(data_version=dv, code=code, defaults={
        'name': name, 'basis': basis, 'notes': '显式权重拆分（演示假设），禁止默认平均拆分'})
    for bucket, weight in weights.items():
        DemandSplitWeight.objects.get_or_create(profile=profile, bucket=bucket, defaults={'weight': Decimal(weight)})
    return profile


def _demand_version(dv, code, name, status, version_no, granularity, demand_type, lines):
    version, _ = DemandVersion.objects.get_or_create(data_version=dv, code=code, defaults={
        'name': name, 'status': status, 'version_no': version_no, 'granularity': granularity,
        'demand_type': demand_type, 'source': SOURCE, 'data_nature': '合成数据'})
    for spec in lines:
        DemandLine.objects.get_or_create(
            demand_version=version, sku_id=spec['sku'].pk, node_id=spec['node'].pk,
            demand_date=spec['date'], defaults={
                'quantity': Decimal(spec['qty']), 'uom': spec.get('uom', None) or spec['sku'].base_uom,
                'granularity': spec.get('granularity', '日'), 'period_end': spec.get('period_end'),
                'demand_kind': spec.get('kind', '预测'),
                'order_included_in_forecast': spec.get('included', False),
                'adjust_type': spec.get('adjust', '正常'), 'priority': spec.get('priority', 100),
                'due_time': spec.get('due_time'), 'split_profile': spec.get('profile'),
                'source': SOURCE, 'data_nature': '合成数据'})
    return version


def _capacity(dv, m, quals, caps):
    for factory, line, sku, ok in quals:
        LineSkuQualification.objects.get_or_create(data_version=dv, line=line, sku=sku, defaults={
            'factory': factory, 'qualified': ok, 'data_nature': '合成数据', 'source': SOURCE})
    for line, sku, rated, rate, rate_uom in caps:
        kwargs = {
            'rated_boxes_per_hour': Decimal(rated), 'shift_hours': Decimal('8'),
            'effective_from': D(1), 'effective_to': D(31), 'data_nature': '合成数据'}
        if rate is not None:
            kwargs['capacity_rate'] = Decimal(rate)
            kwargs['rate_uom'] = rate_uom
        LineCapacity.objects.get_or_create(data_version=dv, line=line, sku=sku, effective_from=D(1), defaults=kwargs)


def _common_rules_for_version(dv, m, lag='4', week_profile=None, month_profile=None):
    for sku in [SKU.objects.get(code='SKU-CASE-A'), SKU.objects.get(code='SKU-CASE-B')]:
        MinBatchRule.objects.get_or_create(data_version=dv, sku=sku, line=None, defaults={
            'min_batch_qty': Decimal('20'), 'continuous_hours': Decimal('0'), 'uom': m['box'],
            'data_nature': '演示假设'})
    ReleaseParameter.objects.get_or_create(data_version=dv, sku=None, param_name='放行检验时长', defaults={
        'param_value': lag, 'unit': '小时', 'effective_from': D(1),
        'confirmation_status': '演示假设', 'data_nature': '演示假设'})
    for line, clean, co in [(m['l1'], 10, 20), (m['l3'], 15, 15)]:
        ChangeoverRule.objects.get_or_create(data_version=dv, line=line, from_sku=None, to_sku=None, defaults={
            'cleaning_minutes': clean, 'changeover_minutes': co, 'data_nature': '演示假设'})


def _calendar(dv, m, days, lines, shift='D1', start_hour=8, end_hour=16, downtime=None, calendar_type='生产'):
    downtime = downtime or {}
    for day in days:
        for line in lines:
            ProductionCalendar.objects.get_or_create(
                data_version=dv, line=line, plan_date=day, shift_code=shift, defaults={
                    'factory': line.factory, 'sku': None,
                    'start_time': _dt(day, start_hour), 'end_time': _dt(day, end_hour),
                    'calendar_type': calendar_type, 'downtime_minutes': downtime.get((day, line.code), 0),
                    'data_nature': '合成数据'})


def _material(dv, m, factory, code, name, qty, doc_no, batch_no, available_day, available_hour=8):
    return MaterialInventory.objects.create(
        data_version=dv, factory=factory, material_code=code, material_name=name,
        available_qty=Decimal(qty), uom=m['set'], available_at=_dt(available_day, available_hour),
        expected_arrival=_dt(available_day, available_hour), doc_no=doc_no, batch_no=batch_no,
        data_nature='合成数据')


def _supply(dv, m, sku, node, stype, qty, avail_day, *, doc_no='', batch_no='', line_no='1',
            available_hour=8, release_status='已放行', decision_cutoff=None):
    obj = FinishedInventorySupply.objects.create(
        data_version=dv, sku=sku, node=node, supply_type=stype, quantity=Decimal(qty),
        available_date=avail_day, available_at=_dt(avail_day, available_hour),
        decision_cutoff=decision_cutoff, release_status=release_status,
        source_doc_no=doc_no, source_line_no=line_no, batch_no=batch_no, uom=m['box'], source=SOURCE,
        data_nature='合成数据')
    return obj


def seed_case_a01(m):
    code = 'CASE-A01'
    node = SupplyNode.objects.get(code='N-ZA')
    sku_a = SKU.objects.get(code='SKU-CASE-A')
    sku_b = SKU.objects.get(code='SKU-CASE-B')
    week_weights = {1: '1', 2: '1', 3: '1', 4: '1', 5: '2', 6: '1', 7: '1'}
    month_weights = {d: ('1' if d <= 7 else ('2' if d <= 14 else '0')) for d in range(1, 32)}
    for version, suffix in [('V0', '需求版本调整与周度保供基准'), ('V1', '需求版本调整与周度保供异常'),
                            ('V2', '需求版本调整与周度保供恢复')]:
        _scenario, dv = _case_version(code, version, suffix, D(1), D(14), _dt(D(1), 0))
        if _populated(dv):
            if version in ('V1', 'V2'):
                demand_v = DemandVersion.objects.filter(data_version=dv, code=f'DV-A01-{version}').first()
                if demand_v:
                    DemandLine.objects.get_or_create(
                        demand_version=demand_v, sku=sku_b, node=node, demand_date=D(7), defaults={
                            'quantity': Decimal('30'), 'uom': sku_b.base_uom, 'adjust_type': '减少',
                            'source': SOURCE, 'data_nature': '合成数据'})
            continue
        month_profile = _profile(dv, 'SP-MONTH', '月内日权重（前7天1、次7天2、其余0）', '月', month_weights)
        week_profile = _profile(dv, 'SP-WEEK', '周内日权重（周五2、其余1）', '周', week_weights)
        if version == 'V0':
            lines = [
                {'sku': sku_a, 'node': node, 'date': D(1), 'period_end': D(31), 'granularity': '月',
                 'qty': 630, 'profile': month_profile},
                {'sku': sku_b, 'node': node, 'date': D(3), 'qty': 100},
                {'sku': sku_b, 'node': node, 'date': D(5), 'qty': 100},
                {'sku': sku_b, 'node': node, 'date': D(7), 'qty': 50},
            ]
            _demand_version(dv, 'DV-A01-V0', 'A01 基准需求（月+日，已发布）', '已发布', 'V0', '混合', '预测', lines)
            # 另一周度需求版本（草稿，仅对比展示）
            alt_lines = [
                {'sku': sku_a, 'node': node, 'date': D(1), 'period_end': D(7), 'granularity': '周',
                 'qty': 240, 'profile': week_profile},
                {'sku': sku_b, 'node': node, 'date': D(3), 'qty': 100},
            ]
            _demand_version(dv, 'DV-A01-WK', 'A01 周度备选版本（草稿，仅差异对比）', '草稿', 'WK', '混合', '预测', alt_lines)
            _supply(dv, m, sku_a, node, '现货', 100, D(1), doc_no='STK-A01-A', batch_no='BA01A')
            _supply(dv, m, sku_b, node, '现货', 50, D(1), doc_no='STK-A01-B', batch_no='BA01B')
        elif version == 'V1':
            lines = [
                {'sku': sku_a, 'node': node, 'date': D(1), 'period_end': D(31), 'granularity': '月',
                 'qty': 780, 'profile': month_profile, 'adjust': '增加'},
                {'sku': sku_b, 'node': node, 'date': D(3), 'qty': 120, 'adjust': '增加'},
                {'sku': sku_b, 'node': node, 'date': D(4), 'qty': 100, 'adjust': '提前'},
                {'sku': sku_b, 'node': node, 'date': D(6), 'qty': 80, 'kind': '急单', 'priority': 1,
                 'adjust': '增加', 'due_time': _dt(D(6), 12)},
                {'sku': sku_b, 'node': node, 'date': D(7), 'qty': 30, 'adjust': '减少'},
                {'sku': sku_b, 'node': node, 'date': D(9), 'qty': 40, 'adjust': '延期'},
            ]
            _demand_version(dv, 'DV-A01-V1', 'A01 异常需求（增减/提前/延期/急单，已发布）', '已发布', 'V1', '混合', '调整', lines)
            _supply(dv, m, sku_a, node, '现货', 100, D(1), doc_no='STK-A01-A', batch_no='BA01A')
            _supply(dv, m, sku_b, node, '现货', 50, D(1), doc_no='STK-A01-B', batch_no='BA01B')
        else:
            lines = [
                {'sku': sku_a, 'node': node, 'date': D(1), 'period_end': D(31), 'granularity': '月',
                 'qty': 780, 'profile': month_profile, 'adjust': '增加'},
                {'sku': sku_b, 'node': node, 'date': D(3), 'qty': 120, 'adjust': '增加'},
                {'sku': sku_b, 'node': node, 'date': D(4), 'qty': 100, 'adjust': '提前'},
                {'sku': sku_b, 'node': node, 'date': D(6), 'qty': 80, 'kind': '急单', 'priority': 1,
                 'adjust': '增加', 'due_time': _dt(D(6), 12)},
                {'sku': sku_b, 'node': node, 'date': D(7), 'qty': 30, 'adjust': '减少'},
                {'sku': sku_b, 'node': node, 'date': D(9), 'qty': 40, 'adjust': '延期'},
            ]
            _demand_version(dv, 'DV-A01-V2', 'A01 恢复需求（同 V1 调整，已发布）', '已发布', 'V2', '混合', '调整', lines)
            _supply(dv, m, sku_a, node, '现货', 100, D(1), doc_no='STK-A01-A', batch_no='BA01A')
            _supply(dv, m, sku_b, node, '现货', 50, D(1), doc_no='STK-A01-B', batch_no='BA01B')
            _supply(dv, m, sku_a, node, '确认供给', 200, D(8), doc_no='CNF-A01-01', batch_no='BCNF-A01')
            _calendar(dv, m, [D(d) for d in range(2, 7)], [m['l1'], m['l2'], m['l3']],
                      shift='D2', start_hour=16, end_hour=24)
        quals = [(m['f1'], m['l1'], sku_a, True), (m['f1'], m['l1'], sku_b, True),
                 (m['f1'], m['l2'], sku_b, True), (m['f2'], m['l3'], sku_a, True), (m['f2'], m['l3'], sku_b, True)]
        caps = [(m['l1'], sku_a, '100', '200', m['kg']), (m['l1'], sku_b, '100', '0.2', m['ton']),
                (m['l2'], sku_b, '120', None, None), (m['l3'], sku_a, '80', None, None), (m['l3'], sku_b, '80', None, None)]
        _capacity(dv, m, quals, caps)
        _calendar(dv, m, [D(d) for d in range(1, 15)], [m['l1'], m['l2'], m['l3']])
        _common_rules_for_version(dv, m)
        for sku, mat, name in [(sku_a, 'MAT-CASE-A', '案例A包材（合成）'), (sku_b, 'MAT-CASE-B', '案例B包材（合成）')]:
            KeyMaterialUsage.objects.get_or_create(data_version=dv, sku=sku, material_code=mat, defaults={
                'material_name': name, 'qty_per_unit': Decimal('1'), 'uom': m['set'], 'data_nature': '演示假设'})
            _material(dv, m, m['f1'], mat, name, 1500, f'PO-A01-{mat}-F01', f'B-{mat}-F01', D(1))
            _material(dv, m, m['f2'], mat, name, 800, f'PO-A01-{mat}-F02', f'B-{mat}-F02', D(1))


def seed_case_a02(m):
    code = 'CASE-A02'
    node = SupplyNode.objects.get(code='N-ZA')
    sku_a = SKU.objects.get(code='SKU-CASE-A')
    sku_b = SKU.objects.get(code='SKU-CASE-B')
    for version, suffix in [('V0', '主工厂产能下降与跨厂补产基准'), ('V1', '主工厂产能下降与跨厂补产异常'),
                            ('V2', '主工厂产能下降与跨厂补产恢复')]:
        _scenario, dv = _case_version(code, version, suffix, D(1), D(14), _dt(D(1), 0))
        if _populated(dv):
            if version in ('V1', 'V2'):
                demand_v = DemandVersion.objects.filter(data_version=dv, code=f'DV-A01-{version}').first()
                if demand_v:
                    DemandLine.objects.get_or_create(
                        demand_version=demand_v, sku=sku_b, node=node, demand_date=D(7), defaults={
                            'quantity': Decimal('30'), 'uom': sku_b.base_uom, 'adjust_type': '减少',
                            'source': SOURCE, 'data_nature': '合成数据'})
            continue
        lines = []
        for day in [2, 3, 4, 5]:
            lines.append({'sku': sku_a, 'node': node, 'date': D(day), 'qty': 150})
            lines.append({'sku': sku_b, 'node': node, 'date': D(day), 'qty': 200})
        _demand_version(dv, f'DV-A02-{version}', f'A02 需求（每日 A150/B200，已发布）', '已发布', version, '日', '预测', lines)
        quals = [(m['f1'], m['l1'], sku_a, True), (m['f1'], m['l1'], sku_b, True),
                 (m['f1'], m['l2'], sku_b, True), (m['f2'], m['l3'], sku_a, True), (m['f2'], m['l3'], sku_b, True)]
        caps = [(m['l1'], sku_a, '100', '200', m['kg']), (m['l1'], sku_b, '100', '0.2', m['ton']),
                (m['l2'], sku_b, '120', None, None), (m['l3'], sku_a, '80', None, None), (m['l3'], sku_b, '80', None, None)]
        _capacity(dv, m, quals, caps)
        # V1/V2 主工厂 L01 在 12-01~12-05 计划停机 420 分钟（实际可用 1h/天）；V2 增加 L01/L02 D2 恢复班次
        downtime = {}
        if version in ('V1', 'V2'):
            for day in range(1, 6):
                downtime[(D(day), 'L01')] = 420
        _calendar(dv, m, [D(d) for d in range(1, 15)], [m['l1'], m['l2']], downtime=downtime)
        _calendar(dv, m, [D(d) for d in range(2, 15)], [m['l3']], downtime=downtime)
        if version == 'V2':
            _calendar(dv, m, [D(d) for d in range(1, 6)], [m['l1'], m['l2']], shift='D2', start_hour=16, end_hour=24)
        _common_rules_for_version(dv, m)
        FrozenProductionPlan.objects.get_or_create(
            data_version=dv, line=m['l1'], sku=sku_a, plan_date=D(2), shift_code='D1', defaults={
                'factory': m['f1'], 'frozen_qty': Decimal('60'), 'release_time': _dt(D(2), 12),
                'completion_time': _dt(D(2), 16), 'source_doc_no': 'FD-A02-01', 'uom': m['box'],
                'data_nature': '合成数据'})
        for sku, mat, name in [(sku_a, 'MAT-CASE-A', '案例A包材（合成）'), (sku_b, 'MAT-CASE-B', '案例B包材（合成）')]:
            KeyMaterialUsage.objects.get_or_create(data_version=dv, sku=sku, material_code=mat, defaults={
                'material_name': name, 'qty_per_unit': Decimal('1'), 'uom': m['set'], 'data_nature': '演示假设'})
            _material(dv, m, m['f1'], mat, name, 1500, f'PO-A02-{mat}-F01', f'B-{mat}-F01', D(1))
            _material(dv, m, m['f2'], mat, name, 800, f'PO-A02-{mat}-F02', f'B-{mat}-F02', D(1))


def seed_case_a03(m):
    code = 'CASE-A03'
    node = SupplyNode.objects.get(code='N-ZA')
    sku_a = SKU.objects.get(code='SKU-SPLIT-A')
    sku_b = SKU.objects.get(code='SKU-SPLIT-B')
    for version, suffix, qty_a, qty_b in [
        ('V0', '半成品组批及多规格分装基准', 240, 160),
        ('V1', '半成品组批及多规格分装异常', 400, 100),
        ('V2', '半成品组批及多规格分装恢复', 400, 240),
    ]:
        _scenario, dv = _case_version(code, version, suffix, D(10), D(10), _dt(D(10), 0))
        if _populated(dv):
            continue
        lines = [{'sku': sku_a, 'node': node, 'date': D(10), 'qty': qty_a},
                 {'sku': sku_b, 'node': node, 'date': D(10), 'qty': qty_b}]
        _demand_version(dv, f'DV-A03-{version}', f'A03 需求 A{qty_a}/B{qty_b}（已发布）', '已发布', version, '日', '预测', lines)
        quals = [(m['f2'], m['l3'], sku_a, True), (m['f2'], m['l3'], sku_b, True)]
        caps = [(m['l3'], sku_a, '80', None, None), (m['l3'], sku_b, '80', None, None)]
        _capacity(dv, m, quals, caps)
        _calendar(dv, m, [D(10)], [m['l3']])
        if version == 'V2':
            _calendar(dv, m, [D(10)], [m['l3']], shift='D2', start_hour=16, end_hour=24)
        _common_rules_for_version(dv, m)
        for sku in (sku_a, sku_b):
            KeyMaterialUsage.objects.get_or_create(data_version=dv, sku=sku, material_code='MAT-SPLIT-PACK', defaults={
                'material_name': '分装包材（合成）', 'qty_per_unit': Decimal('1'), 'uom': m['set'],
                'data_nature': '演示假设'})
        _material(dv, m, m['f2'], 'MAT-SPLIT-PACK', '分装包材（合成）', 1200,
                  f'PO-A03-PACK-{version}', 'B-SPLIT-01', D(1))


def seed_case_a04(m):
    code = 'CASE-A04'
    node = SupplyNode.objects.get(code='N-ZA')
    sku_a = SKU.objects.get(code='SKU-CASE-A')
    sku_b = SKU.objects.get(code='SKU-CASE-B')
    for version, suffix in [('V0', '包材延期及质量放行异常基准'), ('V1', '包材延期及质量放行异常异常'),
                            ('V2', '包材延期及质量放行异常恢复')]:
        _scenario, dv = _case_version(code, version, suffix, D(1), D(14), _dt(D(8), 0))
        if _populated(dv):
            # 幂等补齐去重键字段（旧合成数据升级）
            for f in FrozenProductionPlan.objects.filter(data_version=dv, source_doc_no='FD-A04-A-01'):
                f.batch_no = 'BFD-A04-A'
                f.source_line_no = '1'
                f.save(update_fields=['batch_no', 'source_line_no'])
            for f in FrozenProductionPlan.objects.filter(data_version=dv, source_doc_no='FD-A04-B-01'):
                f.batch_no = 'BFD-A04-B'
                f.source_line_no = '1'
                f.save(update_fields=['batch_no', 'source_line_no'])
            for sup in FinishedInventorySupply.objects.filter(data_version=dv, source_doc_no='FD-A04-A-01'):
                sup.source_line_no = '1'
                sup.batch_no = 'BFD-A04-A'
                sup.available_date = D(10)
                sup.available_at = _dt(D(10), 10)
                sup.save(update_fields=['source_line_no', 'batch_no', 'available_date', 'available_at'])
            continue
        lines = [
            {'sku': sku_a, 'node': node, 'date': D(9), 'qty': 200, 'due_time': _dt(D(9), 23)},
            {'sku': sku_a, 'node': node, 'date': D(10), 'qty': 200, 'due_time': _dt(D(10), 23)},
            {'sku': sku_b, 'node': node, 'date': D(9), 'qty': 100, 'due_time': _dt(D(9), 18)},
        ]
        _demand_version(dv, f'DV-A04-{version}', f'A04 需求（A 12-09/12-10 各200，B 12-09 100）', '已发布', version, '日', '预测', lines)
        quals = [(m['f1'], m['l1'], sku_a, True), (m['f1'], m['l1'], sku_b, True), (m['f1'], m['l2'], sku_b, True)]
        caps = [(m['l1'], sku_a, '100', '200', m['kg']), (m['l1'], sku_b, '100', '0.2', m['ton']),
                (m['l2'], sku_b, '120', None, None)]
        _capacity(dv, m, quals, caps)
        _calendar(dv, m, [D(9), D(10)], [m['l1'], m['l2'], m['l3']])
        if version == 'V2':
            _calendar(dv, m, [D(9)], [m['l1']], shift='D2', start_hour=16, end_hour=24)
        lag = '4' if version in ('V0', 'V2') else '12'
        _common_rules_for_version(dv, m, lag=lag)
        # 确认供给 40 与冻结产出 40 同单（FD-A04-A-01）→ 必须去重，只计一次
        _supply(dv, m, sku_a, node, '确认供给', 40, D(10), doc_no='FD-A04-A-01', batch_no='BFD-A04-A', available_hour=10)
        FrozenProductionPlan.objects.get_or_create(
            data_version=dv, line=m['l1'], sku=sku_a, plan_date=D(9), shift_code='D1', defaults={
                'factory': m['f1'], 'frozen_qty': Decimal('40'), 'release_time': _dt(D(10), 10),
                'completion_time': _dt(D(9), 16), 'source_doc_no': 'FD-A04-A-01',
                'source_line_no': '1', 'batch_no': 'BFD-A04-A', 'uom': m['box'],
                'data_nature': '合成数据'})
        FrozenProductionPlan.objects.get_or_create(
            data_version=dv, line=m['l1'], sku=sku_b, plan_date=D(9), shift_code='D1', defaults={
                'factory': m['f1'], 'frozen_qty': Decimal('30'), 'release_time': _dt(D(10), 12),
                'completion_time': _dt(D(9), 16), 'source_doc_no': 'FD-A04-B-01',
                'source_line_no': '1', 'batch_no': 'BFD-A04-B', 'uom': m['box'],
                'data_nature': '合成数据'})
        for sku, mat, name in [(sku_a, 'MAT-CASE-A', '案例A包材（合成）'), (sku_b, 'MAT-CASE-B', '案例B包材（合成）')]:
            KeyMaterialUsage.objects.get_or_create(data_version=dv, sku=sku, material_code=mat, defaults={
                'material_name': name, 'qty_per_unit': Decimal('1'), 'uom': m['set'], 'data_nature': '演示假设'})
        # 包材 A 多批次到货：V0 11-10 到货 300；V1 第二批延期至 12-13；V2 拆批加急（12-09 150 + 12-10 150）
        _material(dv, m, m['f1'], 'MAT-CASE-A', '案例A包材（合成）', 150, f'PO-A04-A-B1-{version}', 'B-A04-A1', D(1))
        if version == 'V0':
            _material(dv, m, m['f1'], 'MAT-CASE-A', '案例A包材（合成）', 300, 'PO-A04-A-B2', 'B-A04-A2', D(10))
        elif version == 'V1':
            _material(dv, m, m['f1'], 'MAT-CASE-A', '案例A包材（合成）', 300, 'PO-A04-A-B2-DELAY', 'B-A04-A2', D(13))
        else:
            _material(dv, m, m['f1'], 'MAT-CASE-A', '案例A包材（合成）', 150, 'PO-A04-A-B2EXP', 'B-A04-A2A', D(9))
            _material(dv, m, m['f1'], 'MAT-CASE-A', '案例A包材（合成）', 150, 'PO-A04-A-B2EXP', 'B-A04-A2B', D(10))
        _material(dv, m, m['f1'], 'MAT-CASE-B', '案例B包材（合成）', 500, f'PO-A04-B-{version}', 'B-A04-B1', D(1))


@transaction.atomic
def seed_cases():
    m = ensure_master()
    seed_case_a01(m)
    seed_case_a02(m)
    seed_case_a03(m)
    seed_case_a04(m)
