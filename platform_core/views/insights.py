"""DEV-04B 专业业务界面：矩阵、热力图、甘特图、冷链接口与决策对比（全部读取真实 Run）。"""
from datetime import date, timedelta
from decimal import Decimal
from django.shortcuts import render, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.timezone import localtime
from django.contrib import messages
from django.views.decorators.http import require_GET
from ..services.plan_engine import current_chain, stale_for_display as is_stale
from ..models import DataVersion, PlanRun, TransferRun, PlanResult, SemiBatchPlan, ProductionCalendar, WarehouseBatchInventory
from ..services.plan_engine import latest_run, load_scenario_inputs, load_rule_set, compute_capacity_load, to_dec, dstr
from ..services.transfer_engine import latest_transfer_run, is_transfer_stale, load_transfer_inputs
from ..business_context import (
    chain_of_version, current_group_versions, resolve_version, version_group_options,
    comparison_source, global_context_version, decision_compare_url, is_rich,
)


def _versions():
    return DataVersion.objects.filter(is_reference=False).select_related('scenario').order_by('pk')


def _chain_of(dv):
    return chain_of_version(dv)


def _persist_version(request, dv):
    if dv is not None:
        from ..business_context import set_selected_version
        set_selected_version(request, dv)


def _dv(request, cold=False):
    qs = _versions()
    if cold is None:
        raw0 = request.GET.get('version') or request.POST.get('version') or ''
        cand0 = qs.filter(pk=raw0).first() if str(raw0).isdigit() else None
        if cand0 is not None:
            chain = chain_of_version(cand0)
        else:
            chain = 'B' if request.GET.get('chain') == 'B' else 'A'
    else:
        chain = 'B' if cold else 'A'
    raw = request.GET.get('version') or request.POST.get('version') or ''
    if str(raw).isdigit():
        cand = qs.filter(pk=raw).first()
        if cand is not None and chain_of_version(cand) != chain:
            messages.warning(request, '所选数据版本不适用于当前业务链，已切换到适用版本')
    dv = resolve_version(request, chain)
    allowed = version_group_options(chain, dv) if dv is not None else current_group_versions(chain)
    return dv, allowed


def _base(ctx, dv, versions, nav, title):
    ctx.update({'dv': dv, 'versions': [v for v in versions if v.simulation_code or v.is_reference is False], 'nav_code': nav, 'title': title,
                'version_query': f'?version={dv.pk}' if dv else ''})
    return ctx


def _period_key(day, gran):
    if gran == '日': return day.isoformat()
    if gran == '周':
        y, w, _ = day.isocalendar(); return f'{y}-W{w:02d}'
    return day.strftime('%Y-%m')


