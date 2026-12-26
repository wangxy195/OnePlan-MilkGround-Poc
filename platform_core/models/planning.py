from decimal import Decimal
from django.db import models
from .common import DATA_NATURE, CONFIRMATION
from .master import Uom, SKU, Factory, ProductionLine, SupplyNode


class DemandSplitProfile(models.Model):
    BASIS = [('周', '周内日权重'), ('月', '月内日权重')]
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='split_profiles', verbose_name='数据版本')
    code = models.CharField('拆分规则编码', max_length=40)
    name = models.CharField('拆分规则名称', max_length=100)
    basis = models.CharField('拆分基准', max_length=4, choices=BASIS)
    notes = models.CharField('说明', max_length=300, blank=True)

    class Meta:
        ordering = ['code']
        verbose_name = '需求拆分规则'
        verbose_name_plural = '需求拆分规则'
        constraints = [models.UniqueConstraint(fields=['data_version', 'code'], name='uniq_split_profile_code')]

    def __str__(self):
        return f'{self.code} · {self.name}'


class DemandSplitWeight(models.Model):
    profile = models.ForeignKey(DemandSplitProfile, on_delete=models.CASCADE, related_name='weights', verbose_name='拆分规则')
    bucket = models.PositiveSmallIntegerField('权重序号')
    weight = models.DecimalField('权重', max_digits=10, decimal_places=4)

    class Meta:
        ordering = ['bucket']
        verbose_name = '需求拆分权重'
        verbose_name_plural = '需求拆分权重'
        constraints = [models.UniqueConstraint(fields=['profile', 'bucket'], name='uniq_split_weight_bucket')]


class DemandVersion(models.Model):
    STATUS = [('草稿', '草稿'), ('已发布', '已发布'), ('已归档', '已归档')]
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='demand_versions', verbose_name='数据版本')
    code = models.CharField('需求版本编码', max_length=40)
    name = models.CharField('需求版本名称', max_length=100)
    status = models.CharField('状态', max_length=10, choices=STATUS, default='草稿')
    version_no = models.CharField('版本号', max_length=20, default='V1')
    GRANULARITIES = [('日', '日'), ('周', '周'), ('月', '月'), ('混合', '混合')]
    DEMAND_TYPES = [('预测', '预测'), ('订单', '订单'), ('预测含订单', '预测含订单'), ('调整', '调整')]
    granularity = models.CharField('需求粒度', max_length=4, choices=GRANULARITIES, default='日')
    demand_type = models.CharField('需求类型', max_length=10, choices=DEMAND_TYPES, default='预测')
    parent_version = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='copies')
    split_profile = models.ForeignKey('DemandSplitProfile', null=True, blank=True, on_delete=models.PROTECT,
                                      related_name='demand_versions', verbose_name='默认拆分规则')
    source = models.CharField('数据来源', max_length=100, default='合成数据导入')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')
    notes = models.CharField('说明', max_length=300, blank=True)

    class Meta:
        ordering = ['-pk']
        verbose_name = '需求版本'
        verbose_name_plural = '需求版本'
        constraints = [models.UniqueConstraint(fields=['data_version', 'code'], name='uniq_demand_version_code')]

    def __str__(self):
        return f'{self.code} · {self.name}'


class DemandLine(models.Model):
    demand_version = models.ForeignKey(DemandVersion, on_delete=models.PROTECT, related_name='lines', verbose_name='需求版本')
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name='demand_lines', verbose_name='SKU')
    node = models.ForeignKey(SupplyNode, on_delete=models.PROTECT, related_name='demand_lines', verbose_name='需求节点')
    demand_date = models.DateField('需求日期')
    GRANULARITIES = [('日', '日'), ('周', '周'), ('月', '月')]
    KINDS = [('预测', '预测'), ('订单', '订单'), ('急单', '急单')]
    ADJUST_TYPES = [('正常', '正常'), ('增加', '增加'), ('减少', '减少'), ('提前', '提前'), ('延期', '延期')]
    granularity = models.CharField('行粒度', max_length=4, choices=GRANULARITIES, default='日')
    period_end = models.DateField('周期结束日期', null=True, blank=True)
    demand_kind = models.CharField('需求性质', max_length=6, choices=KINDS, default='预测')
    order_included_in_forecast = models.BooleanField('订单已包含在预测中', default=False,
                                                     help_text='为真时该订单/急单行不再重复累计，避免预测与已包含订单重复。')
    adjust_type = models.CharField('调整类型', max_length=6, choices=ADJUST_TYPES, default='正常')
    priority = models.PositiveSmallIntegerField('需求优先级（小者优先）', default=100)
    due_time = models.DateTimeField('需求交期时间', null=True, blank=True)
    split_profile = models.ForeignKey(DemandSplitProfile, null=True, blank=True, on_delete=models.PROTECT,
                                      related_name='demand_lines', verbose_name='拆分规则')
    quantity = models.DecimalField('需求数量', max_digits=14, decimal_places=2)
    uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='demand_lines', verbose_name='计量单位')
    source = models.CharField('数据来源', max_length=100, default='合成数据导入')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['demand_date', 'sku__code']
        verbose_name = '需求明细'
        verbose_name_plural = '需求明细'
        constraints = [models.UniqueConstraint(fields=['demand_version', 'sku', 'node', 'demand_date'], name='uniq_demand_line')]

    def __str__(self):
        return f'{self.demand_version.code} · {self.sku.code} · {self.demand_date}'


