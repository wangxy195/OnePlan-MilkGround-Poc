from django import forms
from datetime import date
from django.utils import timezone

A={'demand':120,'demand_other':20,'stock':30,'line_hours':8,'packs':30,'pack_date':'2026-12-09T08:00'}
B={'target':140,'local_qty':20,'transit_qty':10,'direct_qty':10,'transit_in_stock':False,'main_qty':70,'backup_qty':30,'main_release':'2026-12-07T09:00','deadline':'2026-12-10T16:00','disabled_route':''}
OVERRIDES={'A':{'demand_other':25,'pack_date':'2026-12-11T08:00'},'B':{'main_release':'2026-12-10T12:00'}}

def q(label,limit=100000): return forms.IntegerField(label=label,min_value=0,max_value=limit)
def dt(label): return forms.DateTimeField(label=label, input_formats=['%Y-%m-%dT%H:%M'], widget=forms.DateTimeInput(format='%Y-%m-%dT%H:%M',attrs={'type':'datetime-local','step':'60'},))
class InputForm(forms.Form):
    revision=forms.IntegerField(widget=forms.HiddenInput)
    def clean(self):
        d=super().clean()
        for key,val in list(d.items()):
            if hasattr(val,'isoformat'):
                if not date(2026,12,7)<=val.date()<=date(2026,12,13): self.add_error(key,'请使用演示窗口 2026-12-07 至 2026-12-13。')
                else: d[key]=timezone.make_naive(val).isoformat(timespec='minutes')
        return d
class PlanningForm(InputForm):
    demand=q('125g 需求（箱）')
    demand_other=q('450g 需求（箱）')
    stock=q('125g 可用现货（箱）')
    line_hours=q('增量班次有效小时',8)
    packs=q('增量包材（套）')
    pack_date=dt('包材可用时间')
class TransferForm(InputForm):
    target=q('战区A目标（箱）')
    local_qty=q('战区A现货（箱）')
    transit_qty=q('在途已发（箱）')
    direct_qty=q('直发已发（箱）')
    transit_in_stock=forms.BooleanField(label='在途已包含在现货中',required=False)
    main_qty=q('主货源净可分（箱）')
    backup_qty=q('备选货源净可分（箱）')
    main_release=dt('主批次预计放行')
    deadline=dt('战区A到仓截止')
    disabled_route=forms.ChoiceField(label='停用路线',required=False,choices=[('','不停止'),('P-M','P-M 主来源直送'),('P-B','P-B 小车直发'),('P-W','P-W 等车合发'),('P-C','P-C 中转')])
    def clean(self):
        d=super().clean()
        if self.is_valid_guard(d): self.add_error('local_qty','选择已计入现货后，现货不能小于该笔在途数量。')
        return d
    def is_valid_guard(self,d):
        return d.get('transit_in_stock') and d.get('local_qty',0)<d.get('transit_qty',0)
FORMS={'A':PlanningForm,'B':TransferForm}