@require_GET
def workbench(request):
    ver, versions = _dv(request, cold=None)
    chain = _chain_of(ver) if ver else 'A'
    sop, mps, daily = current_chain(ver) if ver and chain == 'A' else (None, None, None)
    trun = latest_transfer_run(ver) if (ver and chain == 'B') else None
    if trun: trun.stale = is_transfer_stale(trun)
    valid = lambda r: bool(r and not r.stale)
    sop_ok, mps_ok, daily_ok, tr_ok = valid(sop), valid(mps), valid(daily), valid(trun)
    sres = sop.result if sop_ok else {}; mres = mps.result if mps_ok else {}; dres = daily.result if daily_ok else {}
    tres = trun.result if tr_ok else {}
    gm = {m['label']: m['value'] for m in (dres.get('gross_fulfillment_metrics') or [])}
    tm = {m['label']: m['value'] for m in (tres.get('metrics') or [])}
    sraw = sres.get('raw', {}) or {}
    mraw = mres.get('raw', {}) or {}
    frozen_total = sum((to_dec(e.get('qty')) for e in mres.get('frozen_supply', []) if e.get('counted')), Decimal('0'))
    kpi = {}; kpi_cards = []; risks = []; risk_items = []; quick_links = []
    if chain == 'A':
        ontime_v = gm.get('按期满足量（全需求口径）', '—')
        rate_txt = '—'
        if daily_ok and sop_ok and sraw.get('total_demand') and gm.get('按期满足量（全需求口径）') is not None and Decimal(sraw['total_demand']) > 0:
            rate_txt = f"{(Decimal(gm['按期满足量（全需求口径）']) / Decimal(sraw['total_demand']) * 100).quantize(Decimal('0.01'))}%"
        kpi = {
            'demand': sraw.get('total_demand', '—') if sop_ok else '—',
            'existing': sraw.get('total_covered', '—') if sop_ok else '—',
            'net': sraw.get('total_gap', '—') if sop_ok else '—',
            'frozen': dstr(frozen_total) if mps_ok else '—',
            'planned': mraw.get('planned_total', '—') if mps_ok else '—',
            'ontime': ontime_v, 'rate': rate_txt,
            'delayed': gm.get('延期可满足量（全需求口径）', '—'), 'unmet': gm.get('最终未满足量（全需求口径）', '—'),
        }
        try:
            a_unmet_risk = daily_ok and Decimal(str(gm.get('最终未满足量（全需求口径）', '0'))) > 0
        except Exception:
            a_unmet_risk = False
        kpi_cards = [
            {'label': '总需求', 'value': kpi['demand'], 'sub': '全需求口径（箱）', 'risk': False},
            {'label': '既有供给 / 排产前净需求', 'value': f"{kpi['existing']} / {kpi['net']}", 'sub': '既有覆盖 / 排产前净需求（箱）', 'risk': False},
            {'label': '冻结供给 / 新增排产', 'value': f"{kpi['frozen']} / {kpi['planned']}", 'sub': '冻结有效供给 / 新增计划（箱）', 'risk': False},
            {'label': '预计按期满足', 'value': kpi['ontime'], 'sub': '按全需求口径（箱）', 'risk': False},
            {'label': '预计按期保供率', 'value': rate_txt, 'sub': '按期满足 / 总需求', 'risk': False},
            {'label': '延期 / 最终未满足', 'value': f"{kpi['delayed']} / {kpi['unmet']}", 'sub': '延期可满足 / 最终未满足（箱）', 'risk': a_unmet_risk},
        ]
        if not sop_ok: risks.append('S&OP 尚未计算或已过期，供需平衡结论不可用')
        if not mps_ok: risks.append('MPS 尚未计算或已过期，排产与产能结论不可用')
        if not daily_ok: risks.append('日计划尚未计算或已过期，按期满足与工厂排产结论不可用')
        if not (sop_ok and mps_ok and daily_ok):
            risk_items.append({'category': '计划进度', 'text': '当前方案部分计划环节未计算或计算结果已过期，请重新计算。'})
        if mps_ok:
            gaps = mres.get('remaining_gaps') or []
            if gaps:
                gap_sum = sum((to_dec(g.get('gap_qty')) for g in gaps), Decimal('0'))
                risk_items.append({'category': '生产计划缺口', 'text': f"剩余未安排缺口 {dstr(gap_sum)} 箱，涉及 {len(gaps)} 个缺口日期记录。"})
                reasons_text = '；'.join(g.get('reason', '') for g in gaps)
                if '包材' in reasons_text or '物料' in reasons_text:
                    risk_items.append({'category': '物料短缺', 'text': '部分缺口由关键包材可用量/批次到货时间限制导致。'})
                if any(k in reasons_text for k in ('产能', '产线', '资格', '可用时间窗', '半成品', '起做量')):
                    risk_items.append({'category': '产能或资格受限', 'text': '部分缺口由产线产能、资格、最小起做量或共享半成品时间窗限制导致。'})
            for mat in (mres.get('material_summary') or []):
                if to_dec(mat.get('remaining')) <= 0:
                    risk_items.append({'category': '物料短缺', 'text': f"{mat.get('factory_code', '')} / {mat.get('material_code', '')} 关键包材结余为 0。"})
            if mraw.get('extra_production', '0') not in ('0', 0, '0.00'):
                risk_items.append({'category': '生产计划缺口', 'text': f"最小起做量产生额外生产库存 {mraw.get('extra_production')} 箱，请关注供需覆盖。"})
        if daily_ok:
            risky_release = [r for r in (dres.get('rows') or []) if r.get('release_status') == '未放行']
            if risky_release:
                risk_items.append({'category': '质量放行风险', 'text': f"{len(risky_release)} 条计划产出尚未获得预计放行时间，不可提前抵扣需求。"})
        valid_runs_text = bool(sop_ok or mps_ok or daily_ok)
        quick_links = [
            ('S&OP矩阵', reverse('platform:insights_sop_matrix') + f'?version={ver.pk}' if ver else '#'),
            ('主生产计划', reverse('platform:insights_mps_matrix') + f'?version={ver.pk}' if ver else '#'),
            ('产能分析', reverse('platform:insights_capacity_heat') + f'?version={ver.pk}' if ver else '#'),
            ('工厂排产', reverse('platform:insights_gantt') + f'?version={ver.pk}' if ver else '#'),
            ('物料齐套与放行', reverse('platform:insights_material_release') + f'?version={ver.pk}' if ver else '#'),
        ]
    else:
        rec = tres.get('reconciliation', {}) or {}
        spot = Decimal('0'); transit = Decimal('0'); direct = Decimal('0')
        for t in tres.get('targets', []):
            for d in t.get('existing_detail', []):
                q = to_dec(d.get('qty'))
                if d.get('source_type') == '本地库存': spot += q
                elif '在途' in d.get('source_type', ''): transit += q
                elif '直发' in d.get('source_type', ''): direct += q
        existing = spot + transit + direct
        rate_raw = tm.get('按期满足率(%)', rec.get('satisfaction_rate', '—'))
        rate_txt = f'{rate_raw}%' if rate_raw not in ('—', '', None) and not str(rate_raw).endswith('%') else (rate_raw or '—')
        new_delayed = tm.get('延期新增覆盖', rec.get('new_delayed', '—'))
        kpi = {
            'target': tm.get('总需求/阶段目标', rec.get('total_target', '—')),
            'spot': dstr(spot), 'valid': dstr(transit + direct), 'existing': dstr(existing),
            'net': tm.get('调拨前净需求', rec.get('pre_net_requirement', '—')),
            'new_transfer': tm.get('可执行调拨量', rec.get('suggested_total', '—')),
            'rate': rate_txt,
            'gap': tm.get('最终未满足量', rec.get('final_unmet', '—')),
            'delayed': new_delayed,
        }
        try:
            b_unmet_risk = tr_ok and Decimal(str(rec.get('final_unmet', kpi['gap']) or '0')) > 0
        except Exception:
            b_unmet_risk = False
        kpi_cards = [
            {'label': '阶段目标', 'value': kpi['target'], 'sub': '阶段保供目标（箱）', 'risk': False},
            {'label': '既有覆盖', 'value': kpi['existing'], 'sub': f'本地合格现货 {kpi["spot"]} · 有效在途 {dstr(transit)} · 有效直发 {dstr(direct)}（箱）', 'risk': False},
            {'label': '调拨前净需求', 'value': kpi['net'], 'sub': '阶段目标 - 既有按期覆盖（箱）', 'risk': False},
            {'label': '新增调拨', 'value': kpi['new_transfer'], 'sub': '可执行调拨建议（箱）', 'risk': False},
            {'label': '预计按期保供率', 'value': rate_txt, 'sub': '按期满足 / 阶段目标', 'risk': False},
            {'label': '延期 / 最终未满足', 'value': f"{kpi['delayed']} / {kpi['gap']}", 'sub': '延期新增调拨 / 最终未满足（箱）', 'risk': b_unmet_risk},
        ]
        if not tr_ok: risks.append('低温调拨计划尚未计算或计算结果已过期，保供结论不可用')
        if not tr_ok:
            risk_items.append({'category': '计划进度', 'text': '当前方案低温调拨尚未计算或计算结果已过期，请重新计算。'})
        if tr_ok:
            if rec.get('final_unmet') not in ('0', 0, '0.00', None, '—'):
                risk_items.append({'category': '调拨缺口', 'text': f"最终未满足/剩余缺口 {rec.get('final_unmet')} 箱。"})
            grouped = {}
            for e in (tres.get('exceptions') or []):
                code = e.get('reason_code') or ''
                if not code: continue
                g = grouped.setdefault(code, {'count': 0, 'text': e.get('reason_text') or code})
                g['count'] += 1
            cat_map = {
                'EX_CAPACITY': '车辆/车次异常', 'EX_VEHICLE_DISABLED': '车辆/车次异常', 'EX_VEHICLE_OVERLAP': '车辆/车次异常',
                'EX_TRANSIT_CONNECTION': '中转衔接异常', 'EX_RECEIVE_WINDOW': '收货时窗异常',
                'EX_TEMP_ZONE': '批次温区异常', 'EX_SHELF_LIFE': '批次货龄异常', 'EX_BATCH_NOT_RELEASED': '批次放行异常',
                'EX_INSUFFICIENT_SUPPLY': '批次或货源异常', 'EX_SOURCE_NO_STOCK': '批次或货源异常',
            }
            for code, info in list(grouped.items())[:6]:
                if code in ('EX_ROUTE_SCOPE', 'EX_NO_FEASIBLE_TRIP'): continue
                risk_items.append({'category': cat_map.get(code, '车次/方案异常'), 'text': f"{info['text']}（{info['count']} 条）"})
        valid_runs_text = bool(tr_ok)
        quick_links = [
            ('战区保供矩阵', reverse('platform:insights_cold_matrix') + f'?version={ver.pk}' if ver else '#'),
            ('运输计划', reverse('platform:insights_cold_flow') + f'?version={ver.pk}' if ver else '#'),
            ('模拟调整', reverse('platform:cold_workspace') + f'?version={ver.pk}' if ver else '#'),
            ('调拨结果与导出', reverse('platform:cold_results') + f'?version={ver.pk}' if ver else '#'),
        ]
    # 当前方案 V0/V1/V2 指标概览（取当前业务链正式版本组，基于真实有效结果，不静默替换过期结果）
    scheme_overview = []
    group = current_group_versions(chain)
    if is_rich(ver):
        group = [v for v in group if v.simulation_code == comparison_source(ver).simulation_code]
    for gdv in group:
        if chain == 'A':
            gs, gmp, gd = current_chain(gdv)
            gs_stale, gmp_stale, gd_stale = (bool(r and r.stale) for r in (gs, gmp, gd))
            g_ok = bool(gs and gmp and gd and not (gs_stale or gmp_stale or gd_stale))
            gm2 = {m['label']: m['value'] for m in (gd.result.get('gross_fulfillment_metrics') or [])} if (gd and not gd_stale) else {}
            g_demand = (gs.result.get('raw', {}).get('total_demand', '—') if gs and not gs_stale else '—')
            g_ontime = gm2.get('按期满足量（全需求口径）', '—')
            g_rate = '—'
            try:
                if g_ok and Decimal(str(g_demand)) > 0 and g_ontime not in ('—', None):
                    g_rate = f"{(Decimal(str(g_ontime)) / Decimal(str(g_demand)) * 100).quantize(Decimal('0.01'))}%"
            except Exception:
                pass
            g_unmet = gm2.get('最终未满足量（全需求口径）', '—')
            scheme_overview.append({
                'dv': gdv, 'version': gdv.simulation_version, 'status': ('计算完成' if g_ok else ('计算已过期' if (gs or gmp or gd) else '未计算')),
                'status_class': ('ok' if g_ok else ('warn' if (gs or gmp or gd) else 'gray')),
                'demand': g_demand, 'ontime': g_ontime, 'unmet': g_unmet, 'rate': g_rate,
                'risk': bool(g_ok and g_unmet not in ('—', None) and Decimal(str(g_unmet)) > 0),
            })
        else:
            gr = latest_transfer_run(gdv)
            g_stale = bool(gr and is_transfer_stale(gr))
            grec = (gr.result.get('reconciliation') or {}) if (gr and not g_stale) else {}
            b_rate = '—'
            if gr and not g_stale and grec.get('satisfaction_rate') not in (None, '—'):
                try:
                    b_rate = f"{Decimal(str(grec.get('satisfaction_rate'))).quantize(Decimal('0.01'))}%"
                except Exception:
                    b_rate = f"{grec.get('satisfaction_rate')}%"
            b_unmet = grec.get('final_unmet', '—')
            scheme_overview.append({
                'dv': gdv, 'version': gdv.simulation_version,
                'status': ('计算完成' if (gr and not g_stale) else ('计算已过期' if gr else '未计算')),
                'status_class': ('ok' if (gr and not g_stale) else ('warn' if gr else 'gray')),
                'demand': grec.get('total_target', '—'), 'ontime': grec.get('on_time_satisfied', '—'), 'unmet': b_unmet, 'rate': b_rate,
                'risk': bool(gr and not g_stale and b_unmet not in ('—', None) and Decimal(str(b_unmet)) > 0),
            })
    from ..business_context import CURRENT_GROUP_CODES
    formal_codes = CURRENT_GROUP_CODES['A'] + CURRENT_GROUP_CODES['B']
    formal_map = {v.code: v for v in DataVersion.objects.filter(is_reference=False, code__in=formal_codes).select_related('scenario')}
    formal_versions = [formal_map[c] for c in formal_codes if c in formal_map]
    if is_rich(ver):
        formal_versions = current_group_versions('A') + current_group_versions('B')
        for version in formal_versions:
            version.compare_url = decision_compare_url(version)
    compare_case = (ver.simulation_code if ver and (ver.simulation_code or '').startswith(('MASTER-', 'CASE-')) else
                    (group[0].simulation_code if group else ('MASTER-A' if chain == 'A' else 'MASTER-B')))
    ctx = _base({}, ver, versions, 'overview', '计划工作台')
    ctx.update({'sop': sop, 'mps': mps, 'daily': daily, 'trun': trun, 'chain': chain, 'kpi': kpi, 'kpi_cards': kpi_cards,
                'kpi_rows': [(c['label'], c['value']) for c in kpi_cards],
                'risks': risks, 'risk_items': risk_items, 'quick_links': quick_links,
                'scheme_overview': scheme_overview, 'formal_versions': formal_versions,
                'compare_chain': chain, 'compare_case': compare_case,
                'compare_url': decision_compare_url(ver) if ver else None,
                'valid_runs_text': valid_runs_text, 'has_any_valid': valid_runs_text,
                'masters': DataVersion.objects.filter(is_reference=False, simulation_code__startswith='MASTER').select_related('scenario').order_by('simulation_code','simulation_version','pk')})
    return render(request, 'portal/insights_workbench.html', ctx)