class FinishedInventorySupply(models.Model):
    SUPPLY_TYPES = [('现货', '现货'), ('确认供给', '确认供给')]
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='inventory_supplies', verbose_name='数据版本')
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name='inventory_supplies', verbose_name='SKU')
    node = models.ForeignKey(SupplyNode, on_delete=models.PROTECT, related_name='inventory_supplies', verbose_name='节点')
    supply_type = models.CharField('供给类型', max_length=10, choices=SUPPLY_TYPES, default='现货')
    RELEASE_STATUS = [('已放行', '已放行'), ('待放行', '待放行'), ('未放行', '未放行')]
    quantity = models.DecimalField('数量', max_digits=14, decimal_places=2)
    available_date = models.DateField('可用日期')
    available_at = models.DateTimeField('可用时间', null=True, blank=True)
    decision_cutoff = models.DateTimeField('决策截点', null=True, blank=True)
    release_status = models.CharField('放行状态', max_length=8, choices=RELEASE_STATUS, default='已放行')
    source_doc_no = models.CharField('来源单据号', max_length=60, blank=True, default='')
    source_line_no = models.CharField('来源单据行号', max_length=20, blank=True, default='')
    batch_no = models.CharField('批次号', max_length=40, blank=True, default='')
    uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='inventory_supplies', verbose_name='计量单位')
    source = models.CharField('数据来源', max_length=100, default='合成数据导入')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['available_date', 'sku__code']
        verbose_name = '成品库存及确认供给'
        verbose_name_plural = '成品库存及确认供给'
        constraints = [models.UniqueConstraint(fields=['data_version', 'sku', 'node', 'supply_type', 'available_date'], name='uniq_inventory_supply')]


class LineSkuQualification(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='line_qualifications', verbose_name='数据版本')
    factory = models.ForeignKey(Factory, on_delete=models.PROTECT, related_name='qualifications', verbose_name='工厂')
    line = models.ForeignKey(ProductionLine, on_delete=models.PROTECT, related_name='qualifications', verbose_name='产线')
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name='qualifications', verbose_name='SKU')
    qualified = models.BooleanField('具备生产资格', default=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')
    source = models.CharField('数据来源', max_length=100, default='合成数据导入')

    class Meta:
        ordering = ['factory__code', 'line__code', 'sku__code']
        verbose_name = '产线与SKU生产资格'
        verbose_name_plural = '产线与SKU生产资格'
        constraints = [models.UniqueConstraint(fields=['data_version', 'line', 'sku'], name='uniq_line_sku_qualification')]


class LineCapacity(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='line_capacities', verbose_name='数据版本')
    line = models.ForeignKey(ProductionLine, on_delete=models.PROTECT, related_name='capacities', verbose_name='产线')
    sku = models.ForeignKey(SKU, null=True, blank=True, on_delete=models.PROTECT, related_name='line_capacities', verbose_name='SKU')
    rated_boxes_per_hour = models.DecimalField('额定产能(箱/小时)', max_digits=12, decimal_places=2)
    capacity_rate = models.DecimalField('额定产能(按产能单位/小时)', max_digits=14, decimal_places=4, null=True, blank=True)
    RATE_UOMS = [('数量', '数量单位/小时（如箱/小时）'), ('重量', '重量单位/小时（如kg/h、t/h）')]
    rate_uom = models.ForeignKey(Uom, null=True, blank=True, on_delete=models.PROTECT, related_name='capacity_rates', verbose_name='产能单位')
    shift_hours = models.DecimalField('班次有效小时', max_digits=6, decimal_places=2)
    effective_from = models.DateField('生效日期')
    effective_to = models.DateField('失效日期')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['effective_from', 'line__code']
        verbose_name = '产线额定产能'
        verbose_name_plural = '产线额定产能'
        constraints = [models.UniqueConstraint(fields=['data_version', 'line', 'sku', 'effective_from'], name='uniq_line_capacity')]


class MinBatchRule(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='min_batch_rules', verbose_name='数据版本')
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name='min_batch_rules', verbose_name='SKU')
    line = models.ForeignKey(ProductionLine, null=True, blank=True, on_delete=models.PROTECT, related_name='min_batch_rules', verbose_name='产线')
    min_batch_qty = models.DecimalField('最小起做量', max_digits=14, decimal_places=2)
    continuous_hours = models.DecimalField('连续生产要求(小时)', max_digits=6, decimal_places=2, default=Decimal('0'))
    uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='min_batch_rules', verbose_name='计量单位')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['sku__code']
        verbose_name = '最小起做量与连续生产'
        verbose_name_plural = '最小起做量与连续生产'
        constraints = [models.UniqueConstraint(fields=['data_version', 'sku', 'line'], name='uniq_min_batch_rule')]


