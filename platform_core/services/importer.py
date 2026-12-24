"""Excel 模板、解析、预校验、预览暂存与事务化导入。

原则：
- 预校验阶段只写 ImportJob 暂存表，不写任何正式业务表；
- 空白单元格不视为 0；
- 正式导入在单个数据库事务内完成，任一关键错误整体回滚；
- 同一文件（SHA256 指纹）不允许重复导入。
"""
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
import hashlib

from django.db import transaction
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from ..models import (
    Uom, ProductFamily, SKU, Factory, ProductionLine, SupplyNode, BusinessRule,
    DemandVersion, DemandLine, FinishedInventorySupply, LineSkuQualification, LineCapacity,
    MinBatchRule, ProductionCalendar, ChangeoverRule, FrozenProductionPlan, KeyMaterialUsage,
    MaterialInventory, CaseScope, ZoneDemandTarget, WarehouseBatchInventory, SupplyShipment,
    SourcePriority, TransportRoute, RouteLeg, Vehicle, TransportTrip, ManualResultComparison,
    ImportJob,
)

WINDOW_START = date(2026, 12, 1)
WINDOW_END = date(2027, 1, 31)
DATA_NATURE = ('合成数据', '演示假设', '待确认', '已确认')
CONFIRMATION = ('已确认', '演示假设', '待确认')
TEMP_ZONES = ('常温', '冷藏', '冷冻')
NODE_TYPES = ('工厂', '仓库', '中心仓', '战区')


def col(h, k, t='str', req=True, choices=None, min_value=None):
    return {'h': h, 'k': k, 't': t, 'req': req, 'choices': choices, 'min': min_value}


