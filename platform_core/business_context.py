"""统一业务域 / 场景 / 数据版本 / 当前计算结果上下文选择（仅展示与导航选择，不改变计算与数据）。
- 当前正式版本组：集成生产计划 SCN-0040/0041/0042；低温供应计划 SCN-0037/0038/0039。
- A/B 链分别记忆所选版本；显式 URL version 优先并同步全局选择器；历史版本仅显式访问，不参与默认。
"""
CHAIN_LABELS = {'A': '集成生产计划', 'B': '低温供应计划'}
CURRENT_GROUP_CODES = {
    'A': ['SCN-0040', 'SCN-0041', 'SCN-0042'],
    'B': ['SCN-0037', 'SCN-0038', 'SCN-0039'],
}
DEFAULT_VERSION_CODES = {'A': 'SCN-0042', 'B': 'SCN-0039'}
SESSION_VERSION_KEYS = {'A': 'ux_version_a', 'B': 'ux_version_b'}
LEGACY_SESSION_KEYS = {'A': 'insight_version_a', 'B': 'insight_version_b'}
SESSION_CHAIN_KEY = 'ux_current_chain'


def chain_of_version(dv):
    if dv is None:
        return 'A'
    code = dv.simulation_code or ''
    if code.startswith(('MASTER-B', 'CASE-B')):
        return 'B'
    if code.startswith(('MASTER-A', 'CASE-A')):
        return 'A'
    sc = getattr(dv, 'scenario', None)
    return 'B' if (sc is not None and sc.chain == 'B') else 'A'


def comparison_source(dv):
    """模拟副本沿来源回溯到有案例编码的版本。"""
    seen = set()
    while dv and not dv.simulation_code and dv.source_id and dv.pk not in seen:
        seen.add(dv.pk)
        dv = dv.source
    return dv


def decision_compare_url(dv):
    from django.urls import reverse
    params = {'chain': chain_of_version(dv), 'version': dv.pk}
    source = comparison_source(dv)
    if source.simulation_code:
        params['case'] = source.simulation_code
    if source.pk != dv.pk:
        params['drill'] = dv.pk
    return reverse('platform:insights_decision_compare', query=params)


def _ordered_by_codes(rows, codes):
    by_code = {}
    for row in rows:
        by_code.setdefault(row.code, row)
    return [by_code[c] for c in codes if c in by_code]


def current_group_versions(chain):
    from .models import DataVersion
    codes = CURRENT_GROUP_CODES.get(chain, [])
    rows = list(DataVersion.objects.filter(is_reference=False, code__in=codes).select_related('scenario', 'source'))
    ordered = _ordered_by_codes(rows, codes)
    if ordered:
        return ordered
    # 非正式演示库（测试/隔离库）：仅回退到显式 MASTER 演练组，不把旧版本按最大 ID 推定为正式版本
    prefix = 'MASTER-A' if chain == 'A' else 'MASTER-B'
    rows = list(DataVersion.objects.filter(is_reference=False, simulation_code=prefix).select_related('scenario', 'source').order_by('simulation_version', 'pk'))
    if rows:
        return rows
    # 兼容历史 DEV/CASE 演示库：保持各页面原有可用性，不作为正式方案入口
    if chain == 'A':
        dev = (DataVersion.objects.filter(is_reference=False, simulation_code='', scenario__title__startswith='DEV-02')
               .select_related('scenario', 'source').order_by('-pk').first())
        if dev:
            return [dev]
    prefix = 'CASE-A' if chain == 'A' else 'CASE-B'
    rows = list(DataVersion.objects.filter(is_reference=False, simulation_code__startswith=prefix).select_related('scenario', 'source').order_by('pk'))
    if rows:
        return rows
    return list(DataVersion.objects.filter(is_reference=False, simulation_code__startswith=f'DEMO-RICH-{chain}')
                .select_related('scenario', 'source').order_by('simulation_code', 'simulation_version'))


def is_rich(dv):
    source = comparison_source(dv)
    return bool(source and source.simulation_code.startswith('DEMO-RICH-'))


def default_version(chain):
    group = current_group_versions(chain)
    want = DEFAULT_VERSION_CODES.get(chain)
    for dv in group:
        if dv.code == want:
            return dv
    if group and is_rich(group[0]) and chain == 'B':
        return next((v for v in group if v.simulation_version == 'V0'), group[0])
    if group:
        return group[-1]
    from .models import DataVersion
    base = DataVersion.objects.filter(is_reference=False)
    if chain == 'B':
        dev = base.filter(simulation_code='CASE-B', simulation_version='V0').order_by('pk').first()
        if dev:
            return dev
    dev = base.filter(scenario__title__startswith='DEV-02').select_related('scenario').order_by('-pk').first()
    if dev and chain == 'A':
        return dev
    cands = [d for d in base.select_related('scenario') if chain_of_version(d) == chain]
    return cands[-1] if cands else None


