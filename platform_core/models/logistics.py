from decimal import Decimal
from django.db import models
from .common import DATA_NATURE
from .master import Uom, SKU, Zone, SupplyNode


class CaseScope(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='case_scopes', verbose_name='数据版本')
    code = models.CharField('场景编码', max_length=40)
    name = models.CharField('场景名称', max_length=100)
    chain = models.CharField('链路', max_length=20)
    case_type = models.CharField('案例类型', max_length=20, default='基准')
    description = models.CharField('案例说明', max_length=300, blank=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['code']
        verbose_name = '案例范围'
        verbose_name_plural = '案例范围'
        constraints = [models.UniqueConstraint(fields=['data_version', 'code'], name='uniq_case_scope')]


class ZoneDemandTarget(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='zone_targets', verbose_name='数据版本')
    demand_version = models.ForeignKey('platform_core.DemandVersion', null=True, blank=True, on_delete=models.PROTECT, related_name='zone_targets', verbose_name='需求版本')
    zone = models.ForeignKey(Zone, on_delete=models.PROTECT, related_name='demand_targets', verbose_name='战区')
    target_node = models.ForeignKey(SupplyNode, null=True, blank=True, on_delete=models.PROTECT, related_name='zone_targets', verbose_name='目标节点')
    sku = models.ForeignKey(SKU, null=True, blank=True, on_delete=models.PROTECT, related_name='zone_demand_targets', verbose_name='SKU')
    demand_date = models.DateField('需求日期')
    due_time = models.DateTimeField('交期时间', null=True, blank=True)
    demand_qty = models.DecimalField('需求数量', max_digits=14, decimal_places=2)
    stage = models.CharField('保供阶段', max_length=20, default='常规')
    priority = models.PositiveIntegerField('优先级（小者优先）', default=100)
    target_qty = models.DecimalField('保供目标数量', max_digits=14, decimal_places=2)
    uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='zone_targets', verbose_name='计量单位')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['demand_date', 'zone__code']
        verbose_name = '战区需求及阶段保供目标'
        verbose_name_plural = '战区需求及阶段保供目标'
        constraints = [models.UniqueConstraint(fields=['data_version', 'demand_version', 'zone', 'sku', 'demand_date', 'stage'], name='uniq_zone_demand_target_v2')]


class WarehouseBatchInventory(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='batch_inventories', verbose_name='数据版本')
    node = models.ForeignKey(SupplyNode, on_delete=models.PROTECT, related_name='batch_inventories', verbose_name='仓库节点')
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name='batch_inventories', verbose_name='SKU')
    batch_no = models.CharField('批次号', max_length=40)
    production_date = models.DateField('生产日期')
    expiry_date = models.DateField('有效期至')
    qty = models.DecimalField('批次数量', max_digits=14, decimal_places=2)
    reserved_qty = models.DecimalField('预占数量', max_digits=14, decimal_places=2, default=Decimal('0'))
    expected_release_time = models.DateTimeField('预计放行时间', null=True, blank=True)
    actual_release_time = models.DateTimeField('实际放行时间', null=True, blank=True)
    RELEASE_STATUS = [('已放行', '已放行'), ('待放行', '待放行'), ('未放行', '未放行')]
    release_status = models.CharField('质量放行状态', max_length=8, choices=RELEASE_STATUS, default='已放行')
    frozen_qty = models.DecimalField('冻结数量', max_digits=14, decimal_places=2, default=Decimal('0'))
    data_cutoff = models.DateTimeField('数据截点', null=True, blank=True)
    temp_zone = models.CharField('温区', max_length=10, default='冷藏')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['expiry_date', 'batch_no']
        verbose_name = '仓库批次库存'
        verbose_name_plural = '仓库批次库存'
        constraints = [models.UniqueConstraint(fields=['data_version', 'node', 'sku', 'batch_no'], name='uniq_batch_inventory')]

    @property
    def net_available(self):
        return self.qty - self.reserved_qty - self.frozen_qty


