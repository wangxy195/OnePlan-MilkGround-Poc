from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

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
            except (ValueError, TypeError):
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


@require_http_methods(['GET'])
def dataset_list(request, key):
    config = DATASETS.get(key)
    if not config:
        raise Http404('未知数据集')
    _active(request, config.get('nav', ''))
    model = config['model']
    qs = model.objects.all()
    if config.get('select_related'):
        qs = qs.select_related(*config['select_related'])
    qs, q, applied, filter_ui = _apply_filters(request, qs, config)
    page_obj, qs_page = _pagination(request, qs, 15)
    return render(request, 'portal/dataset_list.html', {
        'key': key, 'cfg': config, 'title': config['title'],
        'page_obj': page_obj, 'columns': config['columns'], 'q': q,
        'filter_ui': filter_ui, 'applied_filters': applied, 'qs': qs_page,
        'tabs': [{'key': k, 'label': label, 'active': k == key} for k, label in dataset_tabs(key)],
        'nav_code': config.get('nav', ''),
    })
