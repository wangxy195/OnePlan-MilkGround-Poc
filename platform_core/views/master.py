from django.contrib import messages
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.db.models import Q, Sum
from django.db.models.deletion import ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from ..business_context import resolve_version, is_rich
from ..models import DemandVersion
from ..registry import CRUD, DATASETS, dataset_tabs


def _active(request, code):
    request._nav_active = code


def _apply_filters(request, qs, config):
    q = (request.GET.get('q') or '').strip()
    if q and config.get('search'):
        cond = Q()
        for field in config['search']:
            cond |= Q(**{f'{field}__icontains': q})
        qs = qs.filter(cond)
    applied = []
    filter_ui = []
    for f in config.get('filters', []):
        param = f['param']
        raw = (request.GET.get(param) or '').strip()
        target = f.get('related') or param
        if raw:
            try:
                if 'fk' in f:
                    qs = qs.filter(**{f'{target}__pk': int(raw)})
                else:
                    qs = qs.filter(**{target: raw})
                applied.append({**f, 'value': raw})
            except (ValueError, TypeError, ValidationError):
                raw = ''
        if 'fk' in f:
            options = [(str(o.pk), str(o)) for o in f['fk']()]
        else:
            options = list(f.get('choices', []))
        filter_ui.append({'param': param, 'label': f['label'], 'value': raw, 'options': options})
    return qs, q, applied, filter_ui


def _pagination(request, qs, page_size):
    paginator = Paginator(qs, page_size)
    page_obj = paginator.get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)
    return page_obj, params.urlencode()


@require_http_methods(['GET'])
def crud_list(request, key):
    config = CRUD.get(key)
    if not config:
        raise Http404('未知数据对象')
    _active(request, config.get('nav', ''))
    model = config['model']
    qs = model.objects.all()
    if config.get('select_related'):
        qs = qs.select_related(*config['select_related'])
    qs, q, applied, filter_ui = _apply_filters(request, qs, config)
    if config.get('order'):
        qs = qs.order_by(*config['order'])
    page_obj, qs_page = _pagination(request, qs, 10)
    return render(request, 'portal/crud_list.html', {
        'key': key, 'cfg': config, 'title': config['title'],
        'page_obj': page_obj, 'columns': config['columns'], 'q': q,
        'filter_ui': filter_ui, 'applied_filters': applied, 'qs': qs_page,
        'tabs': [{'key': k, 'label': label, 'active': k == key} for k, label in config.get('tabs', [])],
        'can_create': True, 'nav_code': config.get('nav', ''),
    })


@require_http_methods(['GET', 'POST'])
def crud_create(request, key):
    config = CRUD.get(key)
    if not config:
        raise Http404('未知数据对象')
    _active(request, config.get('nav', ''))
    form = config['form'](request.POST or None)
    if request.method == 'POST' and form.is_valid():
        obj = form.save()
        messages.success(request, f'{config["singular"]}已创建：{obj}')
        return redirect('platform:crud_list', key=key)
    if request.method == 'POST':
        messages.error(request, '保存失败，请检查表单中的错误。')
    return render(request, 'portal/form.html', {
        'key': key, 'cfg': config, 'title': f'新增{config["singular"]}', 'form': form,
        'is_edit': False, 'nav_code': config.get('nav', ''),
    })


@require_http_methods(['GET', 'POST'])
def crud_edit(request, key, pk):
    config = CRUD.get(key)
    if not config:
        raise Http404('未知数据对象')
    _active(request, config.get('nav', ''))
    obj = get_object_or_404(config['model'], pk=pk)
    form = config['form'](request.POST or None, instance=obj)
    if request.method == 'POST' and form.is_valid():
        obj = form.save()
        messages.success(request, f'{config["singular"]}已更新：{obj}')
        return redirect('platform:crud_list', key=key)
    if request.method == 'POST':
        messages.error(request, '保存失败，请检查表单中的错误。')
    return render(request, 'portal/form.html', {
        'key': key, 'cfg': config, 'title': f'编辑{config["singular"]}：{obj}', 'form': form,
        'is_edit': True, 'obj': obj, 'nav_code': config.get('nav', ''),
    })


@require_POST
def crud_delete(request, key, pk):
    config = CRUD.get(key)
    if not config:
        raise Http404('未知数据对象')
    obj = get_object_or_404(config['model'], pk=pk)
    label = str(obj)
    try:
        obj.delete()
    except ProtectedError:
        messages.error(request, f'删除被拒绝：{label} 已被业务数据引用，禁止级联误删。')
    except Exception as exc:
        messages.error(request, f'删除失败：{exc}')
    else:
        messages.success(request, f'已删除：{label}')
    return redirect('platform:crud_list', key=key)


def dataset_rows(request, key, config):
    qs = config['model'].objects.all()
    if config.get('select_related'):
        qs = qs.select_related(*config['select_related'])
    context = {}
    if key in ('demand-versions', 'demand-lines', 'inventory-supplies', 'production-calendars', 'frozen-plans'):
        raw = request.GET.get('version') or request.GET.get('data_version')
        dv = resolve_version(request, 'A', explicit=raw)
        if is_rich(dv):
            lookup = 'demand_version__data_version' if key == 'demand-lines' else 'data_version'
            qs = qs.filter(**{lookup: dv})
            config = dict(config, filters=[f for f in config['filters'] if f['param'] != 'data_version'])
            context['scope'] = dv
            if key == 'demand-lines':
                revisions = DemandVersion.objects.filter(data_version=dv).order_by('pk')
                config['filters'] = [
                    {'param': 'demand_version', 'label': '需求版本', 'fk': lambda: revisions},
                    *[{'param': field, 'label': label, 'choices': [(str(x), str(x)) for x in
                      qs.order_by(field).values_list(field, flat=True).distinct()]}
                      for field, label in [('sku__code', 'SKU'), ('node__code', '节点'), ('demand_date', '需求日')]],
                ]
                rev = request.GET.get('demand_version')
                if rev:
                    if not rev.isdigit():
                        raise Http404('需求版本无效')
                    context['revision'] = get_object_or_404(revisions, pk=rev)
                qs = qs.order_by('demand_date', 'sku__code', 'pk')
    qs, q, applied, filters = _apply_filters(request, qs, config)
    if context.get('revision'):
        counted = qs.exclude(demand_kind__in=('订单', '急单'), order_included_in_forecast=True)
        context['totals'] = counted.order_by().values('uom__name').annotate(qty=Sum('quantity'))
    return qs, q, applied, filters, context


@require_http_methods(['GET'])
def dataset_list(request, key):
    config = DATASETS.get(key)
    if not config:
        raise Http404('未知数据集')
    _active(request, config.get('nav', ''))
    qs, q, applied, filter_ui, context = dataset_rows(request, key, config)
    page_obj, qs_page = _pagination(request, qs, 15)
    if context.get('scope') and 'version' not in request.GET:
        qs_page = f"version={context['scope'].pk}&{qs_page}"
    return render(request, 'portal/dataset_list.html', {
        **context,
        'key': key, 'cfg': config, 'title': config['title'],
        'page_obj': page_obj, 'columns': config['columns'], 'q': q,
        'filter_ui': filter_ui, 'applied_filters': applied, 'qs': qs_page,
        'tabs': [{'key': k, 'label': label, 'active': k == key} for k, label in dataset_tabs(key)],
        'nav_code': config.get('nav', ''),
    })
