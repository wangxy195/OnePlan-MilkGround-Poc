"""DEV-04 扩展 Excel 导入：将 DEV-02/03 新增字段接入既有导入闭环。"""
from datetime import date, datetime
from decimal import Decimal
from django.utils import timezone
from ..models import (
    DataVersion, DemandVersion, DemandLine, DemandSplitProfile, DemandSplitWeight, FinishedInventorySupply,
    LineSkuQualification, LineCapacity, MinBatchRule, ProductionCalendar, FrozenProductionPlan,
    KeyMaterialUsage, MaterialInventory, ZoneDemandTarget, WarehouseBatchInventory, SupplyShipment,
    SourcePriority, TransportRoute, RouteLeg, Vehicle, TransportTrip, SkuTransportProfile,
    ScenarioVehicleOverride, SemiFinished, SkuSemiRelation, ReleaseParameter, ScenarioRatioOverride,
    SKU, SupplyNode, Factory, ProductionLine, Zone, Uom, CaseScope,
)

def _bump(summary, label, n=1):
    summary[label] = summary.get(label, 0) + n

def C(h, k, t='str', req=True, choices=None, min_value=None):
    return {'h': h, 'k': k, 't': t, 'req': req, 'choices': choices, 'min': min_value}

EXT_TEMPLATES = {
 'A01X': {'sheet': 'A01X_需求扩展', 'title': 'A01X 需求粒度与拆分扩展', 'scope': 'version',
  'desc': 'DEV-04 扩展：月/周/日需求、周期结束、拆分规则权重、需求性质/调整类型/优先级/交期。',
  'columns': [C('场景编码','scenario_code'), C('需求版本编码','version_code'), C('粒度','granularity',choices=('日','周','月')),
   C('周期开始','period_start','date'), C('周期结束','period_end','date',req=False), C('拆分规则编码','split_profile_code',req=False),
   C('拆分基准','split_basis',req=False,choices=('周','月')), C('拆分权重','split_weights',req=False),
   C('需求性质','demand_kind',req=False,choices=('预测','订单','急单')), C('订单已含预测','included','bool',req=False),
   C('调整类型','adjust_type',req=False,choices=('正常','增加','减少','提前','延期')), C('优先级','priority','int',req=False,min_value=0),
   C('交期时间','due_time','dt',req=False), C('SKU','sku_code'), C('节点','node_code'), C('数量','quantity','dec',min_value=0),
   C('单位','uom_code'), C('数据性质','data_nature',choices=('合成数据','演示假设','待确认','已确认')), C('数据来源','source',req=False)]},
 'A03X': {'sheet': 'A03X_产能扩展', 'title': 'A03X 产能单位与停机扩展', 'scope': 'version',
  'desc': '产能换算值/单位（BOX/KG/TON每小时）、班次有效小时、计划停机、起做量与连续生产。',
  'columns': [C('场景编码','scenario_code'), C('工厂编码','factory_code'), C('产线编码','line_code'), C('SKU编码','sku_code'),
   C('具备资格','qualified','bool'), C('产能换算值','capacity_rate','dec',min_value=0), C('产能单位','rate_uom_code'),
   C('班次有效小时','shift_hours','dec',min_value=0), C('计划停机分钟','downtime_minutes','int',req=False,min_value=0),
   C('生效日','effective_from','date'), C('失效日','effective_to','date'), C('最小起做量','min_batch_qty','dec',req=False,min_value=0),
   C('连续生产小时','continuous_hours','dec',req=False,min_value=0), C('数据性质','data_nature',choices=('合成数据','演示假设','待确认','已确认'))]},
 'A04X': {'sheet': 'A04X_日历冻结扩展', 'title': 'A04X 日历冻结与放行扩展', 'scope': 'version',
  'desc': '班次有效工时/停机/日历类型；冻结数量、预计放行、来源单据行、批次、供给节点。',
  'columns': [C('场景编码','scenario_code'), C('工厂编码','factory_code'), C('产线编码','line_code'), C('SKU编码','sku_code',req=False),
   C('计划日期','plan_date','date'), C('班次','shift_code'), C('开始','start_time','dt'), C('结束','end_time','dt'),
   C('日历类型','calendar_type',choices=('生产','维护','休息','清洗')), C('计划停机分钟','downtime_minutes','int',req=False,min_value=0),
   C('冻结数量','frozen_qty','dec',req=False,min_value=0), C('冻结放行时间','release_time','dt',req=False),
   C('来源单据号','source_doc_no',req=False), C('单据行','source_line_no',req=False), C('批次','batch_no',req=False),
   C('供给节点','supply_node_code',req=False), C('数据性质','data_nature',choices=('合成数据','演示假设','待确认','已确认'))]},
 'A05X': {'sheet': 'A05X_物料批次扩展', 'title': 'A05X 工厂级物料批次扩展', 'scope': 'version',
  'desc': '工厂/节点/单据行/批次/可用时间的物料余额。',
  'columns': [C('场景编码','scenario_code'), C('工厂编码','factory_code'), C('节点编码','node_code',req=False), C('物料编码','material_code'),
   C('物料名称','material_name'), C('数量','quantity','dec',min_value=0), C('单位','uom_code'), C('单据号','doc_no'),
   C('单据行','line_no',req=False), C('批次号','batch_no'), C('可用时间','available_at','dt'), C('数据性质','data_nature',choices=('合成数据','演示假设','待确认','已确认'))]},
 'A06': {'sheet': 'A06_半成品与分装', 'title': 'A06 半成品组批与规格分装', 'scope': 'version',
  'desc': '半成品组批范围/连续生产/收率/速率/产线，SKU分装用量/比例/可调/上下限。',
  'columns': [C('场景编码','scenario_code'), C('半成品编码','semi_code'), C('名称','semi_name'), C('单位','semi_uom'), C('最小起做量','min_batch','dec',min_value=0),
   C('最大组批量','max_batch','dec',min_value=0), C('连续小时','continuous_hours','dec',min_value=0), C('收率','yield_rate','dec',min_value=0),
   C('产出速率','production_rate','dec',min_value=0), C('生产产线','line_code'), C('SKU','sku_code'), C('单箱用量','qty_per_unit','dec',min_value=0),
   C('拆分比例','split_ratio','dec',min_value=0), C('比例可调','ratio_adjustable','bool'), C('下限','min_ratio','dec',req=False,min_value=0),
   C('上限','max_ratio','dec',req=False,min_value=0), C('启用组批','batch_enabled','bool'), C('数据性质','data_nature',choices=('合成数据','演示假设','待确认','已确认'))]},
 'A07': {'sheet': 'A07_场景覆盖与放行', 'title': 'A07 放行参数与场景覆盖', 'scope': 'version',
  'desc': '放行参数（按SKU/全部）与场景级分装比例覆盖（不改全局主数据）。',
  'columns': [C('场景编码','scenario_code'), C('覆盖类型','override_type',choices=('放行参数','场景比例')), C('目标键','target_key'),
   C('参数值','param_value'), C('单位','unit',req=False), C('确认状态','confirmation_status',choices=('已确认','演示假设','待确认')),
   C('说明','note',req=False), C('数据性质','data_nature',choices=('合成数据','演示假设','待确认','已确认'))]},
 'B01X': {'sheet': 'B01X_战区目标扩展', 'title': 'B01X 战区阶段目标扩展', 'scope': 'version',
  'desc': '需求版本、目标节点、SKU、阶段、交期、优先级、目标数量。',
  'columns': [C('场景编码','scenario_code'), C('需求版本编码','version_code'), C('战区','zone_code'), C('目标节点','target_node_code'),
   C('SKU','sku_code'), C('需求日期','demand_date','date'), C('交期时间','due_time','dt',req=False), C('需求数量','demand_qty','dec',min_value=0),
   C('阶段','stage',choices=('常规','阶段一','阶段二','紧急')), C('优先级','priority','int',min_value=0), C('目标数量','target_qty','dec',min_value=0),
   C('单位','uom_code'), C('数据性质','data_nature',choices=('合成数据','演示假设','待确认','已确认'))]},
 'B02X': {'sheet': 'B02X_批次扩展', 'title': 'B02X 批次放行/预占/冻结/截点扩展', 'scope': 'version',
  'desc': '批次账面/预占/冻结/放行状态/预计与实际放行/数据截点/温区。',
  'columns': [C('场景编码','scenario_code'), C('节点','node_code'), C('SKU','sku_code'), C('批次号','batch_no'),
   C('生产日期','production_date','date'), C('有效期至','expiry_date','date'), C('账面量','qty','dec',min_value=0),
   C('预占量','reserved_qty','dec',min_value=0), C('冻结量','frozen_qty','dec',req=False,min_value=0), C('放行状态','release_status',choices=('已放行','待放行','未放行')),
   C('预计放行','expected_release_time','dt',req=False), C('实际放行','actual_release_time','dt',req=False), C('数据截点','data_cutoff','dt',req=False),
   C('温区','temp_zone',choices=('常温','冷藏','冷冻')), C('数据性质','data_nature',choices=('合成数据','演示假设','待确认','已确认'))]},
 'B03X': {'sheet': 'B03X_单据扩展', 'title': 'B03X 在途/直发单据行扩展', 'scope': 'version',
  'desc': '单据行/战区/实际到达/业务状态/已计入现货/是否冲减目标/决策截点。',
  'columns': [C('场景编码','scenario_code'), C('记录类型','record_type',choices=('调拨在途','直发')), C('单据号','doc_no'), C('单据行','doc_line'),
   C('战区','zone_code'), C('来源节点','source_node_code'), C('目标节点','target_node_code'), C('SKU','sku_code'), C('批次号','batch_no',req=False),
   C('数量','qty','dec',min_value=0), C('发运时间','ship_time','dt'), C('预计到达','arrival_time','dt'), C('实际到达','actual_arrival_time','dt',req=False),
   C('业务状态','business_status'), C('已计入现货','is_in_stock','bool'), C('冲减目标','deduct_target','bool'), C('数据截点','data_cutoff','dt',req=False),
   C('温区','temp_zone',choices=('常温','冷藏','冷冻')), C('数据性质','data_nature',choices=('合成数据','演示假设','待确认','已确认'))]},
 'B04X': {'sheet': 'B04X_路线车次扩展', 'title': 'B04X 路线分段/车辆/独立两段车次扩展', 'scope': 'version',
  'desc': '路线、分段、车辆启用/状态、车次、两段独立配对、独立容量、时窗、中转。',
  'columns': [C('场景编码','scenario_code'), C('路线编码','route_code'), C('路线名称','route_name'), C('路线类型','route_type',choices=('直送','中转','等车合发')),
   C('分段号','leg_no','int',min_value=1,req=False), C('起点','origin_code',req=False), C('终点','destination_code',req=False),
   C('运输小时','leg_transit_hours','dec',req=False,min_value=0), C('中转处理小时','handling_hours','dec',req=False,min_value=0), C('分段温区','leg_temp_zones',req=False),
   C('车辆编码','vehicle_code'), C('车辆名称','vehicle_name'), C('车辆类型','vehicle_type'), C('车次编码','trip_code'),
   C('发车','depart_time','dt'), C('到达','arrival_time','dt'), C('第一段到达','leg1_arrival_time','dt',req=False), C('第二段发车','leg2_depart_time','dt',req=False),
   C('中转处理小时','trip_transit_hours','dec',min_value=0), C('载重上限kg','capacity_kg','dec',min_value=0), C('容积上限m3','capacity_m3','dec',min_value=0),
   C('已占载重kg','occupied_kg','dec',min_value=0), C('已占容积m3','occupied_m3','dec',min_value=0),
   C('发车时窗起','depart_window_start','dt'), C('发车时窗止','depart_window_end','dt'), C('收货时窗起','receive_window_start','dt'), C('收货时窗止','receive_window_end','dt'),
   C('温区','temp_zones'), C('车辆启用','vehicle_enabled','bool'), C('车次启用','trip_enabled','bool'), C('车次状态','trip_status'),
   C('配对编码','transit_group',req=False), C('车次分段号','trip_leg_no','int',req=False,min_value=1), C('数据截点','data_cutoff','dt',req=False),
   C('数据性质','data_nature',choices=('合成数据','演示假设','待确认','已确认'))]},
 'B05X': {'sheet': 'B05X_SKU运输属性', 'title': 'B05X SKU运输毛重体积与货龄', 'scope': 'master',
  'desc': '整箱毛重/体积/到仓剩余保质期要求（与整箱净重分离）。',
  'columns': [C('SKU编码','sku_code'), C('整箱毛重kg','gross_weight_kg','dec',min_value=0), C('整箱体积m3','box_volume_m3','dec',min_value=0),
   C('到仓剩余保质期天数','min_shelf_days','int',min_value=0), C('数据性质','data_nature',choices=('合成数据','演示假设','待确认','已确认'))]},
 'B07X': {'sheet': 'B07X_货源关系', 'title': 'B07X 主备货源关系', 'scope': 'version',
  'desc': '目标战区/货源节点/适用SKU（可空）/优先级/生效日/启用。',
  'columns': [C('场景编码','scenario_code'), C('战区','zone_code'), C('货源节点','source_node_code'), C('适用SKU','sku_code',req=False),
   C('优先级','priority','int',min_value=1), C('生效日期','effective_from','date',req=False), C('启用','enabled','bool'), C('数据性质','data_nature',choices=('合成数据','演示假设','待确认','已确认'))]},
 'B06X': {'sheet': 'B06X_场景车辆覆盖', 'title': 'B06X 场景级车辆启用覆盖', 'scope': 'version',
  'desc': '场景级车辆启用状态（不覆盖全局车辆主数据）。',
  'columns': [C('场景编码','scenario_code'), C('车辆编码','vehicle_code'), C('场景启用','enabled','bool'),
   C('场景载重上限kg','max_weight_kg','dec',req=False,min_value=0), C('场景容积上限m3','max_volume_m3','dec',req=False,min_value=0), C('说明','note',req=False)]},
}

