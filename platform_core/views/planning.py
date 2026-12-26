"""DEV-02 计划业务页面：S&OP、MPS、产能负荷、物料齐套、工厂日计划与计划调整。"""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from ..models import (
    DataVersion, DemandVersion, DemandLine, PlanRun, PlanResult, SemiBatchPlan, SkuSemiRelation,
    ProductionCalendar, MaterialInventory, ReleaseParameter, ScenarioRatioOverride, SKU, SupplyNode,
    ProductionLine,
)
from ..services.plan_engine import (
    PlanInputError, PlanStateError, run_plan, stale_for_display as is_stale, latest_run, confirm_run,
    apply_adjustment, diff_demand_versions, compute_capacity_load, load_rule_set,
    copy_demand_version,
)
from ..services.plan_inputs import load_scenario_inputs, RULE_VERSION
from ..services.plan_export import build_plan_run_xlsx
from ..services.versioning import clone_scenario_data
from ..business_context import resolve_version, chain_of_version, set_selected_version, current_group_versions, decision_compare_url
from poc.models import Scenario


def _active(request, code):
    request._nav_active = code


def _selectable_versions():
    return DataVersion.objects.filter(is_reference=False).select_related('scenario').order_by('pk')


def _selected_version(request):
    return resolve_version(request, 'A')


def _run_history(dv, run_type, limit=10):
    runs = list(PlanRun.objects.filter(data_version=dv, run_type=run_type).order_by('-pk')[:limit])
    for run in runs:
        run.is_stale = is_stale(run)
    return runs


def _base_ctx(request, dv, nav_code, title):
    if dv is not None:
        set_selected_version(request, dv)
    return {
        'nav_code': nav_code, 'title': title, 'dv': dv,
        'versions': _selectable_versions(),
        'rule_version': RULE_VERSION,
        'version_query': f'?version={dv.pk}' if dv else '',
        'demand_versions': list(DemandVersion.objects.filter(data_version=dv).order_by('pk')) if dv else [],
    }


# ---------------------------------------------------------------------------
# S&OP
# ---------------------------------------------------------------------------
@require_GET
def sop_diff(request):
    _active(request, 'sop-diff')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'sop-diff', '需求差异')
    versions = list(DemandVersion.objects.filter(data_version=dv).order_by('pk')) if dv else []
    a_id = request.GET.get('a') or ''
    b_id = request.GET.get('b') or ''
    a = b = None
    error = None
    if versions:
        if a_id:
            a = next((v for v in versions if str(v.pk) == str(a_id)), None)
        if b_id:
            b = next((v for v in versions if str(v.pk) == str(b_id)), None)
        if a is None and not a_id:
            a = versions[0]
        if b is None and not b_id:
            b = versions[-1]
    if (a_id and a is None) or (b_id and b is None):
        error = '所选需求版本不存在或不属于当前数据版本。'
    diff = None
    if a and b and not error:
        if a.pk == b.pk:
            error = '请选择两个不同的需求版本进行对比。'
        else:
            try:
                diff = diff_demand_versions(a, b)
            except PlanInputError as exc:
                error = str(exc)
    ctx.update({'demand_versions': versions, 'a': a, 'b': b, 'a_id': str(a.pk) if a else '', 'b_id': str(b.pk) if b else '',
                'diff': diff, 'error': error})
    return render(request, 'portal/sop_diff.html', ctx)


@require_POST
def sop_run(request):
    dv = _selected_version(request)
    if dv is None:
        messages.error(request, '请先选择非参考数据版本。')
        return redirect('platform:sop_balance')
    selected = request.POST.get('demand_version') or None
    try:
        run, created = run_plan('S&OP', data_version=dv, selected_demand_version_id=selected)
    except PlanInputError as exc:
        messages.error(request, f'S&OP 计算失败：{exc}')
    else:
        if created:
            messages.success(request, f'已生成 S&OP 供需平衡计算批次 #{run.pk}。')
        else:
            messages.info(request, f'相同输入已存在 S&OP 计算批次 #{run.pk}，沿用原计算结果。')
    return redirect(reverse('platform:sop_balance') + f'?version={dv.pk}')


@require_GET
def sop_balance(request):
    _active(request, 'sop-balance')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'sop-balance', '供需平衡')
    run = latest_run(dv, 'S&OP') if dv else None
    if run:
        run.stale = is_stale(run)
    ctx.update({
        'run': run, 'result': run.result if run else None, 'stale': bool(run and run.stale),
        'history': _run_history(dv, 'S&OP') if dv else [],
    })
    return render(request, 'portal/sop_balance.html', ctx)


