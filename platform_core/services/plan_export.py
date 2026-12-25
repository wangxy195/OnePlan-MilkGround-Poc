"""DEV-02 计划运行 Excel 导出：页面展示与导出使用同一份 PlanResult/SupplyGap/PlanAdjustment 数据。"""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from django.utils.timezone import localtime


def _local_str(dt, fmt='%Y-%m-%d %H:%M'):
    if not dt:
        return ''
    try:
        return localtime(dt).strftime(fmt)
    except Exception:
        return dt.strftime(fmt)


def _sheet(wb, title, headers, rows):
    ws = wb.create_sheet(title[:28])
    ws.append(headers)
    for row in rows:
        ws.append(row)
    for idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=idx)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='163650')
        ws.column_dimensions[get_column_letter(idx)].width = min(42, max(14, len(str(headers[idx - 1])) * 2 + 4))
    ws.freeze_panes = 'A2'
    return ws


def plan_result_rows(run):
    rows = []
    for r in run.plan_results.select_related('factory', 'line', 'sku', 'uom').order_by(
            'plan_date', 'line__code', 'shift_code', 'sku__code'):
        rows.append([
            r.plan_date.strftime('%Y-%m-%d'), r.factory.code if r.factory else '', r.line.code if r.line else '',
            r.shift_code, r.sku.code, str(r.quantity), r.uom.code, r.status, r.note,
        ])
    return rows


PLAN_RESULT_HEADERS = ['计划日期', '工厂', '产线', '班次', 'SKU', '计划数量', '单位', '状态', '说明']