class SupplyShipment(models.Model):
    RECORD_TYPES = [('调拨在途', '调拨在途'), ('直发', '直发')]
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='shipments', verbose_name='数据版本')
    record_type = models.CharField('记录类型', max_length=10, choices=RECORD_TYPES)
    doc_no = models.CharField('单据号', max_length=40)
    doc_line = models.CharField('单据行号', max_length=20, default='1')
    zone = models.ForeignKey(Zone, null=True, blank=True, on_delete=models.PROTECT, related_name='shipments', verbose_name='目标战区')
    source_node = models.ForeignKey(SupplyNode, on_delete=models.PROTECT, related_name='shipments_out', verbose_name='来源节点')
    target_node = models.ForeignKey(SupplyNode, on_delete=models.PROTECT, related_name='shipments_in', verbose_name='目标节点')
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name='shipments', verbose_name='SKU')
    batch_no = models.CharField('批次号', max_length=40, blank=True)
    qty = models.DecimalField('数量', max_digits=14, decimal_places=2)
    ship_time = models.DateTimeField('发运时间')
    arrival_time = models.DateTimeField('预计到达时间')
    actual_arrival_time = models.DateTimeField('实际到达时间', null=True, blank=True)
    business_status = models.CharField('业务状态', max_length=12, default='在途')
    is_in_stock = models.BooleanField('是否已计入现货', default=False)
    deduct_target = models.BooleanField('是否冲减目标', default=True)
    data_cutoff = models.DateTimeField('数据截点', null=True, blank=True)
    temp_zone = models.CharField('温区', max_length=10, default='冷藏')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['arrival_time', 'doc_no']
        verbose_name = '调拨在途与直发'
        verbose_name_plural = '调拨在途与直发'
        constraints = [models.UniqueConstraint(fields=['data_version', 'record_type', 'doc_no', 'doc_line', 'sku', 'batch_no', 'source_node', 'target_node'], name='uniq_supply_shipment_v2')]


