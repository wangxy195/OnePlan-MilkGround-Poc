"""DEV-03 调拨运行 Excel 导出：与页面共用 TransferRun.result / TransferSuggestion / TransferAdjustment 数据。"""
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
    for r in rows:
        ws.append(r)
    for i in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=i)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='163650')
        ws.column_dimensions[get_column_letter(i)].width = min(42, max(14, len(str(headers[i - 1])) * 2 + 4))
    ws.freeze_panes = 'A2'
    return ws


def build_transfer_run_xlsx(run):
    wb = Workbook(); wb.remove(wb.active)
    res = run.result or {}
    summary = [
        ['运行编号', f'#{run.pk}'], ['运行类型', '低温动态保供与调拨'], ['规则版本', run.rule_version],
        ['方案名称', run.scenario.title if run.scenario_id else run.data_version.name], ['数量单位', '箱'], ['数据版本', run.data_version.code], ['阶段', run.stage], ['状态', run.status],
        ['输入修订', run.input_revision], ['输入快照哈希', run.input_hash],
        ['选定需求版本', run.selected_demand_version.code if run.selected_demand_version else ''],
        ['父运行', f'#{run.parent_run_id}' if run.parent_run_id else ''],
        ['生成时间', _local_str(run.created_at)],
        ['确认时间', _local_str(run.confirmed_at)],
        ['数据性质', '合成数据/演示假设；POC建议确认，不代表真实下单、锁库或发运'],
    ]
    for m in res.get('metrics', []):
        summary.append([m.get('label', ''), m.get('value', '')])
    _sheet(wb, '运行摘要', ['项目', '值'], summary)
    snap = res.get('selected_demand_version') or {}
    ref = [
        ['方案名称', run.scenario.title if run.scenario_id else run.data_version.name], ['数量单位', '箱'], ['数据版本', run.data_version.code], ['输入修订', run.input_revision], ['输入快照哈希', run.input_hash],
        ['需求版本', snap.get('code', '')], ['保供阶段', run.stage],
        ['快照批次数量', len((run.snapshot or {}).get('batches', []))],
        ['快照目标数量', len((run.snapshot or {}).get('targets', []))],
        ['快照车次数量', len((run.snapshot or {}).get('trips', []))],
        ['对账恒等式', '总需求 = 按期满足 + 延期满足 + 最终未满足' if (res.get('reconciliation') or {}).get('equation_ok') else '不通过'],
    ]
    _sheet(wb, '输入快照引用', ['项目', '值'], ref)
    _sheet(wb, '战区保供', ['战区', 'SKU', '目标节点', '目标日期', '交期', '优先级', '需求数量', '阶段目标', '既有按期覆盖', '既有延期覆盖', '调拨前净需求', '既有供给明细'],
           [[t.get('zone_code', ''), t.get('sku_code', ''), t.get('target_node_code', ''), t.get('target_date', ''),
             t.get('due_time', ''), t.get('priority', ''), t.get('demand_qty', ''), t.get('target_qty', ''),
             t.get('existing_ontime', ''), t.get('existing_delayed', ''), t.get('pre_net_requirement', ''),
             ';'.join(f"{d.get('source_type')}:{d.get('qty')}" for d in t.get('existing_detail', []))]
            for t in res.get('targets', [])])
    sugs = list(run.suggestions.select_related('zone', 'sku', 'source_node', 'target_node', 'route', 'trip').order_by('pk'))
    _sheet(wb, '批次分货', ['建议ID', '战区', 'SKU', '批次', '来源', '目标', '路线', '类型', '车次', '数量', '载重kg', '容积m3', '到达时间', '按期', '供给性质', '状态', '说明'],
           [[s.pk, s.zone.code, s.sku.code, s.batch_no, s.source_node.code if s.source_node else '',
             s.target_node.code if s.target_node else '', s.route.code if s.route else '',
             s.route.route_type if s.route else '', s.trip.trip_code if s.trip else '', str(s.qty), str(s.weight_kg),
             str(s.volume_m3), _local_str(s.arrival_time),
             '是' if s.is_on_time else '否', s.supply_status, s.status, s.reason] for s in sugs])
    _sheet(wb, '车次及装载', ['车次', '路线', '类型', '车辆', '发车', '到达', '载重上限', '容积上限', '已占载重', '已占容积', '合计占用kg（含既有）', '合计占用m³（含既有）', '剩余载重', '剩余容积', '载重负荷%', '任务'],
           [[t.get('trip_code', ''), t.get('route_code', ''), t.get('route_type', ''), t.get('vehicle_code', ''),
             t.get('depart', ''), t.get('arrival', ''), t.get('capacity_kg', ''), t.get('capacity_m3', ''),
             t.get('occupied_existing_kg', ''), t.get('occupied_existing_m3', ''), t.get('used_kg', ''),
             t.get('used_m3', ''), t.get('remaining_kg', ''), t.get('remaining_m3', ''), t.get('weight_load_pct', ''),
             ';'.join(f"{x.get('sku_code')}×{x.get('qty')}" for x in t.get('tasks', []))]
            for t in res.get('trip_loads', [])])
    _sheet(wb, '运输分段', ['分段', '车次', '路线', '起点', '终点', '发车', '到达', '数量', '载重kg', '容积m3', '温区'],
           [[s.get('leg_no', ''), s.get('trip_code', ''), s.get('route_code', ''), s.get('from_node', ''),
             s.get('to_node', ''), s.get('depart', ''), s.get('arrival', ''), s.get('qty', ''), s.get('weight_kg', ''),
             s.get('volume_m3', ''), s.get('temp_zone', '')] for s in res.get('segments', [])])
    _sheet(wb, '异常及淘汰原因', ['异常编码', '异常说明', '影响对象类型', '影响对象', '业务数量', '车次', '方案调整建议', '严重度'],
           [[e.get('reason_code', ''), e.get('reason_text', ''), e.get('object_type', ''), e.get('object_key', ''),
             e.get('business_qty', ''), e.get('trip_code', ''), e.get('adjustment_action', ''), e.get('severity', '')]
            for e in res.get('exceptions', [])])
    _sheet(wb, '业务规则与方案对比', ['类型', '编号/名称', '参数/值', '说明/结果'],
           [['规则', r.get('code', ''), r.get('param', ''), f"{r.get('name', '')}（{r.get('status', '')}）"] for r in (run.assumptions or [])]
           + [['候选方案', a.get('name', ''), f"按期{a.get('ontime')}/延期{a.get('delayed')}/未满足{a.get('unmet')}", '独立资源快照比较'] for a in res.get('alternatives', [])])
    _sheet(wb, '调整记录', ['编号', '建议ID', '类型', '调整前', '调整后', '原因', '操作人', '时间'],
           [[a.pk, a.suggestion_id or '', a.action, str(a.before_data), str(a.after_data), a.reason, a.created_by,
             _local_str(a.created_at)] for a in run.adjustments.select_related('suggestion').order_by('pk')])
    stream = BytesIO(); wb.save(stream); return stream.getvalue()