class ProductionCalendar(models.Model):
    CAL_TYPES = [('生产', '生产'), ('维护', '维护'), ('休息', '休息'), ('清洗', '清洗')]
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='calendars', verbose_name='数据版本')
    factory = models.ForeignKey(Factory, on_delete=models.PROTECT, related_name='calendars', verbose_name='工厂')
    line = models.ForeignKey(ProductionLine, on_delete=models.PROTECT, related_name='calendars', verbose_name='产线')
    sku = models.ForeignKey(SKU, null=True, blank=True, on_delete=models.PROTECT, related_name='calendars', verbose_name='SKU')
    plan_date = models.DateField('计划日期')
    shift_code = models.CharField('班次编码', max_length=20)
    start_time = models.DateTimeField('开始时间')
    end_time = models.DateTimeField('结束时间')
    calendar_type = models.CharField('日历类型', max_length=10, choices=CAL_TYPES, default='生产')
    downtime_minutes = models.PositiveIntegerField('计划停机分钟', default=0)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    @property
    def effective_hours(self):
        if not self.start_time or not self.end_time:
            return '0'
        from decimal import Decimal
        duration = Decimal(str((self.end_time - self.start_time).total_seconds())) / Decimal('3600')
        effective = max(Decimal('0'), duration - Decimal(self.downtime_minutes or 0) / Decimal('60'))
        return format(effective.normalize(), 'f')

    class Meta:
        ordering = ['plan_date', 'line__code', 'shift_code']
        verbose_name = '生产日历'
        verbose_name_plural = '生产日历'
        constraints = [models.UniqueConstraint(fields=['data_version', 'line', 'plan_date', 'shift_code'], name='uniq_calendar_slot')]


class ChangeoverRule(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='changeover_rules', verbose_name='数据版本')
    line = models.ForeignKey(ProductionLine, on_delete=models.PROTECT, related_name='changeover_rules', verbose_name='产线')
    from_sku = models.ForeignKey(SKU, null=True, blank=True, on_delete=models.PROTECT, related_name='changeover_from', verbose_name='前序SKU')
    to_sku = models.ForeignKey(SKU, null=True, blank=True, on_delete=models.PROTECT, related_name='changeover_to', verbose_name='后序SKU')
    cleaning_minutes = models.PositiveIntegerField('清洗分钟', default=0)
    changeover_minutes = models.PositiveIntegerField('换线分钟', default=0)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['line__code', 'pk']
        verbose_name = '清洗和换线约束'
        verbose_name_plural = '清洗和换线约束'


