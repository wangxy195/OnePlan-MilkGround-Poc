"""场景数据版本管理与克隆，保证不同场景之间结构化数据相互隔离。"""
from django.db import transaction

from ..models import (
    DataVersion, DemandVersion, DemandLine, FinishedInventorySupply, LineSkuQualification,
    LineCapacity, MinBatchRule, ProductionCalendar, ChangeoverRule, FrozenProductionPlan,
    KeyMaterialUsage, MaterialInventory, ReleaseParameter,
    CaseScope, ZoneDemandTarget, WarehouseBatchInventory, SupplyShipment, SourcePriority,
    TransportTrip, TransferSuggestion, TransferException, ManualResultComparison,
    DemandSplitProfile, DemandSplitWeight, ScenarioVehicleOverride, ScenarioRatioOverride,
)


def get_or_create_version(scenario):
    version, _ = DataVersion.objects.get_or_create(
        scenario=scenario,
        defaults={
            'code': f'SCN-{scenario.pk:04d}',
            'name': f'场景 #{scenario.pk} {scenario.title}',
            'notes': '场景专属结构化数据版本（与其他场景隔离）',
        },
    )
    return version


def ensure_reference_version():
    version, _ = DataVersion.objects.get_or_create(
        code='REF-BASE',
        defaults={'name': '历史参考数据（不参与场景计算）', 'is_reference': True,
                  'notes': '仅作参考与对照，不得自动参与任何场景计算'},
    )
    return version


DIRECT_MODELS = [
    CaseScope, FinishedInventorySupply, LineSkuQualification, LineCapacity, MinBatchRule,
    ProductionCalendar, ChangeoverRule, FrozenProductionPlan, KeyMaterialUsage, MaterialInventory,
    ReleaseParameter, ZoneDemandTarget, WarehouseBatchInventory, SupplyShipment, SourcePriority,
    TransportTrip, ScenarioVehicleOverride, ScenarioRatioOverride,
]


def _clone_simple(obj, target_version):
    data = {}
    for field in obj._meta.fields:
        if field.primary_key or field.name == 'data_version':
            continue
        # 外键字段使用 attname（如 sku_id）赋主键值，避免把整数赋给关系描述符
        data[field.attname] = getattr(obj, field.attname)
    data['data_version'] = target_version
    return obj.__class__.objects.create(**data)


@transaction.atomic
def clone_scenario_data(source_scenario, new_scenario):
    """将源场景的数据版本与结构化数据复制到新场景，源与副本互不影响。"""
    src = get_or_create_version(source_scenario)
    base_code = f'DRILL-{new_scenario.pk:04d}'
    code = base_code
    seq = 1
    while DataVersion.objects.filter(code=code).exclude(scenario=new_scenario).exists():
        seq += 1
        code = f'{base_code}-{seq}'
    src_label = f'{src.code} {src.simulation_code or "样例方案"} {src.simulation_version or "—"}'.strip()
    dst, _ = DataVersion.objects.get_or_create(
        scenario=new_scenario,
        defaults={'code': code, 'name': f'模拟方案 {new_scenario.title}',
                  'source': src, 'notes': f'由 {src_label}（{source_scenario.title}）克隆的模拟方案；仅复制结构化业务输入与规则覆盖，不复制旧Run结果，独立于源场景',
                  'revision': src.revision, 'demo_rules_enabled': src.demo_rules_enabled,
                  'cycle_start': src.cycle_start, 'cycle_end': src.cycle_end, 'decision_cutoff': src.decision_cutoff},
    )
    if dst.pk == src.pk:
        return dst
    profile_map = {}
    for profile in DemandSplitProfile.objects.filter(data_version=src):
        new_profile = DemandSplitProfile.objects.create(
            data_version=dst, code=profile.code, name=profile.name, basis=profile.basis, notes=profile.notes)
        profile_map[profile.pk] = new_profile
        for w in profile.weights.all():
            DemandSplitWeight.objects.create(profile=new_profile, bucket=w.bucket, weight=w.weight)
    demand_version_map = {}
    for dv in DemandVersion.objects.filter(data_version=src):
        new_dv = DemandVersion.objects.create(
            data_version=dst, code=dv.code, name=dv.name, status=dv.status, version_no=dv.version_no,
            source=dv.source, data_nature=dv.data_nature, notes=dv.notes,
            granularity=dv.granularity, demand_type=dv.demand_type,
            split_profile=profile_map.get(dv.split_profile_id) if dv.split_profile_id else None,
            parent_version=None)
        demand_version_map[dv.pk] = new_dv.pk
        for line in dv.lines.all():
            DemandLine.objects.create(
                demand_version=new_dv, sku=line.sku, node=line.node, demand_date=line.demand_date,
                quantity=line.quantity, uom=line.uom, source=line.source, data_nature=line.data_nature,
                granularity=line.granularity, period_end=line.period_end, demand_kind=line.demand_kind,
                order_included_in_forecast=line.order_included_in_forecast, adjust_type=line.adjust_type,
                priority=line.priority, due_time=line.due_time,
                split_profile=profile_map.get(line.split_profile_id) if line.split_profile_id else None)
    for model in DIRECT_MODELS:
        for obj in model.objects.filter(data_version=src):
            new_obj = _clone_simple(obj, dst)
            if new_obj.__class__.__name__ == 'ZoneDemandTarget' and obj.demand_version_id in demand_version_map:
                new_obj.demand_version_id = demand_version_map[obj.demand_version_id]
                new_obj.save(update_fields=['demand_version_id'])
    return dst
