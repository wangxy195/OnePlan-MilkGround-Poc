from django.db import models


class ImportJob(models.Model):
    """导入作业/暂存区记录。预览阶段的解析结果只写入此暂存表，不写正式业务表。"""
    STATUS = [('preview', '预校验通过·待确认'), ('invalid', '校验未通过'), ('imported', '已导入'), ('failed', '导入失败·已回滚')]
    file_name = models.CharField('文件名', max_length=200)
    file_hash = models.CharField('文件指纹(SHA256)', max_length=64, db_index=True)
    sheet_names = models.JSONField('工作表', default=list)
    status = models.CharField('状态', max_length=12, choices=STATUS, default='preview')
    data_version = models.ForeignKey('platform_core.DataVersion', null=True, blank=True, on_delete=models.PROTECT, related_name='import_jobs', verbose_name='目标数据版本')
    payload = models.JSONField('解析暂存数据', default=dict)
    preview = models.JSONField('预览数据', default=dict)
    errors = models.JSONField('错误明细', default=list)
    warnings = models.JSONField('提示信息', default=list)
    row_count = models.IntegerField('数据行数', default=0)
    error_count = models.IntegerField('错误数', default=0)
    applied_summary = models.JSONField('写入汇总', default=dict)
    created_at = models.DateTimeField('上传时间', auto_now_add=True)
    confirmed_at = models.DateTimeField('确认导入时间', null=True, blank=True)

    class Meta:
        ordering = ['-pk']
        verbose_name = '导入记录'
        verbose_name_plural = '导入记录'

    def __str__(self):
        return f'#{self.pk} {self.file_name} [{self.get_status_display()}]'