@require_GET
def sop_guarantee(request):
    _active(request, 'sop-guarantee')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'sop-guarantee', '保供分析')
    run = latest_run(dv, 'S&OP') if dv else None
    guarantee_rows = []
    stale = bool(run and is_stale(run))
    if dv and not stale:
        demand = run.selected_demand_version if run else DemandVersion.objects.filter(
            data_version=dv, status='已发布').order_by('-version_no', '-pk').first()
        ctx['no_input'] = not demand or not demand.lines.exists()
    if run and not stale and not ctx.get('no_input'):
        balance = {(r['sku_id'], r['node_id'], r['gap_date']): r for r in (run.result or {}).get('balance_rows', [])}
        mps = latest_run(dv, 'MPS')
        mps_remaining = {}
        reasons = {}
        valid_mps = mps and mps.selected_demand_version_id == run.selected_demand_version_id and not is_stale(mps)
        daily = latest_run(dv, '日计划')
        if valid_mps and daily and daily.source_run_id == mps.pk and not is_stale(daily):
            ctx['daily'] = daily
        if valid_mps:
            for g in (mps.result or {}).get('remaining_gaps', []):
                key = (g['sku_id'], g['node_id'], g['gap_date'])
                mps_remaining[key] = mps_remaining.get(key, Decimal('0')) + Decimal(g['gap_qty'])
                if g.get('reason'):
                    reasons[(g['sku_code'], g['node_code'], g['gap_date'])] = g['reason']
        if 'daily' in ctx:
            ctx['fulfillment'] = [
                dict(row, mps_reason=reasons.get((row['sku_code'], row['node_code'], row['demand_date']))
                     if Decimal(row['unmet_qty']) > 0 else None)
                for row in ctx['daily'].result.get('gross_fulfillment', [])
            ]
        for gap in (run.result or {}).get('gap_rows', []):
            key = (gap['sku_id'], gap['node_id'], gap['gap_date'])
            bal = balance.get(key, {})
            demand = Decimal(bal.get('demand_qty') or '0')
            gap_qty = Decimal(gap['gap_qty'])
            ratio = (gap_qty / demand * 100) if demand > 0 else Decimal('0')
            ratio = ratio.quantize(Decimal('0.01'))
            if ratio >= Decimal('50'):
                level, badge = '高', 'danger'
            elif ratio >= Decimal('25'):
                level, badge = '中', 'warn'
            else:
                level, badge = '低', 'gray'
            remaining = mps_remaining.get(key, Decimal(0)) if valid_mps else None
            if remaining is None:
                advice = '尚未生成可用的 MPS 计划，建议先运行 MPS 评估可补产量。'
            elif remaining <= 0:
                advice = 'MPS 已覆盖该缺口，按 MPS 计划执行并跟踪包材/产能。'
            elif remaining < gap_qty:
                advice = f'MPS 已覆盖 {gap_qty - remaining}，仍缺 {remaining}；建议补充包材/加班或协调需求优先级。'
            else:
                advice = 'MPS 暂无可补产量，建议按保供阶段调整需求或协调跨厂资源。'
            guarantee_rows.append({
                'sku_code': gap['sku_code'], 'node_code': gap['node_code'], 'gap_date': gap['gap_date'],
                'demand_qty': bal.get('demand_qty', ''), 'covered_qty': bal.get('covered_qty', ''),
                'gap_qty': gap['gap_qty'], 'uom': gap['uom'], 'gap_ratio': str(ratio),
                'level': level, 'badge': badge, 'advice': advice, 'reason': gap['reason'],
            })
        guarantee_rows.sort(key=lambda r: (-Decimal(r['gap_ratio']), r['gap_date'], r['sku_code']))
    sku = request.GET.get('product')
    if sku and ctx.get('daily'):
        result = ctx['daily'].result
        ctx['product'] = sku
        ctx['fulfillment'] = [r for r in ctx['fulfillment'] if r['sku_code'] == sku]
        ctx['batches'] = [r for r in result['rows'] if r['sku_code'] == sku]
        ctx['supplies'] = [r for r in run.result['supply_detail'] if r['sku_code'] == sku]
        ctx['qualified'] = dv.line_qualifications.filter(sku__code=sku, qualified=True).select_related('line', 'factory')
        ctx['limits'] = dv.min_batch_rules.filter(sku__code=sku).select_related('line')
        materials = set(dv.material_usages.filter(sku__code=sku).values_list('material_code', flat=True))
        ctx['materials'] = [r for r in mps.result['material_summary'] if r['material_code'] in materials]
        slots = {(r['line_code'], r['plan_date'], r['shift_code']) for r in ctx['batches']}
        ctx['slots'] = [r for r in result['slot_checks']
                        if (r['line_code'], r['plan_date'], r['shift_code']) in slots]
        guarantee_rows = [r for r in guarantee_rows if r['sku_code'] == sku]
    ctx.update({'run': run, 'stale': stale, 'guarantee_rows': guarantee_rows})
    return render(request, 'portal/sop_guarantee.html', ctx)


# ---------------------------------------------------------------------------
# MPS
# ---------------------------------------------------------------------------
@require_POST
def mps_run(request):
    dv = _selected_version(request)
    if dv is None:
        messages.error(request, '请先选择非参考数据版本。')
        return redirect('platform:mps_plan')
    selected = request.POST.get('demand_version') or None
    try:
        run, created = run_plan('MPS', data_version=dv, selected_demand_version_id=selected)
    except PlanInputError as exc:
        messages.error(request, f'MPS 计算失败：{exc}')
    else:
        if created:
            messages.success(request, f'已生成主生产计划计算批次 #{run.pk}。')
        else:
            messages.info(request, f'相同输入已存在 MPS 计算批次 #{run.pk}，沿用原计算结果。')
    return redirect(reverse('platform:mps_plan') + f'?version={dv.pk}')


@require_GET
def mps_plan(request):
    _active(request, 'mps-plan')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'mps-plan', '主生产计划')
    run = latest_run(dv, 'MPS') if dv else None
    stale = bool(run and is_stale(run))
    if run:
        run.stale = stale
    rows = []
    if run and not stale:
        rows = list(run.plan_results.select_related('factory', 'line', 'sku', 'uom').order_by(
            'plan_date', 'line__code', 'shift_code', 'sku__code'))
    ctx.update({'run': run, 'stale': stale, 'plan_rows': rows, 'result': run.result if run else None,
                'history': _run_history(dv, 'MPS') if dv else []})
    return render(request, 'portal/mps_plan.html', ctx)


@require_GET
def mps_allocation(request):
    _active(request, 'mps-allocation')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'mps-allocation', '工厂分配')
    run = latest_run(dv, 'MPS') if dv else None
    stale = bool(run and is_stale(run))
    result = (run.result or {}) if run else {}
    factory_totals = {}
    for row in result.get('allocations', []):
        key = row['factory_code']
        factory_totals[key] = factory_totals.get(key, Decimal('0')) + Decimal(row['quantity'])
    ctx.update({
        'run': run, 'stale': stale, 'result': result,
        'allocations': [] if stale else result.get('allocations', []),
        'remaining_gaps': result.get('remaining_gaps', []),
        'factory_summary': result.get('factory_summary', []),
        'factory_totals': [{'factory_code': k, 'quantity': str(v)} for k, v in sorted(factory_totals.items())],
    })
    return render(request, 'portal/mps_allocation.html', ctx)


@require_GET
def mps_capacity(request):
    _active(request, 'mps-capacity')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'mps-capacity', '产能负荷')
    load = {'rows': [], 'metrics': []}
    warnings = []
    error = None
    mps_run = latest_run(dv, 'MPS') if dv else None
    mps_used = False
    if dv:
        try:
            inputs = load_scenario_inputs(data_version=dv)
            rules = load_rule_set(demo_enabled=inputs['demo_rules_enabled'])
            mps_rows = []
            if mps_run and not is_stale(mps_run):
                mps_rows = [{'line_id': r.line_id, 'plan_date': r.plan_date, 'shift_code': r.shift_code,
                             'sku_id': r.sku_id, 'sku_code': r.sku.code, 'quantity': str(r.quantity)}
                            for r in mps_run.plan_results.select_related('sku')]
                mps_used = bool(mps_rows)
            semi_batches = (mps_run.result or {}).get('semi_batches') or [] if mps_used else []
            load, warnings = compute_capacity_load(inputs, rules, mps_rows, semi_batches)
            quals = inputs['qualifications']
            caps = inputs['capacities']
        except PlanInputError as exc:
            error = str(exc)
            quals, caps = [], []
    else:
        quals, caps = [], []
    ctx.update({'load': load, 'warnings': warnings, 'error': error, 'mps_run': mps_run, 'mps_used': mps_used,
                'qualifications': quals, 'capacities': caps})
    return render(request, 'portal/mps_capacity.html', ctx)


