from decimal import Decimal
from django.db import models
from .common import DATA_NATURE


class Uom(models.Model):
    DIMENSIONS = [('数量', '数量'), ('重量', '重量'), ('体积', '体积'), ('时间', '时间')]
    code = models.CharField('单位编码', max_length=20, unique=True)
    name = models.CharField('单位名称', max_length=50)
    dimension = models.CharField('量纲', max_length=10, choices=DIMENSIONS, default='数量')
    is_base = models.BooleanField('基本单位', default=False)
    base_uom = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='conversions', verbose_name='基准单位')
    factor = models.DecimalField('换算系数', max_digits=16, decimal_places=6, default=Decimal('1'))
    note = models.CharField('说明', max_length=200, blank=True)

    class Meta:
        ordering = ['code']
        verbose_name = '计量单位'
        verbose_name_plural = '计量单位'

    def __str__(self):
        return f'{self.code} · {self.name}'

    @property
    def conversion_hint(self):
        return f'1 {self.code} = {self.factor} {self.base_uom.code}' if self.base_uom_id else '基本单位'


class ProductFamily(models.Model):
    code = models.CharField('产品族编码', max_length=30, unique=True)
    name = models.CharField('产品族名称', max_length=100)
    description = models.CharField('说明', max_length=300, blank=True)

    class Meta:
        ordering = ['code']
        verbose_name = '产品族'
        verbose_name_plural = '产品族'

    def __str__(self):
        return f'{self.code} · {self.name}'


class SKU(models.Model):
    TEMP_ZONES = [('常温', '常温'), ('冷藏', '冷藏'), ('冷冻', '冷冻')]
    code = models.CharField('SKU编码', max_length=40, unique=True)
    name = models.CharField('SKU名称', max_length=100)
    product_family = models.ForeignKey(ProductFamily, on_delete=models.PROTECT, related_name='skus', verbose_name='产品族')
    spec = models.CharField('规格', max_length=100, blank=True)
    net_weight_g = models.DecimalField('整箱净重(g)', max_digits=12, decimal_places=2, null=True, blank=True)
    base_uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='skus', verbose_name='基本计量单位')
    shelf_life_days = models.PositiveIntegerField('保质期(天)', null=True, blank=True)
    temp_zone = models.CharField('温区', max_length=10, choices=TEMP_ZONES, default='冷藏')
    active = models.BooleanField('启用', default=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')
    source = models.CharField('数据来源', max_length=100, default='DEV-01 合成样例')

    class Meta:
        ordering = ['code']
        verbose_name = 'SKU及规格'
        verbose_name_plural = 'SKU及规格'

    def __str__(self):
        return f'{self.code} · {self.name}'


class SemiFinished(models.Model):
    code = models.CharField('半成品编码', max_length=40, unique=True)
    name = models.CharField('半成品名称', max_length=100)
    spec = models.CharField('规格', max_length=100, blank=True)
    uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='semi_finished', verbose_name='计量单位')
    shelf_life_days = models.PositiveIntegerField('保质期(天)', null=True, blank=True)
    min_batch_qty = models.DecimalField('半成品最小起做量', max_digits=14, decimal_places=2, null=True, blank=True)
    max_batch_qty = models.DecimalField('半成品最大组批量', max_digits=14, decimal_places=2, null=True, blank=True)
    continuous_hours = models.DecimalField('连续生产小时', max_digits=6, decimal_places=2, default=Decimal('0'))
    yield_rate = models.DecimalField('收率', max_digits=6, decimal_places=4, default=Decimal('1'))
    production_rate = models.DecimalField('半成品产出速率(单位/小时)', max_digits=12, decimal_places=2, null=True, blank=True)
    production_line = models.ForeignKey('ProductionLine', null=True, blank=True, on_delete=models.PROTECT,
                                        related_name='semi_finished', verbose_name='半成品生产产线')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')
    source = models.CharField('数据来源', max_length=100, default='DEV-01 合成样例')

    class Meta:
        ordering = ['code']
        verbose_name = '半成品'
        verbose_name_plural = '半成品'

    def __str__(self):
        return f'{self.code} · {self.name}'