@require_GET
def sop_matrix(request):
    dv, versions = _dv(request)
    gran = request.GET.get('granularity') or '周'
    if gran not in ('日','周','月'): gran = '周'
    sku_filter = (request.GET.get('sku') or '').strip(); node_filter = (request.GET.get('node') or '').strip()
    run = latest_run(dv, 'S&OP') if dv else None
    stale = bool(run and is_stale(run)); mps = latest_run(dv, 'MPS') if dv else None
    mps_valid = bool(mps and not is_stale(mps))
    daily = latest_run(dv, '日计划') if dv else None
    daily_valid = bool(daily and not is_stale(daily))
    if is_rich(dv):
        mps_valid = bool(mps_valid and run and run.selected_demand_version_id == mps.selected_demand_version_id)
        daily_valid = bool(daily_valid and mps_valid and daily.source_run_id == mps.pk)
    periods = []; rows = []
    if run and not stale:
        res = run.result; demand_by = {}; gap_by = {}; pre_net_by = {}
        for r in res.get('demand_rows', []):
            if sku_filter and r['sku_code'] != sku_filter: continue
            if node_filter and r['node_code'] != node_filter: continue
            p = _period_key(date.fromisoformat(r['demand_date']), gran)
            demand_by[(r['sku_code'], r['node_code'], p)] = demand_by.get((r['sku_code'], r['node_code'], p), Decimal('0')) + Decimal(r['quantity'])
        for r in res.get('balance_rows', []):
            if sku_filter and r['sku_code'] != sku_filter: continue
            if node_filter and r['node_code'] != node_filter: continue
            p = _period_key(date.fromisoformat(r['gap_date']), gran)
            gap_by[(r['sku_code'], r['node_code'], p)] = gap_by.get((r['sku_code'], r['node_code'], p), Decimal('0')) + Decimal(r['gap_qty'])
            d = Decimal(r.get('demand_qty') or '0'); g = Decimal(r.get('gap_qty') or '0')
            pre_net_by[(r['sku_code'], r['node_code'], p)] = pre_net_by.get((r['sku_code'], r['node_code'], p), Decimal('0')) + max(Decimal('0'), d - Decimal(r.get('covered_qty') or '0'))
        periods = sorted({k[2] for k in demand_by} | {k[2] for k in gap_by})
        spot_by = {}; confirmed_by = {}; planned_by = {}; frozen_by = {}; unmet_by = {}
        for s in res.get('supply_detail', []):
            if not s.get('available_date'): continue
            p = _period_key(date.fromisoformat(s['available_date']), gran)
            if s.get('supply_type') == '现货':
                spot_by[(s['sku_code'], p)] = spot_by.get((s['sku_code'], p), Decimal('0')) + Decimal(s['quantity'])
            else:
                confirmed_by[(s['sku_code'], p)] = confirmed_by.get((s['sku_code'], p), Decimal('0')) + Decimal(s['quantity'])
        gross_by = {}
        if daily_valid:
            for gr in (daily.result.get('gross_fulfillment') or []):
                p = _period_key(date.fromisoformat(gr['demand_date']), gran)
                k = (gr['sku_code'], gr.get('node_code'), p)
                g = gross_by.setdefault(k, {'on_time': Decimal('0'), 'delayed': Decimal('0'), 'unmet': Decimal('0')})
                g['on_time'] += Decimal(gr.get('on_time_qty') or '0')
                g['delayed'] += Decimal(gr.get('delayed_qty') or '0')
                g['unmet'] += Decimal(gr.get('unmet_qty') or '0')
        if mps_valid:
            for a in mps.result.get('allocations', []):
                p = _period_key(date.fromisoformat(a['plan_date']), gran)
                planned_by[(a['sku_code'], p)] = planned_by.get((a['sku_code'], p), Decimal('0')) + Decimal(a['quantity'])
            for e in mps.result.get('frozen_supply', []):
                if e.get('counted'):
                    p = _period_key(date.fromisoformat(e['release_time'][:10]) if e.get('release_time') else date(2026,12,1), gran)
                    frozen_by[(e['sku_code'], p)] = frozen_by.get((e['sku_code'], p), Decimal('0')) + Decimal(e['qty'])
            for g in mps.result.get('remaining_gaps', []):
                p = _period_key(date.fromisoformat(g['gap_date']), gran)
                unmet_by[(g['sku_code'], p)] = unmet_by.get((g['sku_code'], p), Decimal('0')) + Decimal(g['gap_qty'])
        # Weekly opening/ending are point-in-time values (non-additive); map only weekly periods
        wk_open = {}; wk_end = {}
        for w in res.get('weekly_rows', []):
            p = _period_key(date.fromisoformat(w['week_start']), '周')
            wk_open[(w['sku_code'], w['node_code'], p)] = Decimal(w.get('opening_inventory') or '0')
            wk_end[(w['sku_code'], w['node_code'], p)] = Decimal(w.get('ending_inventory') or '0')
        keys = sorted({(k[0], k[1]) for k in demand_by} | {(k[0], k[1]) for k in gap_by})
        for sku, node in keys:
            def per_raw(p):
                d = demand_by.get((sku,node,p), Decimal('0')); pre_gap = gap_by.get((sku,node,p), Decimal('0'))
                spot = spot_by.get((sku,p), Decimal('0')); conf = confirmed_by.get((sku,p), Decimal('0'))
                frz = frozen_by.get((sku,p), Decimal('0')); pl = planned_by.get((sku,p), Decimal('0'))
                pre_net = pre_net_by.get((sku,node,p), pre_gap)
                ontime_supply = spot + conf + frz + pl
                opening = wk_open.get((sku,node,p)) if gran == '周' else None
                ending = wk_end.get((sku,node,p)) if gran == '周' else None
                gvals = gross_by.get((sku,node,p)) if daily_valid else None
                if gvals is not None:
                    on_time_ful = gvals['on_time']; delayed_val = gvals['delayed']; final_unmet = gvals['unmet']
                else:
                    on_time_ful = None; delayed_val = None; final_unmet = None
                rate_pre = ((d - pre_gap) / d * 100).quantize(Decimal('0.01')) if d > 0 else Decimal('0')
                rate_post = (on_time_ful / d * 100).quantize(Decimal('0.01')) if (d > 0 and on_time_ful is not None) else None
                return {'demand': dstr(d), 'spot': dstr(spot), 'confirmed': dstr(conf), 'frozen': dstr(frz), 'pre_net': dstr(pre_net),
                        'planned': dstr(pl), 'ontime_supply': dstr(ontime_supply),
                        'opening': dstr(opening) if opening is not None else '—',
                        'ending': dstr(ending) if ending is not None else '—',
                        'ontime_gap': dstr(pre_gap), 'delayed': dstr(delayed_val) if delayed_val is not None else '—',
                        'final_unmet': dstr(final_unmet) if final_unmet is not None else '—',
                        'ontime_ful': dstr(on_time_ful) if on_time_ful is not None else '—',
                        'rate_pre': f'{rate_pre}%', 'rate_post': f'{rate_post}%' if rate_post is not None else '未计算',
                        'flag_ontime_gap': pre_gap > 0,
                        'flag_delayed': bool(delayed_val is not None and delayed_val > 0),
                        'flag_final_unmet': bool(final_unmet is not None and final_unmet > 0)}
            cells = [per_raw(p) for p in periods]
            def tot(field):
                vals = [Decimal(c[field]) for c in cells if c[field] not in ('—',)]
                return dstr(sum(vals, Decimal('0')))
            tot_d = sum((demand_by.get((sku,node,p), Decimal('0')) for p in periods), Decimal('0'))
            tot_gap = sum((gap_by.get((sku,node,p), Decimal('0')) for p in periods), Decimal('0'))
            unmet_nums = [Decimal(c['final_unmet']) for c in cells if c['final_unmet'] not in ('—',)]
            tot_unmet = sum(unmet_nums, Decimal('0')) if len(unmet_nums) == len(cells) and cells else None
            ontime_nums = [Decimal(c['ontime_ful']) for c in cells if c['ontime_ful'] not in ('—',)]
            tot_ontime = sum(ontime_nums, Decimal('0')) if len(ontime_nums) == len(cells) and cells else None
            rate = ((tot_d - tot_gap) / tot_d * 100).quantize(Decimal('0.01')) if tot_d > 0 else Decimal('0')
            rate_post = ((tot_ontime / tot_d * 100).quantize(Decimal('0.01')) if (tot_ontime is not None and tot_d > 0) else None)
            def line(label, field, total=None, section=False, flag_field=None):
                if section: return {'section': True, 'label': label}
                return {'label': label, 'cells': [{'v': c[field], 'flag': bool(flag_field and c.get(flag_field))} for c in cells], 'total': total if total is not None else tot(field)}
            opening_total = cells[0]['opening'] if cells else '0'; ending_total = cells[-1]['ending'] if cells else '0'
            lines = [line('需求数量', 'demand'), line('现货/期初供给', 'spot'), line('确认供给', 'confirmed'), line('冻结有效供给', 'frozen'),
                     line('排产前净需求', 'pre_net'), line('新增计划生产', 'planned'), line('按期可用计划供给', 'ontime_supply'),
                     {'section': True, 'label': '时点库存余额（周度结转，不可相加）'}, line('期初库存余额', 'opening', opening_total), line('预计期末库存余额', 'ending', ending_total),
                     {'section': True, 'label': '缺口与满足（排产后，全需求口径）'}, line('排产前净需求缺口', 'ontime_gap', flag_field='flag_ontime_gap'),
                     line('延期满足量', 'delayed', flag_field='flag_delayed'), line('最终未满足', 'final_unmet', flag_field='flag_final_unmet'),
                     line('排产前覆盖率（现有供给覆盖/需求）', 'rate_pre', f'{rate}%'),
                     line('预计按期需求满足率（按期满足/需求）', 'rate_post', f'{rate_post}%' if rate_post is not None else '未计算')]
            rows.append({'sku': sku, 'node': node, 'vals': {p: per_raw(p) for p in periods}, 'lines': lines, 'total_demand': dstr(tot_d), 'total_gap': dstr(tot_gap),
                         'final_unmet': dstr(tot_unmet) if tot_unmet is not None else '—', 'rate': dstr(rate),
                         'rate_post': dstr(rate_post) if rate_post is not None else '未计算'})
    raw = (run.result.get('raw', {}) if (run and not stale) else {}) or {}
    try:
        cov_rate = ((Decimal(raw.get('total_covered') or '0') / Decimal(raw.get('total_demand') or '1')) * 100).quantize(Decimal('0.01')) if Decimal(raw.get('total_demand') or '0') > 0 else Decimal('0')
    except Exception:
        cov_rate = Decimal('0')
    ctx = _base({}, dv, versions, 'sop-matrix', 'S&OP供需平衡')
    ctx.update({'run': run, 'stale': stale, 'gran': gran, 'periods': periods, 'rows': rows, 'sku_filter': sku_filter, 'node_filter': node_filter,
                'skus': sorted({r['sku'] for r in rows}), 'nodes': sorted({r['node'] for r in rows}),
                'coverage_rate': f'{cov_rate:.2f}', 'total_covered': raw.get('total_covered', '—'), 'total_demand': raw.get('total_demand', '—'),
                'daily_valid': daily_valid})
    return render(request, 'portal/insights_sop_matrix.html', ctx)