@require_GET
def mps_material(request):
    _active(request, 'mps-material')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'mps-material', '物料齐套')
    run = latest_run(dv, 'MPS') if dv else None
    stale = bool(run and is_stale(run))
    result = (run.result or {}) if run else {}
    usage_rows, inventory_rows = [], []
    if dv:
        inputs = load_scenario_inputs(data_version=dv)
        usage_rows = inputs['material_usage']
        inventory_rows = inputs['material_inventory']
    ctx.update({
        'run': run, 'stale': stale, 'material_summary': result.get('material_summary', []),
        'usage_rows': usage_rows, 'inventory_rows': inventory_rows,
    })
    return render(request, 'portal/mps_material.html', ctx)


# ---------------------------------------------------------------------------
# 工厂日计划与计划调整
# ---------------------------------------------------------------------------
@require_POST
def daily_run(request):
    dv = _selected_version(request)
    if dv is None:
        messages.error(request, '请先选择非参考数据版本。')
        return redirect('platform:daily_plan')
    mps_run = latest_run(dv, 'MPS')
    if mps_run is None:
        messages.error(request, '请先生成 MPS 主生产计划，再生成工厂日计划。')
        return redirect(reverse('platform:daily_plan') + f'?version={dv.pk}')
    try:
        run, created = run_plan('日计划', data_version=dv, source_run=mps_run)
    except (PlanInputError, PlanStateError) as exc:
        messages.error(request, f'日计划生成失败：{exc}')
    else:
        if created:
            messages.success(request, f'已生成工厂日计划计算批次 #{run.pk}（上游 MPS 计算批次 #{mps_run.pk}）。')
        else:
            messages.info(request, f'相同输入与上游 MPS 已存在日计划计算批次 #{run.pk}，沿用原计算结果。')
    return redirect(reverse('platform:daily_plan') + f'?version={dv.pk}')


@require_POST
def daily_confirm(request):
    dv = _selected_version(request)
    run = get_object_or_404(PlanRun.objects.select_related('data_version', 'source_run'), pk=request.POST.get('run_id'))
    if dv and run.data_version_id != dv.pk:
        messages.error(request, '计划运行不属于当前数据版本。')
        return redirect(reverse('platform:daily_plan') + f'?version={dv.pk}')
    try:
        confirm_run(run)
    except PlanStateError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f'日计划计算批次 #{run.pk} 已模拟确认（结果已冻结，不再允许调整）。')
    return redirect(reverse('platform:daily_plan') + f'?version={run.data_version_id}')


@require_GET
def daily_plan(request):
    _active(request, 'daily-plan')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'daily-plan', '日计划建议')
    run = latest_run(dv, '日计划') if dv else None
    stale = bool(run and is_stale(run))
    if run:
        run.stale = stale
    rows = []
    if run and not stale:
        rows = list(run.plan_results.select_related('factory', 'line', 'sku', 'uom').order_by(
            'plan_date', 'line__code', 'shift_code', 'sku__code'))
    result = run.result if run else None
    ctx.update({
        'run': run, 'stale': stale, 'rows': rows, 'result': result,
        'mps_run': latest_run(dv, 'MPS') if dv else None,
        'history': _run_history(dv, '日计划') if dv else [],
        'adjustments': list(run.adjustments.select_related('plan_result')[:20]) if run else [],
    })
    return render(request, 'portal/daily_plan.html', ctx)


@require_GET
def run_export(request, pk):
    run = get_object_or_404(PlanRun.objects.select_related('data_version', 'source_run'), pk=pk)
    if is_stale(run):
        return HttpResponse('该计划运行已过期（输入或上游计划已变化），不允许导出旧结果作为当前方案。',
                            status=409, content_type='text/plain; charset=utf-8')
    data = build_plan_run_xlsx(run)
    resp = HttpResponse(data, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="dev02_{run.run_type}_run_{run.pk}.xlsx"'
    resp['Cache-Control'] = 'no-store'
    return resp


@require_GET
def plan_adjust(request):
    _active(request, 'plan-adjust')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'plan-adjust', '计划调整')
    run_id = request.GET.get('run') or ''
    run = None
    if run_id and str(run_id).isdigit():
        run = PlanRun.objects.select_related('data_version', 'source_run').filter(
            pk=int(run_id), run_type='日计划', data_version=dv).first() if dv else None
    if run is None and dv:
        run = latest_run(dv, '日计划')
    stale = bool(run and is_stale(run))
    rows = []
    if run and not stale:
        rows = list(run.plan_results.select_related('factory', 'line', 'sku', 'uom').order_by(
            'plan_date', 'line__code', 'shift_code', 'sku__code'))
    daily_runs = list(PlanRun.objects.filter(data_version=dv, run_type='日计划').order_by('-pk')[:10]) if dv else []
    ctx.update({
        'run': run, 'stale': stale, 'rows': rows, 'daily_runs': daily_runs,
        'adjustments': list(run.adjustments.select_related('plan_result')[:50]) if run else [],
    })
    return render(request, 'portal/plan_adjust.html', ctx)


@require_POST
def plan_adjust_submit(request):
    dv = _selected_version(request)
    run = get_object_or_404(PlanRun.objects.select_related('data_version', 'source_run'), pk=request.POST.get('run_id'))
    row = get_object_or_404(PlanResult, pk=request.POST.get('row_id'))
    try:
        adj = apply_adjustment(
            run, row, request.POST.get('action', '调整数量'), request.POST.get('new_qty'),
            request.POST.get('reason', ''), request.POST.get('created_by') or '计划员（本地演示）')
    except (PlanStateError, PlanInputError) as exc:
        messages.error(request, f'调整失败：{exc}')
    else:
        messages.success(
        request, f'已记录调整 #{adj.pk}：{adj.before_qty} → {adj.after_qty}（{adj.action}），'
                 f'已生成新的可追溯计算批次 #{adj.plan_run_id}（原计算批次 #{run.pk} 保持不变）。')
    return redirect(reverse('platform:plan_adjust') + f'?version={run.data_version_id}&run={adj.plan_run_id}')


# ---------------------------------------------------------------------------
# GAP 补齐页面
# ---------------------------------------------------------------------------
@require_POST
def demand_copy(request):
    dv = _selected_version(request)
    version = get_object_or_404(DemandVersion, pk=request.POST.get('demand_version'))
    if dv and version.data_version_id != dv.pk:
        messages.error(request, '需求版本不属于当前数据版本。')
        return redirect(reverse('platform:sop_diff') + f'?version={dv.pk}')
    new_version = copy_demand_version(version)
    messages.success(request, f'已复制需求版本 {version.code} → {new_version.code}（草稿；复制不复制计划结果）。')
    return redirect(reverse('platform:sop_diff') + f'?version={version.data_version_id}&a={version.pk}&b={new_version.pk}')


