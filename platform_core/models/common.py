from django.db import models

DATA_NATURE = [
    ('合成数据', '合成数据'),
    ('演示假设', '演示假设'),
    ('待确认', '待确认'),
    ('已确认', '已确认'),
]
CONFIRMATION = [
    ('已确认', '已确认'),
    ('演示假设', '演示假设'),
    ('待确认', '待确认'),
]


class DataVersion(models.Model):
    """场景/数据版本容器。每个演练场景拥有独立版本，参考版本不参与场景计算。"""
    code = models.CharField('版本编码', max_length=40, unique=True)
    name = models.CharField('版本名称', max_length=100)
    scenario = models.OneToOneField('poc.Scenario', null=True, blank=True, on_delete=models.PROTECT,
                                    related_name='data_version', verbose_name='归属场景')
    is_reference = models.BooleanField('历史参考版本', default=False)
    source = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='clones')
    revision = models.PositiveIntegerField('输入修订', default=1)
    demo_rules_enabled = models.BooleanField('启用演示假设规则', default=False,
                                             help_text='仅演示场景显式启用后，演示假设规则可参与计算；已确认规则不受此限制。')
    cycle_start = models.DateField('计划周期开始', null=True, blank=True)
    cycle_end = models.DateField('计划周期结束', null=True, blank=True)
    decision_cutoff = models.DateTimeField('决策截点', null=True, blank=True)
    simulation_code = models.CharField('模拟案例编码', max_length=40, blank=True, default='')
    simulation_version = models.CharField('模拟版本', max_length=10, blank=True, default='')
    notes = models.CharField('说明', max_length=300, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '数据版本'
        verbose_name_plural = '数据版本'
        ordering = ['pk']

    def __str__(self):
        return f'{self.code} · {self.name}'


class SharedBaseline(models.Model):
    """Last accepted per-key fingerprints, private to this local database."""
    version = models.CharField(max_length=64)
    checksum = models.CharField(max_length=64)
    hashes = models.JSONField()