@require_GET
def mps_matrix(request):
    dv, versions = _dv(request)
    run = latest_run(dv, 'MPS') if dv else None
    stale = bool(run and is_stale(run))
    factory_f = request.GET.get('factory') or ''; line_f = request.GET.get('line') or ''; sku_f = request.GET.get('sku') or ''
    dates = []; rows = []
    if run and not stale:
        qs = run.plan_results.select_related('factory', 'line', 'sku').order_by('factory__code','line__code','sku__code','plan_date')
        if factory_f: qs = qs.filter(factory__code=factory_f)
        if line_f: qs = qs.filter(line__code=line_f)
        if sku_f: qs = qs.filter(sku__code=sku_f)
        data = list(qs); dates = sorted({r.plan_date for r in data} | set(ProductionCalendar.objects.filter(data_version=dv).values_list('plan_date', flat=True)))
        if line_f or factory_f:
            dates = sorted({r.plan_date for r in data} | set(ProductionCalendar.objects.filter(data_version=dv).values_list('plan_date', flat=True)))
        agg = {}
        for r in data:
            key = (r.factory.code, r.line.code, r.sku.code)
            agg.setdefault(key, {})
            agg[key][r.plan_date] = agg[key].get(r.plan_date, Decimal('0')) + r.quantity
        for (f,l,s), by in sorted(agg.items()):
            cells = [{'v': dstr(by.get(d, Decimal('0'))), 'nonzero': by.get(d, Decimal('0')) > 0} for d in dates]
            rows.append({'factory': f, 'line': l, 'sku': s, 'cells': cells, 'total': dstr(sum(by.values(), Decimal('0')))})
    frozen = []; gaps = []; gap_total = '0'
    if run and not stale:
        frozen = [e for e in run.result.get('frozen_supply', []) if e.get('counted')]
        gaps = run.result.get('remaining_gaps', [])
        gap_total = dstr(sum((to_dec(g.get('gap_qty')) for g in gaps), Decimal('0')))
    ctx = _base({}, dv, versions, 'mps-matrix', '主生产计划')
    ctx.update({'run': run, 'stale': stale, 'dates': dates, 'rows': rows, 'frozen': frozen, 'gaps': gaps, 'gap_total': gap_total,
                'factory_f': factory_f, 'line_f': line_f, 'sku_f': sku_f,
                'factories': sorted({r['factory'] for r in rows}), 'lines': sorted({r['line'] for r in rows}), 'skus': sorted({r['sku'] for r in rows})})
    return render(request, 'portal/insights_mps_matrix.html', ctx)