@require_GET
def sop_weekly(request):
    _active(request, 'sop-weekly')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'sop-weekly', '周度供需平衡')
    run = latest_run(dv, 'S&OP') if dv else None
    stale = bool(run and is_stale(run))
    mps_run = latest_run(dv, 'MPS') if dv else None
    mps_stale = bool(mps_run and is_stale(mps_run))
    daily_run = latest_run(dv, '日计划') if dv else None
    daily_stale = bool(daily_run and is_stale(daily_run))
    fulfillment_agg = {}
    if daily_run and not daily_stale:
        for f in (daily_run.result or {}).get('fulfillment', []):
            d = date.fromisoformat(f['gap_date'])
            wk = (d - timedelta(days=d.isoweekday() - 1)).isoformat()
            key = (f['sku_code'], f['node_code'], wk)
            agg = fulfillment_agg.setdefault(key, {'on_time': Decimal('0'), 'delayed': Decimal('0'), 'unmet': Decimal('0')})
            agg['on_time'] += Decimal(f['on_time_qty'])
            agg['delayed'] += Decimal(f['delayed_qty'])
            agg['unmet'] += Decimal(f['unmet_qty'])
    rows = []
    if run:
        for r in (run.result or {}).get('weekly_rows', []):
            gap = Decimal(r['on_time_gap'])
            agg = fulfillment_agg.get((r['sku_code'], r['node_code'], r['week_start']))
            if agg is not None:
                planned_on_time = agg['on_time']
                delayed = agg['delayed']
                final_unmet = agg['unmet']
                post_gap = gap - planned_on_time
            else:
                planned_on_time = Decimal('0')
                delayed = Decimal('0')
                final_unmet = Decimal('0')
                post_gap = gap
            rows.append({
                **r,
                'planned_supply': str(planned_on_time),
                'delayed_possible': str(delayed),
                'final_unmet': str(final_unmet),
                'post_planning_gap': str(max(Decimal('0'), post_gap)),
            })
    ctx.update({'run': run, 'stale': stale, 'rows': rows, 'mps_run': mps_run, 'mps_stale': mps_stale,
                'daily_run': daily_run, 'daily_stale': daily_stale})
    return render(request, 'portal/sop_weekly.html', ctx)


@require_GET
def mps_matrix(request):
    _active(request, 'mps-matrix')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'mps-matrix', 'MPS 工厂 SKU 计划矩阵')
    run = latest_run(dv, 'MPS') if dv else None
    stale = bool(run and is_stale(run))
    dates, matrix_rows = [], []
    if run and not stale:
        rows = list(run.plan_results.select_related('factory', 'sku', 'line'))
        dates = sorted({r.plan_date for r in rows})
        agg = {}
        for r in rows:
            key = (r.factory.code, r.sku.code)
            agg.setdefault(key, {}).setdefault(r.plan_date, Decimal('0'))
            agg[key][r.plan_date] += r.quantity
        for (factory, sku), by_date in sorted(agg.items()):
            cells = [{'date': d.strftime('%m-%d'), 'qty': str(by_date.get(d, Decimal('0'))) } for d in dates]
            matrix_rows.append({
                'factory': factory, 'sku': sku, 'cells': cells,
                'total': str(sum(by_date.values(), Decimal('0'))),
            })
    ctx.update({'run': run, 'stale': stale, 'dates': dates, 'matrix_rows': matrix_rows})
    return render(request, 'portal/mps_matrix.html', ctx)


@require_GET
def daily_matrix(request):
    _active(request, 'daily-matrix')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'daily-matrix', '产线日期排产矩阵')
    run = latest_run(dv, '日计划') if dv else None
    stale = bool(run and is_stale(run))
    slots, line_rows = [], []
    if run and not stale:
        rows = list(run.plan_results.select_related('line', 'factory', 'sku'))
        slots = sorted({(r.plan_date, r.shift_code) for r in rows})
        semi_by_slot = {}
        for b in run.semi_batches.select_related('semi_finished', 'line'):
            semi_by_slot.setdefault((b.line.code, b.plan_date, b.shift_code), []).append(b)
        lines = sorted({r.line.code for r in rows})
        for line_code in lines:
            cells = []
            for day, shift in slots:
                items = [r for r in rows if r.line.code == line_code and r.plan_date == day and r.shift_code == shift]
                semis = semi_by_slot.get((line_code, day, shift), [])
                parts = [f'{r.sku.code}×{r.quantity}（{r.status}）' for r in items]
                parts += [f'半成品 {b.semi_finished.code}×{b.good_qty}（{b.batch_code}）' for b in semis]
                cells.append({'text': '；'.join(parts) if parts else '—'})
            line_rows.append({'line_code': line_code, 'cells': cells})
    ctx.update({'run': run, 'stale': stale, 'slots': slots, 'line_rows': line_rows})
    return render(request, 'portal/daily_matrix.html', ctx)


@require_GET
def daily_semi(request):
    _active(request, 'daily-semi')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'daily-semi', '组批与分装明细')
    run = latest_run(dv, '日计划') if dv else None
    mps_run = latest_run(dv, 'MPS') if dv else None
    stale = bool(run and is_stale(run)) if run else bool(mps_run and is_stale(mps_run))
    batches = []
    ratio_rows = []
    if dv and not stale:
        source_run = run if run else mps_run
        batches = list(SemiBatchPlan.objects.filter(plan_run=source_run).select_related(
            'semi_finished', 'factory', 'line', 'uom').order_by('plan_date', 'line__code', 'batch_code')) if source_run else []
        rels = list(SkuSemiRelation.objects.filter(batch_planning_enabled=True).select_related('sku', 'semi_finished', 'uom'))
        planned_boxes = {}
        if run:
            for r in run.plan_results.select_related('sku'):
                if r.quantity > 0 and r.status != '已取消':
                    planned_boxes[r.sku_id] = planned_boxes.get(r.sku_id, Decimal('0')) + r.quantity
        elif mps_run:
            for a in (mps_run.result or {}).get('allocations', []):
                planned_boxes[a['sku_id']] = planned_boxes.get(a['sku_id'], Decimal('0')) + Decimal(a['quantity'])
        by_semi = {}
        for rel in rels:
            by_semi.setdefault(rel.semi_finished_id, []).append(rel)
        for semi_id, items in sorted(by_semi.items(), key=lambda kv: kv[1][0].semi_finished.code):
            req = {r.sku_id: planned_boxes.get(r.sku_id, Decimal('0')) * r.qty_per_unit for r in items}
            total = sum(req.values(), Decimal('0'))
            for rel in items:
                share = (req[rel.sku_id] / total) if total > 0 else Decimal('0')
                if rel.ratio_adjustable:
                    ok = True
                    if rel.min_ratio is not None and share < rel.min_ratio:
                        ok = False
                    if rel.max_ratio is not None and share > rel.max_ratio:
                        ok = False
                    rule_text = f'可调 [{rel.min_ratio or 0}, {rel.max_ratio or 1}]'
                else:
                    ok = rel.split_ratio is not None and abs(share - rel.split_ratio) <= Decimal('0.0001')
                    rule_text = f'固定 {rel.split_ratio}'
                ratio_rows.append({
                    'semi_code': rel.semi_finished.code, 'sku_code': rel.sku.code,
                    'qty_per_unit': rel.qty_per_unit, 'uom': rel.uom.code,
                    'planned_boxes': str(planned_boxes.get(rel.sku_id, Decimal('0'))),
                    'semi_required': str(req[rel.sku_id].quantize(Decimal('0.01'))),
                    'actual_ratio': str(share.quantize(Decimal('0.0001'))),
                    'rule_text': rule_text, 'ok': ok,
                })
    ctx.update({'run': run, 'mps_run': mps_run, 'stale': stale, 'batches': batches, 'ratio_rows': ratio_rows})
    return render(request, 'portal/daily_semi.html', ctx)