TEMPLATES = {
    'C01': {
        'sheet': 'C01_案例范围', 'title': 'C01 案例范围', 'scope': 'version',
        'desc': '定义本次导入所属场景案例；其他场景数据表通过“场景编码”关联本表。',
        'columns': [
            col('场景编码', 'scenario_code'), col('场景名称', 'scenario_name'),
            col('链路', 'chain', choices=('计划', '低温调拨')),
            col('案例类型', 'case_type', choices=('基准', '异常', '演练')),
            col('案例说明', 'description', req=False),
            col('数据性质', 'data_nature', choices=DATA_NATURE),
        ],
    },
    'C02': {
        'sheet': 'C02_SKU与节点', 'title': 'C02 SKU与节点', 'scope': 'master',
        'desc': '导入产品族、SKU 与供应链节点主数据；计量单位必须已在“计量单位”主数据中维护。',
        'columns': [
            col('产品族编码', 'family_code'), col('产品族名称', 'family_name'),
            col('SKU编码', 'sku_code'), col('SKU名称', 'sku_name'), col('规格', 'spec', req=False),
            col('净含量_g', 'net_weight_g', 'dec', req=False, min_value=0),
            col('计量单位', 'uom_code'),
            col('节点编码', 'node_code'), col('节点名称', 'node_name'),
            col('节点类型', 'node_type', choices=NODE_TYPES),
            col('温区', 'temp_zone', choices=TEMP_ZONES),
            col('保质期天', 'shelf_life_days', 'int', req=False, min_value=0),
            col('数据性质', 'data_nature', choices=DATA_NATURE),
        ],
    },
    'C03': {
        'sheet': 'C03_规则口径', 'title': 'C03 规则口径', 'scope': 'master',
        'desc': '导入业务规则参数；业务确认状态必须明确区分已确认、演示假设、待确认。',
        'columns': [
            col('规则编号', 'rule_code'), col('规则名称', 'rule_name'),
            col('业务域', 'domain', choices=('公共', 'S&OP', 'MPS', '工厂日计划', '低温调拨')),
            col('适用范围', 'scope', req=False), col('参数值', 'param_value'), col('单位', 'unit', req=False),
            col('优先级', 'priority', 'int', min_value=0),
            col('约束类型', 'constraint_type', choices=('硬约束', '软约束')),
            col('启用状态', 'enabled', 'bool'),
            col('规则版本', 'rule_version'), col('数据来源', 'source'),
            col('业务确认状态', 'confirmation_status', choices=CONFIRMATION),
            col('规则说明', 'description', req=False),
        ],
    },
    'A01': {
        'sheet': 'A01_需求版本', 'title': 'A01 需求版本', 'scope': 'version',
        'desc': '导入需求版本及需求明细。同一“需求版本编码”下不可重复 SKU/节点/日期。',
        'columns': [
            col('场景编码', 'scenario_code'), col('需求版本编码', 'version_code'), col('需求版本名称', 'version_name'),
            col('SKU编码', 'sku_code'), col('节点编码', 'node_code'), col('需求日期', 'demand_date', 'date'),
            col('需求数量', 'quantity', 'dec', min_value=0), col('计量单位', 'uom_code'),
            col('数据来源', 'source', req=False),
            col('数据性质', 'data_nature', choices=DATA_NATURE),
        ],
    },
    'A02': {
        'sheet': 'A02_成品库存供给', 'title': 'A02 成品库存供给', 'scope': 'version',
        'desc': '导入成品现货库存及已确认供给。',
        'columns': [
            col('场景编码', 'scenario_code'), col('SKU编码', 'sku_code'), col('节点编码', 'node_code'),
            col('供给类型', 'supply_type', choices=('现货', '确认供给')),
            col('数量', 'quantity', 'dec', min_value=0), col('可用日期', 'available_date', 'date'),
            col('计量单位', 'uom_code'), col('数据来源', 'source', req=False),
            col('数据性质', 'data_nature', choices=DATA_NATURE),
        ],
    },
    'A03': {
        'sheet': 'A03_产线资格与产能', 'title': 'A03 产线资格与产能', 'scope': 'version',
        'desc': '导入工厂产线与SKU生产资格、额定产能及最小起做量；产线须属于所选工厂。',
        'columns': [
            col('场景编码', 'scenario_code'), col('工厂编码', 'factory_code'), col('产线编码', 'line_code'),
            col('SKU编码', 'sku_code'), col('具备生产资格', 'qualified', 'bool'),
            col('班次有效小时', 'shift_hours', 'dec', min_value=0),
            col('额定产能_箱每小时', 'rated_boxes_per_hour', 'dec', min_value=0),
            col('生效日期', 'effective_from', 'date'), col('失效日期', 'effective_to', 'date'),
            col('最小起做量', 'min_batch_qty', 'dec', min_value=0),
            col('连续生产小时', 'continuous_hours', 'dec', min_value=0),
            col('数据性质', 'data_nature', choices=DATA_NATURE), col('数据来源', 'source', req=False),
        ],
    },
    'A04': {
        'sheet': 'A04_日历与冻结排产', 'title': 'A04 日历与冻结排产', 'scope': 'version',
        'desc': '导入生产日历、冻结排产及清洗/换线参数。冻结数量留空表示无冻结计划，不视为 0。',
        'columns': [
            col('场景编码', 'scenario_code'), col('工厂编码', 'factory_code'), col('产线编码', 'line_code'),
            col('SKU编码', 'sku_code'), col('计划日期', 'plan_date', 'date'), col('班次编码', 'shift_code'),
            col('开始时间', 'start_time', 'dt'), col('结束时间', 'end_time', 'dt'),
            col('日历类型', 'calendar_type', choices=('生产', '维护', '休息', '清洗')),
            col('清洗分钟', 'cleaning_minutes', 'int', req=False, min_value=0),
            col('换线分钟', 'changeover_minutes', 'int', req=False, min_value=0),
            col('冻结数量', 'frozen_qty', 'dec', req=False, min_value=0),
            col('冻结放行时间', 'release_time', 'dt', req=False),
            col('数据性质', 'data_nature', choices=DATA_NATURE),
        ],
    },
    'A05': {
        'sheet': 'A05_关键物料', 'title': 'A05 关键物料', 'scope': 'version',
        'desc': '导入关键物料单耗关系、库存及预计到货。',
        'columns': [
            col('场景编码', 'scenario_code'), col('SKU编码', 'sku_code'), col('物料编码', 'material_code'),
            col('物料名称', 'material_name'), col('单耗', 'qty_per_unit', 'dec', min_value=0),
            col('计量单位', 'uom_code'), col('可用库存数量', 'available_qty', 'dec', min_value=0),
            col('预计到货时间', 'expected_arrival', 'dt', req=False),
            col('数据性质', 'data_nature', choices=DATA_NATURE),
        ],
    },
    'B01': {
        'sheet': 'B01_战区需求与目标', 'title': 'B01 战区需求与目标', 'scope': 'version',
        'desc': '导入战区需求及分阶段保供目标。',
        'columns': [
            col('场景编码', 'scenario_code'), col('战区编码', 'zone_code'), col('需求日期', 'demand_date', 'date'),
            col('需求数量', 'demand_qty', 'dec', min_value=0),
            col('保供阶段', 'stage', choices=('常规', '阶段一', '阶段二', '紧急')),
            col('目标数量', 'target_qty', 'dec', min_value=0), col('计量单位', 'uom_code'),
            col('数据性质', 'data_nature', choices=DATA_NATURE),
        ],
    },
    'B02': {
        'sheet': 'B02_节点批次库存', 'title': 'B02 节点批次库存', 'scope': 'version',
        'desc': '导入节点批次库存、预占、放行时间与有效期；有效期须晚于生产日期。',
        'columns': [
            col('场景编码', 'scenario_code'), col('节点编码', 'node_code'), col('SKU编码', 'sku_code'),
            col('批次号', 'batch_no'), col('生产日期', 'production_date', 'date'), col('有效期至', 'expiry_date', 'date'),
            col('数量', 'qty', 'dec', min_value=0), col('预占数量', 'reserved_qty', 'dec', min_value=0),
            col('预计放行时间', 'expected_release_time', 'dt', req=False),
            col('实际放行时间', 'actual_release_time', 'dt', req=False),
            col('温区', 'temp_zone', choices=TEMP_ZONES),
            col('数据性质', 'data_nature', choices=DATA_NATURE),
        ],
    },
    'B03': {
        'sheet': 'B03_调拨在途与直发', 'title': 'B03 调拨在途与直发', 'scope': 'version',
        'desc': '导入调拨在途与直发单据；到达时间不得早于发运时间。',
        'columns': [
            col('场景编码', 'scenario_code'), col('记录类型', 'record_type', choices=('调拨在途', '直发')),
            col('单据号', 'doc_no'), col('来源节点', 'source_node'), col('目标节点', 'target_node'),
            col('SKU编码', 'sku_code'), col('批次号', 'batch_no', req=False),
            col('数量', 'qty', 'dec', min_value=0), col('发运时间', 'ship_time', 'dt'), col('到达时间', 'arrival_time', 'dt'),
            col('是否已计入现货', 'is_in_stock', 'bool'), col('温区', 'temp_zone', choices=TEMP_ZONES),
            col('数据性质', 'data_nature', choices=DATA_NATURE),
        ],
    },
    'B04': {
        'sheet': 'B04_路线车次与时窗', 'title': 'B04 路线车次与时窗', 'scope': 'version',
        'desc': '导入路线分段、车辆与车次时窗；校验分段衔接、载重/容积上限及发车/收货时窗。',
        'columns': [
            col('场景编码', 'scenario_code'), col('路线编码', 'route_code'), col('路线名称', 'route_name'),
            col('路线类型', 'route_type', choices=('直送', '中转', '等车合发')),
            col('分段号', 'leg_no', 'int', min_value=1), col('起点节点', 'origin'), col('终点节点', 'destination'),
            col('车辆编码', 'vehicle_code'), col('车辆名称', 'vehicle_name'), col('车辆类型', 'vehicle_type'),
            col('车次编码', 'trip_code'), col('发车时间', 'depart_time', 'dt'), col('到达时间', 'arrival_time', 'dt'),
            col('载重上限_kg', 'capacity_kg', 'dec', min_value=0), col('容积上限_m3', 'capacity_m3', 'dec', min_value=0),
            col('已占载重_kg', 'occupied_kg', 'dec', min_value=0), col('已占容积_m3', 'occupied_m3', 'dec', min_value=0),
            col('发车时窗起', 'depart_window_start', 'dt'), col('发车时窗止', 'depart_window_end', 'dt'),
            col('收货时窗起', 'receive_window_start', 'dt'), col('收货时窗止', 'receive_window_end', 'dt'),
            col('中转时长_小时', 'transit_hours', 'dec', min_value=0),
            col('温区', 'temp_zones'), col('数据性质', 'data_nature', choices=DATA_NATURE),
        ],
    },
    'C04': {
        'sheet': 'C04_人工结果与异常', 'title': 'C04 人工结果与异常', 'scope': 'version',
        'desc': '导入人工结果对照与异常原因；差异应等于系统值减人工值（容差 0.01）。',
        'columns': [
            col('场景编码', 'scenario_code'), col('案例编号', 'case_code'), col('指标名称', 'metric_name'),
            col('人工值', 'manual_value', 'dec'), col('系统值', 'system_value', 'dec'), col('差异', 'variance', 'dec'),
            col('异常原因', 'exception_reason', req=False),
            col('数据性质', 'data_nature', choices=DATA_NATURE),
        ],
    },
}

CODE_ORDER = ['C02', 'C03', 'C01', 'C04', 'A01', 'A02', 'A03', 'A04', 'A05', 'B01', 'B02', 'B03', 'B04']
SHEET_TO_CODE = {spec['sheet']: code for code, spec in TEMPLATES.items()}

BOOL_TRUE = {'是', 'true', 'TRUE', 'True', '1', 'Y', 'y', 'yes', '启用'}
BOOL_FALSE = {'否', 'false', 'FALSE', 'False', '0', 'N', 'n', 'no', '停用'}


class CellError(ValueError):
    pass


def fmt_cell(value):
    if value is None:
        return ''
    if isinstance(value, bool):
        return '是' if value else '否'
    if isinstance(value, Decimal):
        return format(value.normalize(), 'f')
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M')
    if isinstance(value, date):
        return value.strftime('%Y-%m-%d')
    return str(value)