class FrozenProductionPlan(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='frozen_plans', verbose_name='数据版本')
    factory = models.ForeignKey(Factory, on_delete=models.PROTECT, related_name='frozen_plans', verbose_name='工厂')
    line = models.ForeignKey(ProductionLine, on_delete=models.PROTECT, related_name='frozen_plans', verbose_name='产线')
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name='frozen_plans', verbose_name='SKU')
    plan_date = models.DateField('计划日期')
    shift_code = models.CharField('班次编码', max_length=20)
    frozen_qty = models.DecimalField('冻结数量', max_digits=14, decimal_places=2)
    release_time = models.DateTimeField('预计放行时间', null=True, blank=True)
    completion_time = models.DateTimeField('生产完成时间', null=True, blank=True)
    source_doc_no = models.CharField('来源单据号（用于与确认供给去重）', max_length=60, blank=True, default='')
    source_line_no = models.CharField('来源单据行号（去重键）', max_length=20, blank=True, default='')
    batch_no = models.CharField('批次号（去重键）', max_length=40, blank=True, default='')
    supply_node = models.ForeignKey(SupplyNode, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name='frozen_plans', verbose_name='供给范围节点')
    uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='frozen_plans', verbose_name='计量单位')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['plan_date', 'line__code']
        verbose_name = '冻结生产计划'
        verbose_name_plural = '冻结生产计划'
        constraints = [models.UniqueConstraint(fields=['data_version', 'line', 'sku', 'plan_date', 'shift_code'], name='uniq_frozen_plan')]


class KeyMaterialUsage(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='material_usages', verbose_name='数据版本')
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name='material_usages', verbose_name='SKU')
    material_code = models.CharField('物料编码', max_length=40)
    material_name = models.CharField('物料名称', max_length=100)
    qty_per_unit = models.DecimalField('单耗', max_digits=14, decimal_places=4)
    uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='material_usages', verbose_name='用量单位')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['sku__code', 'material_code']
        verbose_name = '关键物料用量关系'
        verbose_name_plural = '关键物料用量关系'
        constraints = [models.UniqueConstraint(fields=['data_version', 'sku', 'material_code'], name='uniq_material_usage')]


class MaterialInventory(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='material_inventories', verbose_name='数据版本')
    factory = models.ForeignKey(Factory, null=True, blank=True, on_delete=models.PROTECT, related_name='material_inventories', verbose_name='所属工厂')
    node = models.ForeignKey(SupplyNode, null=True, blank=True, on_delete=models.PROTECT, related_name='material_inventories', verbose_name='库存节点')
    material_code = models.CharField('物料编码', max_length=40)
    material_name = models.CharField('物料名称', max_length=100)
    available_qty = models.DecimalField('可用库存数量', max_digits=14, decimal_places=2)
    uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='material_inventories', verbose_name='计量单位')
    expected_arrival = models.DateTimeField('预计到货时间', null=True, blank=True)
    doc_no = models.CharField('供应单据号', max_length=60, blank=True, default='')
    line_no = models.CharField('单据行号', max_length=20, blank=True, default='')
    batch_no = models.CharField('批次号', max_length=40, blank=True, default='')
    available_at = models.DateTimeField('可用时间', null=True, blank=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['factory__code', 'material_code', 'available_at', 'pk']
        verbose_name = '关键物料库存及批次到货'
        verbose_name_plural = '关键物料库存及批次到货'
        constraints = [models.UniqueConstraint(fields=['data_version', 'factory', 'material_code', 'doc_no', 'batch_no'],
                                               name='uniq_material_inventory_batch')]


class ReleaseParameter(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='release_parameters', verbose_name='数据版本')
    sku = models.ForeignKey(SKU, null=True, blank=True, on_delete=models.PROTECT, related_name='release_parameters', verbose_name='SKU')
    param_name = models.CharField('参数名称', max_length=80)
    param_value = models.CharField('参数值', max_length=80)
    unit = models.CharField('单位', max_length=30, blank=True)
    effective_from = models.DateField('生效日期', null=True, blank=True)
    confirmation_status = models.CharField('业务确认状态', max_length=10, choices=CONFIRMATION, default='待确认')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='待确认')

    class Meta:
        ordering = ['sku__code', 'param_name']
        verbose_name = '生产及质量放行参数'
        verbose_name_plural = '生产及质量放行参数'
        constraints = [models.UniqueConstraint(fields=['data_version', 'sku', 'param_name'], name='uniq_release_parameter')]


