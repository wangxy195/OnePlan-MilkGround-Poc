from django.db import models

class Scenario(models.Model):
    chain=models.CharField(max_length=1,choices=[('A','计划'),('B','低温调拨')])
    title=models.CharField(max_length=100)
    baseline=models.BooleanField(default=False)
    source=models.ForeignKey('self',null=True,blank=True,on_delete=models.PROTECT)
    revision=models.PositiveIntegerField(default=1)
    inputs=models.JSONField()

class Run(models.Model):
    scenario=models.ForeignKey(Scenario,on_delete=models.PROTECT,related_name='runs')
    revision=models.PositiveIntegerField()
    rule_version=models.CharField(max_length=30)
    snapshot=models.JSONField()
    result=models.JSONField()
    created=models.DateTimeField(auto_now_add=True)
    confirmed=models.DateTimeField(null=True,blank=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['scenario','revision','rule_version'],name='unique_run_revision')]