@require_GET
def quality_fulfillment(request):
    _active(request, 'quality-fulfillment')
    dv = _selected_version(request)
    ctx = _base_ctx(request, dv, 'quality-fulfillment', '质量放行及按期保供明细')
    run = latest_run(dv, '日计划') if dv else None
    stale = bool(run and is_stale(run))
    rows, fulfillment, metrics = [], [], []
    if run and not stale:
        rows = list(run.plan_results.select_related('factory', 'line', 'sku', 'uom').order_by(
            'plan_date', 'line__code', 'shift_code', 'sku__code'))
        fulfillment = (run.result or {}).get('fulfillment', [])
        metrics = (run.result or {}).get('fulfillment_metrics', [])
    ctx.update({'run': run, 'stale': stale, 'rows': rows, 'fulfillment': fulfillment,
                'fulfillment_metrics': metrics,
                'gross_fulfillment': (run.result or {}).get('gross_fulfillment', []) if run and not stale else [],
                'gross_metrics': (run.result or {}).get('gross_fulfillment_metrics', []) if run and not stale else [],
                'reconciliation': (run.result or {}).get('reconciliation', {}) if run and not stale else {},
                'release_params': (run.result or {}).get('release_params', []) if run and not stale else []})
    return render(request, 'portal/quality_fulfillment.html', ctx)


@require_GET
def simulation_compare(request):
    _active(request, 'simulation-compare')
    resolve_version(request, 'A')
    codes = list(DataVersion.objects.filter(is_reference=False).exclude(simulation_code='')
                 .values_list('simulation_code', flat=True).distinct().order_by('simulation_code'))
    selected = request.GET.get('case') or (codes[0] if codes else '')
    versions_info = []
    cases_summary = []
    for code in codes:
        entries = []
        for ver in ('V0', 'V1', 'V2'):
            dv = DataVersion.objects.filter(simulation_code=code, simulation_version=ver).select_related('scenario').order_by('-pk').first()
            if dv is None:
                continue
            sop = latest_run(dv, 'S&OP')
            mps = latest_run(dv, 'MPS')
            daily = latest_run(dv, '日计划')
            for r in (sop, mps, daily):
                if r:
                    r.stale = is_stale(r)
            entries.append({
                'version': ver, 'dv': dv, 'sop': sop, 'mps': mps, 'daily': daily,
                'sop_stale': bool(sop and sop.stale), 'mps_stale': bool(mps and mps.stale),
                'daily_stale': bool(daily and daily.stale),
                'sop_metrics': {m['label']: m['value'] for m in (sop.result or {}).get('metrics', [])} if sop else {},
                'factory_dist': {f['factory_code']: f['quantity'] for f in (mps.result or {}).get('factory_summary', [])} if mps else {},
                'semi_count': len((mps.result or {}).get('semi_batches', [])) if mps else 0,
                'fulfillment': {m['label']: m['value'] for m in (daily.result or {}).get('fulfillment_metrics', [])} if daily else {},
            })
        cases_summary.append({'code': code, 'entries': entries})
        if code == selected:
            versions_info = entries
    ctx = {'nav_code': 'simulation-compare', 'title': '计划方案对比', 'cases': cases_summary,
           'selected_case': selected, 'entries': versions_info}
    return render(request, 'portal/simulation_compare.html', ctx)


@require_POST
def simulation_run(request):
    code = request.POST.get('case') or ''
    versions = list(DataVersion.objects.filter(simulation_code=code, is_reference=False).order_by('simulation_version', 'pk'))
    if not versions:
        messages.error(request, '未找到该案例的场景版本。')
        return redirect(reverse('platform:simulation_compare'))
    ok = 0
    errors = []
    for dv in versions:
        try:
            sop, _ = run_plan('S&OP', data_version=dv)
            mps, _ = run_plan('MPS', data_version=dv)
            daily, _ = run_plan('日计划', data_version=dv, source_run=mps)
            ok += 1
        except (PlanInputError, PlanStateError) as exc:
            errors.append(f'{dv.simulation_version}: {exc}')
    if ok:
        messages.success(request, f'案例 {code} 已完成 {ok} 个版本（{", ".join(dv.simulation_version for dv in versions)}）的 S&OP/MPS/日计划重算；V2 恢复方案基于自身结构化输入重新计算。')
    if errors:
        messages.error(request, '部分版本计算失败：' + '；'.join(errors[:3]))
    return redirect(reverse('platform:simulation_compare') + f'?case={code}')


@require_GET
def weekly_balance(request):
    return sop_weekly(request)


# ---------------------------------------------------------------------------
# P0-05 场景在线调整工作区
# ---------------------------------------------------------------------------
def _workspace_editable(dv):
    return bool(dv and dv.scenario_id and dv.demo_rules_enabled and dv.simulation_version != 'V0'
                and not dv.simulation_code.startswith('DEMO-RICH-'))


def _bump_revision(dv):
    dv.revision = (dv.revision or 1) + 1
    dv.save(update_fields=['revision'])


def _parse_dt_local(text):
    from datetime import datetime as _dt
    text = (text or '').strip()
    if not text:
        return None
    for fmt in ('%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M'):
        try:
            return _dt.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError('时间格式无效（应为 YYYY-MM-DD HH:MM）。')


def _is_cold_domain(dv):
    if dv is None:
        return False
    code = dv.simulation_code or ''
    if code.startswith(('CASE-B', 'MASTER-B')):
        return True
    if code.startswith(('CASE-A', 'MASTER-A')):
        return False
    return bool(dv.scenario and dv.scenario.chain == 'B')