def parse_cell(raw, coldef):
    """解析单个单元格为 Python 类型；空白返回 None（绝不视为 0）。"""
    t = coldef['t']
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = raw.strip()
        if raw == '':
            return None
    try:
        if t == 'str':
            value = str(raw)
        elif t == 'int':
            if isinstance(raw, bool):
                raise CellError('应为整数')
            d = Decimal(str(raw).replace(',', ''))
            if d != d.to_integral_value():
                raise CellError('应为整数')
            value = int(d)
        elif t == 'dec':
            if isinstance(raw, bool):
                raise CellError('应为数值')
            value = Decimal(str(raw).replace(',', ''))
            if not value.is_finite():
                raise CellError('应为有限数值')
        elif t == 'date':
            if isinstance(raw, datetime):
                value = raw.date()
                if raw.hour or raw.minute or raw.second:
                    raise CellError('日期列不应包含时间')
            elif isinstance(raw, date):
                value = raw
            else:
                value = datetime.strptime(str(raw), '%Y-%m-%d').date()
        elif t == 'dt':
            if isinstance(raw, datetime):
                value = raw.replace(tzinfo=None)
            elif isinstance(raw, date):
                raise CellError('需要日期时间（YYYY-MM-DD HH:MM），不能只有日期')
            else:
                text = str(raw).replace('T', ' ')
                value = datetime.strptime(text[:16], '%Y-%m-%d %H:%M')
        elif t == 'bool':
            if isinstance(raw, bool):
                value = raw
            elif isinstance(raw, (int, float)) and int(raw) in (0, 1):
                value = bool(int(raw))
            elif str(raw) in BOOL_TRUE:
                value = True
            elif str(raw) in BOOL_FALSE:
                value = False
            else:
                raise CellError('应为 是/否')
        else:
            value = raw
    except CellError:
        raise
    except (InvalidOperation, ValueError, TypeError):
        expected = {'int': '整数', 'dec': '数值', 'date': '日期 YYYY-MM-DD', 'dt': '日期时间 YYYY-MM-DD HH:MM', 'bool': '是/否'}.get(t, '文本')
        raise CellError(f'数据类型不合法，应为{expected}')
    if coldef.get('choices') and value not in coldef['choices']:
        raise CellError('取值不在允许范围：' + '/'.join(coldef['choices']))
    if coldef.get('min') is not None and isinstance(value, (int, Decimal)) and value < coldef['min']:
        raise CellError(f'数值不能小于 {coldef["min"]}')
    return value


def encode(value):
    if isinstance(value, Decimal):
        return format(value, 'f')
    if isinstance(value, datetime):
        return value.isoformat(timespec='minutes')
    if isinstance(value, date):
        return value.isoformat()
    return value


def decode(value, coldef):
    if value is None:
        return None
    t = coldef['t']
    if t == 'dec':
        return Decimal(str(value))
    if t == 'int':
        return int(value)
    if t == 'date':
        return date.fromisoformat(str(value)[:10])
    if t == 'dt':
        parsed = datetime.fromisoformat(str(value))
        if timezone.is_naive(parsed):
            parsed = timezone.make_aware(parsed)
        return parsed
    if t == 'bool':
        return bool(value)
    return str(value)


def decode_row(encoded, spec):
    cols = {c['k']: c for c in spec['columns']}
    row = {'_row': encoded['_row']}
    for k, v in encoded.items():
        if k == '_row':
            continue
        row[k] = decode(v, cols[k]) if k in cols else v
    return row


def decode_payload(payload):
    sheets = []
    for item in payload.get('sheets', []):
        spec = TEMPLATES[item['code']]
        sheets.append({'code': item['code'], 'name': item['name'],
                       'rows': [decode_row(r, spec) for r in item['rows']]})
    return sheets


def parse_workbook(file_bytes):
    try:
        wb = load_workbook(BytesIO(file_bytes), data_only=True, read_only=True)
    except Exception:
        return {'sheets': [], 'errors': [{'sheet': '-', 'row': 0, 'column': '-', 'message': '无法解析 Excel 文件，请上传 .xlsx 文件'}], 'warnings': [], 'row_count': 0}
    errors, warnings, sheets = [], [], []
    row_count = 0
    matched = 0
    for ws in wb.worksheets:
        title = (ws.title or '').strip()
        code = SHEET_TO_CODE.get(title)
        if not code:
            warnings.append({'sheet': title, 'row': 0, 'column': '-', 'message': '未识别的工作表，已忽略'})
            continue
        matched += 1
        spec = TEMPLATES[code]
        rows_iter = ws.iter_rows(values_only=True)
        header = next(rows_iter, None)
        if header is None:
            errors.append({'sheet': title, 'row': 1, 'column': '-', 'message': '工作表为空，缺少表头'})
            continue
        actual = {}
        for idx, cell_value in enumerate(header):
            if cell_value is None:
                continue
            key = str(cell_value).strip()
            if key:
                actual[key] = idx
        expected = [c['h'] for c in spec['columns']]
        missing = [h for h in expected if h not in actual]
        extra = [h for h in actual if h not in expected]
        for h in missing:
            errors.append({'sheet': title, 'row': 1, 'column': h, 'message': f'缺少必需列“{h}”'})
        if extra:
            warnings.append({'sheet': title, 'row': 1, 'column': '-', 'message': '忽略模板外列：' + '、'.join(extra)})
        if missing:
            continue
        parsed_rows = []
        for excel_row, values in enumerate(rows_iter, start=2):
            if values is None or all(v is None or (isinstance(v, str) and v.strip() == '') for v in values):
                continue
            row_count += 1
            parsed = {'_row': excel_row}
            row_ok = True
            for c in spec['columns']:
                idx = actual[c['h']]
                raw = values[idx] if idx < len(values) else None
                try:
                    val = parse_cell(raw, c)
                except CellError as exc:
                    errors.append({'sheet': title, 'row': excel_row, 'column': c['h'], 'message': str(exc)})
                    row_ok = False
                    continue
                if val is None and c['req']:
                    errors.append({'sheet': title, 'row': excel_row, 'column': c['h'], 'message': '必填项为空（空白不视为 0）'})
                    row_ok = False
                    continue
                parsed[c['k']] = encode(val)
            if row_ok:
                parsed_rows.append(parsed)
        sheets.append({'code': code, 'name': title, 'rows': parsed_rows})
    wb.close()
    if matched == 0:
        errors.append({'sheet': '-', 'row': 0, 'column': '-', 'message': '未找到可识别的工作表，请使用平台提供的模板'})
    order = {code: i for i, code in enumerate(CODE_ORDER)}
    sheets.sort(key=lambda s: order[s['code']])
    return {'sheets': sheets, 'errors': errors, 'warnings': warnings, 'row_count': row_count}


# ---------------------------------------------------------------- validation context

def build_context(dv, decoded_sheets):
    ctx = {
        'uoms': set(Uom.objects.values_list('code', flat=True)),
        'skus': set(SKU.objects.values_list('code', flat=True)),
        'nodes': set(SupplyNode.objects.values_list('code', flat=True)),
        'factories': set(Factory.objects.values_list('code', flat=True)),
        'lines': {l.code: l.factory.code for l in ProductionLine.objects.select_related('factory')},
        'zones': set(__import__('platform_core.models', fromlist=['Zone']).Zone.objects.values_list('code', flat=True)),
        'case_codes': set(CaseScope.objects.filter(data_version=dv).values_list('code', flat=True)) if dv else set(),
    }
    for item in decoded_sheets:
        code = item['code']
        for r in item['rows']:
            if code == 'C01':
                ctx['case_codes'].add(r['scenario_code'])
            elif code == 'C02':
                ctx['skus'].add(r['sku_code'])
                ctx['nodes'].add(r['node_code'])
    return ctx


def err(errors, sheet, row, column, message):
    errors.append({'sheet': sheet, 'row': row, 'column': column, 'message': message})


