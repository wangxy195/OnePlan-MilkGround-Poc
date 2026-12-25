"""统一的列表列、筛选、搜索及导出列定义，保证页面表格与 Excel 导出口径一致。"""
from decimal import Decimal
from django.db.models import Model
from . import forms as F
from .models import (
    DataVersion, Uom, ProductFamily, SKU, SemiFinished, Factory, ProductionLine,
    Warehouse, Zone, SupplyNode, SupplyRelation, SkuSemiRelation, BusinessRule,
    DemandVersion, DemandLine, FinishedInventorySupply, LineSkuQualification,
    LineCapacity, MinBatchRule, ProductionCalendar, ChangeoverRule, FrozenProductionPlan,
    KeyMaterialUsage, MaterialInventory, ReleaseParameter, PlanRun, PlanResult, SupplyGap, PlanAdjustment,
    SemiBatchPlan, DemandSplitProfile,
    CaseScope, ZoneDemandTarget, WarehouseBatchInventory, SupplyShipment, SourcePriority,
    TransportRoute, RouteLeg, Vehicle, TransportTrip, TempZoneCompatibility,
    TransferSuggestion, TransferException, ManualResultComparison,
)


def pretty(value):
    if value is None:
        return ''
    if isinstance(value, bool):
        return '是' if value else '否'
    if isinstance(value, Decimal):
        text = format(value.normalize(), 'f')
        return text
    if hasattr(value, 'strftime'):
        if hasattr(value, 'hour'):
            try:
                from django.utils import timezone
                if timezone.is_aware(value):
                    value = timezone.localtime(value)
            except Exception:
                pass
            return value.strftime('%Y-%m-%d %H:%M')
        return value.strftime('%Y-%m-%d')
    return str(value)


def resolve(obj, path):
    cur = obj
    for part in path.split('.'):
        if cur is None:
            return None
        display = f'get_{part}_display'
        if hasattr(cur, display):
            cur = getattr(cur, display)()
        else:
            cur = getattr(cur, part)
        if callable(cur):
            cur = cur()
    return cur


def cell(obj, path):
    return pretty(resolve(obj, path))


