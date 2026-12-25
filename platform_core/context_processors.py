from django.urls import reverse, NoReverseMatch
from .navigation import NAV, find_item
from .business_context import (
    CHAIN_LABELS, chain_of_version, global_context_version, resolve_version,
    version_group_options, version_run_status, decision_compare_url, is_rich,
)


def _url_for(item):
    name, *args = item['url']
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return '#'


def platform_context(request):
    top_dv, top_chain = global_context_version(request)
    rich = is_rich(top_dv)
    active_id = getattr(request, '_nav_active', '')
    if not active_id and request.path == '/':
        active_id = 'workbench'
    groups = []
    active_group = None
    active_item = None
    for group in NAV:
        items = []
        for item in group['items']:
            url = _url_for(item)
            match = request.path == url or (url not in ('/', '#') and request.path.startswith(url))
            if item['id'] == 'decision-compare' and top_dv:
                url = decision_compare_url(top_dv)
            elif rich and (item['id'] == 'workbench' or
                           (top_chain == 'B' and group['id'] == 'cold') or
                           (top_chain == 'A' and (group['id'] in ('sop', 'mps', 'daily')
                                                  or item['id'] == 'scenario-workspace'))):
                url += f'?version={top_dv.pk}'
            items.append({'id': item['id'], 'label': item['label'], 'url': url, 'active': False,
                          'icon': item.get('icon', 'dot'), 'pending': item['url'][0] == 'platform:pending'})
            if match and active_item is None:
                active_item = items[-1]
                active_item['active'] = True
                active_group = {'id': group['id'], 'label': group['label'], 'icon': group.get('icon', 'dot')}
        groups.append({'id': group['id'], 'label': group['label'], 'icon': group.get('icon', 'dot'),
                       'items': items, 'active': False})
    if active_id:
        g, i = find_item(active_id)
        if i:
            active_group = {'id': g['id'], 'label': g['label'], 'icon': g.get('icon', 'dot')}
            active_item = None
            for group in groups:
                for item in group['items']:
                    item['active'] = item['id'] == active_id
                    if item['active']:
                        active_item = item
                group['active'] = any(item['active'] for item in group['items'])
    elif active_item:
        for group in groups:
            group['active'] = any(item['active'] for item in group['items'])
    run_text, run_class = version_run_status(top_dv)
    crumb = [{'label': '首页', 'url': '/'}]
    if active_group and active_item:
        crumb.append({'label': active_group['label'], 'url': None})
        if active_item['label'] != active_group['label']:
            crumb.append({'label': active_item['label'], 'url': None})
    # 顶栏全局选择器：业务域切换 + 当前业务域计划版本（保留当前页面筛选参数）
    query_params = []
    for key in request.GET.keys():
        if key in ('version', 'page') or (rich and key in ('data_version', 'demand_version', 'a', 'b', 'case', 'drill')):
            continue
        for val in request.GET.getlist(key):
            query_params.append({'name': key, 'value': val})
    top_options = version_group_options(top_chain, top_dv)
    try:
        top_domain_a_url = reverse('platform:insights_workbench') + '?chain=A'
        top_domain_b_url = reverse('platform:insights_workbench') + '?chain=B'
    except NoReverseMatch:
        top_domain_a_url = '/?chain=A'
        top_domain_b_url = '/?chain=B'
    return {
        'nav_groups': groups,
        'nav_active_item': active_item,
        'nav_active_group': active_group,
        'breadcrumbs': crumb,
        'rich_demo': rich,
        'top_dv': top_dv,
        'top_chain': top_chain,
        'top_chain_label': CHAIN_LABELS.get(top_chain, '集成生产计划'),
        'top_version_options': top_options,
        'top_query_params': query_params,
        'top_domain_a_url': top_domain_a_url,
        'top_domain_b_url': top_domain_b_url,
        'top_run_status': run_text,
        'top_run_class': run_class,
        'top_dv_biz': (CHAIN_LABELS.get(chain_of_version(top_dv), '') if top_dv else ''),
    }