@require_GET
def capacity_heat(request):
    dv, versions = _dv(request)
    run = latest_run(dv, 'MPS') if dv else None
    stale = bool(run and is_stale(run))
    rows = []; metrics = []
    if dv and run and not stale:
        try:
            inputs = load_scenario_inputs(data_version=dv); rules = load_rule_set(demo_enabled=inputs['demo_rules_enabled'])
            mps_rows = [{'line_id': r.line_id, 'plan_date': r.plan_date, 'shift_code': r.shift_code, 'sku_id': r.sku_id, 'sku_code': r.sku.code, 'quantity': str(r.quantity)} for r in run.plan_results.select_related('sku')]
            load, _w = compute_capacity_load(inputs, rules, mps_rows, run.result.get('semi_batches', []))
            rows = load['rows']; metrics = load['metrics']
            for r in rows:
                try: r['remaining_hours'] = dstr(max(Decimal('0'), Decimal(r.get('available_hours') or '0') - Decimal(r.get('load_hours') or '0')))
                except Exception: r['remaining_hours'] = '0'
            heat_dates = sorted({r['plan_date'] for r in rows})
            by_line = {}
            for r in rows:
                key = (r.get('factory_code') or '', r.get('line_code') or '')
                by_line.setdefault(key, {'factory': key[0], 'line': key[1], 'cells': {}, 'details': []})
                by_line[key]['cells'][r['plan_date']] = r
                by_line[key]['details'].append(r)
            rows = [{'factory': v['factory'], 'line': v['line'],
                     'cells': [v['cells'].get(d) for d in heat_dates]} for v in by_line.values()]
            ctx_heat_dates = heat_dates
        except Exception as exc:  # noqa: BLE001
            rows = []; metrics = [{'label': '错误', 'value': str(exc)}]; ctx_heat_dates = []
    else:
        ctx_heat_dates = []
    ctx = _base({}, dv, versions, 'capacity-heat', '产能热力')
    ctx.update({'run': run, 'stale': stale, 'rows': rows, 'metrics': metrics, 'heat_dates': ctx_heat_dates})
    return render(request, 'portal/insights_capacity_heat.html', ctx)