@require_POST
def scenario_copy(request):
    """将源数据版本复制为独立模拟场景；复制结构化输入与规则覆盖，不复制旧计算批次。"""
    raw = request.POST.get('source_version') or request.POST.get('version') or ''
    src_dv = DataVersion.objects.filter(pk=raw, is_reference=False).select_related('scenario', 'source').first() if str(raw).isdigit() else None
    if src_dv is None or src_dv.scenario is None:
        messages.error(request, '来源数据版本不存在或为参考版本，无法复制。')
        return redirect(reverse('platform:scenario_workspace'))
    back = reverse('platform:cold_workspace' if _is_cold_domain(src_dv) else 'platform:scenario_workspace') + f'?version={src_dv.pk}'
    new_title = (request.POST.get('new_title') or '').strip()
    if not new_title:
        messages.error(request, '请填写模拟场景名称。')
        return redirect(back)
    if len(new_title) > 100:
        messages.error(request, '模拟场景名称不能超过 100 个字符。')
        return redirect(back)
    try:
        with transaction.atomic():
            new_scn = Scenario.objects.create(
                chain='B' if _is_cold_domain(src_dv) else 'A',
                title=new_title, baseline=False, source=src_dv.scenario, revision=1, inputs={})
            new_dv = clone_scenario_data(src_dv.scenario, new_scn)
            # 模拟方案不继承正式方案编码与版本组，不自动进入默认正式方案组
            new_dv.simulation_code = ''
            new_dv.simulation_version = ''
            new_dv.save(update_fields=['simulation_code', 'simulation_version'])
    except Exception as exc:  # noqa: BLE001
        messages.error(request, f'复制失败，事务已回滚，未生成不完整数据：{exc}')
        return redirect(back)
    target = 'platform:cold_workspace' if _is_cold_domain(src_dv) else 'platform:scenario_workspace'
    messages.success(
        request,
        f'已创建模拟方案「{new_scn.title}」（{new_dv.code}），来源 {src_dv.code} · '
        f'{src_dv.scenario.title}（{src_dv.simulation_code or "样例方案"} {src_dv.simulation_version or "—"}）；'
        f'已复制结构化业务输入与规则覆盖，未复制旧计算批次与结果。')
    return redirect(reverse(target) + f'?version={new_dv.pk}')


@require_GET
def scenario_workspace(request):
    _active(request, 'scenario-workspace')
    dv = resolve_version(request, 'A')
    all_versions = current_group_versions('A')
    if dv is not None and all(v.pk != dv.pk for v in all_versions):
        all_versions = all_versions + [dv]
    ctx = {
        'nav_code': 'scenario-workspace', 'title': '场景调整工作区', 'dv': dv, 'all_versions': all_versions,
        'editable': _workspace_editable(dv), 'version_query': f'?version={dv.pk}' if dv else '',
        'version_options': all_versions,
        'compare_url': decision_compare_url(dv) if dv else None,
    }
    if dv:
        demand_versions = list(DemandVersion.objects.filter(data_version=dv).order_by('pk'))
        ctx['demand_versions'] = demand_versions
        ctx['published_versions'] = [v for v in demand_versions if v.status == '已发布']
        ctx['demand_lines'] = list(DemandLine.objects.filter(demand_version__data_version=dv)
                                   .select_related('demand_version', 'sku', 'node', 'uom').order_by('demand_version__pk', 'demand_date'))
        ctx['skus'] = list(SKU.objects.filter(active=True).order_by('code'))
        ctx['nodes'] = list(SupplyNode.objects.filter(active=True).order_by('code'))
        ctx['calendars'] = list(ProductionCalendar.objects.filter(data_version=dv)
                                .select_related('line', 'factory').order_by('plan_date', 'line__code', 'shift_code'))
        ctx['lines'] = list(ProductionLine.objects.select_related('factory').order_by('code'))
        ctx['materials'] = list(MaterialInventory.objects.filter(data_version=dv)
                                .select_related('factory', 'uom').order_by('factory__code', 'material_code', 'batch_no'))
        overrides = {o.relation_id: o for o in ScenarioRatioOverride.objects.filter(data_version=dv)}
        rels = []
        for rel in SkuSemiRelation.objects.filter(batch_planning_enabled=True).select_related('sku', 'semi_finished', 'uom'):
            ov = overrides.get(rel.pk)
            rels.append({
                'rel': rel, 'effective_ratio': ov.split_ratio if ov else rel.split_ratio,
                'overridden': bool(ov), 'override_ratio': ov.split_ratio if ov else None,
            })
        ctx['semi_relations'] = rels
        ctx['release_params'] = list(ReleaseParameter.objects.filter(data_version=dv).select_related('sku').order_by('param_name'))
        latest = {}
        for rt in ('S&OP', 'MPS', '日计划'):
            r = latest_run(dv, rt)
            if r:
                r.stale = is_stale(r)
            latest[rt] = r
        ctx['latest_runs'] = latest
        ctx['history'] = {rt: _run_history(dv, rt) for rt in ('S&OP', 'MPS', '日计划')}
        ctx['ratio_overrides'] = overrides
        any_run = any(latest.values())
        any_stale = any(r and r.stale for r in latest.values())
        if not any_run:
            calc_text, calc_class = '未计算', 'gray'
        elif any_stale:
            calc_text, calc_class = '计算已过期，请重新计算', 'warn'
        elif not all(latest.values()):
            calc_text, calc_class = '计算未完成', 'warn'
        else:
            calc_text, calc_class = '计算完成', 'ok'
        ctx['calc_text'] = calc_text; ctx['calc_class'] = calc_class; ctx['any_run'] = any_run; ctx['any_stale'] = any_stale
        ctx['latest_daily'] = latest.get('日计划')
        daily = latest.get('日计划')
        ctx['can_confirm'] = bool(_workspace_editable(dv) and daily and not daily.stale and daily.status == '草稿' and not daily.adjusted_runs.exists())
        ctx['can_export'] = bool(daily and not daily.stale)
        ctx['source_dv'] = dv.source
        ctx['chain_domain'] = '集成生产计划'
    return render(request, 'portal/scenario_workspace.html', ctx)