CRUD = {
    'uoms': {
        'model': Uom, 'title': '计量单位', 'singular': '计量单位', 'form': F.UomForm, 'nav': 'master-uom',
        'columns': [('单位编码', 'code'), ('单位名称', 'name'), ('量纲', 'dimension'), ('基本单位', 'is_base'),
                    ('换算关系', 'conversion_hint'), ('说明', 'note')],
        'search': ['code', 'name'], 'order': ['code'],
        'filters': [{'param': 'dimension', 'label': '量纲', 'choices': [('数量', '数量'), ('重量', '重量'), ('体积', '体积'), ('时间', '时间')]}],
        'tabs': [('uoms', '计量单位')],
    },
    'product-families': {
        'model': ProductFamily, 'title': '产品族', 'singular': '产品族', 'form': F.ProductFamilyForm, 'nav': 'master-products',
        'columns': [('产品族编码', 'code'), ('产品族名称', 'name'), ('说明', 'description')],
        'search': ['code', 'name'],
        'tabs': [('product-families', '产品族'), ('skus', 'SKU及规格'), ('semi-finished', '半成品'), ('sku-semi-relations', '规格分装关系')],
    },
    'skus': {
        'model': SKU, 'title': 'SKU及规格', 'singular': 'SKU', 'form': F.SKUForm, 'nav': 'master-products',
        'columns': [('SKU编码', 'code'), ('SKU名称', 'name'), ('产品族', 'product_family.name'), ('规格', 'spec'),
                    ('净含量(g)', 'net_weight_g'), ('基本单位', 'base_uom.code'), ('保质期(天)', 'shelf_life_days'),
                    ('温区', 'temp_zone'), ('数据性质', 'data_nature'), ('启用', 'active')],
        'search': ['code', 'name', 'spec'], 'select_related': ['product_family', 'base_uom'],
        'filters': [{'param': 'product_family', 'label': '产品族', 'fk': lambda: ProductFamily.objects.all()},
                    {'param': 'temp_zone', 'label': '温区', 'choices': [('常温', '常温'), ('冷藏', '冷藏'), ('冷冻', '冷冻')]},
                    {'param': 'data_nature', 'label': '数据性质', 'choices': [('合成数据', '合成数据'), ('演示假设', '演示假设'), ('待确认', '待确认'), ('已确认', '已确认')]}],
        'tabs': [('product-families', '产品族'), ('skus', 'SKU及规格'), ('semi-finished', '半成品'), ('sku-semi-relations', '规格分装关系')],
    },
    'semi-finished': {
        'model': SemiFinished, 'title': '半成品', 'singular': '半成品', 'form': F.SemiFinishedForm, 'nav': 'master-products',
        'columns': [('半成品编码', 'code'), ('名称', 'name'), ('规格', 'spec'), ('单位', 'uom.code'), ('保质期(天)', 'shelf_life_days'), ('数据性质', 'data_nature')],
        'search': ['code', 'name'], 'select_related': ['uom'],
        'tabs': [('product-families', '产品族'), ('skus', 'SKU及规格'), ('semi-finished', '半成品'), ('sku-semi-relations', '规格分装关系')],
    },
    'sku-semi-relations': {
        'model': SkuSemiRelation, 'title': '规格分装关系', 'singular': '分装关系', 'form': F.SkuSemiRelationForm, 'nav': 'master-products',
        'columns': [('成品SKU', 'sku.code'), ('半成品', 'semi_finished.code'), ('单件用量', 'qty_per_unit'), ('单位', 'uom.code'), ('数据性质', 'data_nature')],
        'search': ['sku__code', 'semi_finished__code'], 'select_related': ['sku', 'semi_finished', 'uom'],
        'tabs': [('product-families', '产品族'), ('skus', 'SKU及规格'), ('semi-finished', '半成品'), ('sku-semi-relations', '规格分装关系')],
    },
    'factories': {
        'model': Factory, 'title': '工厂', 'singular': '工厂', 'form': F.FactoryForm, 'nav': 'master-factory',
        'columns': [('工厂编码', 'code'), ('工厂名称', 'name'), ('区域', 'region'), ('数据性质', 'data_nature'), ('启用', 'active')],
        'search': ['code', 'name', 'region'],
        'tabs': [('factories', '工厂'), ('lines', '产线')],
    },
    'lines': {
        'model': ProductionLine, 'title': '产线', 'singular': '产线', 'form': F.ProductionLineForm, 'nav': 'master-factory',
        'columns': [('产线编码', 'code'), ('产线名称', 'name'), ('所属工厂', 'factory.code'), ('产线类型', 'line_type'),
                    ('额定产能(箱/小时)', 'rated_boxes_per_hour'), ('标准班次小时', 'shift_hours'), ('温区', 'temp_zone'),
                    ('数据性质', 'data_nature'), ('启用', 'active')],
        'search': ['code', 'name'], 'select_related': ['factory'],
        'filters': [{'param': 'factory', 'label': '工厂', 'fk': lambda: Factory.objects.all()},
                    {'param': 'line_type', 'label': '产线类型', 'choices': [('灌装', '灌装'), ('包装', '包装'), ('分装', '分装'), ('其他', '其他')]}],
        'tabs': [('factories', '工厂'), ('lines', '产线')],
    },
    'warehouses': {
        'model': Warehouse, 'title': '仓库', 'singular': '仓库', 'form': F.WarehouseForm, 'nav': 'master-warehouse',
        'columns': [('仓库编码', 'code'), ('仓库名称', 'name'), ('所属工厂', 'factory.code'), ('仓库类型', 'node_type'),
                    ('支持温区', 'temp_zones'), ('数据性质', 'data_nature'), ('启用', 'active')],
        'search': ['code', 'name'], 'select_related': ['factory'],
        'filters': [{'param': 'node_type', 'label': '仓库类型', 'choices': [('工厂仓', '工厂仓'), ('中心仓', '中心仓'), ('区域仓', '区域仓'), ('战区仓', '战区仓')]}],
        'tabs': [('warehouses', '仓库'), ('zones', '战区'), ('supply-nodes', '节点'), ('supply-relations', '供给关系')],
    },
    'zones': {
        'model': Zone, 'title': '战区', 'singular': '战区', 'form': F.ZoneForm, 'nav': 'master-warehouse',
        'columns': [('战区编码', 'code'), ('战区名称', 'name'), ('区域', 'region'), ('数据性质', 'data_nature'), ('启用', 'active')],
        'search': ['code', 'name', 'region'],
        'tabs': [('warehouses', '仓库'), ('zones', '战区'), ('supply-nodes', '节点'), ('supply-relations', '供给关系')],
    },
    'supply-nodes': {
        'model': SupplyNode, 'title': '节点', 'singular': '节点', 'form': F.SupplyNodeForm, 'nav': 'master-warehouse',
        'columns': [('节点编码', 'code'), ('节点名称', 'name'), ('节点类型', 'node_type'), ('对应工厂', 'factory.code'),
                    ('对应仓库', 'warehouse.code'), ('对应战区', 'zone.code'), ('数据性质', 'data_nature'), ('启用', 'active')],
        'search': ['code', 'name'], 'select_related': ['factory', 'warehouse', 'zone'],
        'filters': [{'param': 'node_type', 'label': '节点类型', 'choices': [('工厂', '工厂'), ('仓库', '仓库'), ('中心仓', '中心仓'), ('战区', '战区')]}],
        'tabs': [('warehouses', '仓库'), ('zones', '战区'), ('supply-nodes', '节点'), ('supply-relations', '供给关系')],
    },
    'supply-relations': {
        'model': SupplyRelation, 'title': '节点供给关系', 'singular': '供给关系', 'form': F.SupplyRelationForm, 'nav': 'master-warehouse',
        'columns': [('供给节点', 'source.code'), ('需求节点', 'target.code'), ('供给类型', 'supply_type'),
                    ('优先级', 'priority'), ('提前期(小时)', 'lead_time_hours'), ('数据性质', 'data_nature'), ('启用', 'enabled')],
        'search': ['source__code', 'target__code'], 'select_related': ['source', 'target'],
        'filters': [{'param': 'supply_type', 'label': '供给类型', 'choices': [('直发', '直发'), ('调拨', '调拨'), ('中转', '中转')]}],
        'tabs': [('warehouses', '仓库'), ('zones', '战区'), ('supply-nodes', '节点'), ('supply-relations', '供给关系')],
    },
    'business-rules': {
        'model': BusinessRule, 'title': '业务规则', 'singular': '业务规则', 'form': F.BusinessRuleForm, 'nav': 'master-rules',
        'columns': [('规则编号', 'code'), ('规则名称', 'name'), ('业务域', 'domain'), ('适用范围', 'scope'),
                    ('参数值', 'param_value'), ('单位', 'unit'), ('优先级', 'priority'), ('约束类型', 'constraint_type'),
                    ('规则版本', 'rule_version'), ('确认状态', 'confirmation_status'), ('启用', 'enabled')],
        'search': ['code', 'name', 'scope', 'description'],
        'filters': [{'param': 'domain', 'label': '业务域', 'choices': [('公共', '公共'), ('S&OP', 'S&OP'), ('MPS', 'MPS'), ('工厂日计划', '工厂日计划'), ('低温调拨', '低温调拨')]},
                    {'param': 'confirmation_status', 'label': '业务确认状态', 'choices': [('已确认', '已确认'), ('演示假设', '演示假设'), ('待确认', '待确认')]},
                    {'param': 'enabled', 'label': '启用状态', 'choices': [('1', '启用'), ('0', '停用')]}],
        'tabs': [],
    },
}