def check_window(errors, sheet, r, key, label):
    value = r.get(key)
    if isinstance(value, datetime):
        d = value.date()
    elif isinstance(value, date):
        d = value
    else:
        return
    if not (WINDOW_START <= d <= WINDOW_END):
        err(errors, sheet, r['_row'], label, f'日期超出允许窗口 {WINDOW_START} 至 {WINDOW_END}')


def check_dup(errors, sheet, rows, key_fn, label):
    seen = {}
    for r in rows:
        key = key_fn(r)
        if key in seen:
            err(errors, sheet, r['_row'], label, f'文件内重复：{key}（首次出现在第 {seen[key]} 行）')
        else:
            seen[key] = r['_row']


def need_dv(errors, sheet, dv):
    if dv is None:
        err(errors, sheet, 0, '-', '场景数据导入必须选择目标数据版本')
        return False
    return True


def check_refs(errors, sheet, r, ctx, *, scenario=True, sku=False, node=False, uom=False, factory=False, line=False, zone=False):
    if scenario and r['scenario_code'] not in ctx['case_codes']:
        err(errors, sheet, r['_row'], '场景编码', f'场景编码 {r["scenario_code"]} 未在案例范围(C01)中定义')
    for flag, key, pool, label in [
        (sku, 'sku_code', ctx['skus'], 'SKU'), (node, 'node_code', ctx['nodes'], '节点'),
        (uom, 'uom_code', ctx['uoms'], '计量单位'), (factory, 'factory_code', ctx['factories'], '工厂'),
        (zone, 'zone_code', ctx['zones'], '战区'),
    ]:
        if flag and r[key] not in pool:
            colname = {'sku_code': 'SKU编码', 'node_code': '节点编码', 'uom_code': '计量单位',
                       'factory_code': '工厂编码', 'zone_code': '战区编码'}[key]
            err(errors, sheet, r['_row'], colname, f'{label} {r[key]} 不存在（主外键校验失败）')
    if line:
        if r.get('line_code') not in ctx['lines']:
            err(errors, sheet, r['_row'], '产线编码', f'产线 {r.get("line_code")} 不存在')
        elif factory and r.get('factory_code') in ctx['factories'] and ctx['lines'][r['line_code']] != r.get('factory_code'):
            err(errors, sheet, r['_row'], '产线编码', f'产线 {r["line_code"]} 不属于工厂 {r.get("factory_code")}')


# ---------------------------------------------------------------- validators

def val_c01(rows, sheet, dv, ctx):
    errs = []
    if not need_dv(errs, sheet, dv):
        return errs
    check_dup(errs, sheet, rows, lambda r: r['scenario_code'], '场景编码')
    existing = set(CaseScope.objects.filter(data_version=dv).values_list('code', flat=True))
    for r in rows:
        if r['scenario_code'] in existing:
            err(errs, sheet, r['_row'], '场景编码', f'场景编码 {r["scenario_code"]} 在当前数据版本已存在')
    return errs


def val_c02(rows, sheet, dv, ctx):
    errs = []
    check_dup(errs, sheet, rows, lambda r: r['sku_code'], 'SKU编码')
    check_dup(errs, sheet, rows, lambda r: r['node_code'], '节点编码')
    db_skus = set(SKU.objects.values_list('code', flat=True))
    db_nodes = set(SupplyNode.objects.values_list('code', flat=True))
    for r in rows:
        if r['uom_code'] not in ctx['uoms']:
            err(errs, sheet, r['_row'], '计量单位', f'计量单位 {r["uom_code"]} 不存在')
        if r['sku_code'] in db_skus:
            err(errs, sheet, r['_row'], 'SKU编码', f'SKU {r["sku_code"]} 已存在（重复导入防护）')
        if r['node_code'] in db_nodes:
            err(errs, sheet, r['_row'], '节点编码', f'节点 {r["node_code"]} 已存在（重复导入防护）')
    return errs


def val_c03(rows, sheet, dv, ctx):
    errs = []
    check_dup(errs, sheet, rows, lambda r: (r['rule_code'], r['rule_version']), '规则编号+规则版本')
    for r in rows:
        if BusinessRule.objects.filter(code=r['rule_code'], rule_version=r['rule_version']).exists():
            err(errs, sheet, r['_row'], '规则编号', f'规则 {r["rule_code"]}（版本 {r["rule_version"]}）已存在')
    return errs


def val_a01(rows, sheet, dv, ctx):
    errs = []
    if not need_dv(errs, sheet, dv):
        return errs
    check_dup(errs, sheet, rows, lambda r: (r['version_code'], r['sku_code'], r['node_code'], r['demand_date']), '需求明细主键')
    for r in rows:
        check_refs(errs, sheet, r, ctx, scenario=True, sku=True, node=True, uom=True)
        check_window(errs, sheet, r, 'demand_date', '需求日期')
        dv_obj = DemandVersion.objects.filter(data_version=dv, code=r['version_code']).first()
        if dv_obj:
            if dv_obj.name != r['version_name']:
                err(errs, sheet, r['_row'], '需求版本名称', '与已存在的需求版本名称不一致')
            sku = SKU.objects.filter(code=r['sku_code']).first()
            node = SupplyNode.objects.filter(code=r['node_code']).first()
            if sku and node and DemandLine.objects.filter(demand_version=dv_obj, sku=sku, node=node, demand_date=r['demand_date']).exists():
                err(errs, sheet, r['_row'], '需求日期', '需求明细已存在（重复导入防护）')
    return errs


def val_a02(rows, sheet, dv, ctx):
    errs = []
    if not need_dv(errs, sheet, dv):
        return errs
    check_dup(errs, sheet, rows, lambda r: (r['sku_code'], r['node_code'], r['supply_type'], r['available_date']), '供给主键')
    for r in rows:
        check_refs(errs, sheet, r, ctx, scenario=True, sku=True, node=True, uom=True)
        check_window(errs, sheet, r, 'available_date', '可用日期')
        sku = SKU.objects.filter(code=r['sku_code']).first()
        node = SupplyNode.objects.filter(code=r['node_code']).first()
        if sku and node and FinishedInventorySupply.objects.filter(
                data_version=dv, sku=sku, node=node, supply_type=r['supply_type'], available_date=r['available_date']).exists():
            err(errs, sheet, r['_row'], '可用日期', '库存供给记录已存在（重复导入防护）')
    return errs


def val_a03(rows, sheet, dv, ctx):
    errs = []
    if not need_dv(errs, sheet, dv):
        return errs
    check_dup(errs, sheet, rows, lambda r: (r['line_code'], r['sku_code']), '产线+SKU资格')
    for r in rows:
        check_refs(errs, sheet, r, ctx, scenario=True, sku=True, factory=True, line=True)
        check_window(errs, sheet, r, 'effective_from', '生效日期')
        check_window(errs, sheet, r, 'effective_to', '失效日期')
        if r['effective_from'] > r['effective_to']:
            err(errs, sheet, r['_row'], '失效日期', '失效日期不得早于生效日期')
        line = ProductionLine.objects.filter(code=r['line_code']).first()
        sku = SKU.objects.filter(code=r['sku_code']).first()
        if line and sku:
            if LineSkuQualification.objects.filter(data_version=dv, line=line, sku=sku).exists():
                err(errs, sheet, r['_row'], 'SKU编码', '产线资格已存在（重复导入防护）')
            if LineCapacity.objects.filter(data_version=dv, line=line, sku=sku, effective_from=r['effective_from']).exists():
                err(errs, sheet, r['_row'], '生效日期', '产线产能记录已存在（重复导入防护）')
            minb = MinBatchRule.objects.filter(data_version=dv, sku=sku, line=line).first()
            if minb and minb.min_batch_qty != r['min_batch_qty']:
                err(errs, sheet, r['_row'], '最小起做量', '与已存在的最小起做量规则冲突')
    return errs