@require_GET
def gantt(request):
    dv, versions = _dv(request)
    run = latest_run(dv, '日计划') if dv else None
    stale = bool(run and is_stale(run))
    lanes = []; untimed = []; task_list = []; mode = request.GET.get('date') or ''
    view_mode = request.GET.get('view') or 'gantt'
    if view_mode not in ('gantt', 'list'): view_mode = 'gantt'
    factory_f = request.GET.get('factory') or ''; line_f = request.GET.get('line') or ''
    days = []; dates = []; factories = []; lines = []
    if run and not stale:
        rows = list(run.plan_results.select_related('factory', 'line', 'sku'))
        semis = list(run.semi_batches.select_related('semi_finished', 'line'))
        dates = sorted({r.plan_date for r in rows} | {b.plan_date for b in semis})
        if mode: dates = [d for d in dates if d.isoformat() == mode]
        factories = sorted({r.factory.code for r in rows})
        lines = sorted({r.line.code for r in rows})
        all_tasks = []
        for r in rows:
            if mode and r.plan_date.isoformat() != mode: continue
            if factory_f and r.factory.code != factory_f: continue
            if line_f and r.line.code != line_f: continue
            all_tasks.append({'date': r.plan_date, 'line': r.line.code, 'factory': r.factory.code, 'shift': r.shift_code,
                              'resource': f'{r.factory.code} / {r.line.code} / {r.shift_code}',
                              'kind': 'frozen' if r.status == '冻结锁定' else ('adjusted' if r.status == '已调整' else 'finished'),
                              'type': '冻结生产' if r.status == '冻结锁定' else '成品分装', 'sku': r.sku.code, 'batch': r.batch_code,
                              'qty': dstr(r.quantity), 'start': r.start_time, 'end': r.completion_time,
                              'release': r.expected_release_time, 'lock': '锁定' if r.status == '冻结锁定' else '可调整',
                              'note': r.note or ''})
        for b in semis:
            if mode and b.plan_date.isoformat() != mode: continue
            if factory_f and b.line.factory.code != factory_f: continue
            if line_f and b.line.code != line_f: continue
            all_tasks.append({'date': b.plan_date, 'line': b.line.code, 'factory': b.line.factory.code, 'shift': b.shift_code,
                              'resource': f'{b.line.factory.code} / {b.line.code} / {b.shift_code}',
                              'kind': 'semi', 'type': '半成品组批', 'sku': b.semi_finished.code, 'batch': b.batch_code,
                              'qty': dstr(b.good_qty), 'start': b.start_time, 'end': b.end_time, 'release': None,
                              'lock': '锁定批次', 'note': b.note or ''})
        for t in all_tasks:
            t['timed'] = bool(t['start'] and t['end'] and t['end'] > t['start'])
            if not t['timed']:
                untimed.append(t); continue
            t['start_local'] = localtime(t['start']); t['end_local'] = localtime(t['end'])
            t['start_txt'] = t['start_local'].strftime('%m-%d %H:%M'); t['end_txt'] = t['end_local'].strftime('%m-%d %H:%M')
            t['release_txt'] = localtime(t['release']).strftime('%m-%d %H:%M') if t['release'] else '未知/不适用'
            if t['date'] not in days: days.append(t['date'])
        task_list = sorted([t for t in all_tasks if t['timed']], key=lambda x: (x['date'], x['start_local'], x['line'], x['batch']))
        for day in sorted(days):
            day_tasks = [t for t in all_tasks if t['timed'] and t['date'] == day]
            if not day_tasks: continue
            # Unified axis for the whole date across every lane (same date => same hour scale & shift boundaries)
            axis_start = min(t['start_local'] for t in day_tasks).replace(hour=0, minute=0, second=0, microsecond=0)
            axis_end = axis_start + timezone.timedelta(days=1)
            span = (axis_end - axis_start).total_seconds()
            slots = sorted({(t['factory'], t['line'], t['shift']) for t in day_tasks})
            cal_by_line = {}
            for cal in ProductionCalendar.objects.filter(data_version=dv, plan_date=day).select_related('line'):
                try:
                    cs = localtime(cal.start_time); ce = localtime(cal.end_time)
                    cal_by_line.setdefault(cal.line.code, []).append({
                        'left': round((cs - axis_start).total_seconds() / span * 100, 2),
                        'right': round((ce - axis_start).total_seconds() / span * 100, 2),
                        'label': cal.shift_code, 'text': f'{cs.strftime("%H:%M")}-{ce.strftime("%H:%M")}'})
                except Exception:
                    continue
            for factory, line_code, shift in slots:
                tasks = [t for t in day_tasks if t['factory'] == factory and t['line'] == line_code and t['shift'] == shift]
                for t in tasks:
                    t['left'] = round((t['start_local'] - axis_start).total_seconds() / span * 100, 2)
                    t['width'] = max(round((t['end_local'] - t['start_local']).total_seconds() / span * 100, 2), 0.2)
                lanes.append({'date': day, 'factory': factory, 'line': line_code, 'shift': shift,
                              'tmin': axis_start.strftime('%m-%d %H:%M'), 'tmax': (axis_end - timezone.timedelta(minutes=1)).strftime('%m-%d %H:%M'),
                              'ticks': [f'{h:02d}:00' for h in range(0, 24, 6)], 'tasks': tasks,
                              'boundaries': sorted(cal_by_line.get(line_code, []), key=lambda x: x['left'])})
    ctx = _base({}, dv, versions, 'gantt', '工厂排产')
    ctx.update({'run': run, 'stale': stale, 'lanes': lanes, 'untimed': untimed, 'task_list': task_list,
                'view_mode': view_mode, 'selected_date': mode,
                'factory_f': factory_f, 'line_f': line_f, 'dates': dates, 'factories': factories, 'lines': lines})
    return render(request, 'portal/insights_gantt.html', ctx)


@require_GET
def material_release(request):
    dv, versions = _dv(request)
    mps = latest_run(dv, 'MPS') if dv else None; daily = latest_run(dv, '日计划') if dv else None
    mps_stale = bool(mps and is_stale(mps)); d_stale = bool(daily and is_stale(daily))
    mats = (mps.result.get('material_summary', []) if mps and not mps_stale else [])
    batches = (mps.result.get('batches', []) if mps and not mps_stale else [])
    rows = []
    if daily and not d_stale:
        rows = list(daily.plan_results.select_related('factory', 'line', 'sku', 'uom').order_by('plan_date','line__code','shift_code','sku__code'))
    ctx = _base({}, dv, versions, 'material-release', '物料齐套与放行')
    ctx.update({'mps': mps, 'mps_stale': mps_stale, 'daily': daily, 'daily_stale': d_stale, 'mats': mats, 'batches': batches, 'rows': rows})
    return render(request, 'portal/insights_material_release.html', ctx)


