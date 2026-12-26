"""DEMO-RICH input contract. No model or query is chosen by a file."""
import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal

from django.core.management.base import CommandError
from django.db import models
from poc.models import Scenario
from platform_core import models as m

LABEL = '合成演示数据'
PRESETS = [f'DEMO-RICH-{group}-V{i}' for group in ('A', 'B', 'B-Q', 'B-T') for i in range(3)]
MASTER = """Uom ProductFamily Factory ProductionLine Warehouse Zone SupplyNode SKU
SemiFinished SupplyRelation SkuSemiRelation BusinessRule TransportRoute RouteLeg
Vehicle TempZoneCompatibility SkuTransportProfile""".split()
DETAIL = """Scenario DataVersion DemandSplitProfile DemandSplitWeight DemandVersion
DemandLine FinishedInventorySupply LineSkuQualification LineCapacity MinBatchRule
ProductionCalendar ChangeoverRule FrozenProductionPlan KeyMaterialUsage MaterialInventory
ReleaseParameter ScenarioRatioOverride CaseScope ZoneDemandTarget WarehouseBatchInventory
SupplyShipment SourcePriority TransportTrip ScenarioVehicleOverride""".split()
TABLES = {n: Scenario if n == 'Scenario' else getattr(m, n) for n in MASTER + DETAIL}
FIELDS = {n: [f for f in model._meta.fields if not f.primary_key and
              f.name not in ('created_at', 'revision', 'updated_at')]
          for n, model in TABLES.items()}
KEYS = {'ChangeoverRule': ('data_version', 'line', 'from_sku', 'to_sku'),
        'SkuTransportProfile': ('sku',), 'Scenario': ('version',)}
for name, model in TABLES.items():
    unique = [c.fields for c in model._meta.constraints if isinstance(c, models.UniqueConstraint)]
    KEYS.setdefault(name, unique[0] if unique else ('code',))
SCHEMA = 'team-1/platform_core-0008'
UNITS = {'SemiFinished': 'KG', 'SkuSemiRelation': 'KG', 'KeyMaterialUsage': 'SET',
         'MaterialInventory': 'SET'}
UNIT_CODES = {'BOX', 'SET', 'KG', 'TON', 'M3', 'HOUR'}


def require(test, message):
    if not test:
        raise CommandError(message)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else encode(value).encode()).hexdigest()


def key(name, row):
    return '/'.join('~' if row[k] is None else str(row[k]) for k in KEYS[name])


def scope(name, k):
    return '*' if name in MASTER else k.split('/')[0]


def empty():
    return {n: {} for n in TABLES}


def index(data):
    return {n: {k: digest(row) for k, row in rows.items()} for n, rows in data.items()}


def snapshot(codes):
    """Map local FKs to natural keys. Private version rows never enter this snapshot."""
    data, objects, ids = empty(), empty(), empty()
    versions = m.DataVersion.objects.filter(code__in=codes)
    owners = {v.scenario_id: v.code for v in versions}
    ids['Scenario'].update(owners)
    for n, model in TABLES.items():
        qs = model.objects.order_by('pk')
        if n == 'Scenario':
            qs = qs.filter(pk__in=owners)
        elif n == 'DataVersion':
            qs = versions
        elif n in DETAIL:
            path = {'DemandLine': 'demand_version__', 'DemandSplitWeight': 'profile__'}.get(n, '')
            qs = qs.filter(**{path + 'data_version__in': versions})
        rows = list(qs)
        # Self-references can point forward.
        for obj in rows:
            if n in ('DataVersion', 'Uom'):
                ids[n][obj.pk] = obj.code
            elif n == 'DemandVersion':
                ids[n][obj.pk] = ids['DataVersion'][obj.data_version_id] + '/' + obj.code
        for obj in rows:
            row = {'version': owners[obj.pk]} if n == 'Scenario' else {}
            for f in FIELDS[n]:
                val = f.value_from_object(obj)
                if val is not None:
                    if f.is_relation:
                        target = f.related_model.__name__
                        val = ids[target].get(val)
                        require(val is not None, f'{n}.{f.name} 引用了范围外的对象')
                    elif isinstance(val, datetime):
                        val = val.astimezone(timezone.utc).isoformat()
                    elif isinstance(f, (models.DateField, models.TimeField, models.DecimalField)):
                        val = str(val)
                row[f.name] = val
            k = key(n, row)
            require(k not in data[n], f'{n} 业务键重复')
            ids[n][obj.pk] = k
            data[n][k], objects[n][k] = row, obj
    return data, objects