def val_a04(rows, sheet, dv, ctx):
    errs = []
    if not need_dv(errs, sheet, dv):
        return errs
    check_dup(errs, sheet, rows, lambda r: (r['line_code'], r['plan_date'], r['shift_code']), '产线+日期+班次')
    for r in rows:
        check_refs(errs, sheet, r, ctx, scenario=True, sku=True, factory=True, line=True)
        check_window(errs, sheet, r, 'start_time', '开始时间')
        check_window(errs, sheet, r, 'end_time', '结束时间')
        if r['release_time']:
            check_window(errs, sheet, r, 'release_time', '冻结放行时间')
        if r['end_time'] <= r['start_time']:
            err(errs, sheet, r['_row'], '结束时间', '结束时间必须晚于开始时间')
        line = ProductionLine.objects.filter(code=r['line_code']).first()
        sku = SKU.objects.filter(code=r['sku_code']).first()
        if line:
            if ProductionCalendar.objects.filter(data_version=dv, line=line, plan_date=r['plan_date'], shift_code=r['shift_code']).exists():
                err(errs, sheet, r['_row'], '班次编码', '生产日历记录已存在（重复导入防护）')
            if sku and r.get('frozen_qty') is not None and FrozenProductionPlan.objects.filter(
                    data_version=dv, line=line, sku=sku, plan_date=r['plan_date'], shift_code=r['shift_code']).exists():
                err(errs, sheet, r['_row'], '冻结数量', '冻结排产记录已存在（重复导入防护）')
    return errs


def val_a05(rows, sheet, dv, ctx):
    errs = []
    if not need_dv(errs, sheet, dv):
        return errs
    check_dup(errs, sheet, rows, lambda r: (r['sku_code'], r['material_code']), 'SKU+物料')
    check_dup(errs, sheet, rows, lambda r: r['material_code'], '物料库存(物料编码)')
    for r in rows:
        check_refs(errs, sheet, r, ctx, scenario=True, sku=True, uom=True)
        if r['expected_arrival']:
            check_window(errs, sheet, r, 'expected_arrival', '预计到货时间')
        sku = SKU.objects.filter(code=r['sku_code']).first()
        if sku and KeyMaterialUsage.objects.filter(data_version=dv, sku=sku, material_code=r['material_code']).exists():
            err(errs, sheet, r['_row'], '物料编码', '物料用量关系已存在（重复导入防护）')
        if MaterialInventory.objects.filter(data_version=dv, material_code=r['material_code']).exists():
            err(errs, sheet, r['_row'], '物料编码', '物料库存记录已存在（重复导入防护）')
    return errs


def val_b01(rows, sheet, dv, ctx):
    errs = []
    if not need_dv(errs, sheet, dv):
        return errs
    check_dup(errs, sheet, rows, lambda r: (r['zone_code'], r['demand_date'], r['stage']), '战区+日期+阶段')
    for r in rows:
        check_refs(errs, sheet, r, ctx, scenario=True, uom=True, zone=True)
        check_window(errs, sheet, r, 'demand_date', '需求日期')
        zone_obj = __import__('platform_core.models', fromlist=['Zone']).Zone.objects.filter(code=r['zone_code']).first()
        if zone_obj and ZoneDemandTarget.objects.filter(
                data_version=dv, zone=zone_obj, demand_date=r['demand_date'], stage=r['stage']).exists():
            err(errs, sheet, r['_row'], '需求日期', '战区需求目标已存在（重复导入防护）')
    return errs


def val_b02(rows, sheet, dv, ctx):
    errs = []
    if not need_dv(errs, sheet, dv):
        return errs
    check_dup(errs, sheet, rows, lambda r: (r['node_code'], r['sku_code'], r['batch_no']), '节点+SKU+批次')
    for r in rows:
        check_refs(errs, sheet, r, ctx, scenario=True, sku=True, node=True)
        check_window(errs, sheet, r, 'production_date', '生产日期')
        if r['expiry_date'] <= r['production_date']:
            err(errs, sheet, r['_row'], '有效期至', '有效期必须晚于生产日期')
        if r['reserved_qty'] > r['qty']:
            err(errs, sheet, r['_row'], '预占数量', '预占数量不得大于批次数量')
        if r['expected_release_time']:
            check_window(errs, sheet, r, 'expected_release_time', '预计放行时间')
        if r['actual_release_time']:
            check_window(errs, sheet, r, 'actual_release_time', '实际放行时间')
        node = SupplyNode.objects.filter(code=r['node_code']).first()
        sku = SKU.objects.filter(code=r['sku_code']).first()
        if node and sku and WarehouseBatchInventory.objects.filter(
                data_version=dv, node=node, sku=sku, batch_no=r['batch_no']).exists():
            err(errs, sheet, r['_row'], '批次号', '批次库存记录已存在（重复导入防护）')
    return errs


def val_b03(rows, sheet, dv, ctx):
    errs = []
    if not need_dv(errs, sheet, dv):
        return errs
    check_dup(errs, sheet, rows, lambda r: (r['record_type'], r['doc_no'], r['sku_code'], r['batch_no']), '单据号+SKU+批次')
    for r in rows:
        check_refs(errs, sheet, r, ctx, scenario=True, sku=True)
        for key, label in [('source_node', '来源节点'), ('target_node', '目标节点')]:
            if r[key] not in ctx['nodes']:
                err(errs, sheet, r['_row'], label, f'节点 {r[key]} 不存在')
        if r['source_node'] == r['target_node']:
            err(errs, sheet, r['_row'], '目标节点', '来源节点与目标节点不能相同')
        check_window(errs, sheet, r, 'ship_time', '发运时间')
        check_window(errs, sheet, r, 'arrival_time', '到达时间')
        if r['arrival_time'] < r['ship_time']:
            err(errs, sheet, r['_row'], '到达时间', '到达时间不得早于发运时间')
        src = SupplyNode.objects.filter(code=r['source_node']).first()
        dst = SupplyNode.objects.filter(code=r['target_node']).first()
        sku = SKU.objects.filter(code=r['sku_code']).first()
        if src and dst and sku and SupplyShipment.objects.filter(
                data_version=dv, record_type=r['record_type'], doc_no=r['doc_no'], sku=sku,
                batch_no=r['batch_no'] or '').exists():
            err(errs, sheet, r['_row'], '单据号', '调拨在途/直发记录已存在（重复导入防护）')
    return errs