@require_GET
def cold_matrix(request):
    dv, versions = _dv(request, cold=True)
    run = latest_transfer_run(dv) if dv else None
    stale = bool(run and is_transfer_stale(run))
    rows = []
    if run and not stale:
        res = run.result; sug_by = {}
        def target_key(row):
            return tuple(row[k] for k in ('zone_code', 'sku_code', 'target_node_code', 'target_date', 'due_time'))

        for suggestion in res['suggestions']:
            sug_by.setdefault(target_key(suggestion), []).append(suggestion)
        for t in res.get('targets', []):
            existing = t['existing_detail']
            timely = [d for d in existing if d['is_on_time']]
            spot = sum((Decimal(d['qty']) for d in timely if d['source_type'] == '本地库存'), Decimal('0'))
            transit = sum((Decimal(d['qty']) for d in timely if '在途' in d['source_type']), Decimal('0'))
            direct = sum((Decimal(d['qty']) for d in timely if '直发' in d['source_type']), Decimal('0'))
            trips = sug_by.get(target_key(t), [])
            new_on = sum((to_dec(s['qty']) for s in trips if s['is_on_time']), Decimal(0))
            new_del = sum((to_dec(s['qty']) for s in trips if not s['is_on_time']), Decimal(0))
            reasons = dict.fromkeys(e['reason_text'] for e in res['exceptions']
                                    if e.get('zone_code') == t['zone_code'] and e.get('sku_code') == t['sku_code']
                                    and e['reason_code'] != 'EX_ROUTE_SCOPE')
            net = Decimal(t['pre_net_requirement'])
            unmet = max(Decimal('0'), net - to_dec(t['existing_delayed']) - new_on - new_del)
            rows.append({'zone': t['zone_code'], 'sku': t['sku_code'], 'due': t['due_time'], 'target': t['target_qty'], 'spot': dstr(spot), 'transit': dstr(transit),
                         'direct': dstr(direct), 'net': t['pre_net_requirement'], 'new_ontime': dstr(new_on), 'new_delayed': dstr(new_del),
                         'unmet': dstr(unmet), 'existing_detail': existing, 'late': t['existing_delayed'],
                         'target_day': t['target_date'], 'node': t['target_node_code'],
                         'trips': trips, 'reasons': list(reasons) if unmet else []})
    metrics = []
    if rows:
        tr = sum((to_dec(r['target']) for r in rows), Decimal('0'))
        spot = sum((to_dec(r['spot']) for r in rows), Decimal('0'))
        transit = sum((to_dec(r['transit']) for r in rows), Decimal('0'))
        direct = sum((to_dec(r['direct']) for r in rows), Decimal('0'))
        net = sum((to_dec(r['net']) for r in rows), Decimal('0'))
        new_on = sum((to_dec(r['new_ontime']) for r in rows), Decimal('0'))
        new_del = sum((to_dec(r['new_delayed']) for r in rows), Decimal('0'))
        unmet = sum((to_dec(r['unmet']) for r in rows), Decimal('0'))
        rate = to_dec(res['reconciliation']['satisfaction_rate'])
        summary = {'late': res['reconciliation']['existing_delayed'], 'zone': '合计', 'sku': '全部SKU', 'target': dstr(tr), 'spot': dstr(spot), 'transit': dstr(transit), 'direct': dstr(direct),
                   'net': dstr(net), 'new_ontime': dstr(new_on), 'new_delayed': dstr(new_del), 'unmet': dstr(unmet), 'rate': dstr(rate)}
        metrics = [{'label': '阶段目标', 'value': dstr(tr)}, {'label': '已有点库存货', 'value': dstr(spot)}, {'label': '有效在途', 'value': dstr(transit)},
                   {'label': '有效直发', 'value': dstr(direct)}, {'label': '调拨前净需求', 'value': dstr(net)}, {'label': '新增调拨(按期)', 'value': dstr(new_on)},
                   {'label': '新增调拨(延期)', 'value': dstr(new_del)}, {'label': '按期满足率', 'value': f'{dstr(rate)}%'}, {'label': '剩余缺口', 'value': dstr(unmet)}]
    else:
        summary = None
    ctx = _base({}, dv, versions, 'cold-matrix', '战区保供矩阵')
    ctx.update({'run': run, 'stale': stale, 'rows': rows, 'summary': summary if run and not stale else None, 'metrics': metrics, 'result': run.result if run else None})
    return render(request, 'portal/insights_cold_matrix.html', ctx)