@require_POST
def scenario_workspace_apply(request):
    dv_raw = request.POST.get('version') or ''
    dv = DataVersion.objects.filter(pk=dv_raw, is_reference=False).select_related('scenario').first() if str(dv_raw).isdigit() else None
    if dv is None:
        messages.error(request, '数据版本不存在或为参考版本。')
        return redirect(reverse('platform:scenario_workspace'))
    if chain_of_version(dv) != 'A':
        messages.error(request, '当前数据版本不属于集成生产计划业务域，禁止在本工作区调整。')
        return redirect(reverse('platform:scenario_workspace'))
    set_selected_version(request, dv)
    back = reverse('platform:scenario_workspace') + f'?version={dv.pk}'
    if not _workspace_editable(dv):
        messages.error(request, '当前方案为只读，请创建模拟方案后进行调整。')
        return redirect(back)
    action = request.POST.get('action') or ''
    try:
        if action in ('demand_edit', 'demand_reduce', 'demand_add'):
            from ..business_context import is_rich
            if is_rich(dv):
                archived = DemandVersion.objects.filter(data_version=dv, status='已归档')
                if action == 'demand_add':
                    archived = archived.filter(pk=request.POST.get('demand_version') or None)
                else:
                    archived = archived.filter(lines__pk=request.POST.get('line_id'))
                if archived.exists():
                    raise ValueError('归档需求只读，请调整已发布版本。')
        if action == 'demand_edit':
            line = DemandLine.objects.select_related('demand_version', 'sku').get(pk=request.POST.get('line_id'), demand_version__data_version=dv)
            qty = Decimal((request.POST.get('quantity') or '').strip())
            if qty < 0:
                raise ValueError('需求数量不能为负。')
            if line.sku.base_uom.code == 'BOX' and qty != qty.to_integral_value():
                raise ValueError('整箱需求数量必须为整数箱。')
            new_date = request.POST.get('demand_date') or str(line.demand_date)
            new_day = date.fromisoformat(str(new_date))
            if line.granularity == '日':
                line.demand_date = new_day
            elif new_day != line.demand_date:
                span_days = ((line.period_end or line.demand_date) - line.demand_date).days
                line.demand_date = new_day
                line.period_end = new_day + timedelta(days=span_days)
            line.quantity = qty
            if request.POST.get('adjust_type'):
                line.adjust_type = request.POST.get('adjust_type')
            due = (request.POST.get('due_time') or '').strip()
            if due:
                from django.utils import timezone as _tz
                line.due_time = _tz.make_aware(_parse_dt_local(due), _tz.get_current_timezone())
            line.save()
            _bump_revision(dv)
            messages.success(request, f'已保存需求调整：{line.sku.code} {line.demand_date} 数量 {line.quantity}（修订号 {dv.revision}）；旧计算已失效，请重新执行 S&OP/MPS/日计划。')
        elif action == 'demand_add':
            dv_id = request.POST.get('demand_version')
            demand_v = DemandVersion.objects.filter(pk=dv_id, data_version=dv).first() if str(dv_id).isdigit() else None
            if demand_v is None:
                demand_v = DemandVersion.objects.filter(data_version=dv, status='已发布').order_by('pk').first()
            if demand_v is None:
                raise ValueError('当前数据版本没有可用需求版本。')
            sku = SKU.objects.get(pk=request.POST.get('sku'))
            node = SupplyNode.objects.get(pk=request.POST.get('node'))
            qty = Decimal((request.POST.get('quantity') or '0').strip())
            day = date.fromisoformat(request.POST.get('demand_date'))
            if qty <= 0:
                raise ValueError('新增急单/需求数量必须大于 0。')
            if sku.base_uom.code == 'BOX' and qty != qty.to_integral_value():
                raise ValueError('整箱需求数量必须为整数箱。')
            if DemandLine.objects.filter(demand_version=demand_v, sku=sku, node=node, demand_date=day).exists():
                raise ValueError('该需求版本在相同 SKU/节点/日期已存在需求行，请编辑原行。')
            if DemandLine.objects.filter(demand_version=demand_v, sku=sku, node=node).filter(
                    Q(period_end__isnull=True, demand_date=day) | Q(period_end__gte=day, demand_date__lte=day)).exists():
                raise ValueError('与现有周/月需求周期重叠，禁止重复累计。')
            kind = request.POST.get('demand_kind') or '急单'
            priority = int(request.POST.get('priority') or (1 if kind == '急单' else 100))
            due = (request.POST.get('due_time') or '').strip()
            due_dt = None
            if due:
                from django.utils import timezone as _tz
                due_dt = _tz.make_aware(_parse_dt_local(due), _tz.get_current_timezone())
            DemandLine.objects.create(
                demand_version=demand_v, sku=sku, node=node, demand_date=day, quantity=qty, uom=sku.base_uom,
                granularity='日', demand_kind=kind, adjust_type=request.POST.get('adjust_type') or '增加',
                priority=priority, due_time=due_dt, source='场景调整工作区', data_nature='演示假设')
            _bump_revision(dv)
            messages.success(request, f'已在需求版本 {demand_v.code} 新增{kind}：{sku.code} {day} × {qty}（修订号 {dv.revision}）。')
        elif action == 'demand_reduce':
            line = DemandLine.objects.select_related('demand_version', 'sku').get(pk=request.POST.get('line_id'), demand_version__data_version=dv)
            new_qty = Decimal((request.POST.get('new_quantity') or '0').strip())
            if new_qty < 0 or new_qty >= line.quantity:
                raise ValueError('需求减少后的数量必须 ≥0 且小于原数量。')
            if line.sku.base_uom.code == 'BOX' and new_qty != new_qty.to_integral_value():
                raise ValueError('整箱需求数量必须为整数箱。')
            if new_qty == 0:
                code = line.demand_version.code
                line.delete()
                _bump_revision(dv)
                messages.success(request, f'需求行已减少为 0 并删除（版本 {code}），修订号 {dv.revision}。')
            else:
                line.quantity = new_qty
                line.adjust_type = '减少'
                line.save()
                _bump_revision(dv)
                messages.success(request, f'已减少需求行数量至 {new_qty}（修订号 {dv.revision}）。')
        elif action == 'calendar_edit':
            cal = ProductionCalendar.objects.get(pk=request.POST.get('calendar_id'), data_version=dv)
            from django.utils import timezone as _tz
            start = _parse_dt_local(request.POST.get('start_time')) or _tz.localtime(cal.start_time).replace(tzinfo=None)
            end = _parse_dt_local(request.POST.get('end_time')) or _tz.localtime(cal.end_time).replace(tzinfo=None)
            from django.utils import timezone as _tz
            cal.start_time = _tz.make_aware(start, _tz.get_current_timezone())
            cal.end_time = _tz.make_aware(end, _tz.get_current_timezone())
            if cal.end_time <= cal.start_time:
                raise ValueError('班次结束时间必须晚于开始时间。')
            ctype = request.POST.get('calendar_type') or cal.calendar_type
            if ctype not in ('生产', '维护', '休息', '清洗'):
                raise ValueError('日历类型无效。')
            cal.calendar_type = ctype
            downtime = int(request.POST.get('downtime_minutes') or 0)
            duration_min = (cal.end_time - cal.start_time).total_seconds() / 60
            if downtime < 0 or downtime > duration_min:
                raise ValueError('计划停机分钟必须在 0 与班次时长之间。')
            cal.downtime_minutes = downtime
            cal.save()
            _bump_revision(dv)
            messages.success(request, f'已保存班次调整：{cal.line.code} {cal.plan_date} {cal.shift_code}，有效工时 {dstr_hours(cal)}h（修订号 {dv.revision}）。')
        elif action == 'shift_add':
            line = ProductionLine.objects.get(pk=request.POST.get('line_id'))
            day = date.fromisoformat(request.POST.get('plan_date'))
            shift_code = (request.POST.get('shift_code') or '').strip()
            if not shift_code:
                raise ValueError('班次编码必填。')
            if ProductionCalendar.objects.filter(data_version=dv, line=line, plan_date=day, shift_code=shift_code).exists():
                raise ValueError('该产线日期班次已存在。')
            start = _parse_dt_local(request.POST.get('start_time'))
            end = _parse_dt_local(request.POST.get('end_time'))
            if start is None or end is None or end <= start:
                raise ValueError('新增班次必须提供有效开始/结束时间且结束晚于开始。')
            from django.utils import timezone as _tz
            downtime = int(request.POST.get('downtime_minutes') or 0)
            duration_min = (end - start).total_seconds() / 60
            if downtime < 0 or downtime > duration_min:
                raise ValueError('计划停机分钟不合法。')
            ProductionCalendar.objects.create(
                data_version=dv, factory=line.factory, line=line, plan_date=day, shift_code=shift_code,
                start_time=_tz.make_aware(start, _tz.get_current_timezone()),
                end_time=_tz.make_aware(end, _tz.get_current_timezone()),
                calendar_type=request.POST.get('calendar_type') or '生产', downtime_minutes=downtime,
                data_nature='演示假设')
            _bump_revision(dv)
            messages.success(request, f'已为 {line.code} {day} 新增班次 {shift_code}（修订号 {dv.revision}）。')
        elif action == 'material_edit':
            mat = MaterialInventory.objects.get(pk=request.POST.get('material_id'), data_version=dv)
            qty = Decimal((request.POST.get('available_qty') or '0').strip())
            if qty < 0:
                raise ValueError('包材数量不能为负。')
            mat.available_qty = qty
            at_text = (request.POST.get('available_at') or '').strip()
            if at_text:
                from django.utils import timezone as _tz
                mat.available_at = _tz.make_aware(_parse_dt_local(at_text), _tz.get_current_timezone())
            mat.save()
            _bump_revision(dv)
            messages.success(request, f'已保存包材调整：{mat.factory.code if mat.factory else "未指定"} {mat.material_code} 批次 {mat.batch_no} 数量 {mat.available_qty}（修订号 {dv.revision}）。')
        elif action == 'ratio_edit':
            rel = SkuSemiRelation.objects.select_related('sku', 'semi_finished').get(pk=request.POST.get('relation_id'))
            val = Decimal((request.POST.get('split_ratio') or '').strip())
            if not rel.batch_planning_enabled:
                raise ValueError('该分装关系未启用组批与分装约束。')
            if not rel.ratio_adjustable:
                raise ValueError('该分装关系为固定比例，不允许调整。')
            if val <= 0 or val >= 1:
                raise ValueError('分装比例必须在 (0,1) 之间。')
            if rel.min_ratio is not None and val < rel.min_ratio:
                raise ValueError(f'分装比例 {val} 低于允许下限 {rel.min_ratio}。')
            if rel.max_ratio is not None and val > rel.max_ratio:
                raise ValueError(f'分装比例 {val} 高于允许上限 {rel.max_ratio}。')
            ScenarioRatioOverride.objects.update_or_create(
                data_version=dv, relation=rel, defaults={
                    'split_ratio': val, 'note': f'场景级覆盖 {rel.sku.code}@{rel.semi_finished.code} 比例 {val}（不修改全局主数据）'})
            _bump_revision(dv)
            messages.success(request, f'已保存场景级分装比例：{rel.sku.code} = {val}（仅作用于当前数据版本 {dv.code}，全局主数据未修改；修订号 {dv.revision}）。')
        elif action == 'release_edit':
            param = ReleaseParameter.objects.get(pk=request.POST.get('param_id'), data_version=dv)
            val = Decimal((request.POST.get('param_value') or '').strip())
            if val < 0:
                raise ValueError('放行周期不能为负。')
            param.param_value = str(val)
            param.save()
            _bump_revision(dv)
            messages.success(request, f'已保存质量放行周期：{param.param_name} = {param.param_value} {param.unit}（修订号 {dv.revision}）。')
        else:
            raise ValueError('未知调整动作。')
    except (ValueError, InvalidOperation) as exc:
        messages.error(request, f'保存失败：{exc}')
    except Exception as exc:  # noqa: BLE001
        messages.error(request, f'保存失败：{exc}')
    return redirect(back)