class SourcePriority(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='source_priorities', verbose_name='数据版本')
    zone = models.ForeignKey(Zone, on_delete=models.PROTECT, related_name='source_priorities', verbose_name='目标战区')
    source_node = models.ForeignKey(SupplyNode, on_delete=models.PROTECT, related_name='source_priorities', verbose_name='货源节点')
    sku = models.ForeignKey(SKU, null=True, blank=True, on_delete=models.PROTECT, related_name='source_priorities', verbose_name='适用SKU')
    effective_from = models.DateField('生效日期', null=True, blank=True)
    priority = models.PositiveIntegerField('优先级', default=100)
    enabled = models.BooleanField('启用', default=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['zone__code', 'priority']
        verbose_name = '货源优先级'
        verbose_name_plural = '货源优先级'
        constraints = [models.UniqueConstraint(fields=['data_version', 'zone', 'source_node', 'sku'], name='uniq_source_priority_v2')]


class TransportRoute(models.Model):
    ROUTE_TYPES = [('直送', '直送'), ('中转', '中转'), ('等车合发', '等车合发')]
    code = models.CharField('路线编码', max_length=40, unique=True)
    name = models.CharField('路线名称', max_length=100)
    origin = models.ForeignKey(SupplyNode, on_delete=models.PROTECT, related_name='routes_from', verbose_name='起点节点')
    destination = models.ForeignKey(SupplyNode, on_delete=models.PROTECT, related_name='routes_to', verbose_name='终点节点')
    route_type = models.CharField('路线类型', max_length=20, choices=ROUTE_TYPES, default='直送')
    enabled = models.BooleanField('启用', default=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['code']
        verbose_name = '运输路线'
        verbose_name_plural = '运输路线'

    def __str__(self):
        return f'{self.code} · {self.name}'


class RouteLeg(models.Model):
    route = models.ForeignKey(TransportRoute, on_delete=models.PROTECT, related_name='legs', verbose_name='路线')
    leg_no = models.PositiveIntegerField('分段号')
    origin = models.ForeignKey(SupplyNode, on_delete=models.PROTECT, related_name='legs_from', verbose_name='分段起点')
    destination = models.ForeignKey(SupplyNode, on_delete=models.PROTECT, related_name='legs_to', verbose_name='分段终点')
    transit_hours = models.DecimalField('运输时长(小时)', max_digits=8, decimal_places=2, default=Decimal('0'))
    handling_hours = models.DecimalField('中转处理时间(小时)', max_digits=8, decimal_places=2, default=Decimal('0'))
    temp_zones = models.CharField('温区', max_length=50, default='冷藏')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['route__code', 'leg_no']
        verbose_name = '路线分段'
        verbose_name_plural = '路线分段'
        constraints = [models.UniqueConstraint(fields=['route', 'leg_no'], name='uniq_route_leg')]


class Vehicle(models.Model):
    code = models.CharField('车辆编码', max_length=30, unique=True)
    name = models.CharField('车辆名称', max_length=80)
    vehicle_type = models.CharField('车辆类型', max_length=30, default='冷藏车')
    max_weight_kg = models.DecimalField('载重上限(kg)', max_digits=12, decimal_places=2)
    max_volume_m3 = models.DecimalField('容积上限(m3)', max_digits=12, decimal_places=3)
    temp_zones = models.CharField('支持温区', max_length=50, default='冷藏')
    enabled = models.BooleanField('启用', default=True)
    STATUS = [('可用', '可用'), ('停用', '停用'), ('维护', '维护')]
    status = models.CharField('车辆状态', max_length=10, choices=STATUS, default='可用')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['code']
        verbose_name = '车辆'
        verbose_name_plural = '车辆'

    def __str__(self):
        return f'{self.code} · {self.name}'


class TransportTrip(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='trips', verbose_name='数据版本')
    route = models.ForeignKey(TransportRoute, on_delete=models.PROTECT, related_name='trips', verbose_name='路线')
    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name='trips', verbose_name='车辆')
    trip_code = models.CharField('车次编码', max_length=40)
    depart_time = models.DateTimeField('发车时间')
    arrival_time = models.DateTimeField('到达时间')
    capacity_kg = models.DecimalField('载重上限(kg)', max_digits=12, decimal_places=2)
    capacity_m3 = models.DecimalField('容积上限(m3)', max_digits=12, decimal_places=3)
    occupied_kg = models.DecimalField('已占载重(kg)', max_digits=12, decimal_places=2, default=Decimal('0'))
    occupied_m3 = models.DecimalField('已占容积(m3)', max_digits=12, decimal_places=3, default=Decimal('0'))
    depart_window_start = models.DateTimeField('发车时窗起')
    depart_window_end = models.DateTimeField('发车时窗止')
    receive_window_start = models.DateTimeField('收货时窗起')
    receive_window_end = models.DateTimeField('收货时窗止')
    transit_hours = models.DecimalField('中转处理时长(小时)', max_digits=8, decimal_places=2, default=Decimal('0'))
    leg1_arrival_time = models.DateTimeField('第一段到达时间', null=True, blank=True)
    leg2_depart_time = models.DateTimeField('第二段发车时间', null=True, blank=True)
    transit_group = models.CharField('两段独立车次配对编码', max_length=40, blank=True, default='')
    leg_no = models.PositiveSmallIntegerField('独立车次分段号', default=1)
    enabled = models.BooleanField('启用', default=True)
    STATUS = [('正常', '正常'), ('停用', '停用'), ('取消', '取消')]
    status = models.CharField('车次状态', max_length=10, choices=STATUS, default='正常')
    data_cutoff = models.DateTimeField('数据截点', null=True, blank=True)
    temp_zones = models.CharField('温区', max_length=50, default='冷藏')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['depart_time', 'trip_code']
        verbose_name = '车次'
        verbose_name_plural = '车次'
        constraints = [models.UniqueConstraint(fields=['data_version', 'trip_code'], name='uniq_transport_trip')]

    @property
    def remaining_kg(self):
        return self.capacity_kg - self.occupied_kg

    @property
    def remaining_m3(self):
        return self.capacity_m3 - self.occupied_m3


class TempZoneCompatibility(models.Model):
    from_zone = models.CharField('发货温区', max_length=10)
    to_zone = models.CharField('收货温区', max_length=10)
    compatible = models.BooleanField('兼容', default=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='演示假设')

    class Meta:
        ordering = ['from_zone', 'to_zone']
        verbose_name = '温区兼容关系'
        verbose_name_plural = '温区兼容关系'
        constraints = [models.UniqueConstraint(fields=['from_zone', 'to_zone'], name='uniq_temp_zone_compat')]


class TransferSuggestion(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='transfer_suggestions', verbose_name='数据版本')
    run = models.ForeignKey('platform_core.TransferRun', null=True, blank=True, on_delete=models.PROTECT, related_name='suggestions', verbose_name='调拨运行')
    zone = models.ForeignKey(Zone, on_delete=models.PROTECT, related_name='transfer_suggestions', verbose_name='战区')
    target_node = models.ForeignKey(SupplyNode, null=True, blank=True, on_delete=models.PROTECT, related_name='transfer_suggestions_in', verbose_name='目标节点')
    source_node = models.ForeignKey(SupplyNode, null=True, blank=True, on_delete=models.PROTECT, related_name='transfer_suggestions_out', verbose_name='来源节点')
    route = models.ForeignKey(TransportRoute, null=True, blank=True, on_delete=models.PROTECT, related_name='suggestions', verbose_name='路线')
    trip = models.ForeignKey(TransportTrip, null=True, blank=True, on_delete=models.PROTECT, related_name='suggestions', verbose_name='车次')
    second_trip = models.ForeignKey(TransportTrip, null=True, blank=True, on_delete=models.PROTECT, related_name='second_suggestions', verbose_name='第二段独立车次')
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name='transfer_suggestions', verbose_name='SKU')
    batch_no = models.CharField('批次号', max_length=40, blank=True)
    target_date = models.DateField('目标日期', null=True, blank=True)
    due_time = models.DateTimeField('需求交期', null=True, blank=True)
    qty = models.DecimalField('建议数量', max_digits=14, decimal_places=2)
    weight_kg = models.DecimalField('载重(kg)', max_digits=12, decimal_places=2, default=Decimal('0'))
    volume_m3 = models.DecimalField('容积(m3)', max_digits=12, decimal_places=3, default=Decimal('0'))
    is_on_time = models.BooleanField('按期到达', default=True)
    supply_status = models.CharField('供给性质', max_length=20, default='已放行')
    source_priority = models.PositiveIntegerField('货源优先级', default=100)
    arrival_time = models.DateTimeField('预计到达时间', null=True, blank=True)
    status = models.CharField('状态', max_length=20, default='草稿')
    reason = models.CharField('异常原因', max_length=200, blank=True)
    rule_version = models.CharField('规则版本', max_length=30, default='PENDING-DEV03')


