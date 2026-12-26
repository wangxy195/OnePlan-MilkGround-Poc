from django.db import models
from django.db.models import Count
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET

from ..navigation import PENDING
from ..models import (DataVersion, Uom, ProductFamily, SKU, SemiFinished, Factory, ProductionLine,
                      Warehouse, Zone, SupplyNode, SupplyRelation, BusinessRule, DemandVersion,
                      DemandLine, FinishedInventorySupply, CaseScope, WarehouseBatchInventory,
                      ImportJob, PlanRun, TransferRun)
from .master import _active
from ..business_context import is_rich
from ..services.plan_engine import latest_run, is_stale
from ..services.transfer_engine import latest_transfer_run, is_transfer_stale


def _demo_run(dv):
    if dv.scenario.chain == 'B':
        run = latest_transfer_run(dv)
        return run if run and not is_transfer_stale(run) else None
    from ..services.plan_engine import current_chain
    run = current_chain(dv)[2]
    return run if run and not run.stale else None


def _current_runs():
    from poc.models import Scenario, Run
    from poc.engine import RULE_VERSION
    items = []
    for s in Scenario.objects.order_by('chain', '-baseline', 'pk'):
        run = s.runs.filter(revision=s.revision, rule_version=RULE_VERSION).first()
        items.append({'scenario': s, 'run': run})
    return items


@require_GET
def dashboard(request):
    _active(request, 'overview')
    scenarios = _current_runs()
    risks = []
    for item in scenarios:
        run = item['run']
        if not run:
            continue
        for name, value in run.result.get('metrics', {}).items():
            if '缺口' in name and isinstance(value, (int, float)) and value > 0:
                risks.append({'chain': item['scenario'].chain, 'title': item['scenario'].title,
                              'scenario_id': item['scenario'].pk, 'run_id': run.pk, 'metric': name, 'value': value})
    stats = [
        ('SKU', SKU.objects.count(), 'skus'),
        ('工厂', Factory.objects.count(), 'factories'),
        ('产线', ProductionLine.objects.count(), 'lines'),
        ('仓库', Warehouse.objects.count(), 'warehouses'),
        ('战区', Zone.objects.count(), 'zones'),
        ('业务规则', BusinessRule.objects.count(), 'business-rules'),
    ]
    data_stats = [
        ('需求版本', DemandVersion.objects.count(), 'demand-versions'),
        ('需求明细', DemandLine.objects.count(), 'demand-lines'),
        ('批次库存', WarehouseBatchInventory.objects.count(), 'batch-inventories'),
        ('案例范围', CaseScope.objects.count(), 'case-scopes'),
        ('导入记录', ImportJob.objects.count(), None),
    ]
    return render(request, 'portal/dashboard.html', {
        'scenario_items': scenarios, 'risks': risks, 'stats': stats, 'data_stats': data_stats,
        'nav_code': 'overview',
        'updated': ImportJob.objects.filter(status='imported').order_by('-confirmed_at').first(),
    })


@require_GET
def pending(request, code):
    info = PENDING.get(code)
    if not info:
        from django.http import Http404
        raise Http404('未知功能')
    request._nav_active = ''
    for group_id, item_id in _pending_nav_lookup(code):
        request._nav_active = item_id
    title, desc = info
    return render(request, 'portal/pending.html', {'title': title, 'desc': desc, 'nav_code': request._nav_active})


def _pending_nav_lookup(code):
    from ..navigation import all_items
    for group, item in all_items():
        if item['url'][0] == 'platform:pending' and item['url'][1] == code:
            yield group['id'], item['id']


@require_GET
def scenarios(request):
    _active(request, 'scenario-manage')
    items = _current_runs()
    for item in items:
        item['version'] = DataVersion.objects.filter(scenario=item['scenario']).first()
        item['run_count'] = item['scenario'].runs.count()
        dv = item['version']
        if is_rich(dv):
            item['rich'] = True
            item['run'] = _demo_run(dv)
            model = TransferRun if dv.scenario.chain == 'B' else PlanRun
            item['run_count'] = model.objects.filter(data_version=dv).count()
    versions = DataVersion.objects.select_related('scenario').order_by('pk')
    return render(request, 'portal/scenarios.html', {
        'items': items, 'versions': versions, 'nav_code': 'scenario-manage',
        'current_scenario_id': request.GET.get('scenario'),
    })