def val_b04(rows, sheet, dv, ctx):
    errs = []
    if not need_dv(errs, sheet, dv):
        return errs
    check_dup(errs, sheet, rows, lambda r: r['trip_code'], '车次编码')
    existing_routes = set(TransportRoute.objects.values_list('code', flat=True))
    existing_vehicles = set(Vehicle.objects.values_list('code', flat=True))
    trip_existing = set(TransportTrip.objects.filter(data_version=dv).values_list('trip_code', flat=True))
    for r in rows:
        if r['scenario_code'] not in ctx['case_codes']:
            err(errs, sheet, r['_row'], '场景编码', f'场景编码 {r["scenario_code"]} 未在案例范围(C01)中定义')
        for key, label in [('origin', '起点节点'), ('destination', '终点节点')]:
            if r[key] not in ctx['nodes']:
                err(errs, sheet, r['_row'], label, f'节点 {r[key]} 不存在')
        if r['route_code'] in existing_routes:
            err(errs, sheet, r['_row'], '路线编码', f'路线 {r["route_code"]} 已存在（重复导入防护）')
        if r['vehicle_code'] in existing_vehicles:
            err(errs, sheet, r['_row'], '车辆编码', f'车辆 {r["vehicle_code"]} 已存在（重复导入防护）')
        if r['trip_code'] in trip_existing:
            err(errs, sheet, r['_row'], '车次编码', f'车次 {r["trip_code"]} 在当前数据版本已存在')
        check_window(errs, sheet, r, 'depart_time', '发车时间')
        check_window(errs, sheet, r, 'arrival_time', '到达时间')
        for key, label in [('depart_window_start', '发车时窗起'), ('depart_window_end', '发车时窗止'),
                           ('receive_window_start', '收货时窗起'), ('receive_window_end', '收货时窗止')]:
            check_window(errs, sheet, r, key, label)
        if r['depart_time'] >= r['arrival_time']:
            err(errs, sheet, r['_row'], '到达时间', '到达时间必须晚于发车时间')
        if not (r['depart_window_start'] <= r['depart_time'] <= r['depart_window_end']):
            err(errs, sheet, r['_row'], '发车时间', '发车时间不在发车时窗内')
        if not (r['receive_window_start'] <= r['arrival_time'] <= r['receive_window_end']):
            err(errs, sheet, r['_row'], '到达时间', '到达时间不在收货时窗内')
        if r['occupied_kg'] > r['capacity_kg']:
            err(errs, sheet, r['_row'], '已占载重_kg', '已占载重超过载重上限')
        if r['occupied_m3'] > r['capacity_m3']:
            err(errs, sheet, r['_row'], '已占容积_m3', '已占容积超过容积上限')
    # 同一车辆的属性/上限须一致；车次容量不得超过车辆上限（车辆上限取自模板车辆列）
    vehicle_specs = {}
    route_specs = defaultdict(list)
    for r in rows:
        vkey = r['vehicle_code']
        spec = (r['vehicle_name'], r['vehicle_type'], r['capacity_kg'], r['capacity_m3'], r['temp_zones'])
        if vkey in vehicle_specs and vehicle_specs[vkey] != spec:
            err(errs, sheet, r['_row'], '车辆编码', f'同一车辆 {vkey} 的名称/类型/载重容积上限/温区不一致')
        vehicle_specs[vkey] = spec
        route_specs[r['route_code']].append(r)
    for code, rr in route_specs.items():
        first = rr[0]
        for r in rr[1:]:
            for key, label in [('route_name', '路线名称'), ('route_type', '路线类型'), ('origin', '起点节点'), ('destination', '终点节点')]:
                if r[key] != first[key]:
                    err(errs, sheet, r['_row'], label, f'同一路线 {code} 的{label}不一致')
        legs = sorted(rr, key=lambda x: x['leg_no'])
        numbers = [r['leg_no'] for r in legs]
        if numbers != list(range(1, len(legs) + 1)):
            err(errs, sheet, first['_row'], '分段号', f'路线 {code} 的分段号必须从 1 开始连续')
        if legs:
            if legs[0]['origin'] != first['origin']:
                err(errs, sheet, legs[0]['_row'], '起点节点', f'路线 {code} 第 1 段起点必须等于路线起点')
            if legs[-1]['destination'] != first['destination']:
                err(errs, sheet, legs[-1]['_row'], '终点节点', f'路线 {code} 最后一段终点必须等于路线终点')
            for prev, nxt in zip(legs, legs[1:]):
                if prev['destination'] != nxt['origin']:
                    err(errs, sheet, nxt['_row'], '起点节点', f'路线 {code} 第 {nxt["leg_no"]} 段起点与上一段终点不衔接')
    return errs


def val_c04(rows, sheet, dv, ctx):
    errs = []
    if not need_dv(errs, sheet, dv):
        return errs
    check_dup(errs, sheet, rows, lambda r: (r['case_code'], r['metric_name']), '案例编号+指标名称')
    for r in rows:
        if r['scenario_code'] not in ctx['case_codes']:
            err(errs, sheet, r['_row'], '场景编码', f'场景编码 {r["scenario_code"]} 未在案例范围(C01)中定义')
        expected = r['system_value'] - r['manual_value']
        if abs(expected - r['variance']) > Decimal('0.01'):
            err(errs, sheet, r['_row'], '差异', f'差异应等于系统值-人工值（{expected}）')
        if ManualResultComparison.objects.filter(
                data_version=dv, case_code=r['case_code'], metric_name=r['metric_name']).exists():
            err(errs, sheet, r['_row'], '案例编号', '人工结果对照记录已存在（重复导入防护）')
    return errs


VALIDATORS = {'C01': val_c01, 'C02': val_c02, 'C03': val_c03, 'C04': val_c04,
              'A01': val_a01, 'A02': val_a02, 'A03': val_a03, 'A04': val_a04, 'A05': val_a05,
              'B01': val_b01, 'B02': val_b02, 'B03': val_b03, 'B04': val_b04}


def validate_all(decoded_sheets, dv):
    ctx = build_context(dv, decoded_sheets)
    errors = []
    for item in decoded_sheets:
        errors.extend(VALIDATORS[item['code']](item['rows'], item['name'], dv, ctx))
    return errors, ctx


# ---------------------------------------------------------------- apply (transactional)

def _bump(summary, label, n=1):
    summary[label] = summary.get(label, 0) + n


def apply_c01(rows, dv, summary):
    for r in rows:
        CaseScope.objects.create(data_version=dv, code=r['scenario_code'], name=r['scenario_name'], chain=r['chain'],
                                 case_type=r['case_type'], description=r['description'] or '', data_nature=r['data_nature'])
        _bump(summary, '案例范围')


def apply_c02(rows, dv, summary):
    for r in rows:
        family, created = ProductFamily.objects.get_or_create(code=r['family_code'], defaults={'name': r['family_name']})
        if created:
            _bump(summary, '产品族')
        uom = Uom.objects.get(code=r['uom_code'])
        SKU.objects.create(code=r['sku_code'], name=r['sku_name'], product_family=family, spec=r['spec'] or '',
                           net_weight_g=r['net_weight_g'], base_uom=uom, shelf_life_days=r['shelf_life_days'],
                           temp_zone=r['temp_zone'], data_nature=r['data_nature'], source='Excel导入：' + family.code)
        _bump(summary, 'SKU')
        SupplyNode.objects.create(code=r['node_code'], name=r['node_name'], node_type=r['node_type'], data_nature=r['data_nature'])
        _bump(summary, '节点')


def apply_c03(rows, dv, summary):
    for r in rows:
        BusinessRule.objects.create(code=r['rule_code'], name=r['rule_name'], domain=r['domain'], scope=r['scope'] or '',
                                    param_value=r['param_value'], unit=r['unit'] or '', priority=r['priority'],
                                    constraint_type=r['constraint_type'], enabled=r['enabled'],
                                    rule_version=r['rule_version'], source=r['source'],
                                    confirmation_status=r['confirmation_status'], description=r['description'] or '')
        _bump(summary, '业务规则')