class TransferException(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='transfer_exceptions', verbose_name='数据版本')
    run = models.ForeignKey('platform_core.TransferRun', null=True, blank=True, on_delete=models.PROTECT, related_name='exceptions', verbose_name='调拨运行')
    object_type = models.CharField('影响对象类型', max_length=30, blank=True, default='')
    object_key = models.CharField('影响对象标识', max_length=120, blank=True, default='')
    business_qty = models.DecimalField('影响业务数量', max_digits=14, decimal_places=2, null=True, blank=True)
    adjustment_action = models.CharField('方案调整建议', max_length=200, blank=True, default='')
    suggestion = models.ForeignKey(TransferSuggestion, null=True, blank=True, on_delete=models.PROTECT, related_name='exceptions', verbose_name='调拨建议')
    trip = models.ForeignKey(TransportTrip, null=True, blank=True, on_delete=models.PROTECT, related_name='exceptions', verbose_name='车次')
    reason_code = models.CharField('异常编码', max_length=40)
    reason_text = models.CharField('异常说明', max_length=200)
    severity = models.CharField('严重度', max_length=20, default='提示')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['-pk']
        verbose_name = '调拨异常原因'
        verbose_name_plural = '调拨异常原因'


class ManualResultComparison(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='manual_comparisons', verbose_name='数据版本')
    scenario_code = models.CharField('场景编码', max_length=40)
    case_code = models.CharField('案例编号', max_length=40)
    metric_name = models.CharField('指标名称', max_length=80)
    manual_value = models.DecimalField('人工值', max_digits=14, decimal_places=2)
    system_value = models.DecimalField('系统值', max_digits=14, decimal_places=2)
    variance = models.DecimalField('差异', max_digits=14, decimal_places=2)
    exception_reason = models.CharField('异常原因', max_length=200, blank=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['case_code', 'metric_name']
        verbose_name = '人工结果与异常对照'
        verbose_name_plural = '人工结果与异常对照'
        constraints = [models.UniqueConstraint(fields=['data_version', 'case_code', 'metric_name'], name='uniq_manual_comparison')]


class SkuTransportProfile(models.Model):
    sku = models.OneToOneField(SKU, on_delete=models.PROTECT, related_name='transport_profile', verbose_name='SKU')
    gross_weight_kg = models.DecimalField('整箱毛重(kg)', max_digits=10, decimal_places=3)
    box_volume_m3 = models.DecimalField('整箱体积(m3)', max_digits=10, decimal_places=4)
    min_remaining_shelf_life_days = models.PositiveIntegerField('到仓剩余保质期要求(天)', default=0)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        verbose_name = 'SKU运输属性'
        verbose_name_plural = 'SKU运输属性'


class ScenarioVehicleOverride(models.Model):
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='vehicle_overrides', verbose_name='数据版本')
    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name='scenario_overrides', verbose_name='车辆')
    enabled = models.BooleanField('场景启用状态', default=True)
    max_weight_kg = models.DecimalField('场景载重上限(kg)', max_digits=12, decimal_places=2, null=True, blank=True)
    max_volume_m3 = models.DecimalField('场景容积上限(m3)', max_digits=12, decimal_places=3, null=True, blank=True)
    note = models.CharField('说明', max_length=200, blank=True, default='')

    class Meta:
        verbose_name = '场景车辆覆盖'
        verbose_name_plural = '场景车辆覆盖'
        constraints = [models.UniqueConstraint(fields=['data_version', 'vehicle'], name='uniq_scenario_vehicle_override')]