def register(g):
    TEMPLATES=g['TEMPLATES']; VALIDATORS=g['VALIDATORS']; APPLIERS=g['APPLIERS']
    TEMPLATES.update(EXT_TEMPLATES)
    g['CODE_ORDER'][:] = g['CODE_ORDER'] + list(EXT_TEMPLATES.keys())
    g['SHEET_TO_CODE'].update({spec['sheet']: code for code, spec in EXT_TEMPLATES.items()})
    err=g['err']; check_dup=g['check_dup']; check_window=g['check_window']; Uom_=Uom; SKU_=SKU; Node_=SupplyNode; Factory_=Factory; Line_=ProductionLine; Zone_=Zone
    from datetime import datetime as _dt

    def need_dv(errors, sheet, dv):
        if dv is None:
            err(errors, sheet, 0, '-', '场景数据表必须选择明确的场景数据版本'); return False
        if dv.is_reference:
            err(errors, sheet, 0, '-', '历史参考版本禁止导入场景业务数据'); return False
        return True

    def v_a01x(rows, sheet, dv, ctx):
        errors=[]; need_dv(errors,sheet,dv); check_dup(errors,sheet,rows,lambda r:(r['version_code'],r['sku_code'],r['node_code'],r['period_start']),'需求版本+SKU+节点+周期开始')
        for r in rows:
            check_window(errors,sheet,r,'period_start','周期开始'); check_window(errors,sheet,r,'period_end','周期结束')
            if r['period_end'] and r['period_end'] < r['period_start']: err(errors,sheet,r['_row'],'周期结束','周期结束早于开始')
            if r['granularity'] in ('周','月') and not (r['split_profile_code'] and r['split_basis'] and r['split_weights']): err(errors,sheet,r['_row'],'拆分权重','周/月需求必须提供显式拆分规则与权重')
            if r['sku_code'] not in ctx['skus']: err(errors,sheet,r['_row'],'SKU','SKU不存在')
            if r['node_code'] not in ctx['nodes']: err(errors,sheet,r['_row'],'节点','节点不存在')
            if r['uom_code'] not in ctx['uoms']: err(errors,sheet,r['_row'],'单位','计量单位不存在')
            if dv:
                if DemandVersion.objects.filter(data_version=dv, code=r['version_code'], status='已发布').exists() and (DemandVersion.objects.filter(data_version=dv, code=r['version_code'], status='已发布').first().demandversion_status if False else False): pass
                if DemandVersion.objects.filter(data_version=dv, code=r['version_code']).exists() and DemandLine.objects.filter(demand_version__data_version=dv, demand_version__code=r['version_code'], sku__code=r['sku_code'], node__code=r['node_code'], demand_date=r['period_start']).exists():
                    err(errors,sheet,r['_row'],'需求版本编码','数据库中已存在同版本同SKU/节点/周期需求行，重复导入被阻止')
        return errors

    def v_a03x(rows, sheet, dv, ctx):
        errors=[]; need_dv(errors,sheet,dv); check_dup(errors,sheet,rows,lambda r:(r['line_code'],r['sku_code'],r['effective_from']),'产线+SKU+生效日')
        for r in rows:
            for key,label in [('factory_code','工厂'),('line_code','产线'),('sku_code','SKU'),('rate_uom_code','产能单位')]:
                pool={'factory_code':ctx['factories'],'line_code':set(ctx['lines']),'sku_code':ctx['skus'],'rate_uom_code':ctx['uoms']}[key]
                if r[key] not in pool: err(errors,sheet,r['_row'],label,f'{label} {r[key]} 不存在')
            if r['line_code'] in ctx['lines'] and r['factory_code'] in ctx['factories'] and ctx['lines'][r['line_code']] != r['factory_code']: err(errors,sheet,r['_row'],'产线编码','产线不属于所选工厂')
            if r['effective_to'] < r['effective_from']: err(errors,sheet,r['_row'],'失效日','失效日早于生效日')
            try:
                u=Uom.objects.get(code=r['rate_uom_code'])
                if u.dimension not in ('数量','重量'): err(errors,sheet,r['_row'],'产能单位','产能单位量纲仅支持数量或重量')
            except Uom.DoesNotExist: pass
        return errors

    def v_a04x(rows, sheet, dv, ctx):
        errors=[]; need_dv(errors,sheet,dv); check_dup(errors,sheet,rows,lambda r:(r['line_code'],r['plan_date'],r['shift_code']),'产线+日期+班次')
        for r in rows:
            check_window(errors,sheet,r,'plan_date','计划日期')
            if r['end_time'] <= r['start_time']: err(errors,sheet,r['_row'],'结束','结束必须晚于开始')
            mins=(r['end_time']-r['start_time']).total_seconds()/60
            if (r.get('downtime_minutes') or 0) > mins: err(errors,sheet,r['_row'],'计划停机分钟','停机分钟超过班次时长')
            if r['line_code'] not in ctx['lines']: err(errors,sheet,r['_row'],'产线编码','产线不存在')
            if r.get('sku_code') and r['sku_code'] not in ctx['skus']: err(errors,sheet,r['_row'],'SKU编码','SKU不存在')
            if r.get('frozen_qty') not in (None,'') and r['frozen_qty'] > 0 and not r.get('release_time'): err(errors,sheet,r['_row'],'冻结放行时间','冻结数量>0必须提供放行时间')
            if r.get('frozen_qty') not in (None,'') and r['frozen_qty'] > 0 and r.get('release_time') and r['release_time'] < r['end_time']: err(errors,sheet,r['_row'],'冻结放行时间','冻结放行时间早于班次结束时间，与生产完成时间矛盾')
            if r.get('supply_node_code') and r['supply_node_code'] not in ctx['nodes']: err(errors,sheet,r['_row'],'供给节点','节点不存在')
        return errors

    def v_a05x(rows, sheet, dv, ctx):
        errors=[]; need_dv(errors,sheet,dv); check_dup(errors,sheet,rows,lambda r:(r['factory_code'],r['material_code'],r['doc_no'],r['batch_no']),'工厂+物料+单据+批次')
        for r in rows:
            if r['factory_code'] not in ctx['factories']: err(errors,sheet,r['_row'],'工厂编码','工厂不存在')
            if r.get('node_code') and r['node_code'] not in ctx['nodes']: err(errors,sheet,r['_row'],'节点编码','节点不存在')
            if r['uom_code'] not in ctx['uoms']: err(errors,sheet,r['_row'],'单位','计量单位不存在')
        return errors

    def v_a06(rows, sheet, dv, ctx):
        errors=[]; need_dv(errors,sheet,dv); check_dup(errors,sheet,rows,lambda r:(r['semi_code'],r['sku_code']),'半成品+SKU')
        for r in rows:
            if r['sku_code'] not in ctx['skus']: err(errors,sheet,r['_row'],'SKU','SKU不存在')
            if r['line_code'] not in ctx['lines']: err(errors,sheet,r['_row'],'生产产线','产线不存在')
            if r['min_batch'] > r['max_batch']: err(errors,sheet,r['_row'],'最大组批量','最大组批量小于最小起做量')
            if not (0 < r['yield_rate'] <= 1): err(errors,sheet,r['_row'],'收率','收率必须在(0,1]')
            if r['min_ratio'] is not None and r['split_ratio'] < r['min_ratio']: err(errors,sheet,r['_row'],'拆分比例','低于下限')
            if r['max_ratio'] is not None and r['split_ratio'] > r['max_ratio']: err(errors,sheet,r['_row'],'拆分比例','高于上限')
        return errors

    def v_a07(rows, sheet, dv, ctx):
        errors=[]; need_dv(errors,sheet,dv)
        for r in rows:
            if r['override_type']=='放行参数':
                try: Decimal(r['param_value'])
                except Exception: err(errors,sheet,r['_row'],'参数值','放行参数必须为数值小时')
            else:
                try:
                    val=Decimal(r['param_value'])
                    if not (0 < val < 1): err(errors,sheet,r['_row'],'参数值','比例必须在(0,1)')
                    sku_code,__,semi=(r['target_key'].partition('@')+('',))[:3] if False else (r['target_key'].split('@')+[''])[:2]
                    if sku_code not in ctx['skus']: err(errors,sheet,r['_row'],'目标键','SKU不存在')
                except Exception: err(errors,sheet,r['_row'],'参数值','非法比例')
        return errors

    def v_b01x(rows, sheet, dv, ctx):
        errors=[]; need_dv(errors,sheet,dv); check_dup(errors,sheet,rows,lambda r:(r['version_code'],r['zone_code'],r['sku_code'],r['demand_date'],r['stage']),'版本+战区+SKU+日期+阶段')
        for r in rows:
            check_window(errors,sheet,r,'demand_date','需求日期')
            for key,pool,label in [('zone_code',ctx['zones'],'战区'),('target_node_code',ctx['nodes'],'目标节点'),('sku_code',ctx['skus'],'SKU'),('uom_code',ctx['uoms'],'单位')]:
                if r[key] not in pool: err(errors,sheet,r['_row'],label,f'{label}不存在')
            if r['target_qty']>r['demand_qty'] if False else False: pass
            if r['due_time'] and r['due_time'].date() < r['demand_date']: err(errors,sheet,r['_row'],'交期时间','交期早于需求日期')
        return errors

    def v_b02x(rows, sheet, dv, ctx):
        errors=[]; need_dv(errors,sheet,dv); check_dup(errors,sheet,rows,lambda r:(r['node_code'],r['sku_code'],r['batch_no']),'节点+SKU+批次')
        for r in rows:
            check_window(errors,sheet,r,'production_date','生产日期'); check_window(errors,sheet,r,'expiry_date','有效期')
            if r['expiry_date'] <= r['production_date']: err(errors,sheet,r['_row'],'有效期至','有效期必须晚于生产日期')
            if (r['reserved_qty'] + (r.get('frozen_qty') or 0)) > r['qty']: err(errors,sheet,r['_row'],'预占量','预占+冻结超过账面量')
            if r['node_code'] not in ctx['nodes']: err(errors,sheet,r['_row'],'节点','节点不存在')
            if r['sku_code'] not in ctx['skus']: err(errors,sheet,r['_row'],'SKU','SKU不存在')
            if r['release_status']!='已放行' and not r.get('expected_release_time'): err(errors,sheet,r['_row'],'预计放行','未放行批次必须提供预计放行时间')
        return errors

    def v_b03x(rows, sheet, dv, ctx):
        errors=[]; need_dv(errors,sheet,dv); check_dup(errors,sheet,rows,lambda r:(r['doc_no'],r['doc_line'],r['sku_code'],r.get('batch_no') or '',r['source_node_code'],r['target_node_code']),'单据号+行+SKU+批次+来源+目标')
        for r in rows:
            check_window(errors,sheet,r,'ship_time','发运时间'); check_window(errors,sheet,r,'arrival_time','预计到达')
            if r['arrival_time'] < r['ship_time']: err(errors,sheet,r['_row'],'预计到达','到达早于发运')
            if r['source_node_code'] == r['target_node_code']: err(errors,sheet,r['_row'],'目标节点','来源与目标相同')
            for key,pool,label in [('source_node_code',ctx['nodes'],'来源节点'),('target_node_code',ctx['nodes'],'目标节点'),('sku_code',ctx['skus'],'SKU'),('zone_code',ctx['zones'],'战区')]:
                if r[key] not in pool: err(errors,sheet,r['_row'],label,f'{label}不存在')
        return errors

    def v_b04x(rows, sheet, dv, ctx):
        errors=[]; need_dv(errors,sheet,dv); check_dup(errors,sheet,rows,lambda r:(r['trip_code'],r['transit_group'],r['trip_leg_no']),'车次编码+配对+分段')
        for r in rows:
            if r['arrival_time'] <= r['depart_time']: err(errors,sheet,r['_row'],'到达','到达必须晚于发车')
            if not (r['depart_window_start'] <= r['depart_time'] <= r['depart_window_end']): err(errors,sheet,r['_row'],'发车时窗','发车时间不在发车时窗内')
            if (r.get('occupied_kg') or 0) > r['capacity_kg'] or (r.get('occupied_m3') or 0) > r['capacity_m3']: err(errors,sheet,r['_row'],'已占载重','已占超过上限')
            if r['route_type']=='中转' and not (r.get('leg_transit_hours') is not None and r.get('leg_transit_hours')>0): err(errors,sheet,r['_row'],'运输小时','中转路线分段运输时长必须 >0')
            if r.get('origin_code') and r['origin_code'] not in ctx['nodes']: err(errors,sheet,r['_row'],'起点','节点不存在')
            if r.get('destination_code') and r['destination_code'] not in ctx['nodes']: err(errors,sheet,r['_row'],'终点','节点不存在')
        return errors

    def v_b05x(rows, sheet, dv, ctx):
        errors=[]
        for r in rows:
            if r['sku_code'] not in ctx['skus']: err(errors,sheet,r['_row'],'SKU编码','SKU不存在')
        return errors

    def v_b07x(rows, sheet, dv, ctx):
        errors=[]; need_dv(errors,sheet,dv); check_dup(errors,sheet,rows,lambda r:(r['zone_code'],r['source_node_code'],r.get('sku_code') or ''),'战区+货源+SKU')
        for r in rows:
            if r['zone_code'] not in ctx['zones']: err(errors,sheet,r['_row'],'战区','战区不存在')
            if r['source_node_code'] not in ctx['nodes']: err(errors,sheet,r['_row'],'货源节点','节点不存在')
            if r.get('sku_code') and r['sku_code'] not in ctx['skus']: err(errors,sheet,r['_row'],'适用SKU','SKU不存在')
        return errors

    def v_b06x(rows, sheet, dv, ctx):
        errors=[]; need_dv(errors,sheet,dv); check_dup(errors,sheet,rows,lambda r:(r['scenario_code'],r['vehicle_code']),'场景+车辆')
        for r in rows:
            if not Vehicle.objects.filter(code=r['vehicle_code']).exists(): err(errors,sheet,r['_row'],'车辆编码','车辆不存在')
        return errors

    # ---------------- apply ----------------
    def ap_a01x(rows, dv, summary):
        for r in rows:
            ver,created=DemandVersion.objects.get_or_create(data_version=dv,code=r['version_code'],defaults={'name':r['version_code'],'status':'已发布','version_no':r['version_code'],'granularity':r['granularity'],'demand_type':'预测','source':r.get('source') or 'Excel扩展导入','data_nature':r['data_nature']})
            profile=None
            if r['granularity'] in ('周','月'):
                profile,_=DemandSplitProfile.objects.get_or_create(data_version=dv,code=r['split_profile_code'],defaults={'name':r['split_profile_code'],'basis':r['split_basis'],'notes':'Excel导入显式拆分权重'})
                for part in r['split_weights'].split(';'):
                    if not part.strip(): continue
                    b,w=part.split(':'); DemandSplitWeight.objects.update_or_create(profile=profile,bucket=int(b),defaults={'weight':Decimal(w)})
            DemandLine.objects.create(demand_version=ver,sku=SKU.objects.get(code=r['sku_code']),node=SupplyNode.objects.get(code=r['node_code']),
                demand_date=r['period_start'],period_end=r.get('period_end'),granularity=r['granularity'],quantity=r['quantity'],uom=Uom.objects.get(code=r['uom_code']),
                demand_kind=r.get('demand_kind') or '预测',order_included_in_forecast=bool(r.get('included')),adjust_type=r.get('adjust_type') or '正常',
                priority=r.get('priority') if r.get('priority') is not None else 100,due_time=r.get('due_time'),split_profile=profile,
                source=r.get('source') or 'Excel扩展导入',data_nature=r['data_nature'])
            _bump(summary,'需求明细（扩展）')

    def ap_a03x(rows, dv, summary):
        for r in rows:
            f=Factory.objects.get(code=r['factory_code']); l=ProductionLine.objects.get(code=r['line_code']); s=SKU.objects.get(code=r['sku_code']); u=Uom.objects.get(code=r['rate_uom_code'])
            LineSkuQualification.objects.create(data_version=dv,factory=f,line=l,sku=s,qualified=r['qualified'],data_nature=r['data_nature'])
            LineCapacity.objects.create(data_version=dv,line=l,sku=s,rated_boxes_per_hour=(r['capacity_rate'] if u.dimension=='数量' else Decimal('0')),capacity_rate=r['capacity_rate'],rate_uom=u,shift_hours=r['shift_hours'],effective_from=r['effective_from'],effective_to=r['effective_to'],data_nature=r['data_nature'])
            if r.get('min_batch_qty') is not None:
                MinBatchRule.objects.create(data_version=dv,sku=s,line=l,min_batch_qty=r['min_batch_qty'],continuous_hours=r.get('continuous_hours') or 0,uom=Uom.objects.get(code='BOX'),data_nature=r['data_nature'])
            if r.get('downtime_minutes') is not None:
                ProductionCalendar.objects.filter(data_version=dv,line=l,plan_date=r['effective_from'],shift_code='D1').update(downtime_minutes=r['downtime_minutes'])
            _bump(summary,'资格与产能扩展')

    def ap_a04x(rows, dv, summary):
        for r in rows:
            l=ProductionLine.objects.get(code=r['line_code']); s=SKU.objects.filter(code=r.get('sku_code')).first() if r.get('sku_code') else None
            ProductionCalendar.objects.create(data_version=dv,factory=l.factory,line=l,sku=s,plan_date=r['plan_date'],shift_code=r['shift_code'],start_time=r['start_time'],end_time=r['end_time'],calendar_type=r['calendar_type'],downtime_minutes=r.get('downtime_minutes') or 0,data_nature=r['data_nature'])
            if r.get('frozen_qty') and r['frozen_qty']>0:
                FrozenProductionPlan.objects.create(data_version=dv,factory=l.factory,line=l,sku=s,plan_date=r['plan_date'],shift_code=r['shift_code'],frozen_qty=r['frozen_qty'],release_time=r.get('release_time'),source_doc_no=r.get('source_doc_no') or '',source_line_no=r.get('source_line_no') or '',batch_no=r.get('batch_no') or '',supply_node=SupplyNode.objects.filter(code=r.get('supply_node_code')).first() if r.get('supply_node_code') else None,uom=Uom.objects.get(code='BOX'),data_nature=r['data_nature'])
            _bump(summary,'日历冻结扩展')

    def ap_a05x(rows, dv, summary):
        for r in rows:
            MaterialInventory.objects.create(data_version=dv,factory=Factory.objects.get(code=r['factory_code']),node=SupplyNode.objects.filter(code=r.get('node_code')).first() if r.get('node_code') else None,material_code=r['material_code'],material_name=r['material_name'],available_qty=r['quantity'],uom=Uom.objects.get(code=r['uom_code']),available_at=r['available_at'],expected_arrival=r['available_at'],doc_no=r['doc_no'],line_no=r.get('line_no') or '',batch_no=r['batch_no'],data_nature=r['data_nature'])
            _bump(summary,'物料批次扩展')

    def ap_a06(rows, dv, summary):
        for r in rows:
            semi,__=SemiFinished.objects.update_or_create(code=r['semi_code'],defaults={'name':r['semi_name'],'uom':Uom.objects.get(code=r['semi_uom']),'min_batch_qty':r['min_batch'],'max_batch_qty':r['max_batch'],'continuous_hours':r['continuous_hours'],'yield_rate':r['yield_rate'],'production_rate':r['production_rate'],'production_line':ProductionLine.objects.get(code=r['line_code']),'data_nature':r['data_nature'],'source':'Excel扩展导入'})
            SkuSemiRelation.objects.update_or_create(sku=SKU.objects.get(code=r['sku_code']),semi_finished=semi,defaults={'qty_per_unit':r['qty_per_unit'],'uom':Uom.objects.get(code=r['semi_uom']),'split_ratio':r['split_ratio'],'ratio_adjustable':r['ratio_adjustable'],'min_ratio':r.get('min_ratio'),'max_ratio':r.get('max_ratio'),'batch_planning_enabled':r['batch_enabled'],'data_nature':r['data_nature']})
            _bump(summary,'半成品分装')

    def ap_a07(rows, dv, summary):
        for r in rows:
            if r['override_type']=='放行参数':
                s=SKU.objects.filter(code=r['target_key']).first(); p=ReleaseParameter.objects.filter(data_version=dv,sku=s,param_name='放行检验时长').first()
                if p: p.param_value=r['param_value']; p.unit=r.get('unit') or '小时'; p.confirmation_status=r['confirmation_status']; p.data_nature=r['data_nature']; p.save()
                else: ReleaseParameter.objects.create(data_version=dv,sku=s,param_name='放行检验时长',param_value=r['param_value'],unit=r.get('unit') or '小时',confirmation_status=r['confirmation_status'],data_nature=r['data_nature'])
            else:
                sku_code,semi_code=(r['target_key'].split('@')+[''])[:2]
                rel=SkuSemiRelation.objects.get(sku__code=sku_code,semi_finished__code=semi_code)
                ScenarioRatioOverride.objects.update_or_create(data_version=dv,relation=rel,defaults={'split_ratio':Decimal(r['param_value']),'note':r.get('note') or 'Excel场景覆盖'})
            _bump(summary,'放行与覆盖')

    def ap_b01x(rows, dv, summary):
        for r in rows:
            dver,__=DemandVersion.objects.get_or_create(data_version=dv,code=r['version_code'],defaults={'name':r['version_code'],'status':'已发布','version_no':r['version_code'],'granularity':'日','demand_type':'预测','source':'Excel扩展导入','data_nature':r['data_nature']})
            ZoneDemandTarget.objects.create(data_version=dv,demand_version=dver,zone=Zone.objects.get(code=r['zone_code']),target_node=SupplyNode.objects.get(code=r['target_node_code']),sku=SKU.objects.get(code=r['sku_code']),demand_date=r['demand_date'],due_time=r.get('due_time'),demand_qty=r['demand_qty'],target_qty=r['target_qty'],stage=r['stage'],priority=r['priority'],uom=Uom.objects.get(code=r['uom_code']),data_nature=r['data_nature'])
            _bump(summary,'战区目标扩展')

    def ap_b02x(rows, dv, summary):
        for r in rows:
            WarehouseBatchInventory.objects.create(data_version=dv,node=SupplyNode.objects.get(code=r['node_code']),sku=SKU.objects.get(code=r['sku_code']),batch_no=r['batch_no'],production_date=r['production_date'],expiry_date=r['expiry_date'],qty=r['qty'],reserved_qty=r['reserved_qty'],frozen_qty=r.get('frozen_qty') or 0,release_status=r['release_status'],expected_release_time=r.get('expected_release_time'),actual_release_time=r.get('actual_release_time'),data_cutoff=r.get('data_cutoff'),temp_zone=r['temp_zone'],data_nature=r['data_nature'])
            _bump(summary,'批次扩展')

    def ap_b03x(rows, dv, summary):
        for r in rows:
            SupplyShipment.objects.create(data_version=dv,record_type=r['record_type'],doc_no=r['doc_no'],doc_line=r['doc_line'],zone=Zone.objects.get(code=r['zone_code']),source_node=SupplyNode.objects.get(code=r['source_node_code']),target_node=SupplyNode.objects.get(code=r['target_node_code']),sku=SKU.objects.get(code=r['sku_code']),batch_no=r.get('batch_no') or '',qty=r['qty'],ship_time=r['ship_time'],arrival_time=r['arrival_time'],actual_arrival_time=r.get('actual_arrival_time'),business_status=r['business_status'],is_in_stock=r['is_in_stock'],deduct_target=r['deduct_target'],data_cutoff=r.get('data_cutoff'),temp_zone=r['temp_zone'],data_nature=r['data_nature'])
            _bump(summary,'单据扩展')

    def ap_b04x(rows, dv, summary):
        route_meta={}
        for r in rows:
            m=route_meta.setdefault(r['route_code'], {'legs':[]})
            m['legs'].append(r)
        for code,m in route_meta.items():
            legs=sorted(m['legs'], key=lambda x: x.get('leg_no') or 1)
            m['origin']=legs[0]['origin_code']; m['destination']=legs[-1]['destination_code']; m['sample']=legs[0]
        for r in rows:
            o=SupplyNode.objects.get(code=r['origin_code']); d=SupplyNode.objects.get(code=r['destination_code'])
            meta=route_meta[r['route_code']]
            route,__=TransportRoute.objects.get_or_create(code=r['route_code'],defaults={'name':r['route_name'],'origin':SupplyNode.objects.get(code=meta['origin']),'destination':SupplyNode.objects.get(code=meta['destination']),'route_type':r['route_type'],'enabled':True,'data_nature':r['data_nature']})
            if r.get('leg_no'):
                RouteLeg.objects.get_or_create(route=route,leg_no=r['leg_no'],defaults={'origin':o,'destination':d,'transit_hours':r.get('leg_transit_hours') or 0,'handling_hours':r.get('handling_hours') or 0,'temp_zones':r.get('leg_temp_zones') or '冷藏','data_nature':r['data_nature']})
            veh,__=Vehicle.objects.get_or_create(code=r['vehicle_code'],defaults={'name':r['vehicle_name'],'vehicle_type':r['vehicle_type'],'max_weight_kg':r['capacity_kg'],'max_volume_m3':r['capacity_m3'],'temp_zones':r['temp_zones'],'enabled':r['vehicle_enabled'],'status':'可用' if r['vehicle_enabled'] else '停用','data_nature':r['data_nature']})
            TransportTrip.objects.create(data_version=dv,route=route,vehicle=veh,trip_code=r['trip_code'],depart_time=r['depart_time'],arrival_time=r['arrival_time'],leg1_arrival_time=r.get('leg1_arrival_time'),leg2_depart_time=r.get('leg2_depart_time'),transit_group=r.get('transit_group') or '',leg_no=r.get('trip_leg_no') or 1,capacity_kg=r['capacity_kg'],capacity_m3=r['capacity_m3'],occupied_kg=r['occupied_kg'],occupied_m3=r['occupied_m3'],depart_window_start=r['depart_window_start'],depart_window_end=r['depart_window_end'],receive_window_start=r['receive_window_start'],receive_window_end=r['receive_window_end'],transit_hours=r['trip_transit_hours'],temp_zones=r['temp_zones'],enabled=r['trip_enabled'],status=r['trip_status'],data_cutoff=r.get('data_cutoff'),data_nature=r['data_nature'])
            _bump(summary,'路线车次扩展')

    def ap_b05x(rows, dv, summary):
        for r in rows:
            SkuTransportProfile.objects.update_or_create(sku=SKU.objects.get(code=r['sku_code']),defaults={'gross_weight_kg':r['gross_weight_kg'],'box_volume_m3':r['box_volume_m3'],'min_remaining_shelf_life_days':r['min_shelf_days'],'data_nature':r['data_nature']})
            _bump(summary,'SKU运输属性')

    def ap_b07x(rows, dv, summary):
        for r in rows:
            SourcePriority.objects.create(data_version=dv,zone=Zone.objects.get(code=r['zone_code']),source_node=SupplyNode.objects.get(code=r['source_node_code']),sku=SKU.objects.filter(code=r.get('sku_code')).first() if r.get('sku_code') else None,priority=r['priority'],effective_from=r.get('effective_from'),enabled=r['enabled'],data_nature=r['data_nature'])
            _bump(summary,'货源关系')

    def ap_b06x(rows, dv, summary):
        for r in rows:
            ScenarioVehicleOverride.objects.update_or_create(data_version=dv,vehicle=Vehicle.objects.get(code=r['vehicle_code']),defaults={'enabled':r['enabled'],'max_weight_kg':r.get('max_weight_kg'),'max_volume_m3':r.get('max_volume_m3'),'note':r.get('note') or 'Excel场景覆盖'})
            _bump(summary,'场景车辆覆盖')

    VALIDATORS.update({'A01X':v_a01x,'A03X':v_a03x,'A04X':v_a04x,'A05X':v_a05x,'A06':v_a06,'A07':v_a07,'B01X':v_b01x,'B02X':v_b02x,'B03X':v_b03x,'B04X':v_b04x,'B05X':v_b05x,'B06X':v_b06x,'B07X':v_b07x})
    APPLIERS.update({'A01X':ap_a01x,'A03X':ap_a03x,'A04X':ap_a04x,'A05X':ap_a05x,'A06':ap_a06,'A07':ap_a07,'B01X':ap_b01x,'B02X':ap_b02x,'B03X':ap_b03x,'B04X':ap_b04x,'B05X':ap_b05x,'B06X':ap_b06x,'B07X':ap_b07x})
