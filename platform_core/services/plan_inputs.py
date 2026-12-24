"""DEV-02 计划输入适配器：仅从场景专属数据版本读取结构化输入，排除历史参考版本。

设计要点：
- 场景数据版本由 `get_or_create_version(scenario)` 获得；若显式传入 data_version，
  仍拒绝 `is_reference=True` 的参考版本，防止历史参考数据混入计算。
- 规则只读取 `rule_version == RULE_VERSION` 且 `enabled=True` 的记录；
  `confirmation_status='待确认'` 的规则不得作为硬约束使用，仅记入提示；
  `演示假设` 规则只有在数据版本显式启用 `demo_rules_enabled=True` 时才允许参与计算。
- `input_hash` 由全部结构化输入 + 依赖主数据快照 + 规则确定性序列化后计算 SHA-256，
  输入、规则或主数据变化后旧计划运行自动判定为过期。
"""
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json

from ..models import (
    BusinessRule, DemandVersion, DemandLine, DemandSplitProfile, DemandSplitWeight,
    FinishedInventorySupply, LineSkuQualification, LineCapacity, MinBatchRule, ProductionCalendar,
    ChangeoverRule, FrozenProductionPlan, KeyMaterialUsage, MaterialInventory, ReleaseParameter,
    Uom, ProductFamily, SKU, SemiFinished, Factory, ProductionLine, Warehouse, Zone,
    SupplyNode, SupplyRelation, SkuSemiRelation, TempZoneCompatibility, ScenarioRatioOverride,
)
from .versioning import get_or_create_version

RULE_VERSION = 'DEV02-1.0'
USABLE_CONFIRMATION = ('已确认', '演示假设')


class PlanInputError(ValueError):
    """计划输入不满足计算前置条件（如参考版本、缺少必需规则/数据）。"""


def load_rules(rule_version=RULE_VERSION):
    """返回 (可用规则, 被排除的待确认规则)。"""
    usable, pending = [], []
    for rule in BusinessRule.objects.filter(enabled=True, rule_version=rule_version).order_by('priority', 'code'):
        if rule.confirmation_status in USABLE_CONFIRMATION:
            usable.append(rule)
        else:
            pending.append(rule)
    return usable, pending


def load_scenario_inputs(scenario=None, data_version=None):
    """仅从场景专属数据版本或显式指定的版本读取结构化输入。

    明确排除 is_reference=True 的历史参考版本。
    """
    if data_version is None:
        if scenario is None:
            raise PlanInputError('必须指定场景或数据版本。')
        data_version = get_or_create_version(scenario)
    if data_version.is_reference:
        raise PlanInputError(f'数据版本 {data_version.code} 为历史参考版本（is_reference=True），禁止参与计划计算。')
    rules, pending_rules = load_rules()
    return {
        'version': data_version,
        'demand_versions': list(DemandVersion.objects.filter(data_version=data_version).select_related('data_version', 'split_profile')),
        'demand_lines': list(DemandLine.objects.filter(demand_version__data_version=data_version)
                             .select_related('demand_version', 'sku', 'node', 'uom', 'split_profile')),
        'split_profiles': list(DemandSplitProfile.objects.filter(data_version=data_version)),
        'split_weights': list(DemandSplitWeight.objects.filter(profile__data_version=data_version)
                              .select_related('profile')),
        'inventory': list(FinishedInventorySupply.objects.filter(data_version=data_version)
                          .select_related('sku', 'node', 'uom')),
        'qualifications': list(LineSkuQualification.objects.filter(data_version=data_version)
                               .select_related('factory', 'line', 'sku')),
        'capacities': list(LineCapacity.objects.filter(data_version=data_version).select_related('line', 'sku', 'rate_uom')),
        'min_batch': list(MinBatchRule.objects.filter(data_version=data_version).select_related('sku', 'line', 'uom')),
        'calendars': list(ProductionCalendar.objects.filter(data_version=data_version)
                          .select_related('factory', 'line', 'sku')),
        'changeover': list(ChangeoverRule.objects.filter(data_version=data_version)
                           .select_related('line', 'from_sku', 'to_sku')),
        'frozen': list(FrozenProductionPlan.objects.filter(data_version=data_version)
                       .select_related('factory', 'line', 'sku', 'uom')),
        'material_usage': list(KeyMaterialUsage.objects.filter(data_version=data_version).select_related('sku', 'uom')),
        'material_inventory': list(MaterialInventory.objects.filter(data_version=data_version)
                                   .select_related('factory', 'node', 'uom')),
        'release_params': list(ReleaseParameter.objects.filter(data_version=data_version).select_related('sku')),
        'ratio_overrides': list(ScenarioRatioOverride.objects.filter(data_version=data_version).select_related('relation')),
        'semi_finished': list(SemiFinished.objects.all().select_related('uom', 'production_line__factory')),
        'semi_relations': list(SkuSemiRelation.objects.all().select_related('sku', 'semi_finished', 'uom')),
        'rules': rules,
        'pending_rules': pending_rules,
        'demo_rules_enabled': bool(data_version.demo_rules_enabled),
    }