class TransferRun(models.Model):
    RUN_TYPES = [('调拨', '低温调拨建议')]
    STATUS = [('草稿', '草稿'), ('已确认', '已确认')]
    data_version = models.ForeignKey('platform_core.DataVersion', on_delete=models.PROTECT, related_name='transfer_runs', verbose_name='数据版本')
    scenario = models.ForeignKey('poc.Scenario', null=True, blank=True, on_delete=models.PROTECT, related_name='transfer_runs', verbose_name='绑定场景')
    run_type = models.CharField('运行类型', max_length=10, choices=RUN_TYPES, default='调拨')
    stage = models.CharField('保供阶段', max_length=20, default='常规')
    input_revision = models.PositiveIntegerField('输入修订', default=1)
    selected_demand_version = models.ForeignKey('platform_core.DemandVersion', null=True, blank=True, on_delete=models.PROTECT, related_name='transfer_runs', verbose_name='选定需求版本')
    rule_version = models.CharField('规则版本', max_length=30, default='DEV03-1.0')
    input_hash = models.CharField('输入快照哈希', max_length=64)
    snapshot = models.JSONField('输入快照', default=dict)
    master_snapshot = models.JSONField('主数据快照', default=dict)
    result = models.JSONField('计算结果', default=dict)
    assumptions = models.JSONField('规则假设标识', default=list)
    warnings = models.JSONField('提示与异常', default=list)
    status = models.CharField('状态', max_length=10, choices=STATUS, default='草稿')
    parent_run = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='adjusted_runs', verbose_name='父运行')
    activated_at = models.DateTimeField('最近重新选用时间', null=True, blank=True)
    created_at = models.DateTimeField('生成时间', auto_now_add=True)
    confirmed_at = models.DateTimeField('确认时间', null=True, blank=True)

    class Meta:
        ordering = ['-pk']
        verbose_name = '低温调拨运行'
        verbose_name_plural = '低温调拨运行'
        constraints = [models.UniqueConstraint(fields=['data_version', 'stage', 'rule_version', 'input_hash'], name='uniq_transfer_run_input')]


class TransferAdjustment(models.Model):
    ACTIONS = [('调整数量', '调整数量'), ('调整批次', '调整批次'), ('调整车次', '调整车次'), ('调整路线', '调整路线'), ('取消建议', '取消建议')]
    run = models.ForeignKey(TransferRun, on_delete=models.PROTECT, related_name='adjustments', verbose_name='调拨运行')
    suggestion = models.ForeignKey(TransferSuggestion, null=True, blank=True, on_delete=models.PROTECT, related_name='adjustments', verbose_name='调拨建议')
    action = models.CharField('调整类型', max_length=12, choices=ACTIONS)
    before_data = models.JSONField('调整前快照', default=dict)
    after_data = models.JSONField('调整后快照', default=dict)
    reason = models.CharField('调整原因', max_length=300)
    created_at = models.DateTimeField('调整时间', auto_now_add=True)
    created_by = models.CharField('操作人', max_length=60, default='计划员（本地演示）')

    class Meta:
        ordering = ['-pk']
        verbose_name = '调拨方案调整记录'
        verbose_name_plural = '调拨方案调整记录'
