"""DEV-03 低温动态保供与调拨页面。"""
from datetime import date, datetime
from decimal import Decimal
from collections import Counter
from django.utils import timezone
from django.contrib import messages
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from ..models import (
    DataVersion, TransferRun, TransferSuggestion, TransferAdjustment, ZoneDemandTarget,
    WarehouseBatchInventory, TransportTrip, Vehicle, ScenarioVehicleOverride, ScenarioVehicleOverride as SVO,
)
from ..services.transfer_engine import (
    TransferInputError, TransferStateError, run_transfer, is_transfer_stale, latest_transfer_run,
    confirm_transfer_run, apply_transfer_adjustment, load_transfer_inputs, dstr, _dt, _ls,
)
from ..services.transfer_export import build_transfer_run_xlsx
from ..business_context import resolve_version, chain_of_version, set_selected_version, current_group_versions, decision_compare_url


def _active(request, code):
    request._nav_active = code


def _versions():
    return DataVersion.objects.filter(is_reference=False).select_related('scenario').order_by('pk')


def _is_cold_domain(dv):
    return chain_of_version(dv) == 'B'


def _cold_versions(versions):
    return [v for v in versions if _is_cold_domain(v)]


def _selected_version(request, cold_only=True):
    versions = _versions()
    if cold_only:
        dv = resolve_version(request, 'B')
        return dv, versions
    raw = request.GET.get('version') or request.POST.get('version') or ''
    dv = versions.filter(pk=raw).first() if str(raw).isdigit() else None
    return dv, versions


def _ctx(request, dv, versions, nav, title):
    if dv is not None:
        set_selected_version(request, dv)
    run = latest_transfer_run(dv) if dv else None
    stale = bool(run and is_transfer_stale(run))
    if run:
        run.stale = stale
    return {'nav_code': nav, 'title': title, 'dv': dv, 'versions': versions, 'version_options': _cold_versions(list(versions)),
            'run': run, 'stale': stale,
            'result': run.result if run and not stale else None, 'version_query': f'?version={dv.pk}' if dv else ''}


def _run_banner(run, stale):
    return {'run': run, 'stale': stale, 'result': run.result if run and not stale else None}


@require_GET
def coverage(request):
    _active(request, 'cold-coverage')
    dv, versions = _selected_version(request)
    ctx = _ctx(request, dv, versions, 'cold-coverage', '战区保供目标与缺口矩阵')
    return render(request, 'portal/cold_coverage.html', ctx)


@require_POST
def run_transfer_view(request):
    dv, _ = _selected_version(request)
    if dv is None:
        messages.error(request, '请先选择低温场景数据版本')
        return redirect('platform:cold_coverage')
    dv_id = request.POST.get('data_version_id') or (dv.pk if dv else None)
    dv = DataVersion.objects.filter(pk=dv_id, is_reference=False).first() if dv_id else dv
    back = request.POST.get('next') or reverse('platform:cold_coverage')
    try:
        run, created = run_transfer(data_version=dv, demand_version_id=request.POST.get('demand_version') or None,
                                    stage=request.POST.get('stage') or None)
        if created:
            messages.success(request, f'已生成低温调拨计算批次 #{run.pk}（阶段 {run.stage}）。')
        else:
            messages.info(request, f'相同输入已存在调拨计算批次 #{run.pk}，沿用原计算结果。')
    except (TransferInputError, TransferStateError) as exc:
        messages.error(request, f'调拨计算失败：{exc}')
    return redirect(back + (('&' if '?' in back else '?') + f'version={dv.pk}' if dv else ''))