def _serialize_value(value):
    if isinstance(value, Decimal):
        return format(value, 'f')
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def serialize_instance(obj):
    data = {}
    for field in obj._meta.concrete_fields:
        data[field.name] = _serialize_value(getattr(obj, field.attname))
    return data


INPUT_MODELS = [
    ('demand_versions', DemandVersion),
    ('demand_lines', DemandLine),
    ('split_profiles', DemandSplitProfile),
    ('inventory', FinishedInventorySupply),
    ('qualifications', LineSkuQualification),
    ('capacities', LineCapacity),
    ('min_batch', MinBatchRule),
    ('calendars', ProductionCalendar),
    ('changeover', ChangeoverRule),
    ('frozen', FrozenProductionPlan),
    ('material_usage', KeyMaterialUsage),
    ('material_inventory', MaterialInventory),
    ('release_params', ReleaseParameter),
    ('ratio_overrides', ScenarioRatioOverride),
]

MASTER_MODELS = [
    Uom, ProductFamily, SKU, SemiFinished, Factory, ProductionLine, Warehouse, Zone,
    SupplyNode, SupplyRelation, SkuSemiRelation, TempZoneCompatibility,
]


def snapshot_payload(inputs):
    """将结构化输入序列化为可 JSON 持久化的快照（用于快照展示与哈希）。"""
    payload = {'data_version': {'id': inputs['version'].pk, 'code': inputs['version'].code,
                                'revision': inputs['version'].revision,
                                'demo_rules_enabled': bool(inputs['version'].demo_rules_enabled)}}
    for key, model in INPUT_MODELS:
        rows = inputs.get(key) or []
        rows = sorted(rows, key=lambda o: o.pk)
        payload[key] = [serialize_instance(o) for o in rows]
    weights = sorted(inputs.get('split_weights') or [], key=lambda o: (o.profile_id, o.bucket, o.pk))
    payload['split_weights'] = [{'profile_id': w.profile_id, 'bucket': w.bucket, 'weight': _serialize_value(w.weight)}
                                for w in weights]
    payload['rules'] = [serialize_instance(r) for r in sorted(inputs.get('rules') or [], key=lambda o: (o.code, o.pk))]
    payload['pending_rules'] = [serialize_instance(r) for r in sorted(inputs.get('pending_rules') or [], key=lambda o: (o.code, o.pk))]
    return payload


def master_payload():
    """依赖主数据快照（全局主数据）。主数据变化同样触发计划运行过期。"""
    payload = {}
    for model in MASTER_MODELS:
        rows = list(model.objects.all())
        payload[model._meta.model_name] = [serialize_instance(o) for o in sorted(rows, key=lambda o: o.pk)]
    return payload


def payload_hash(run_type, payload, master, extra=None):
    doc = {'run_type': run_type, 'rule_version': RULE_VERSION, 'inputs': payload, 'master': master}
    if extra:
        doc['extra'] = extra
    raw = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def current_payload_hash(run_type, inputs, extra=None):
    return payload_hash(run_type, snapshot_payload(inputs), master_payload(), extra)
