"""结构化数据 Excel 导出。列与页面列表共用 registry 定义，保证页面与导出口径一致。"""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from ..registry import CRUD, DATASETS, cell


def get_export_config(key):
    if key in CRUD:
        return CRUD[key], CRUD[key]['model']
    if key in DATASETS:
        return DATASETS[key], DATASETS[key]['model']
    return None, None


def export_title(key):
    cfg, _ = get_export_config(key)
    return cfg['title'] if cfg else None


def export_rows(key, queryset=None):
    cfg, model = get_export_config(key)
    qs = model.objects.all() if queryset is None else queryset
    if cfg.get('select_related'):
        qs = qs.select_related(*cfg['select_related'])
    if cfg.get('order'):
        qs = qs.order_by(*cfg['order'])
    headers = [label for label, _ in cfg['columns']]
    rows = [[cell(obj, path) for _, path in cfg['columns']] for obj in qs]
    return headers, rows


def build_xlsx(key, queryset=None, totals=None):
    cfg, _ = get_export_config(key)
    headers, rows = export_rows(key, queryset)
    wb = Workbook()
    ws = wb.active
    ws.title = cfg['title'][:28]
    ws.append(headers)
    for row in rows:
        ws.append(row)
    for idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=idx)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='163650')
        ws.column_dimensions[get_column_letter(idx)].width = min(40, max(14, len(str(headers[idx - 1])) * 2 + 4))
    ws.freeze_panes = 'A2'
    meta = wb.create_sheet('导出说明')
    meta.append(['项目', '内容'])
    meta.append(['数据集', cfg['title']])
    meta.append(['导出行数', len(rows)])
    meta.append(['数据性质', 'DEV-01 平台数据导出（合成/演示数据，不代表客户确认口径）'])
    meta.append(['口径说明', '列与页面列表一致，由统一 registry 渲染'])
    if totals is not None:
        meta.append(['净需求口径', '预测已含的订单和急单保留明细，不重复累计'])
        for total in totals:
            meta.append([f"筛选后净需求（{total['uom__name']}）", total['qty']])
    stream = BytesIO()
    wb.save(stream)
    return stream.getvalue()