def _dv_filter():
    return {'param': 'data_version', 'label': '数据版本', 'fk': lambda: DataVersion.objects.all()}


def _tabs(group):
    names = {
        'sop': [('demand-versions', '需求版本'), ('demand-lines', '需求明细'), ('inventory-supplies', '成品库存及确认供给')],
        'mps': [('line-capacities', '产线额定产能'), ('line-qualifications', '生产资格'), ('min-batch-rules', '最小起做量'), ('production-calendars', '生产日历'), ('frozen-plans', '冻结排产'), ('changeover-rules', '清洗换线'), ('material-usages', '关键物料用量'), ('material-inventories', '物料库存及到货')],
        'cold': [('zone-targets', '战区需求与目标'), ('batch-inventories', '批次库存'), ('shipments', '调拨在途与直发'), ('source-priorities', '货源优先级'), ('trips', '车次'), ('routes', '路线'), ('route-legs', '路线分段'), ('vehicles', '车辆'), ('temp-compat', '温区兼容'), ('transfer-suggestions', '调拨建议'), ('transfer-exceptions', '调拨异常')],
        'scenario': [('case-scopes', '案例范围'), ('manual-results', '人工结果对照'), ('plan-runs', '计划运行'), ('plan-results', '计划结果'), ('supply-gaps', '供需缺口'), ('plan-adjustments', '计划调整记录'), ('semi-batches', '半成品组批计划'), ('release-parameters', '放行参数')],
    }
    return names.get(group, [])