def apply_a01(rows, dv, summary):
    for r in rows:
        ver, created = DemandVersion.objects.get_or_create(
            data_version=dv, code=r['version_code'],
            defaults={'name': r['version_name'], 'status': '草稿', 'version_no': r['version_code'],
                      'source': r['source'] or 'Excel导入', 'data_nature': r['data_nature']})
        if created:
            _bump(summary, '需求版本')
        DemandLine.objects.create(demand_version=ver, sku=SKU.objects.get(code=r['sku_code']),
                                  node=SupplyNode.objects.get(code=r['node_code']), demand_date=r['demand_date'],
                                  quantity=r['quantity'], uom=Uom.objects.get(code=r['uom_code']),
                                  source=r['source'] or 'Excel导入', data_nature=r['data_nature'])
        _bump(summary, '需求明细')


def apply_a02(rows, dv, summary):
    for r in rows:
        FinishedInventorySupply.objects.create(
            data_version=dv, sku=SKU.objects.get(code=r['sku_code']), node=SupplyNode.objects.get(code=r['node_code']),
            supply_type=r['supply_type'], quantity=r['quantity'], available_date=r['available_date'],
            uom=Uom.objects.get(code=r['uom_code']), source=r['source'] or 'Excel导入', data_nature=r['data_nature'])
        _bump(summary, '成品库存及确认供给')


def apply_a03(rows, dv, summary):
    for r in rows:
        factory = Factory.objects.get(code=r['factory_code'])
        line = ProductionLine.objects.get(code=r['line_code'])
        sku = SKU.objects.get(code=r['sku_code'])
        LineSkuQualification.objects.create(data_version=dv, factory=factory, line=line, sku=sku,
                                            qualified=r['qualified'], data_nature=r['data_nature'],
                                            source=r['source'] or 'Excel导入')
        _bump(summary, '产线资格')
        LineCapacity.objects.create(data_version=dv, line=line, sku=sku,
                                    rated_boxes_per_hour=r['rated_boxes_per_hour'], shift_hours=r['shift_hours'],
                                    effective_from=r['effective_from'], effective_to=r['effective_to'],
                                    data_nature=r['data_nature'])
        _bump(summary, '产线额定产能')
        MinBatchRule.objects.create(data_version=dv, sku=sku, line=line, min_batch_qty=r['min_batch_qty'],
                                    continuous_hours=r['continuous_hours'], uom=sku.base_uom,
                                    data_nature=r['data_nature'])
        _bump(summary, '最小起做量')


def apply_a04(rows, dv, summary):
    for r in rows:
        factory = Factory.objects.get(code=r['factory_code'])
        line = ProductionLine.objects.get(code=r['line_code'])
        sku = SKU.objects.get(code=r['sku_code'])
        ProductionCalendar.objects.create(
            data_version=dv, factory=factory, line=line, sku=sku, plan_date=r['plan_date'], shift_code=r['shift_code'],
            start_time=r['start_time'], end_time=r['end_time'], calendar_type=r['calendar_type'], data_nature=r['data_nature'])
        _bump(summary, '生产日历')
        if r.get('frozen_qty') is not None:
            FrozenProductionPlan.objects.create(
                data_version=dv, factory=factory, line=line, sku=sku, plan_date=r['plan_date'], shift_code=r['shift_code'],
                frozen_qty=r['frozen_qty'], release_time=r.get('release_time'), uom=sku.base_uom, data_nature=r['data_nature'])
            _bump(summary, '冻结排产')
        if r.get('cleaning_minutes') is not None or r.get('changeover_minutes') is not None:
            ChangeoverRule.objects.create(
                data_version=dv, line=line, from_sku=None, to_sku=sku,
                cleaning_minutes=r.get('cleaning_minutes') or 0, changeover_minutes=r.get('changeover_minutes') or 0,
                data_nature=r['data_nature'])
            _bump(summary, '清洗换线约束')


def apply_a05(rows, dv, summary):
    for r in rows:
        sku = SKU.objects.get(code=r['sku_code'])
        uom = Uom.objects.get(code=r['uom_code'])
        KeyMaterialUsage.objects.create(data_version=dv, sku=sku, material_code=r['material_code'],
                                        material_name=r['material_name'], qty_per_unit=r['qty_per_unit'], uom=uom,
                                        data_nature=r['data_nature'])
        _bump(summary, '关键物料用量')
        MaterialInventory.objects.create(data_version=dv, material_code=r['material_code'], material_name=r['material_name'],
                                         available_qty=r['available_qty'], uom=uom, expected_arrival=r.get('expected_arrival'),
                                         data_nature=r['data_nature'])
        _bump(summary, '物料库存')


def apply_b01(rows, dv, summary):
    Zone = __import__('platform_core.models', fromlist=['Zone']).Zone
    for r in rows:
        ZoneDemandTarget.objects.create(data_version=dv, zone=Zone.objects.get(code=r['zone_code']),
                                        demand_date=r['demand_date'], demand_qty=r['demand_qty'], stage=r['stage'],
                                        target_qty=r['target_qty'], uom=Uom.objects.get(code=r['uom_code']),
                                        data_nature=r['data_nature'])
        _bump(summary, '战区需求与目标')


def apply_b02(rows, dv, summary):
    for r in rows:
        WarehouseBatchInventory.objects.create(
            data_version=dv, node=SupplyNode.objects.get(code=r['node_code']), sku=SKU.objects.get(code=r['sku_code']),
            batch_no=r['batch_no'], production_date=r['production_date'], expiry_date=r['expiry_date'], qty=r['qty'],
            reserved_qty=r['reserved_qty'], expected_release_time=r.get('expected_release_time'),
            actual_release_time=r.get('actual_release_time'), temp_zone=r['temp_zone'], data_nature=r['data_nature'])
        _bump(summary, '批次库存')


def apply_b03(rows, dv, summary):
    for r in rows:
        SupplyShipment.objects.create(
            data_version=dv, record_type=r['record_type'], doc_no=r['doc_no'],
            source_node=SupplyNode.objects.get(code=r['source_node']), target_node=SupplyNode.objects.get(code=r['target_node']),
            sku=SKU.objects.get(code=r['sku_code']), batch_no=r['batch_no'] or '', qty=r['qty'],
            ship_time=r['ship_time'], arrival_time=r['arrival_time'], is_in_stock=r['is_in_stock'],
            temp_zone=r['temp_zone'], data_nature=r['data_nature'])
        _bump(summary, '调拨在途与直发')


