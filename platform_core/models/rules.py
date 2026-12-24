from django.db import models
from .common import CONFIRMATION


class BusinessRule(models.Model):
    DOMAINS = [('公共', '公共'), ('S&OP', 'S&OP'), ('MPS', 'MPS'), ('工厂日计划', '工厂日计划'), ('低温调拨', '低温调拨')]
    CONSTRAINTS = [('硬约束', '硬约束'), ('软约束', '软约束')]
    code = models.CharField('规则编号', max_length=40)
    name = models.CharField('规则名称', max_length=100)
    domain = models.CharField('业务域', max_length=20, choices=DOMAINS, default='公共')
    scope = models.CharField('适用范围', max_length=150, blank=True)
    param_value = models.CharField('参数值', max_length=100)
    unit = models.CharField('单位', max_length=30, blank=True)
    priority = models.PositiveIntegerField('优先级', default=100)
    constraint_type = models.CharField('约束类型', max_length=10, choices=CONSTRAINTS, default='硬约束')
    enabled = models.BooleanField('启用', default=True)
    rule_version = models.CharField('规则版本', max_length=30, default='DEMO-0.1')
    source = models.CharField('数据来源', max_length=100, default='演示规则')
    confirmation_status = models.CharField('业务确认状态', max_length=10, choices=CONFIRMATION, default='演示假设')
    description = models.CharField('规则说明', max_length=300, blank=True)

    class Meta:
        ordering = ['domain', 'priority', 'code']
        verbose_name = '业务规则'
        verbose_name_plural = '业务规则'
        constraints = [models.UniqueConstraint(fields=['code', 'rule_version'], name='uniq_rule_code_version')]

    def __str__(self):
        return f'{self.code} · {self.name}'