@require_GET
def cold_flow(request):
    dv, versions = _dv(request, cold=True)
    run = latest_transfer_run(dv) if dv else None
    stale = bool(run and is_transfer_stale(run))
    suggestions = []; loads = {}; segments = []; alternatives = []; exceptions = []
    transport_kpis = []; trip_summary = []
    if run and not stale:
        suggestions = list(run.suggestions.select_related('zone', 'sku', 'source_node', 'target_node', 'route', 'trip', 'second_trip').order_by('pk'))
        loads = {t['trip_code']: t for t in run.result.get('trip_loads', [])}
        segments = run.result.get('segments', []); alternatives = run.result.get('alternatives', [])
        exceptions = [e for e in run.result.get('exceptions', []) if e.get('reason_code') != 'EX_ROUTE_SCOPE']
        tm = {m['label']: m['value'] for m in (run.result.get('metrics') or [])}
        rate_raw = tm.get('按期满足率(%)', '—')
        try:
            rate_txt = f"{Decimal(str(rate_raw)):.2f}".rstrip('0').rstrip('.') + '%'
        except Exception:
            rate_txt = str(rate_raw)
        transport_kpis = [
            {'label': '阶段目标', 'value': tm.get('总需求/阶段目标', '—'), 'sub': '阶段保供目标（箱）'},
            {'label': '既有供给覆盖', 'value': tm.get('既有供给按期覆盖', '—'), 'sub': '本地合格现货 + 有效在途/直发'},
            {'label': '调拨前净需求', 'value': tm.get('调拨前净需求', '—'), 'sub': '阶段目标 - 既有按期覆盖'},
            {'label': '新增调拨', 'value': tm.get('建议调拨量', '—'), 'sub': f"建议 {tm.get('建议调拨量', '—')} / 可执行 {tm.get('可执行调拨量', '—')}"},
            {'label': '预计按期保供率', 'value': rate_txt, 'sub': f"按期满足 {run.result.get('reconciliation', {}).get('on_time_satisfied', '—')} / 阶段目标"},
            {'label': '延期 / 最终未满足', 'value': f"{tm.get('延期新增覆盖', '—')} / {tm.get('最终未满足量', '—')}", 'sub': f"按期新增覆盖 {tm.get('按期新增覆盖', '—')}"},
        ]
        for s in suggestions:
            t = loads.get(s.trip.trip_code, {})
            cap_w = to_dec(t.get('capacity_kg') or '1'); cap_v = to_dec(t.get('capacity_m3') or '1')
            s.w_pct = float(min(Decimal('100'), (s.weight_kg / cap_w * 100).quantize(Decimal('0.1')))) if cap_w > 0 else 0
            s.v_pct = float(min(Decimal('100'), (s.volume_m3 / cap_v * 100).quantize(Decimal('0.1')))) if cap_v > 0 else 0
            s.cap_kg = t.get('capacity_kg', ''); s.cap_m3 = t.get('capacity_m3', '')
            s.business_flow = (s.route.name if getattr(s.route, 'name', '') else ('中转：货源仓→中心仓→目标仓' if s.route.route_type == '中转' else '直送：货源仓→目标仓'))
            s.business_route = s.route.route_code if hasattr(s.route, 'route_code') else (s.route.code if hasattr(s.route, 'code') else s.route_id)
        # Trip-level load summary: new occupancy (suggestions) vs existing occupancy vs total
        trip_summary = []
        for t in run.result.get('trip_loads', []):
            code = t.get('trip_code'); items = [s for s in suggestions if s.trip.trip_code == code]
            new_kg = sum((s.weight_kg for s in items), Decimal('0')); new_m3 = sum((s.volume_m3 for s in items), Decimal('0'))
            ex_kg = to_dec(t.get('occupied_existing_kg') or '0'); ex_m3 = to_dec(t.get('occupied_existing_m3') or '0')
            cap_kg = to_dec(t.get('capacity_kg') or '0'); cap_m3 = to_dec(t.get('capacity_m3') or '0')
            tot_kg = new_kg + ex_kg; tot_m3 = new_m3 + ex_m3
            trip_summary.append({'trip_code': code, 'route_type': t.get('route_type'), 'depart': t.get('depart'), 'arrival': t.get('arrival'),
                                 'new_kg': dstr(new_kg), 'new_m3': dstr(new_m3), 'existing_kg': dstr(ex_kg), 'existing_m3': dstr(ex_m3),
                                 'total_kg': dstr(tot_kg), 'total_m3': dstr(tot_m3), 'cap_kg': dstr(cap_kg), 'cap_m3': dstr(cap_m3),
                                 'w_pct': dstr((tot_kg / cap_kg * 100).quantize(Decimal('0.01'))) if cap_kg > 0 else '0',
                                 'v_pct': dstr((tot_m3 / cap_m3 * 100).quantize(Decimal('0.01'))) if cap_m3 > 0 else '0',
                                 'remaining_kg': dstr(max(Decimal('0'), cap_kg - tot_kg)), 'remaining_m3': dstr(max(Decimal('0'), cap_m3 - tot_m3)),
                                 'items': [f'{s.sku.code} {s.qty}箱={s.weight_kg}kg/{s.volume_m3}m³' for s in items]})
        for a in alternatives:
            rt = a.get('by_route_type') or {}
            a['by_route_text'] = '；'.join(f'{k} {v}' for k, v in rt.items()) or '—'
        grouped = {}
        for e in exceptions:
            code = e.get('reason_code') or '未分类'; g = grouped.setdefault(code, {'code': code, 'label': e.get('reason_text') or code, 'count': 0, 'items': []})
            g['count'] += 1; g['items'].append(e)
        exceptions = [{'code': g['code'], 'label': g['label'], 'count': g['count'], 'items': g['items']} for g in grouped.values()]
    ctx = _base({}, dv, versions, 'cold-flow', '运输计划')
    if run and not stale:
        pairs = {}
        for trip in dv.trips.exclude(transit_group='').select_related('vehicle').prefetch_related('route__legs'):
            pairs.setdefault((trip.route_id, trip.transit_group), {})[trip.leg_no] = trip
        ctx['relays'] = []
        for (_, group), legs in pairs.items():
            if 1 in legs and 2 in legs:
                first, second = legs[1], legs[2]
                ready = first.arrival_time + timedelta(hours=float(first.transit_hours))
                ctx['relays'].append(dict(group=group, first=first, second=second, ready=ready,
                                          connected=ready <= second.depart_time,
                                          hub=next((leg.destination for leg in first.route.legs.all() if leg.leg_no == 1), None),
                                          loads=[loads[t.trip_code] for t in (first, second) if t.trip_code in loads]))
    ctx.update({'run': run, 'stale': stale, 'suggestions': suggestions, 'loads': loads, 'trip_summary': trip_summary, 'transport_kpis': transport_kpis, 'segments': segments, 'alternatives': alternatives, 'exceptions': exceptions})
    return render(request, 'portal/insights_cold_flow.html', ctx)


@require_GET
def decision_compare(request):
    chain = request.GET.get('chain')
    if chain not in ('A', 'B'):
        _, chain = global_context_version(request)
    explicit = request.GET.get('version') or request.GET.get('drill')
    selected = resolve_version(request, chain, explicit=explicit)
    source = comparison_source(selected)
    current = current_group_versions(chain)
    cases = sorted({v.simulation_code for v in current if v.simulation_code})
    selected_case = source.simulation_code if source else ''
    if selected_case and selected_case not in cases:
        cases.append(selected_case)
    case = request.GET.get('case')
    if explicit or case not in cases:
        case = selected_case or (cases[0] if cases else '')
    group = [v for v in current if v.simulation_code == case]
    if not group and case:
        group = list(_versions().filter(simulation_code=case))
    if group and case != selected_case:
        selected = resolve_version(request, chain, explicit=group[0].pk)
        source = selected

    def make_a_entry(dv, ver_label):
        runs = current_chain(dv)
        stale = any(r and r.stale for r in runs)
        sop, mps, daily = (r if r and not r.stale else None for r in runs)
        gm = {m['label']: m['value'] for m in ((daily.result.get('gross_fulfillment_metrics') or []) if daily else [])}
        gaps = (mps.result.get('remaining_gaps') or []) if mps else []
        return {'version': ver_label, 'dv': dv, 'stale': stale, 'sop': sop, 'mps': mps, 'daily': daily,
                'demand': (sop.result.get('raw', {}) if sop else {}), 'mps_raw': (mps.result.get('raw', {}) if mps else {}),
                'f1': gm.get('按期满足量（全需求口径）', '—'), 'f2': gm.get('延期可满足量（全需求口径）', '—'), 'f3': gm.get('最终未满足量（全需求口径）', '—'),
                'gap_reasons': list(dict.fromkeys(g.get('reason', '') for g in gaps if g.get('reason')))[:3],
                'factories': (mps.result.get('factory_summary') or []) if mps else [],
                'semi_count': len(mps.result.get('semi_batches') or []) if mps else 0}

    def make_b_entry(dv, ver_label):
        run = latest_transfer_run(dv)
        stale = bool(run and is_transfer_stale(run))
        if stale:
            run = None
        rec = run.result.get('reconciliation', {}) if run else {}
        exc = (run.result.get('exceptions') or []) if run else []
        return {'version': ver_label, 'dv': dv, 'trun': run, 'rec': rec, 'stale': stale,
                'gap_reasons': list(dict.fromkeys(e.get('reason_text', '') for e in exc if e.get('reason_text')))[:3],
                'trip_count': len(run.result.get('trip_loads') or []) if run else 0}

    make_entry = make_b_entry if chain == 'B' else make_a_entry
    by_ver = {}
    for v in group:
        by_ver.setdefault(v.simulation_version, v)
    # 来源版本可能是显式打开的历史案例，或与当前组有相同的版本标签。
    if source and source.simulation_code == case and source.simulation_version:
        by_ver[source.simulation_version] = source
    entries = [make_entry(by_ver[label], label) for label in ('V0', 'V1', 'V2') if label in by_ver]
    if selected and all(e['dv'].pk != selected.pk for e in entries):
        entries.append(make_entry(selected, selected.simulation_version or '模拟方案'))
    return render(request, 'portal/insights_decision_compare.html', {'nav_code': 'decision-compare', 'title': '方案对比', 'chain': chain, 'case': case, 'cases': cases, 'entries': entries})