class PlanRun(models.Model):
    RUN_TYPES = [('S&OP', 'S&OP 供需平衡'), ('MPS', 'MPS 主生产计划'), ('日计划', '工厂日计划')]
    STATUS = [('草稿', '草稿'), ('已确认', '已确认')]
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='plan_runs', verbose_name='数据版本')
    scenario = models.ForeignKey('poc.Scenario', null=True, blank=True, on_delete=models.PROTECT, related_name='plan_runs', verbose_name='绑定场景')
    input_revision = models.PositiveIntegerField('输入修订', default=1)
    selected_demand_version = models.ForeignKey(DemandVersion, null=True, blank=True, on_delete=models.PROTECT,
                                                related_name='selected_plan_runs', verbose_name='选定需求版本')
    master_snapshot = models.JSONField('主数据快照', default=dict)
    run_type = models.CharField('计划类型', max_length=10, choices=RUN_TYPES)
    rule_version = models.CharField('规则版本', max_length=30, default='DEV02-1.0')
    input_hash = models.CharField('输入快照哈希', max_length=64)
    snapshot = models.JSONField('输入快照', default=dict)
    result = models.JSONField('计算结果', default=dict)
    assumptions = models.JSONField('规则假设标识', default=list)
    warnings = models.JSONField('提示与跳过项', default=list)
    status = models.CharField('状态', max_length=10, choices=STATUS, default='草稿')
    source_run = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='derived_runs', verbose_name='上游计划运行')
    parent_run = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='adjusted_runs', verbose_name='被调整的源运行')
    activated_at = models.DateTimeField('最近重新选用时间', null=True, blank=True)
    created_at = models.DateTimeField('生成时间', auto_now_add=True)
    confirmed_at = models.DateTimeField('确认时间', null=True, blank=True)

    class Meta:
        ordering = ['-pk']
        verbose_name = '计划运行'
        verbose_name_plural = '计划运行'
        constraints = [models.UniqueConstraint(fields=['data_version', 'run_type', 'rule_version', 'input_hash'],
                                               name='uniq_plan_run_input')]

    def __str__(self):
        return f'{self.run_type} #{self.pk} · {self.status}'


class PlanResult(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='plan_results', verbose_name='数据版本')
    plan_run = models.ForeignKey(PlanRun, null=True, blank=True, on_delete=models.PROTECT, related_name='plan_results', verbose_name='计划运行')
    plan_date = models.DateField('计划日期')
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name='plan_results', verbose_name='SKU')
    factory = models.ForeignKey(Factory, null=True, blank=True, on_delete=models.PROTECT, related_name='plan_results', verbose_name='工厂')
    line = models.ForeignKey(ProductionLine, null=True, blank=True, on_delete=models.PROTECT, related_name='plan_results', verbose_name='产线')
    quantity = models.DecimalField('计划数量', max_digits=14, decimal_places=2)
    uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='plan_results', verbose_name='计量单位')
    rule_version = models.CharField('规则版本', max_length=30, default='PENDING-DEV02')
    status = models.CharField('状态', max_length=20, default='草稿')
    shift_code = models.CharField('班次编码', max_length=20, blank=True, default='')
    batch_code = models.CharField('组批编号', max_length=60, blank=True, default='')
    start_time = models.DateTimeField('生产开始时间', null=True, blank=True)
    completion_time = models.DateTimeField('生产完成时间', null=True, blank=True)
    expected_release_time = models.DateTimeField('预计放行时间', null=True, blank=True)
    available_time = models.DateTimeField('可用供给时间', null=True, blank=True)
    release_status = models.CharField('放行状态', max_length=20, blank=True, default='')
    note = models.CharField('说明', max_length=300, blank=True, default='')
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        ordering = ['plan_date', 'line__code', 'shift_code', 'sku__code']
        verbose_name = '计划结果'
        verbose_name_plural = '计划结果'


class SupplyGap(models.Model):
    plan_run = models.ForeignKey(PlanRun, null=True, blank=True, on_delete=models.PROTECT, related_name='gaps', verbose_name='计划运行')
    plan_result = models.ForeignKey(PlanResult, null=True, blank=True, on_delete=models.PROTECT, related_name='gaps', verbose_name='计划结果')
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name='supply_gaps', verbose_name='SKU')
    node = models.ForeignKey(SupplyNode, null=True, blank=True, on_delete=models.PROTECT, related_name='supply_gaps', verbose_name='节点')
    gap_date = models.DateField('缺口日期')
    gap_qty = models.DecimalField('缺口数量', max_digits=14, decimal_places=2)
    uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='supply_gaps', verbose_name='计量单位')
    reason = models.CharField('原因', max_length=200, blank=True)

    class Meta:
        ordering = ['gap_date', 'sku__code']
        verbose_name = '供需缺口'
        verbose_name_plural = '供需缺口'