class Factory(models.Model):
    code = models.CharField('工厂编码', max_length=30, unique=True)
    name = models.CharField('工厂名称', max_length=100)
    region = models.CharField('区域', max_length=50, blank=True)
    active = models.BooleanField('启用', default=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['code']
        verbose_name = '工厂'
        verbose_name_plural = '工厂'

    def __str__(self):
        return f'{self.code} · {self.name}'


class ProductionLine(models.Model):
    LINE_TYPES = [('灌装', '灌装'), ('包装', '包装'), ('分装', '分装'), ('其他', '其他')]
    code = models.CharField('产线编码', max_length=30, unique=True)
    factory = models.ForeignKey(Factory, on_delete=models.PROTECT, related_name='lines', verbose_name='所属工厂')
    name = models.CharField('产线名称', max_length=100)
    line_type = models.CharField('产线类型', max_length=10, choices=LINE_TYPES, default='灌装')
    rated_boxes_per_hour = models.DecimalField('额定产能(箱/小时)', max_digits=12, decimal_places=2, default=Decimal('0'))
    shift_hours = models.DecimalField('标准班次小时', max_digits=6, decimal_places=2, default=Decimal('8'))
    temp_zone = models.CharField('温区', max_length=10, default='冷藏')
    active = models.BooleanField('启用', default=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['code']
        verbose_name = '产线'
        verbose_name_plural = '产线'

    def __str__(self):
        return f'{self.code} · {self.name}'


class Warehouse(models.Model):
    NODE_TYPES = [('工厂仓', '工厂仓'), ('中心仓', '中心仓'), ('区域仓', '区域仓'), ('战区仓', '战区仓')]
    code = models.CharField('仓库编码', max_length=30, unique=True)
    name = models.CharField('仓库名称', max_length=100)
    factory = models.ForeignKey(Factory, null=True, blank=True, on_delete=models.PROTECT, related_name='warehouses', verbose_name='所属工厂')
    node_type = models.CharField('仓库类型', max_length=10, choices=NODE_TYPES, default='区域仓')
    temp_zones = models.CharField('支持温区', max_length=50, default='冷藏')
    active = models.BooleanField('启用', default=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['code']
        verbose_name = '仓库'
        verbose_name_plural = '仓库'

    def __str__(self):
        return f'{self.code} · {self.name}'


class Zone(models.Model):
    code = models.CharField('战区编码', max_length=30, unique=True)
    name = models.CharField('战区名称', max_length=100)
    region = models.CharField('区域', max_length=50, blank=True)
    active = models.BooleanField('启用', default=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['code']
        verbose_name = '战区'
        verbose_name_plural = '战区'

    def __str__(self):
        return f'{self.code} · {self.name}'


class SupplyNode(models.Model):
    NODE_TYPES = [('工厂', '工厂'), ('仓库', '仓库'), ('中心仓', '中心仓'), ('战区', '战区')]
    code = models.CharField('节点编码', max_length=30, unique=True)
    name = models.CharField('节点名称', max_length=100)
    node_type = models.CharField('节点类型', max_length=10, choices=NODE_TYPES, default='仓库')
    factory = models.ForeignKey(Factory, null=True, blank=True, on_delete=models.PROTECT, related_name='nodes', verbose_name='对应工厂')
    warehouse = models.ForeignKey(Warehouse, null=True, blank=True, on_delete=models.PROTECT, related_name='nodes', verbose_name='对应仓库')
    zone = models.ForeignKey(Zone, null=True, blank=True, on_delete=models.PROTECT, related_name='nodes', verbose_name='对应战区')
    active = models.BooleanField('启用', default=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['code']
        verbose_name = '节点'
        verbose_name_plural = '节点'

    def __str__(self):
        return f'{self.code} · {self.name}'


class SupplyRelation(models.Model):
    SUPPLY_TYPES = [('直发', '直发'), ('调拨', '调拨'), ('中转', '中转')]
    source = models.ForeignKey(SupplyNode, on_delete=models.PROTECT, related_name='outgoing', verbose_name='供给节点')
    target = models.ForeignKey(SupplyNode, on_delete=models.PROTECT, related_name='incoming', verbose_name='需求节点')
    supply_type = models.CharField('供给类型', max_length=10, choices=SUPPLY_TYPES, default='调拨')
    priority = models.PositiveIntegerField('优先级', default=100)
    lead_time_hours = models.DecimalField('提前期(小时)', max_digits=8, decimal_places=2, default=Decimal('0'))
    enabled = models.BooleanField('启用', default=True)
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['priority', 'pk']
        verbose_name = '节点供给关系'
        verbose_name_plural = '节点供给关系'
        constraints = [models.UniqueConstraint(fields=['source', 'target', 'supply_type'], name='uniq_supply_relation')]

    def __str__(self):
        return f'{self.source.code} → {self.target.code} ({self.supply_type})'


class SkuSemiRelation(models.Model):
    sku = models.ForeignKey(SKU, on_delete=models.PROTECT, related_name='semi_relations', verbose_name='成品SKU')
    semi_finished = models.ForeignKey(SemiFinished, on_delete=models.PROTECT, related_name='sku_relations', verbose_name='半成品')
    qty_per_unit = models.DecimalField('单件用量', max_digits=14, decimal_places=4)
    uom = models.ForeignKey(Uom, on_delete=models.PROTECT, related_name='semi_relations', verbose_name='用量单位')
    split_ratio = models.DecimalField('分装比例', max_digits=7, decimal_places=4, null=True, blank=True)
    ratio_adjustable = models.BooleanField('比例可调整', default=False)
    min_ratio = models.DecimalField('最小分装比例', max_digits=7, decimal_places=4, null=True, blank=True)
    max_ratio = models.DecimalField('最大分装比例', max_digits=7, decimal_places=4, null=True, blank=True)
    batch_planning_enabled = models.BooleanField('启用组批与分装约束', default=False,
                                                 help_text='仅显式启用且半成品组批参数完整时进入计算，避免旧数据被隐式约束。')
    data_nature = models.CharField('数据性质', max_length=20, choices=DATA_NATURE, default='合成数据')

    class Meta:
        ordering = ['sku__code', 'semi_finished__code']
        verbose_name = '规格分装关系'
        verbose_name_plural = '规格分装关系'
        constraints = [models.UniqueConstraint(fields=['sku', 'semi_finished'], name='uniq_sku_semi')]

    def __str__(self):
        return f'{self.sku.code} ← {self.semi_finished.code} × {self.qty_per_unit}'