def session_version(request, chain):
    sess = getattr(request, 'session', None)
    if sess is None:
        return None
    from .models import DataVersion
    keys = [SESSION_VERSION_KEYS.get(chain), LEGACY_SESSION_KEYS.get(chain)]
    for key in keys:
        pk = sess.get(key)
        if pk:
            dv = DataVersion.objects.filter(pk=pk, is_reference=False).select_related('scenario', 'source').first()
            if dv and chain_of_version(dv) == chain:
                return dv
    return None


def set_selected_version(request, dv, set_current_chain=True):
    if dv is None:
        return
    try:
        chain = chain_of_version(dv)
        request.session[SESSION_VERSION_KEYS[chain]] = dv.pk
        request.session[LEGACY_SESSION_KEYS[chain]] = dv.pk
        if set_current_chain:
            request.session[SESSION_CHAIN_KEY] = chain
    except Exception:
        pass
    request._ux_dv = dv
    request._ux_chain = chain_of_version(dv)


def resolve_version(request, chain, explicit=None, fallback=True):
    """按 显式URL版本(同链) → 本链会话记忆 → 当前正式版本组默认 的顺序解析。"""
    from .models import DataVersion
    chain = 'B' if chain == 'B' else 'A'
    raw = explicit
    if raw is None:
        raw = request.GET.get('version') or request.POST.get('version') or ''
    dv = None
    if str(raw).isdigit():
        cand = DataVersion.objects.filter(pk=raw, is_reference=False).select_related('scenario', 'source').first()
        if cand and chain_of_version(cand) == chain:
            dv = cand
    if dv is None:
        sess_dv = session_version(request, chain)
        # 会话仅记忆当前正式版本组；历史/演练副本通过显式 URL 访问，不作为默认入口
        if sess_dv is not None and any(v.pk == sess_dv.pk for v in current_group_versions(chain)):
            dv = sess_dv
    if dv is None and fallback:
        dv = default_version(chain)
    if dv is not None:
        set_selected_version(request, dv)
    else:
        request._ux_dv = None
        request._ux_chain = chain
    return dv


def explicit_version(request):
    raw = request.GET.get('version') or request.POST.get('version') or ''
    if str(raw).isdigit():
        from .models import DataVersion
        return DataVersion.objects.filter(pk=raw, is_reference=False).select_related('scenario', 'source').first()
    return None


def global_context_version(request):
    """顶栏全局上下文：优先页面已解析版本；否则读取全局当前链/会话/默认，不覆盖页面选择。"""
    dv = getattr(request, '_ux_dv', None)
    if dv is not None:
        return dv, getattr(request, '_ux_chain', chain_of_version(dv))
    cand = explicit_version(request)
    if cand is not None:
        # 仅当页面未显式声明业务域时，按 URL 版本同步全局展示
        dv = resolve_version(request, chain_of_version(cand), explicit=cand.pk)
        return dv, chain_of_version(dv)
    chain = 'A'
    try:
        chain = request.session.get(SESSION_CHAIN_KEY) or 'A'
    except Exception:
        chain = 'A'
    if chain not in ('A', 'B'):
        chain = 'A'
    dv = session_version(request, chain) or default_version(chain)
    return dv, chain


def version_run_status(dv):
    if dv is None:
        return '未选择', 'gray'
    if chain_of_version(dv) == 'B':
        from .services.transfer_engine import latest_transfer_run, is_transfer_stale
        run = latest_transfer_run(dv)
        if run is None:
            return '未计算', 'gray'
        stale = is_transfer_stale(run)
        return ('已过期，请重新计算' if stale else '计算完成'), ('warn' if stale else 'ok')
    from .services.plan_engine import current_chain
    runs = [r for r in current_chain(dv) if r]
    if not runs:
        return '未计算', 'gray'
    stale = any(r.stale for r in runs)
    if not stale and len(runs) < 3:
        return '计算未完成', 'warn'
    return ('已过期，请重新计算' if stale else '计算完成'), ('warn' if stale else 'ok')


def version_group_options(chain, selected_dv=None):
    group = current_group_versions(chain)
    options = list(group)
    if selected_dv is not None and all(v.pk != selected_dv.pk for v in options):
        options.append(selected_dv)
    return options
