from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from ..models import DataVersion, ImportJob
from ..registry import CRUD, DATASETS
from ..services.exports import build_xlsx, export_title
from ..services.importer import TEMPLATES, confirm_import, preview_upload, template_workbook
from .master import _active, dataset_rows

MAX_UPLOAD_SIZE = 5 * 1024 * 1024


@require_GET
def import_home(request):
    _active(request, 'data-import')
    templates = [{'code': code, 'title': spec['title'], 'sheet': spec['sheet'], 'desc': spec['desc'],
                  'scope': '场景数据' if spec['scope'] == 'version' else '主数据', 'fields': len(spec['columns'])}
                 for code, spec in TEMPLATES.items()]
    versions = DataVersion.objects.select_related('scenario').order_by('is_reference', 'pk')
    recent = ImportJob.objects.select_related('data_version').order_by('-pk')[:5]
    return render(request, 'portal/import_home.html', {
        'templates': templates, 'versions': versions, 'recent': recent, 'nav_code': 'data-import',
        'max_mb': MAX_UPLOAD_SIZE // (1024 * 1024),
    })


@require_GET
def download_template(request, code):
    spec = TEMPLATES.get(code)
    if not spec:
        raise Http404('未知模板')
    data = template_workbook(code)
    resp = HttpResponse(data, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="template_{code}.xlsx"'
    resp['Cache-Control'] = 'no-store'
    return resp


@require_POST
def import_preview_upload(request):
    upload = request.FILES.get('file')
    if not upload:
        messages.error(request, '请选择要上传的 Excel 文件。')
        return redirect('platform:import_home')
    if not upload.name.lower().endswith('.xlsx'):
        messages.error(request, '仅支持 .xlsx 文件。')
        return redirect('platform:import_home')
    data = upload.read()
    if len(data) > MAX_UPLOAD_SIZE:
        messages.error(request, '文件超过 5MB 限制，请拆分后上传。')
        return redirect('platform:import_home')
    dv_id = request.POST.get('data_version') or ''
    dv = None
    if dv_id:
        dv = DataVersion.objects.filter(pk=dv_id).first()
    job = preview_upload(upload.name, data, dv)
    if job.status == 'invalid':
        messages.error(request, f'预校验未通过，共 {job.error_count} 项错误；未写入任何业务数据。')
    else:
        messages.success(request, f'预校验通过，共 {job.row_count} 行数据待确认；预览阶段未写入业务数据。')
    return redirect('platform:import_preview_view', pk=job.pk)


@require_GET
def import_preview_view(request, pk):
    _active(request, 'data-import')
    job = get_object_or_404(ImportJob.objects.select_related('data_version'), pk=pk)
    preview_items = []
    for sheet, info in (job.preview or {}).items():
        preview_items.append({'sheet': sheet, **info})
    return render(request, 'portal/import_preview.html', {
        'job': job, 'preview_items': preview_items, 'nav_code': 'data-import',
    })


@require_POST
def import_confirm(request, pk):
    job = get_object_or_404(ImportJob, pk=pk)
    try:
        confirm_import(job)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect('platform:import_preview_view', pk=job.pk)
    except Exception as exc:  # 事务已回滚，提示具体错误
        messages.error(request, f'导入失败并已整体回滚：{exc}')
        return redirect('platform:import_preview_view', pk=job.pk)
    messages.success(request, f'导入成功：{job.file_name}，写入 {sum(job.applied_summary.values())} 条业务记录。')
    return redirect('platform:import_record', pk=job.pk)


@require_GET
def import_records(request):
    _active(request, 'data-records')
    qs = ImportJob.objects.select_related('data_version').order_by('-pk')
    status = (request.GET.get('status') or '').strip()
    if status:
        qs = qs.filter(status=status)
    page_obj = Paginator(qs, 15).get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'portal/import_records.html', {
        'page_obj': page_obj, 'qs': params.urlencode(), 'status': status,
        'status_choices': ImportJob.STATUS, 'nav_code': 'data-records',
    })


@require_GET
def import_record_detail(request, pk):
    _active(request, 'data-records')
    job = get_object_or_404(ImportJob.objects.select_related('data_version'), pk=pk)
    applied = list((job.applied_summary or {}).items())
    return render(request, 'portal/import_record.html', {'job': job, 'applied': applied, 'nav_code': 'data-records'})


@require_GET
def validation(request):
    _active(request, 'data-validation')
    invalid_jobs = ImportJob.objects.exclude(status__in=['imported', 'preview']).order_by('-pk')[:20]
    counts = []
    for key, cfg in {**CRUD, **DATASETS}.items():
        counts.append({'key': key, 'title': cfg['title'], 'count': cfg['model'].objects.count()})
    latest_imported = ImportJob.objects.filter(status='imported').order_by('-confirmed_at').first()
    return render(request, 'portal/validation.html', {
        'invalid_jobs': invalid_jobs, 'counts': counts, 'latest_imported': latest_imported,
        'nav_code': 'data-validation',
    })


@require_GET
def export_home(request):
    _active(request, 'data-export')
    groups = [
        ('基础数据', [(k, cfg['title'], cfg['model'].objects.count()) for k, cfg in CRUD.items()]),
        ('结构化业务数据', [(k, cfg['title'], cfg['model'].objects.count()) for k, cfg in DATASETS.items()]),
    ]
    return render(request, 'portal/export_home.html', {'groups': groups, 'nav_code': 'data-export'})


@require_GET
def export_dataset(request, key):
    title = export_title(key)
    if not title:
        raise Http404('未知导出数据集')
    rows, context = None, {}
    if key in DATASETS and request.GET:
        rows, _, _, _, context = dataset_rows(request, key, DATASETS[key])
    data = build_xlsx(key, rows, context.get('totals'))
    resp = HttpResponse(data, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    safe = key.replace('/', '_')
    resp['Content-Disposition'] = f'attachment; filename="dev01_{safe}.xlsx"'
    resp['Cache-Control'] = 'no-store'
    return resp