def validate(data):
    versions = data['DataVersion']
    require(set(PRESETS) <= versions.keys() == data['Scenario'].keys(), '缺少必需版本或场景')
    require(set(data['Uom']) == UNIT_CODES, '计量单位范围不符')
    for code, v in versions.items():
        case = v['simulation_code']
        sc = data['Scenario'][code]
        require((code not in PRESETS or (not v['source'] and not sc['source'])) and case in ('DEMO-RICH-A', 'DEMO-RICH-B', 'DEMO-RICH-B-Q', 'DEMO-RICH-B-T')
                and code == case + '-' + v['simulation_version'] and v['scenario'] == code
                and sc['chain'] == case[10] and sc['inputs'] == {'source': LABEL}
                and sc['source'] == v['source'] and LABEL in v['notes'] and not v['is_reference']
                and v['cycle_start'] <= v['cycle_end'], '非共享合成场景或日期错误')
        if code not in PRESETS:
            require(re.fullmatch(r'S[A-Z0-9]{1,9}', v['simulation_version'])
                    and v['source'] in PRESETS and versions[v['source']]['simulation_code'] == case,
                    '仅支持由共享预设直接复制的合成方案')
    for n, rows in data.items():
        for k, row in rows.items():
            require(k == key(n, row) and not re.search(r'[\r\n\\]', k), f'{n} 业务键错误')
            allowed = {'合成数据'}
            if n in ('TempZoneCompatibility', 'ProductionCalendar'):
                allowed.add('演示假设')
            if n == 'ReleaseParameter':
                allowed.add('待确认')
            require(row.get('data_nature', '合成数据') in allowed, f'{n} 数据来源未授权')
            if n in MASTER and 'code' in row and n not in ('Uom', 'BusinessRule'):
                require(re.fullmatch(r'DEMO-RICH-[A-Z0-9-]+', row['code']), f'{n} 超出共享范围')
            if n == 'BusinessRule':
                require(re.fullmatch(r'R-[SMDT]-[0-9]{3}', row['code']) and
                        ('合成' in row['source'] or '演示' in row['source']), '规则来源未确认')
            if n == 'Uom':
                require(Decimal(row['factor']) == (1000 if k == 'TON' else 1)
                        and row['base_uom'] == ('KG' if k == 'TON' else None), '换算错误')
            if n == 'SKU':
                require(row['base_uom'] == 'BOX', 'SKU 单位错误')
            if 'uom' in row:
                require(row['uom'] == UNITS.get(n, 'BOX'), f'{n} 单位错误')
            if n == 'DemandLine':
                v = versions[scope(n, k)]
                require(v['cycle_start'] <= row['demand_date'] <= v['cycle_end']
                        and float(row['quantity']) >= 0, '需求数量或窗口错误')
            if n == 'TransportTrip':
                require(row['arrival_time'] > row['depart_time']
                        and row['receive_window_end'] > row['receive_window_start'], '车次时间窗不合规')
            if n == 'ProductionCalendar':
                require(row['end_time'] > row['start_time'], '班次时段不合规')
            for field in ('qty', 'quantity', 'available_qty', 'reserved_qty', 'frozen_qty', 'demand_qty',
                          'target_qty', 'capacity_kg', 'capacity_m3', 'occupied_kg', 'occupied_m3'):
                if row.get(field) is not None:
                    amount = Decimal(row[field])
                    require(amount.is_finite() and amount >= 0, f'{n} 数量或容量不合规')
            if n == 'WarehouseBatchInventory':
                require(row['production_date'] <= row['expiry_date']
                        and Decimal(row['reserved_qty']) + Decimal(row['frozen_qty']) <= Decimal(row['qty']),
                        '批次数量或有效期错误')
            for f in FIELDS[n]:
                value = row[f.name]
                if f.is_relation and value is not None:
                    target = f.related_model.__name__
                    require(value in data[target], f'{n}.{f.name} 外键不闭合')
                    if n in DETAIL and target in DETAIL and f.name != 'source':
                        require(scope(n, k) == scope(target, value), f'{n} 跨场景引用')
                elif f.name in KEYS[n] and value is not None:
                    require('/' not in str(value) and value != '~', f'{n} 键含保留符')
            require(not re.search(r'(?i)(/users/|/home/|[a-z]:\\\\|https?://|@|token=|password=|秘钥|客户原始)', encode(row)),
                    f'{n} 含疑似私有信息')


def files(data, version, results):
    validate(data)
    require(re.fullmatch(r'\d+\.\d+\.\d+', version), '数据版本请用 x.y.z')
    require(results.keys() == data['DataVersion'].keys(), '摘要场景不完整')
    payload = {n + '.jsonl': ''.join(encode(rows[k]) + '\n' for k in sorted(rows)).encode()
               for n, rows in data.items() if rows}
    payload['results.json'] = (json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    vs = data['DataVersion'].values()
    manifest = dict(schema=SCHEMA, dataset=version, source=LABEL, scenarios=sorted(results),
                    start=min(v['cycle_start'] for v in vs), end=max(v['cycle_end'] for v in vs),
                    rows={n: len(r) for n, r in data.items() if r},
                    sha256={n: digest(b) for n, b in payload.items()})
    payload['manifest.json'] = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()
    return payload


def read(folder):
    require(folder.is_dir() and not folder.is_symlink(), '缺少共享目录')
    allowed = {n + '.jsonl' for n in TABLES} | {'manifest.json', 'results.json'}
    payload = {}
    for path in folder.iterdir():
        require(path.name in allowed and path.is_file() and not path.is_symlink(), '数据包内有未授权文件')
        payload[path.name] = path.read_bytes().replace(b'\r\n', b'\n')
    meta = json.loads(payload['manifest.json'])
    results = json.loads(payload['results.json'])
    data = empty()
    for n, rows in data.items():
        for line in payload.get(n + '.jsonl', b'').splitlines():
            row = json.loads(line)
            fields = (['version'] if n == 'Scenario' else []) + [f.name for f in FIELDS[n]]
            require(list(row) == fields, f'{n} 字段与模型不匹配')
            k = key(n, row)
            require(k not in rows, f'{n} 重复键')
            rows[k] = row
    require(files(data, meta['dataset'], results) == payload, '清单、排序、校验值或模型不匹配')
    return data, meta, results