@require_GET
def exceptions(request):
    _active(request, 'scenario-exception')
    items = [i for i in _current_runs() if not i['scenario'].baseline]
    return render(request, 'portal/exceptions.html', {'items': items, 'nav_code': 'scenario-exception'})


@require_GET
def runs(request):
    _active(request, 'scenario-history')
    from poc.models import Run
    from poc.engine import RULE_VERSION
    all_runs = list(Run.objects.select_related('scenario').order_by('-pk')[:100])
    for r in all_runs:
        r.is_stale = (r.revision != r.scenario.revision or r.rule_version != RULE_VERSION)
    return render(request, 'portal/runs.html', {'runs': all_runs, 'nav_code': 'scenario-history'})


@require_GET
def compare(request):
    _active(request, 'scenario-compare')
    from poc.models import Run
    from poc.engine import RULE_VERSION
    runs_list = list(Run.objects.select_related('scenario').order_by('-pk')[:100])
    for r in runs_list:
        r.is_stale = (r.revision != r.scenario.revision or r.rule_version != RULE_VERSION)
    a_id = request.GET.get('a')
    b_id = request.GET.get('b')
    a = b = None
    comp = []
    row_comp = []
    error = None
    if a_id and b_id:
        try:
            a = Run.objects.select_related('scenario').get(pk=int(a_id))
            b = Run.objects.select_related('scenario').get(pk=int(b_id))
        except (ValueError, Run.DoesNotExist):
            error = '所选计算编号不存在。'
        if a and b:
            if a.scenario.chain != b.scenario.chain:
                error = '仅支持同一链路（A 计划 或 B 低温调拨）的方案对比。'
            else:
                bm = b.result.get('metrics', {})
                for k, v in a.result.get('metrics', {}).items():
                    if k in bm:
                        diff = v - bm[k]
                        comp.append({'metric': k, 'a': v, 'b': bm[k], 'diff': diff,
                                     'better': ('缺口' in k and diff < 0) or ('缺口' not in k and diff > 0)})
                a_rows = a.result.get('rows', [])
                b_rows = b.result.get('rows', [])
                for ra, rb in zip(a_rows, b_rows):
                    row_comp.append({'item': ra[0], 'resource': ra[1], 'a_qty': ra[2], 'b_qty': rb[2],
                                     'a_time': ra[3], 'b_time': rb[3], 'a_note': ra[4], 'b_note': rb[4]})
    return render(request, 'portal/compare.html', {
        'runs_list': runs_list, 'a': a, 'b': b, 'comp': comp, 'row_comp': row_comp,
        'error': error, 'a_id': a_id or '', 'b_id': b_id or '', 'nav_code': 'scenario-compare',
    })


@require_GET
def risks(request):
    _active(request, 'risks')
    items = _current_runs()
    rows = []
    for item in items:
        run = item['run']
        if not run:
            continue
        for name, value in run.result.get('metrics', {}).items():
            if '缺口' in name or '覆盖' in name:
                rows.append({'scenario': item['scenario'], 'run': run, 'metric': name, 'value': value,
                             'is_gap': '缺口' in name and value > 0})
    for dv in DataVersion.objects.filter(is_reference=False, scenario__isnull=False).select_related('scenario', 'source'):
        if not is_rich(dv):
            continue
        run = _demo_run(dv)
        if run:
            rec = run.result['reconciliation']
            if dv.scenario.chain == 'A':
                rec = rec['demand_scope']
            for key, metric in [('final_unmet', '最终缺口'), ('delayed_satisfied', '延期可满足')]:
                value = rec[key]
                rows.append(dict(scenario=dv.scenario, version=dv, run=run, metric=metric,
                                 value=value, is_gap=float(value) > 0))
    return render(request, 'portal/risks.html', {'rows': rows, 'nav_code': 'risks'})