DATASETS = {
    # ---- S&OP ----
    'demand-versions': {
        'model': DemandVersion, 'title': '需求版本', 'nav': 'sop-demand', 'group': 'sop',
        'columns': [('ID', 'pk'), ('数据版本', 'data_version.code'), ('需求版本编码', 'code'), ('名称', 'name'),
                    ('版本号', 'version_no'), ('状态', 'status'), ('数据来源', 'source'), ('数据性质', 'data_nature')],
        'search': ['code', 'name', 'source'], 'select_related': ['data_version'],
        'filters': [_dv_filter(), {'param': 'status', 'label': '状态', 'choices': [('草稿', '草稿'), ('已发布', '已发布'), ('已归档', '已归档')]}],
        'related_dv': True,
    },
    'demand-lines': {
        'model': DemandLine, 'title': '需求明细', 'nav': 'sop-demand', 'group': 'sop',
        'columns': [('数据版本', 'demand_version.data_version.code'), ('需求版本', 'demand_version.code'), ('SKU', 'sku.code'),
                    ('需求节点', 'node.code'), ('需求日期', 'demand_date'), ('交期', 'due_time'),
                    ('类别', 'demand_kind'), ('预测已含', 'order_included_in_forecast'), ('调整', 'adjust_type'),
                    ('需求数量', 'quantity'), ('单位', 'uom.code'), ('数据性质', 'data_nature'), ('数据来源', 'source')],
        'search': ['demand_version__code', 'sku__code', 'node__code'], 'select_related': ['demand_version__data_version', 'sku', 'node', 'uom'],
        'filters': [{'param': 'data_version', 'label': '数据版本', 'related': 'demand_version__data_version'},
                    {'param': 'demand_version', 'label': '需求版本', 'fk': lambda: DemandVersion.objects.all()}],
    },
    'inventory-supplies': {
        'model': FinishedInventorySupply, 'title': '成品库存及确认供给', 'nav': 'sop-demand', 'group': 'sop',
        'columns': [('数据版本', 'data_version.code'), ('SKU', 'sku.code'), ('节点', 'node.code'), ('供给类型', 'supply_type'),
                    ('数量', 'quantity'), ('可用日期', 'available_date'), ('单位', 'uom.code'), ('数据性质', 'data_nature')],
        'search': ['sku__code', 'node__code'], 'select_related': ['data_version', 'sku', 'node', 'uom'],
        'filters': [_dv_filter(), {'param': 'supply_type', 'label': '供给类型', 'choices': [('现货', '现货'), ('确认供给', '确认供给')]}],
    },
    # ---- MPS / 日计划 ----
    'line-capacities': {
        'model': LineCapacity, 'title': '产线额定产能', 'nav': 'mps-capacity', 'group': 'mps',
        'columns': [('数据版本', 'data_version.code'), ('产线', 'line.code'), ('SKU', 'sku.code'), ('额定产能(箱/小时)', 'rated_boxes_per_hour'),
                    ('班次有效小时', 'shift_hours'), ('生效日期', 'effective_from'), ('失效日期', 'effective_to'), ('数据性质', 'data_nature')],
        'search': ['line__code', 'sku__code'], 'select_related': ['data_version', 'line', 'sku'],
        'filters': [_dv_filter()],
    },
    'line-qualifications': {
        'model': LineSkuQualification, 'title': '产线与SKU生产资格', 'nav': 'mps-capacity', 'group': 'mps',
        'columns': [('数据版本', 'data_version.code'), ('工厂', 'factory.code'), ('产线', 'line.code'), ('SKU', 'sku.code'),
                    ('具备资格', 'qualified'), ('数据性质', 'data_nature'), ('数据来源', 'source')],
        'search': ['factory__code', 'line__code', 'sku__code'], 'select_related': ['data_version', 'factory', 'line', 'sku'],
        'filters': [_dv_filter(), {'param': 'qualified', 'label': '具备资格', 'choices': [('1', '是'), ('0', '否')]}],
    },
    'min-batch-rules': {
        'model': MinBatchRule, 'title': '最小起做量与连续生产', 'nav': 'mps-capacity', 'group': 'mps',
        'columns': [('数据版本', 'data_version.code'), ('SKU', 'sku.code'), ('产线', 'line.code'), ('最小起做量', 'min_batch_qty'),
                    ('连续生产小时', 'continuous_hours'), ('单位', 'uom.code'), ('数据性质', 'data_nature')],
        'search': ['sku__code', 'line__code'], 'select_related': ['data_version', 'sku', 'line', 'uom'],
        'filters': [_dv_filter()],
    },
    'production-calendars': {
        'model': ProductionCalendar, 'title': '生产日历', 'nav': 'daily-calendar', 'group': 'mps',
        'columns': [('数据版本', 'data_version.code'), ('工厂', 'factory.code'), ('产线', 'line.code'), ('SKU', 'sku.code'),
                    ('计划日期', 'plan_date'), ('班次', 'shift_code'), ('开始时间', 'start_time'), ('结束时间', 'end_time'),
                    ('日历类型', 'calendar_type'), ('数据性质', 'data_nature')],
        'search': ['factory__code', 'line__code', 'sku__code', 'shift_code'], 'select_related': ['data_version', 'factory', 'line', 'sku'],
        'filters': [_dv_filter(), {'param': 'calendar_type', 'label': '日历类型', 'choices': [('生产', '生产'), ('维护', '维护'), ('休息', '休息'), ('清洗', '清洗')]}],
    },
    'frozen-plans': {
        'model': FrozenProductionPlan, 'title': '冻结生产计划', 'nav': 'daily-frozen', 'group': 'mps',
        'columns': [('数据版本', 'data_version.code'), ('工厂', 'factory.code'), ('产线', 'line.code'), ('SKU', 'sku.code'),
                    ('计划日期', 'plan_date'), ('班次', 'shift_code'), ('冻结数量', 'frozen_qty'), ('预计放行时间', 'release_time'),
                    ('单位', 'uom.code'), ('数据性质', 'data_nature')],
        'search': ['factory__code', 'line__code', 'sku__code'], 'select_related': ['data_version', 'factory', 'line', 'sku', 'uom'],
        'filters': [_dv_filter()],
    },
    'changeover-rules': {
        'model': ChangeoverRule, 'title': '清洗和换线约束', 'nav': 'mps-capacity', 'group': 'mps',
        'columns': [('数据版本', 'data_version.code'), ('产线', 'line.code'), ('前序SKU', 'from_sku.code'), ('后序SKU', 'to_sku.code'),
                    ('清洗分钟', 'cleaning_minutes'), ('换线分钟', 'changeover_minutes'), ('数据性质', 'data_nature')],
        'search': ['line__code'], 'select_related': ['data_version', 'line', 'from_sku', 'to_sku'],
        'filters': [_dv_filter()],
    },
    'material-usages': {
        'model': KeyMaterialUsage, 'title': '关键物料用量关系', 'nav': 'mps-material', 'group': 'mps',
        'columns': [('数据版本', 'data_version.code'), ('SKU', 'sku.code'), ('物料编码', 'material_code'), ('物料名称', 'material_name'),
                    ('单耗', 'qty_per_unit'), ('单位', 'uom.code'), ('数据性质', 'data_nature')],
        'search': ['sku__code', 'material_code', 'material_name'], 'select_related': ['data_version', 'sku', 'uom'],
        'filters': [_dv_filter()],
    },
    'material-inventories': {
        'model': MaterialInventory, 'title': '关键物料库存及预计到货', 'nav': 'mps-material', 'group': 'mps',
        'columns': [('数据版本', 'data_version.code'), ('物料编码', 'material_code'), ('物料名称', 'material_name'),
                    ('可用库存数量', 'available_qty'), ('单位', 'uom.code'), ('预计到货时间', 'expected_arrival'), ('数据性质', 'data_nature')],
        'search': ['material_code', 'material_name'], 'select_related': ['data_version', 'uom'],
        'filters': [_dv_filter()],
    },
    'release-parameters': {
        'model': ReleaseParameter, 'title': '生产及质量放行参数', 'nav': 'mps-capacity', 'group': 'scenario',
        'columns': [('数据版本', 'data_version.code'), ('SKU', 'sku.code'), ('参数名称', 'param_name'), ('参数值', 'param_value'),
                    ('单位', 'unit'), ('生效日期', 'effective_from'), ('确认状态', 'confirmation_status'), ('数据性质', 'data_nature')],
        'search': ['param_name', 'sku__code'], 'select_related': ['data_version', 'sku'],
        'filters': [_dv_filter()],
    },
    # ---- 低温调拨 ----
    'zone-targets': {
        'model': ZoneDemandTarget, 'title': '战区需求及阶段保供目标', 'nav': 'cold-zone', 'group': 'cold',
        'columns': [('数据版本', 'data_version.code'), ('战区', 'zone.code'), ('需求日期', 'demand_date'), ('需求数量', 'demand_qty'),
                    ('保供阶段', 'stage'), ('保供目标数量', 'target_qty'), ('单位', 'uom.code'), ('数据性质', 'data_nature')],
        'search': ['zone__code', 'stage'], 'select_related': ['data_version', 'zone', 'uom'],
        'filters': [_dv_filter(), {'param': 'stage', 'label': '保供阶段', 'choices': [('常规', '常规'), ('阶段一', '阶段一'), ('阶段二', '阶段二'), ('紧急', '紧急')]}],
    },
    'batch-inventories': {
        'model': WarehouseBatchInventory, 'title': '仓库批次库存', 'nav': 'cold-batch', 'group': 'cold',
        'columns': [('数据版本', 'data_version.code'), ('仓库节点', 'node.code'), ('SKU', 'sku.code'), ('批次号', 'batch_no'),
                    ('生产日期', 'production_date'), ('有效期至', 'expiry_date'), ('数量', 'qty'), ('预占数量', 'reserved_qty'),
                    ('净可分数量', 'net_available'), ('预计放行时间', 'expected_release_time'), ('实际放行时间', 'actual_release_time'),
                    ('温区', 'temp_zone'), ('数据性质', 'data_nature')],
        'search': ['batch_no', 'node__code', 'sku__code'], 'select_related': ['data_version', 'node', 'sku'],
        'filters': [_dv_filter(), {'param': 'temp_zone', 'label': '温区', 'choices': [('常温', '常温'), ('冷藏', '冷藏'), ('冷冻', '冷冻')]}],
    },
    'shipments': {
        'model': SupplyShipment, 'title': '调拨在途与直发', 'nav': 'cold-shipment', 'group': 'cold',
        'columns': [('数据版本', 'data_version.code'), ('记录类型', 'record_type'), ('单据号', 'doc_no'), ('来源节点', 'source_node.code'),
                    ('目标节点', 'target_node.code'), ('SKU', 'sku.code'), ('批次号', 'batch_no'), ('数量', 'qty'),
                    ('发运时间', 'ship_time'), ('到达时间', 'arrival_time'), ('已计入现货', 'is_in_stock'), ('温区', 'temp_zone'), ('数据性质', 'data_nature')],
        'search': ['doc_no', 'source_node__code', 'target_node__code', 'sku__code'], 'select_related': ['data_version', 'source_node', 'target_node', 'sku'],
        'filters': [_dv_filter(), {'param': 'record_type', 'label': '记录类型', 'choices': [('调拨在途', '调拨在途'), ('直发', '直发')]},
                    {'param': 'is_in_stock', 'label': '已计入现货', 'choices': [('1', '是'), ('0', '否')]}],
    },
    'source-priorities': {
        'model': SourcePriority, 'title': '货源优先级', 'nav': 'cold-route', 'group': 'cold',
        'columns': [('数据版本', 'data_version.code'), ('战区', 'zone.code'), ('货源节点', 'source_node.code'), ('优先级', 'priority'),
                    ('启用', 'enabled'), ('数据性质', 'data_nature')],
        'search': ['zone__code', 'source_node__code'], 'select_related': ['data_version', 'zone', 'source_node'],
        'filters': [_dv_filter()],
    },
    'routes': {
        'model': TransportRoute, 'title': '运输路线', 'nav': 'cold-route', 'group': 'cold',
        'columns': [('路线编码', 'code'), ('路线名称', 'name'), ('起点节点', 'origin.code'), ('终点节点', 'destination.code'),
                    ('路线类型', 'route_type'), ('启用', 'enabled'), ('数据性质', 'data_nature')],
        'search': ['code', 'name', 'origin__code', 'destination__code'], 'select_related': ['origin', 'destination'],
        'filters': [{'param': 'route_type', 'label': '路线类型', 'choices': [('直送', '直送'), ('中转', '中转'), ('等车合发', '等车合发')]}],
    },
    'route-legs': {
        'model': RouteLeg, 'title': '路线分段', 'nav': 'cold-route', 'group': 'cold',
        'columns': [('路线', 'route.code'), ('分段号', 'leg_no'), ('分段起点', 'origin.code'), ('分段终点', 'destination.code'),
                    ('运输时长(小时)', 'transit_hours'), ('温区', 'temp_zones'), ('数据性质', 'data_nature')],
        'search': ['route__code', 'origin__code', 'destination__code'], 'select_related': ['route', 'origin', 'destination'],
        'filters': [],
    },
    'vehicles': {
        'model': Vehicle, 'title': '车辆', 'nav': 'cold-route', 'group': 'cold',
        'columns': [('车辆编码', 'code'), ('车辆名称', 'name'), ('车辆类型', 'vehicle_type'), ('载重上限(kg)', 'max_weight_kg'),
                    ('容积上限(m3)', 'max_volume_m3'), ('支持温区', 'temp_zones'), ('数据性质', 'data_nature')],
        'search': ['code', 'name', 'vehicle_type'], 'filters': [],
    },
    'trips': {
        'model': TransportTrip, 'title': '车次', 'nav': 'cold-route', 'group': 'cold',
        'columns': [('数据版本', 'data_version.code'), ('车次编码', 'trip_code'), ('路线', 'route.code'), ('车辆', 'vehicle.code'),
                    ('发车时间', 'depart_time'), ('到达时间', 'arrival_time'), ('载重上限(kg)', 'capacity_kg'), ('已占载重(kg)', 'occupied_kg'),
                    ('剩余载重(kg)', 'remaining_kg'), ('容积上限(m3)', 'capacity_m3'), ('已占容积(m3)', 'occupied_m3'), ('剩余容积(m3)', 'remaining_m3'),
                    ('发车时窗起', 'depart_window_start'), ('发车时窗止', 'depart_window_end'), ('收货时窗起', 'receive_window_start'),
                    ('收货时窗止', 'receive_window_end'), ('中转时长(小时)', 'transit_hours'), ('温区', 'temp_zones'), ('数据性质', 'data_nature')],
        'search': ['trip_code', 'route__code', 'vehicle__code'], 'select_related': ['data_version', 'route', 'vehicle'],
        'filters': [_dv_filter()],
    },
    'temp-compat': {
        'model': TempZoneCompatibility, 'title': '温区兼容关系', 'nav': 'cold-route', 'group': 'cold',
        'columns': [('发货温区', 'from_zone'), ('收货温区', 'to_zone'), ('兼容', 'compatible'), ('数据性质', 'data_nature')],
        'search': ['from_zone', 'to_zone'], 'filters': [],
    },
    'transfer-suggestions': {
        'model': TransferSuggestion, 'title': '调拨建议', 'nav': 'cold-route', 'group': 'cold',
        'columns': [('数据版本', 'data_version.code'), ('战区', 'zone.code'), ('车次', 'trip.trip_code'), ('SKU', 'sku.code'),
                    ('批次号', 'batch_no'), ('建议数量', 'qty'), ('预计到达时间', 'arrival_time'), ('状态', 'status'),
                    ('异常原因', 'reason'), ('规则版本', 'rule_version')],
        'search': ['zone__code', 'sku__code', 'batch_no'], 'select_related': ['data_version', 'zone', 'trip', 'sku'],
        'filters': [_dv_filter()],
    },
    'transfer-exceptions': {
        'model': TransferException, 'title': '调拨异常原因', 'nav': 'cold-route', 'group': 'cold',
        'columns': [('数据版本', 'data_version.code'), ('车次', 'trip.trip_code'), ('异常编码', 'reason_code'), ('异常说明', 'reason_text'),
                    ('严重度', 'severity'), ('数据性质', 'data_nature')],
        'search': ['reason_code', 'reason_text'], 'select_related': ['data_version', 'trip'],
        'filters': [_dv_filter()],
    },
    # ---- 场景与结果 ----
    'case-scopes': {
        'model': CaseScope, 'title': '案例范围', 'nav': 'scenario-manage', 'group': 'scenario',
        'columns': [('数据版本', 'data_version.code'), ('场景编码', 'code'), ('场景名称', 'name'), ('链路', 'chain'),
                    ('案例类型', 'case_type'), ('案例说明', 'description'), ('数据性质', 'data_nature')],
        'search': ['code', 'name', 'chain'], 'select_related': ['data_version'], 'filters': [_dv_filter()],
    },
    'manual-results': {
        'model': ManualResultComparison, 'title': '人工结果与异常对照', 'nav': 'scenario-exception', 'group': 'scenario',
        'columns': [('数据版本', 'data_version.code'), ('场景编码', 'scenario_code'), ('案例编号', 'case_code'), ('指标名称', 'metric_name'),
                    ('人工值', 'manual_value'), ('系统值', 'system_value'), ('差异', 'variance'), ('异常原因', 'exception_reason'), ('数据性质', 'data_nature')],
        'search': ['scenario_code', 'case_code', 'metric_name'], 'select_related': ['data_version'], 'filters': [_dv_filter()],
    },
    'plan-runs': {
        'model': PlanRun, 'title': '计划运行', 'nav': 'mps-plan', 'group': 'scenario',
        'columns': [('运行编号', 'pk'), ('数据版本', 'data_version.code'), ('绑定场景', 'scenario.pk'), ('输入修订', 'input_revision'),
                    ('选定需求版本', 'selected_demand_version.code'), ('计划类型', 'run_type'), ('规则版本', 'rule_version'),
                    ('输入快照哈希', 'input_hash'), ('状态', 'status'), ('生成时间', 'created_at'), ('确认时间', 'confirmed_at')],
        'search': ['run_type', 'rule_version', 'input_hash'], 'select_related': ['data_version', 'scenario', 'selected_demand_version'],
        'filters': [_dv_filter(), {'param': 'run_type', 'label': '计划类型', 'choices': [('S&OP', 'S&OP'), ('MPS', 'MPS'), ('日计划', '日计划')]}],
        'order': ['-pk'],
    },
    'plan-results': {
        'model': PlanResult, 'title': '计划结果', 'nav': 'mps-plan', 'group': 'scenario',
        'columns': [('计划运行', 'plan_run.pk'), ('数据版本', 'data_version.code'), ('计划日期', 'plan_date'), ('SKU', 'sku.code'), ('工厂', 'factory.code'),
                    ('产线', 'line.code'), ('班次', 'shift_code'), ('组批编号', 'batch_code'), ('计划数量', 'quantity'), ('单位', 'uom.code'),
                    ('生产完成', 'completion_time'), ('预计放行', 'expected_release_time'), ('可用供给时间', 'available_time'),
                    ('放行状态', 'release_status'), ('规则版本', 'rule_version'), ('状态', 'status'), ('说明', 'note')],
        'search': ['sku__code', 'factory__code', 'line__code', 'status'], 'select_related': ['data_version', 'plan_run', 'sku', 'factory', 'line', 'uom'], 'filters': [_dv_filter()],
    },
    'supply-gaps': {
        'model': SupplyGap, 'title': '供需缺口', 'nav': 'mps-plan', 'group': 'scenario',
        'columns': [('计划运行', 'plan_run.pk'), ('数据版本', 'plan_run.data_version.code'), ('关联计划结果', 'plan_result.pk'), ('SKU', 'sku.code'), ('节点', 'node.code'),
                    ('缺口日期', 'gap_date'), ('缺口数量', 'gap_qty'), ('单位', 'uom.code'), ('原因', 'reason')],
        'search': ['sku__code', 'reason'], 'select_related': ['plan_run__data_version', 'plan_result', 'sku', 'node', 'uom'], 'filters': [],
        'order': ['gap_date', 'sku__code'],
    },
    'plan-adjustments': {
        'model': PlanAdjustment, 'title': '计划调整记录', 'nav': 'plan-adjust', 'group': 'scenario',
        'columns': [('调整编号', 'pk'), ('计划运行', 'plan_run.pk'), ('计划结果', 'plan_result.pk'), ('调整类型', 'action'),
                    ('调整前', 'before_qty'), ('调整后', 'after_qty'), ('原因', 'reason'), ('规则版本', 'rule_version'),
                    ('操作人', 'created_by'), ('调整时间', 'created_at')],
        'search': ['action', 'reason', 'created_by'], 'select_related': ['plan_run', 'plan_result'],
        'filters': [_dv_filter()], 'order': ['-pk'],
    },
    'semi-batches': {
        'model': SemiBatchPlan, 'title': '半成品组批计划', 'nav': 'daily-semi', 'group': 'scenario',
        'columns': [('计划运行', 'plan_run.pk'), ('组批编号', 'batch_code'), ('半成品', 'semi_finished.code'), ('工厂', 'factory.code'),
                    ('产线', 'line.code'), ('计划日期', 'plan_date'), ('班次', 'shift_code'), ('合格产出', 'good_qty'),
                    ('投料数量', 'raw_input_qty'), ('收率', 'yield_rate'), ('占用工时', 'hours_used'), ('组批余量', 'extra_qty'),
                    ('单位', 'uom.code'), ('说明', 'note')],
        'search': ['batch_code', 'semi_finished__code'], 'select_related': ['plan_run', 'semi_finished', 'factory', 'line', 'uom'],
        'filters': [_dv_filter()], 'related_dv': True, 'order': ['plan_date', 'line__code', 'batch_code'],
    },
    'split-profiles': {
        'model': DemandSplitProfile, 'title': '需求拆分规则', 'nav': 'sop-demand', 'group': 'sop',
        'columns': [('数据版本', 'data_version.code'), ('规则编码', 'code'), ('规则名称', 'name'), ('拆分基准', 'basis'), ('说明', 'notes')],
        'search': ['code', 'name'], 'select_related': ['data_version'], 'filters': [_dv_filter()],
    },
}

EXPORT_KEYS = list(CRUD.keys()) + list(DATASETS.keys())


def dataset_tabs(key):
    ds = DATASETS.get(key)
    if not ds:
        return []
    return _tabs(ds.get('group'))


def model_label(model):
    return model._meta.verbose_name