def build_plan_run_xlsx(run):
    wb = Workbook()
    wb.remove(wb.active)
    result = run.result or {}
    metrics = result.get('metrics') or []
    summary_rows = [
        ['计划运行', f'#{run.pk}'], ['计划类型', run.get_run_type_display()], ['规则版本', run.rule_version],
        ['方案名称', run.scenario.title if run.scenario_id else run.data_version.name], ['数据版本', run.data_version.code], ['状态', run.status], ['输入快照哈希', run.input_hash],
        ['生成时间', _local_str(run.created_at)],
        ['确认时间', _local_str(run.confirmed_at)],
        ['上游计划运行', f'#{run.source_run_id}' if run.source_run_id else ''],
        ['数据性质', '合成数据 / 演示假设（不代表客户确认口径）'],
    ]
    for m in metrics:
        summary_rows.append([m.get('label', ''), m.get('value', '')])
    for m in (result.get('gross_fulfillment_metrics') or []):
        summary_rows.append([m.get('label', ''), m.get('value', '')])
    _sheet(wb, '运行摘要', ['项目', '值'], summary_rows)

    _sheet(wb, '计划结果', PLAN_RESULT_HEADERS, plan_result_rows(run))

    gap_rows = []
    for g in run.gaps.select_related('sku', 'node', 'uom', 'plan_result').order_by('gap_date', 'sku__code'):
        gap_rows.append([g.sku.code, g.node.code if g.node else '', g.gap_date.strftime('%Y-%m-%d'),
                         str(g.gap_qty), g.uom.code, g.plan_result_id or '', g.reason])
    _sheet(wb, '供需缺口', ['SKU', '节点', '缺口日期', '缺口数量', '单位', '关联计划结果', '原因'], gap_rows)

    rule_rows = []
    for a in run.assumptions or []:
        rule_rows.append([a.get('code', ''), a.get('name', ''), a.get('param', ''), a.get('unit', ''),
                          a.get('constraint_type', ''), a.get('status', ''), '是' if a.get('is_assumption') else '否'])
    _sheet(wb, '规则与假设', ['规则编号', '规则名称', '参数值', '单位', '约束类型', '确认状态', '假设标识'], rule_rows)

    _sheet(wb, '提示与跳过', ['提示内容'], [[w] for w in (run.warnings or [])])

    adj_rows = []
    for adj in run.adjustments.select_related('plan_result').order_by('pk'):
        pr = adj.plan_result
        adj_rows.append([adj.pk, pr.plan_date.strftime('%Y-%m-%d'), pr.line.code if pr.line else '', pr.shift_code,
                         pr.sku.code, adj.action, str(adj.before_qty), str(adj.after_qty), adj.reason,
                         adj.created_by, _local_str(adj.created_at)])
    _sheet(wb, '调整记录', ['调整编号', '计划日期', '产线', '班次', 'SKU', '调整类型', '调整前', '调整后', '原因', '操作人', '时间'], adj_rows)

    release_rows = []
    for r in run.plan_results.select_related('line', 'sku').order_by('plan_date', 'line__code', 'shift_code', 'sku__code'):
        release_rows.append([r.plan_date.strftime('%Y-%m-%d'), r.line.code if r.line else '', r.shift_code, r.sku.code,
                             r.batch_code, r.status, str(r.quantity),
                             _local_str(r.completion_time),
                             _local_str(r.expected_release_time),
                             _local_str(r.available_time),
                             r.release_status or ''])
    _sheet(wb, '质量放行与组批', ['计划日期', '产线', '班次', 'SKU', '组批编号', '状态', '数量', '生产完成', '预计放行', '可用供给时间', '放行状态'], release_rows)

    semi_rows = []
    for b in run.semi_batches.select_related('semi_finished', 'factory', 'line', 'uom').order_by('plan_date', 'line__code', 'batch_code'):
        semi_rows.append([b.batch_code, b.semi_finished.code, b.factory.code if b.factory else '', b.line.code if b.line else '',
                          b.plan_date.strftime('%Y-%m-%d'), b.shift_code, str(b.good_qty), str(b.raw_input_qty),
                          str(b.yield_rate), str(b.hours_used), str(b.extra_qty), b.uom.code, b.note])
    _sheet(wb, '半成品组批', ['组批编号', '半成品', '工厂', '产线', '计划日期', '班次', '合格产出', '投料数量', '收率', '占用工时', '组批余量', '单位', '说明'], semi_rows)

    ff_rows = []
    for f in (run.result or {}).get('fulfillment', []):
        ff_rows.append([f['sku_code'], f['node_code'], f['gap_date'], f['due_time'], f['demand_gap'],
                        f['on_time_qty'], f['delayed_qty'], f['unmet_qty'], f['reason']])
    _sheet(wb, '质量放行保供', ['SKU', '节点', '缺口日期', '需求交期', '需求缺口', '按期满足量', '延期可满足量', '未满足量', '缺口原因'], ff_rows)

    gross_rows = []
    for g in (run.result or {}).get('gross_fulfillment', []):
        gross_rows.append([g.get('sku_code', ''), g.get('node_code', ''), g.get('demand_date', ''), g.get('due_time', ''),
                           g.get('demand_qty', ''), g.get('on_time_qty', ''), g.get('delayed_qty', ''), g.get('unmet_qty', ''),
                           g.get('reason', ''),
                           ';'.join(f'{k}:{v}' for k, v in (g.get('on_time_sources') or {}).items())])
    if gross_rows:
        _sheet(wb, '全需求口径保供', ['SKU', '节点', '需求日期', '需求交期', '需求数量', '按期满足', '延期满足', '最终未满足', '原因', '按期来源'], gross_rows)

    weekly_rows = []
    for w in (run.result or {}).get('weekly_rows', []):
        weekly_rows.append([w['week_start'], w['week_end'], w['sku_code'], w['node_code'], w['opening_inventory'],
                            w['demand_qty'], w['confirmed_supply'], w['planned_supply'], w['ending_inventory'],
                            w['net_requirement'], w['on_time_satisfied'], w['on_time_gap'], w['satisfaction_rate']])
    if weekly_rows:
        _sheet(wb, '周度供需平衡', ['周开始', '周结束', 'SKU', '节点', '期初库存', '需求', '确认供给', '计划供给', '预计期末库存', '净需求', '按期满足', '按期缺口', '满足率(%)'], weekly_rows)

    stream = BytesIO()
    wb.save(stream)
    return stream.getvalue()