def apply_b04(rows, dv, summary):
    routes, vehicles = {}, {}
    seen_legs = set()
    for r in rows:
        if r['route_code'] not in routes:
            routes[r['route_code']] = TransportRoute.objects.create(
                code=r['route_code'], name=r['route_name'], origin=SupplyNode.objects.get(code=r['origin']),
                destination=SupplyNode.objects.get(code=r['destination']), route_type=r['route_type'],
                data_nature=r['data_nature'])
            _bump(summary, '运输路线')
        if r['vehicle_code'] not in vehicles:
            vehicles[r['vehicle_code']] = Vehicle.objects.create(
                code=r['vehicle_code'], name=r['vehicle_name'], vehicle_type=r['vehicle_type'],
                max_weight_kg=r['capacity_kg'], max_volume_m3=r['capacity_m3'], temp_zones=r['temp_zones'],
                data_nature=r['data_nature'])
            _bump(summary, '车辆')
        route = routes[r['route_code']]
        leg_key = (route.pk, r['leg_no'])
        if leg_key not in seen_legs:
            RouteLeg.objects.create(route=route, leg_no=r['leg_no'], origin=SupplyNode.objects.get(code=r['origin']),
                                    destination=SupplyNode.objects.get(code=r['destination']),
                                    transit_hours=r['transit_hours'], temp_zones=r['temp_zones'],
                                    data_nature=r['data_nature'])
            seen_legs.add(leg_key)
            _bump(summary, '路线分段')
        if not TransportTrip.objects.filter(data_version=dv, trip_code=r['trip_code']).exists():
            TransportTrip.objects.create(
                data_version=dv, route=route, vehicle=vehicles[r['vehicle_code']], trip_code=r['trip_code'],
                depart_time=r['depart_time'], arrival_time=r['arrival_time'], capacity_kg=r['capacity_kg'],
                capacity_m3=r['capacity_m3'], occupied_kg=r['occupied_kg'], occupied_m3=r['occupied_m3'],
                depart_window_start=r['depart_window_start'], depart_window_end=r['depart_window_end'],
                receive_window_start=r['receive_window_start'], receive_window_end=r['receive_window_end'],
                transit_hours=r['transit_hours'], temp_zones=r['temp_zones'], data_nature=r['data_nature'])
            _bump(summary, '车次')


def apply_c04(rows, dv, summary):
    for r in rows:
        ManualResultComparison.objects.create(
            data_version=dv, scenario_code=r['scenario_code'], case_code=r['case_code'], metric_name=r['metric_name'],
            manual_value=r['manual_value'], system_value=r['system_value'], variance=r['variance'],
            exception_reason=r['exception_reason'] or '', data_nature=r['data_nature'])
        _bump(summary, '人工结果对照')


APPLIERS = {'C01': apply_c01, 'C02': apply_c02, 'C03': apply_c03, 'C04': apply_c04,
            'A01': apply_a01, 'A02': apply_a02, 'A03': apply_a03, 'A04': apply_a04, 'A05': apply_a05,
            'B01': apply_b01, 'B02': apply_b02, 'B03': apply_b03, 'B04': apply_b04}


def apply_sheet(item, dv, summary):
    APPLIERS[item['code']](item['rows'], dv, summary)


def build_preview(decoded_sheets, limit=30):
    preview = {}
    for item in decoded_sheets:
        spec = TEMPLATES[item['code']]
        headers = [c['h'] for c in spec['columns']]
        rows = []
        for r in item['rows'][:limit]:
            rows.append([fmt_cell(r.get(c['k'])) for c in spec['columns']])
        preview[item['name']] = {'code': item['code'], 'count': len(item['rows']), 'headers': headers,
                                 'rows': rows, 'truncated': len(item['rows']) > limit}
    return preview


def file_sha256(data):
    return hashlib.sha256(data).hexdigest()


def preview_upload(file_name, file_bytes, dv):
    """解析并预校验；仅创建 ImportJob 暂存记录，不写正式业务表。"""
    parsed = parse_workbook(file_bytes)
    digest = file_sha256(file_bytes)
    errors = list(parsed['errors'])
    warnings = list(parsed['warnings'])
    duplicate = ImportJob.objects.filter(file_hash=digest, status='imported').first()
    if duplicate:
        errors.append({'sheet': '-', 'row': 0, 'column': '-',
                       'message': f'重复导入：相同文件已于导入记录 #{duplicate.pk} 成功导入，未重复写入'})
    if dv is not None and dv.is_reference and any(TEMPLATES[s['code']]['scope'] == 'version' for s in parsed['sheets']):
        errors.append({'sheet': '-', 'row': 0, 'column': '-',
                       'message': '历史参考版本仅作参考，禁止导入场景业务数据；请选择场景专属数据版本'})
    payload = {'sheets': parsed['sheets']}
    job = ImportJob(file_name=file_name, file_hash=digest, sheet_names=[s['name'] for s in parsed['sheets']],
                    data_version=dv, payload=payload, warnings=warnings, row_count=parsed['row_count'])
    if parsed['sheets']:
        decoded = decode_payload(payload)
        sem_errors, _ = validate_all(decoded, dv)
        errors.extend(sem_errors)
    job.errors = errors
    job.error_count = len(errors)
    if errors:
        job.status = 'invalid'
        job.preview = build_preview(decode_payload(payload)) if parsed['sheets'] else {}
    else:
        job.status = 'preview'
        job.preview = build_preview(decode_payload(payload))
    job.save()
    return job


def confirm_import(job):
    """确认导入：重新校验后在单个事务中写入业务表；异常整体回滚。"""
    if job.status != 'preview':
        raise ValueError('该导入记录当前状态不可确认导入')
    duplicate = ImportJob.objects.filter(file_hash=job.file_hash, status='imported').exclude(pk=job.pk).first()
    if duplicate:
        job.status = 'invalid'
        job.errors = (job.errors or []) + [{'sheet': '-', 'row': 0, 'column': '-',
                                            'message': f'重复导入：相同文件已于导入记录 #{duplicate.pk} 导入'}]
        job.error_count = len(job.errors)
        job.save()
        raise ValueError('重复导入被阻止')
    decoded = decode_payload(job.payload)
    errors, _ = validate_all(decoded, job.data_version)
    if errors:
        job.status = 'invalid'
        job.errors = errors
        job.error_count = len(errors)
        job.save()
        raise ValueError('确认时校验未通过，未写入任何业务数据')
    summary = {}
    try:
        with transaction.atomic():
            for item in decoded:
                apply_sheet(item, job.data_version, summary)
            job.status = 'imported'
            job.applied_summary = summary
            job.confirmed_at = timezone.now()
            job.save()
    except Exception as exc:
        job.status = 'failed'
        job.errors = (job.errors or []) + [{'sheet': '-', 'row': 0, 'column': '-',
                                            'message': f'写入异常，已整体回滚：{exc}'}]
        job.error_count = len(job.errors)
        job.save()
        raise
    return job


def template_workbook(code):
    spec = TEMPLATES[code]
    wb = Workbook()
    ws = wb.active
    ws.title = spec['sheet']
    ws.append([c['h'] for c in spec['columns']])
    for i, c in enumerate(spec['columns'], start=1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='163650')
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = max(14, min(26, len(c['h']) * 2 + 4))
    ws.freeze_panes = 'A2'
    guide = wb.create_sheet('填写说明')
    guide.append(['字段', '是否必填', '类型', '可选值', '说明'])
    type_names = {'str': '文本', 'int': '整数', 'dec': '数值', 'date': '日期 YYYY-MM-DD', 'dt': '日期时间 YYYY-MM-DD HH:MM', 'bool': '是/否'}
    for c in spec['columns']:
        guide.append([c['h'], '必填' if c['req'] else '选填', type_names.get(c['t'], c['t']),
                      '/'.join(c['choices']) if c['choices'] else '', '空白不等于 0' if not c['req'] else ''])
    guide.append([])
    guide.append(['模板说明', spec['desc']])
    guide.append(['数据性质', '本模板为合成测试样例结构；正式客户模板字段映射待获得获批脱敏模板后确认。'])
    guide.column_dimensions['A'].width = 24
    guide.column_dimensions['B'].width = 14
    guide.column_dimensions['C'].width = 24
    guide.column_dimensions['D'].width = 32
    guide.column_dimensions['E'].width = 40
    stream = BytesIO()
    wb.save(stream)
    return stream.getvalue()

# DEV-04 扩展导入注册
from .importer_ext import register as _register_ext_import  # noqa: E402
_register_ext_import(globals())