def dstr_hours(cal):
    duration = Decimal(str((cal.end_time - cal.start_time).total_seconds())) / Decimal('3600')
    effective = max(Decimal('0'), duration - Decimal(cal.downtime_minutes or 0) / Decimal('60'))
    return format(effective.normalize(), 'f')


@require_POST
def scenario_workspace_recompute(request):
    dv_raw = request.POST.get('version') or ''
    dv = DataVersion.objects.filter(pk=dv_raw, is_reference=False).select_related('scenario').first() if str(dv_raw).isdigit() else None
    if dv is None:
        messages.error(request, '数据版本不存在或为参考版本。')
        return redirect(reverse('platform:scenario_workspace'))
    if chain_of_version(dv) != 'A':
        messages.error(request, '当前数据版本不属于集成生产计划业务域，禁止重新计算。')
        return redirect(reverse('platform:scenario_workspace'))
    set_selected_version(request, dv)
    back = reverse('platform:scenario_workspace') + f'?version={dv.pk}'
    selected = request.POST.get('demand_version') or None
    try:
        with transaction.atomic():
            sop, c1 = run_plan('S&OP', data_version=dv, selected_demand_version_id=selected)
            mps, c2 = run_plan('MPS', data_version=dv, selected_demand_version_id=selected)
            daily, c3 = run_plan('日计划', data_version=dv, source_run=mps)
        messages.success(
            request,
            f'已重新执行 S&OP #{sop.pk} / MPS #{mps.pk} / 日计划 #{daily.pk}（新运行：{int(c1)+int(c2)+int(c3)} 个）；'
            f'历史批次保留。')
    except (PlanInputError, PlanStateError) as exc:
        messages.error(request, f'重新计算失败：{exc}')
    return redirect(back)