class PlanAdjustment(models.Model):
    ACTIONS = [('调整数量', '调整数量'), ('取消计划', '取消计划'), ('恢复建议', '恢复建议')]
    plan_run = models.ForeignKey(PlanRun, on_delete=models.PROTECT, related_name='adjustments', verbose_name='计划运行')
    plan_result = models.ForeignKey(PlanResult, on_delete=models.PROTECT, related_name='adjustments', verbose_name='计划结果行')
    action = models.CharField('调整类型', max_length=10, choices=ACTIONS, default='调整数量')
    before_qty = models.DecimalField('调整前数量', max_digits=14, decimal_places=2)
    after_qty = models.DecimalField('调整后数量', max_digits=14, decimal_places=2)
    reason = models.CharField('调整原因', max_length=300)
    rule_version = models.CharField('规则版本', max_length=30, default='DEV02-1.0')
    created_by = models.CharField('操作人', max_length=60, default='计划员（本地演示）')
    created_at = models.DateTimeField('调整时间', auto_now_add=True)

    class Meta:
        ordering = ['-pk']
        verbose_name = '计划调整记录'
        verbose_name_plural = '计划调整记录'


class SemiBatchPlan(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='semi_batch_plans', verbose_name='数据版本')
    plan_run = models.ForeignKey(PlanRun, on_delete=models.PROTECT, related_name='semi_batches', verbose_name='计划运行')
    semi_finished = models.ForeignKey('platform_core.SemiFinished', on_delete=models.PROTECT, related_name='batch_plans', verbose_name='半成品')
    factory = models.ForeignKey('platform_core.Factory', null=True, blank=True, on_delete=models.PROTECT, related_name='semi_batches', verbose_name='工厂')
    line = models.ForeignKey('platform_core.ProductionLine', null=True, blank=True, on_delete=models.PROTECT, related_name='semi_batches', verbose_name='产线')
    plan_date = models.DateField('计划日期')
    shift_code = models.CharField('班次编码', max_length=20, default='')
    batch_code = models.CharField('组批编号', max_length=60)
    good_qty = models.DecimalField('合格产出数量', max_digits=14, decimal_places=2)
    raw_input_qty = models.DecimalField('投料数量', max_digits=14, decimal_places=4)
    yield_rate = models.DecimalField('收率', max_digits=6, decimal_places=4)
    hours_used = models.DecimalField('占用工时(小时)', max_digits=8, decimal_places=3)
    extra_qty = models.DecimalField('组批余量', max_digits=14, decimal_places=2, default=Decimal('0'))
    start_time = models.DateTimeField('开始时间', null=True, blank=True)
    end_time = models.DateTimeField('完成时间', null=True, blank=True)
    available_time = models.DateTimeField('半成品可用时间', null=True, blank=True)
    consumed_qty = models.DecimalField('分装消耗数量', max_digits=14, decimal_places=2, default=Decimal('0'))
    remaining_qty = models.DecimalField('剩余数量', max_digits=14, decimal_places=2, default=Decimal('0'))
    dependent_skus = models.CharField('依赖成品SKU', max_length=200, blank=True, default='')
    uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='semi_batches', verbose_name='计量单位')
    note = models.CharField('说明', max_length=300, blank=True, default='')

    class Meta:
        ordering = ['plan_date', 'line__code', 'shift_code', 'batch_code']
        verbose_name = '半成品组批计划'
        verbose_name_plural = '半成品组批计划'


class ScenarioRatioOverride(models.Model):
    """场景级分装比例覆盖：不覆盖全局主数据 SkuSemiRelation，仅对指定场景数据版本生效。"""
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT,
                                     related_name='ratio_overrides', verbose_name='数据版本')
    relation = models.ForeignKey('platform_core.SkuSemiRelation', on_delete=models.PROTECT,
                                 related_name='scenario_overrides', verbose_name='分装关系')
    split_ratio = models.DecimalField('场景分装比例', max_digits=7, decimal_places=4)
    updated_at = models.DateTimeField('更新时间', auto_now=True)
    note = models.CharField('说明', max_length=200, blank=True, default='')

    class Meta:
        ordering = ['relation_id']
        verbose_name = '场景分装比例覆盖'
        verbose_name_plural = '场景分装比例覆盖'
        constraints = [models.UniqueConstraint(fields=['data_version', 'relation'], name='uniq_scenario_ratio_override')]
