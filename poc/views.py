from io import BytesIO
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404,render,redirect
from django.utils import timezone
from django.views.decorators.http import require_GET,require_POST,require_http_methods
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from .models import Scenario,Run
from .forms import FORMS
from .engine import RULE_VERSION,calculate

def create_run(s):
    return Run.objects.get_or_create(scenario=s,revision=s.revision,rule_version=RULE_VERSION,defaults={'snapshot':s.inputs,'result':calculate(s.chain,s.inputs)})[0]
def current(s): return s.runs.filter(revision=s.revision,rule_version=RULE_VERSION).first()
def stale(x): return x.revision!=x.scenario.revision or x.rule_version!=RULE_VERSION

@require_GET
def home(request):
    return render(request,'home.html',{'items':Scenario.objects.order_by('chain','-baseline','pk')})

@require_http_methods(['GET','POST'])
def page(request,pk):
    s=get_object_or_404(Scenario,pk=pk); request._current_scenario_id=s.pk; form=FORMS[s.chain](initial={**s.inputs,'revision':s.revision})
    if request.method=='POST':
        if s.baseline: return HttpResponse('只读基准，请先复制。',status=403)
        form=FORMS[s.chain](request.POST)
        if form.is_valid():
            values=dict(form.cleaned_data); rev=values.pop('revision')
            if rev!=s.revision or (values!=s.inputs and not Scenario.objects.filter(pk=pk,revision=rev,baseline=False).update(inputs=values,revision=rev+1)):
                return HttpResponse('修订已变更，请刷新。',status=409)
            return redirect('page',pk=pk)
    chosen=request.GET.get('run'); x=current(s)
    if chosen:
        if not chosen.isascii() or not chosen.isdigit() or len(chosen)>18: return HttpResponse('无效计算编号',status=400)
        x=get_object_or_404(Run,scenario=s,pk=int(chosen))
    b=Scenario.objects.filter(chain=s.chain,baseline=True).first(); br=current(b) if b else None
    comp=[] if not x or not br else [(k,br.result['metrics'][k],v,v-br.result['metrics'][k]) for k,v in x.result['metrics'].items() if k in br.result['metrics']]
    return render(request,'page.html',{'s':s,'f':form,'x':x,'old':bool(x and stale(x)),'history':s.runs.order_by('-pk')[:20],'comp':comp,'br':br})

@require_POST
@transaction.atomic
def action(request,pk,op):
    s=get_object_or_404(Scenario,pk=pk)
    if op=='copy':
        new=Scenario.objects.create(chain=s.chain,title='演练副本',source=s,inputs=s.inputs)
        # DEV-01: 复制场景时克隆独立结构化数据版本，保证场景间数据隔离
        from platform_core.services.versioning import clone_scenario_data
        clone_scenario_data(s,new)
        return redirect('page',pk=new.pk)
    if op=='run':
        if request.POST.get('revision')!=str(s.revision): return HttpResponse('请刷新后再重算。',status=409)
        create_run(s)
    elif op=='confirm':
        x=current(s)
        if not x or request.POST.get('run')!=str(x.pk): return HttpResponse('结果已过期，请重算。',status=409)
        Run.objects.filter(pk=x.pk,confirmed__isnull=True).update(confirmed=timezone.now())
    else: return HttpResponse('未知操作',status=400)
    return redirect('page',pk=pk)

@require_GET
def export(request,pk):
    x=get_object_or_404(Run.objects.select_related('scenario'),pk=pk)
    if stale(x): return HttpResponse('历史结果不能作为当前方案导出。',status=409)
    wb=Workbook(); ws=wb.active; ws.title='结果摘要'; ws.append(['字段','值'])
    for row in [('计算编号',x.pk),('场景编号',x.scenario_id),('输入修订',x.revision),('规则版本',x.rule_version),('数量单位','箱'),('数据性质','演示假设，非客户确认'),('确认状态','已确认' if x.confirmed else '演示草稿'),*x.result['metrics'].items()]: ws.append(row)
    d=wb.create_sheet('计算明细'); d.append(['对象','资源或路径','数量（箱）','关键时间','原因'])
    for row in x.result['rows']: d.append(row)
    i=wb.create_sheet('输入快照'); i.append(['字段','冻结输入'])
    for row in x.snapshot.items(): i.append(row)
    for tab,widths in [(ws,[27,32]),(d,[18,30,15,24,52]),(i,[25,32])]:
        tab.freeze_panes='A2'; tab.auto_filter.ref=tab.dimensions
        for c in tab[1]: c.font=Font(bold=True,color='FFFFFF'); c.fill=PatternFill('solid',fgColor='163650')
        for j,wd in enumerate(widths,1): tab.column_dimensions[chr(64+j)].width=wd
    stream=BytesIO(); wb.save(stream)
    o=HttpResponse(stream.getvalue(),content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'); o['Content-Disposition']=f'attachment; filename="poc_run_{pk}.xlsx"'; o['Cache-Control']='no-store'
    return o