@require_GET
def batches(request):
    _active(request, 'cold-batches')
    dv, versions = _selected_version(request)
    ctx = _ctx(request, dv, versions, 'cold-batches', '批次库存可用性及风险分析')
    if not ctx['result'] and dv:
        inputs = load_transfer_inputs(data_version=dv)
        rows = []
        for b in sorted(inputs['batches'], key=lambda x: (x.node.code, x.sku.code, x.expiry_date)):
            rows.append({'node_code': b.node.code, 'sku_code': b.sku.code, 'batch_no': b.batch_no,
                         'qty': dstr(b.qty), 'reserved_qty': dstr(b.reserved_qty), 'frozen_qty': dstr(b.frozen_qty),
                         'net_available': dstr(max(Decimal('0'), b.qty - b.reserved_qty - b.frozen_qty)),
                         'release_status': b.release_status, 'expiry_date': b.expiry_date.isoformat(),
                         'temp_zone': b.temp_zone, 'risk': '未运行'})
        ctx['batch_rows'] = rows
    else:
        ctx['batch_rows'] = (ctx['result'] or {}).get('batches', [])
    if dv:
        cutoff = timezone.localdate(dv.decision_cutoff) if dv.decision_cutoff else dv.cycle_start
        inventory = {(b.node.code, b.sku.code, b.batch_no): b for b in
                     dv.batch_inventories.select_related('node', 'sku')}
        allocated = Counter()
        result = ctx['result'] or {}
        for s in result.get('suggestions', []):
            allocated[s['source_code'], s['sku_code'], s['batch_no']] += Decimal(s['qty'])
        for row in ctx['batch_rows']:
            key = row['node_code'], row['sku_code'], row['batch_no']
            batch = inventory[key]
            if cutoff:
                row['age'] = (cutoff - batch.production_date).days
            if result:
                local = Decimal(result['existing_batch_usage'].get(str(batch.pk), '0'))
                row.update(local=local, allocated=allocated[key],
                           balance=Decimal(row['net_available']) - local - allocated[key])
    sku = request.GET.get('batch_sku')
    if sku:
        ctx['batch_rows'] = [b for b in ctx['batch_rows'] if b['sku_code'] == sku]
    return render(request, 'portal/cold_batches.html', ctx)


@require_GET
def sources(request):
    _active(request, 'cold-sources')
    dv, versions = _selected_version(request)
    ctx = _ctx(request, dv, versions, 'cold-sources', '双来源分货建议')
    ctx['suggestions'] = list((ctx['run'].suggestions.select_related('zone', 'sku', 'source_node', 'target_node', 'route', 'trip').order_by('pk'))
                              if ctx['run'] and not ctx['stale'] else [])
    return render(request, 'portal/cold_sources.html', ctx)


@require_GET
def shared(request):
    _active(request, 'cold-shared')
    dv, versions = _selected_version(request)
    ctx = _ctx(request, dv, versions, 'cold-shared', '多战区共享库存分配明细')
    groups = {}
    if ctx['run'] and not ctx['stale']:
        for s in ctx['run'].suggestions.select_related('zone', 'sku', 'source_node', 'target_node', 'trip', 'route'):
            key = (s.source_node.code if s.source_node else '', s.batch_no, s.sku.code)
            g = groups.setdefault(key, {'source': key[0], 'batch_no': key[1], 'sku': key[2], 'total': Decimal('0'), 'rows': []})
            g['total'] += s.qty
            g['rows'].append(s)
        for t in (ctx['result'] or {}).get('targets', []):
            pass
    ctx['groups'] = [groups[k] for k in sorted(groups)]
    ctx['target_rows'] = (ctx['result'] or {}).get('targets', [])
    return render(request, 'portal/cold_shared.html', ctx)


@require_GET
def trips(request):
    _active(request, 'cold-trips')
    dv, versions = _selected_version(request)
    ctx = _ctx(request, dv, versions, 'cold-trips', '路线及车次装载分析')
    ctx['trip_loads'] = (ctx['result'] or {}).get('trip_loads', [])
    return render(request, 'portal/cold_trips.html', ctx)


@require_GET
def alternatives(request):
    _active(request, 'cold-alternatives')
    dv, versions = _selected_version(request)
    ctx = _ctx(request, dv, versions, 'cold-alternatives', '拼车/直发/中转方案对比')
    ctx['alternatives'] = (ctx['result'] or {}).get('alternatives', [])
    return render(request, 'portal/cold_alternatives.html', ctx)


@require_GET
def exceptions(request):
    _active(request, 'cold-exceptions')
    dv, versions = _selected_version(request)
    ctx = _ctx(request, dv, versions, 'cold-exceptions', '动态改派及异常原因')
    ctx['exceptions_rows'] = (ctx['result'] or {}).get('exceptions', [])
    return render(request, 'portal/cold_exceptions.html', ctx)


@require_GET
def results(request):
    _active(request, 'cold-results')
    dv, versions = _selected_version(request)
    ctx = _ctx(request, dv, versions, 'cold-results', '调拨结果确认及导出')
    ctx['suggestions'] = list(ctx['run'].suggestions.select_related('zone', 'sku', 'source_node', 'target_node', 'route', 'trip').order_by('pk')) if ctx['run'] and not ctx['stale'] else []
    ctx['adjustments'] = list(ctx['run'].adjustments.select_related('suggestion').order_by('-pk')) if ctx['run'] and not ctx['stale'] else []
    ctx['trips_all'] = list(TransportTrip.objects.filter(data_version=dv).select_related('route', 'vehicle').order_by('trip_code')) if dv else []
    return render(request, 'portal/cold_results.html', ctx)


@require_GET
def run_export(request, pk):
    run = get_object_or_404(TransferRun.objects.select_related('data_version', 'selected_demand_version'), pk=pk)
    if is_transfer_stale(run):
        return HttpResponse('该调拨运行已过期，不允许导出旧结果作为当前方案。', status=409, content_type='text/plain; charset=utf-8')
    data = build_transfer_run_xlsx(run)
    resp = HttpResponse(data, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="dev03_transfer_run_{pk}.xlsx"'
    resp['Cache-Control'] = 'no-store'
    return resp


@require_POST
def confirm(request):
    run = get_object_or_404(TransferRun.objects.select_related('data_version', 'parent_run'), pk=request.POST.get('run_id'))
    try:
        confirm_transfer_run(run)
        messages.success(request, f'调拨计算批次 #{run.pk} 已完成模拟确认（不代表真实下单、锁库或发运）。')
    except TransferStateError as exc:
        messages.error(request, str(exc))
    return redirect(reverse('platform:cold_results') + f'?version={run.data_version_id}')


@require_POST
def adjust(request):
    run = get_object_or_404(TransferRun.objects.select_related('data_version'), pk=request.POST.get('run_id'))
    sug = get_object_or_404(TransferSuggestion, pk=request.POST.get('suggestion_id'))
    data = {'action': request.POST.get('action') or '调整方案'}
    if request.POST.get('qty'):
        data['qty'] = request.POST.get('qty')
    if request.POST.get('batch_no'):
        data['batch_no'] = request.POST.get('batch_no')
    if request.POST.get('trip_id'):
        data['trip_id'] = request.POST.get('trip_id')
    try:
        adj = apply_transfer_adjustment(run, sug, data, request.POST.get('reason', ''))
        messages.success(request, f'已记录调拨调整 #{adj.pk}，生成新的可追溯计算批次 #{adj.run_id}；原计算批次 #{run.pk} 保持不变。')
        return redirect(reverse('platform:cold_results') + f'?version={run.data_version_id}&run={adj.run_id}')
    except (TransferStateError, TransferInputError, ValueError, Exception) as exc:
        messages.error(request, f'调整失败：{exc}')
    return redirect(reverse('platform:cold_results') + f'?version={run.data_version_id}&run={run.pk}')


@require_GET
def compare(request):
    _active(request, 'cold-compare')
    resolve_version(request, 'B')
    codes = list(DataVersion.objects.filter(is_reference=False, simulation_code__startswith='CASE-B')
                 .values_list('simulation_code', flat=True).distinct().order_by('simulation_code'))
    selected = request.GET.get('case') or (codes[0] if codes else '')
    entries = []
    for code in codes:
        if code != selected:
            continue
        for ver in ('V0', 'V1', 'V2'):
            dv = DataVersion.objects.filter(simulation_code=code, simulation_version=ver).select_related('scenario').order_by('-pk').first()
            if not dv:
                continue
            run = latest_transfer_run(dv)
            if run:
                run.stale = is_transfer_stale(run)
            entries.append({'version': ver, 'dv': dv, 'run': run, 'stale': bool(run and run.stale),
                            'rec': (run.result or {}).get('reconciliation', {}) if run else {}})
    return render(request, 'portal/cold_compare.html', {'nav_code': 'cold-compare', 'title': '低温方案对比',
                                                        'cases': codes, 'selected_case': selected, 'entries': entries})


@require_POST
def compare_run(request):
    code = request.POST.get('case') or ''
    versions = list(DataVersion.objects.filter(simulation_code=code, is_reference=False).order_by('simulation_version'))
    ok = 0; errs = []
    for dv in versions:
        try:
            run_transfer(data_version=dv); ok += 1
        except Exception as exc:  # noqa: BLE001
            errs.append(f'{dv.simulation_version}: {exc}')
    if ok:
        messages.success(request, f'案例 {code} 已重算 {ok} 个版本（V2 使用自身结构化输入重新计算）。')
    if errs:
        messages.error(request, '部分版本失败：' + '；'.join(errs[:3]))
    return redirect(reverse('platform:cold_compare') + f'?case={code}')


def _editable(dv):
    return bool(dv and dv.scenario_id and dv.demo_rules_enabled and dv.simulation_version != 'V0'
                and not dv.simulation_code.startswith('DEMO-RICH-')
                and ZoneDemandTarget.objects.filter(data_version=dv).exists())


def _bump(dv):
    dv.revision = (dv.revision or 1) + 1
    dv.save(update_fields=['revision'])


@require_GET
def workspace(request):
    _active(request, 'cold-workspace')
    dv = resolve_version(request, 'B')
    versions = current_group_versions('B')
    if dv is not None and all(v.pk != dv.pk for v in versions):
        versions = versions + [dv]
    ctx = {'nav_code': 'cold-workspace', 'title': '低温计划工作区', 'dv': dv, 'versions': versions,
           'editable': _editable(dv), 'version_query': f'?version={dv.pk}' if dv else '',
           'compare_url': decision_compare_url(dv) if dv else None}
    if dv:
        ctx['targets'] = list(ZoneDemandTarget.objects.filter(data_version=dv).select_related('demand_version', 'zone', 'target_node', 'sku').order_by('zone__code', 'sku__code'))
        ctx['batches'] = list(WarehouseBatchInventory.objects.filter(data_version=dv).select_related('node', 'sku').order_by('node__code', 'sku__code', 'batch_no'))
        ctx['trips'] = list(TransportTrip.objects.filter(data_version=dv).select_related('route', 'vehicle').order_by('trip_code'))
        ctx['vehicle_overrides'] = {o.vehicle_id: o for o in ScenarioVehicleOverride.objects.filter(data_version=dv)}
        ctx['vehicles'] = list(Vehicle.objects.all().order_by('code'))
        ctx['history'] = []
        for r in TransferRun.objects.filter(data_version=dv).select_related('parent_run').order_by('-pk')[:10]:
            r.stale = is_transfer_stale(r); ctx['history'].append(r)
        latest = latest_transfer_run(dv)
        if latest:
            latest.stale = is_transfer_stale(latest)
        ctx['latest_run'] = latest
        if latest is None:
            ctx['calc_text'], ctx['calc_class'] = '未计算', 'gray'
        elif latest.stale:
            ctx['calc_text'], ctx['calc_class'] = '计算已过期，请重新计算', 'warn'
        else:
            ctx['calc_text'], ctx['calc_class'] = '计算完成', 'ok'
        ctx['can_confirm'] = bool(ctx['editable'] and latest and not latest.stale and latest.status == '草稿')
        ctx['can_export'] = bool(latest and not latest.stale)
        ctx['source_dv'] = dv.source
        ctx['chain_domain'] = '低温供应计划'
    return render(request, 'portal/cold_workspace.html', ctx)


@require_POST
def workspace_apply(request):
    dv = DataVersion.objects.filter(pk=request.POST.get('version'), is_reference=False).select_related('scenario').first() if str(request.POST.get('version') or '').isdigit() else None
    if dv is None:
        messages.error(request, '数据版本不存在')
        return redirect('platform:cold_workspace')
    if chain_of_version(dv) != 'B':
        messages.error(request, '当前数据版本不属于低温供应计划业务域，禁止在本工作区调整。')
        return redirect(reverse('platform:cold_workspace'))
    set_selected_version(request, dv)
    back = reverse('platform:cold_workspace') + f'?version={dv.pk}'
    if not _editable(dv):
        messages.error(request, '当前方案为只读，请创建模拟方案后进行调整。')
        return redirect(back)
    action = request.POST.get('action') or ''
    try:
        from django.utils import timezone
        if action == 'target_edit':
            t = ZoneDemandTarget.objects.get(pk=request.POST.get('target_id'), data_version=dv)
            qty = Decimal((request.POST.get('target_qty') or '').strip())
            if qty < 0 or qty != qty.to_integral_value():
                raise ValueError('目标数量必须为非负整数箱')
            t.target_qty = qty; t.demand_qty = qty
            if request.POST.get('due_time'):
                dtv = datetime.strptime(request.POST.get('due_time').strip(), '%Y-%m-%d %H:%M')
                t.due_time = timezone.make_aware(dtv, timezone.get_current_timezone())
            if request.POST.get('priority'):
                t.priority = int(request.POST.get('priority'))
            t.save(); _bump(dv)
            messages.success(request, f'已保存战区目标：{t.zone.code}/{t.sku.code} 目标 {qty} 箱；旧调拨运行已失效（修订号 {dv.revision}）。')
        elif action == 'batch_edit':
            b = WarehouseBatchInventory.objects.get(pk=request.POST.get('batch_id'), data_version=dv)
            qty = Decimal((request.POST.get('qty') or '').strip()); res = Decimal((request.POST.get('reserved_qty') or '0').strip())
            frozen = Decimal((request.POST.get('frozen_qty') or '0').strip())
            if qty < 0 or res < 0 or frozen < 0 or res + frozen > qty:
                raise ValueError('批次数量/预占/冻结不合法')
            b.qty = qty; b.reserved_qty = res; b.frozen_qty = frozen
            status = request.POST.get('release_status')
            if status in ('已放行', '待放行', '未放行'):
                b.release_status = status
            for fld, key in [('expected_release_time', 'expected_release_time'), ('actual_release_time', 'actual_release_time')]:
                if key in request.POST:
                    raw = (request.POST.get(key) or '').strip()
                    if raw:
                        setattr(b, fld, timezone.make_aware(datetime.strptime(raw, '%Y-%m-%d %H:%M'), timezone.get_current_timezone()))
            b.save(); _bump(dv)
            messages.success(request, f'已保存批次 {b.batch_no} 数量/放行信息（修订号 {dv.revision}）。')
        elif action == 'trip_edit':
            tr = TransportTrip.objects.get(pk=request.POST.get('trip_id'), data_version=dv)
            tr.enabled = request.POST.get('enabled') == '1'
            st = request.POST.get('status')
            if st in ('正常', '停用', '取消'):
                tr.status = st
            for fld, key in [('occupied_kg', 'occupied_kg'), ('occupied_m3', 'occupied_m3'), ('transit_hours', 'transit_hours'), ('capacity_kg', 'capacity_kg'), ('capacity_m3', 'capacity_m3')]:
                if request.POST.get(key) not in (None, ''):
                    val = Decimal(request.POST.get(key).strip())
                    if val < 0:
                        raise ValueError('数值不能为负')
                    setattr(tr, fld, val)
            for fld, key in [('receive_window_start', 'receive_window_start'), ('receive_window_end', 'receive_window_end'),
                             ('depart_time', 'depart_time'), ('arrival_time', 'arrival_time')]:
                if request.POST.get(key):
                    setattr(tr, fld, timezone.make_aware(datetime.strptime(request.POST.get(key).strip(), '%Y-%m-%d %H:%M'), timezone.get_current_timezone()))
            if tr.receive_window_end <= tr.receive_window_start or tr.arrival_time <= tr.depart_time:
                raise ValueError('车次时间窗/发车到达时间不合法')
            tr.save(); _bump(dv)
            messages.success(request, f'已保存车次 {tr.trip_code} 状态/容量/时窗/中转时间（修订号 {dv.revision}）。')
        elif action == 'vehicle_edit':
            v = Vehicle.objects.get(pk=request.POST.get('vehicle_id'))
            enabled = request.POST.get('enabled') == '1'
            ScenarioVehicleOverride.objects.update_or_create(
                data_version=dv, vehicle=v, defaults={'enabled': enabled, 'note': '低温工作区场景级车辆覆盖'})
            _bump(dv)
            messages.success(request, f'已保存场景级车辆启用状态：{v.code}={enabled}（仅当前数据版本，不覆盖全局主数据；修订号 {dv.revision}）。')
        else:
            raise ValueError('未知动作')
    except Exception as exc:  # noqa: BLE001
        messages.error(request, f'保存失败：{exc}')
    return redirect(back)


@require_POST
def workspace_recompute(request):
    dv = DataVersion.objects.filter(pk=request.POST.get('version'), is_reference=False).first() if str(request.POST.get('version') or '').isdigit() else None
    if dv is None:
        messages.error(request, '数据版本不存在')
        return redirect('platform:cold_workspace')
    if chain_of_version(dv) != 'B':
        messages.error(request, '当前数据版本不属于低温供应计划业务域，禁止重新计算。')
        return redirect('platform:cold_workspace')
    set_selected_version(request, dv)
    try:
        run, created = run_transfer(data_version=dv)
        messages.success(request, f'已重新计算低温调拨：计算批次 #{run.pk}（{"新建" if created else "沿用原结果"}），旧计算批次保留并标记过期。')
    except Exception as exc:  # noqa: BLE001
        messages.error(request, f'重新计算失败：{exc}')
    return redirect(reverse('platform:cold_workspace') + f'?version={dv.pk}')
