"""生成 DEV-04 标准空白/合成模板及 MASTER-A/MASTER-B V0/V1/V2 合成导入工作簿。"""
from pathlib import Path
from datetime import date
from django.conf import settings
from django.core.management.base import BaseCommand
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from platform_core.services.importer import TEMPLATES


def _dt(day, h, m=0):
    return f'2026-12-{day:02d} {h:02d}:{m:02d}'


def write_wb(path, rows_by_code):
    wb = Workbook(); wb.remove(wb.active)
    for code in rows_by_code:
        spec = TEMPLATES[code]
        ws = wb.create_sheet(spec['sheet'][:31])
        ws.append([c['h'] for c in spec['columns']])
        for i in range(1, len(spec['columns']) + 1):
            cell = ws.cell(row=1, column=i); cell.font = Font(bold=True, color='FFFFFF'); cell.fill = PatternFill('solid', fgColor='163650')
        for row in rows_by_code[code]:
            ws.append([row.get(c['k'], '') for c in spec['columns']])
        ws.freeze_panes = 'A2'
    guide = wb.create_sheet('填写说明')
    guide.append(['说明', 'DEV-04 合成标准模板（非客户原始模板）；所有数据为合成数据/演示假设，正式客户字段映射待确认'])
    guide.append(['数据性质', '合成数据/演示假设，不代表客户真实数据或已确认规则'])
    wb.save(path)


def master_a_rows(ver):
    scn = f'MASTER-A-{ver}'
    demand_a = 630 if ver == 'V0' else 780
    demand_b = 100 if ver == 'V0' else 120
    cap_a = 200 if ver != 'V1' else 100
    weights = ';'.join(f'{d}:{1 if d <= 7 else (2 if d <= 14 else 0)}' for d in range(1, 32))
    rows = {
        'C01': [dict(scenario_code=scn, scenario_name=f'MASTER-A {ver} 乳业集成计划合成场景', chain='计划', case_type='基准' if ver == 'V0' else ('异常' if ver == 'V1' else '演练'), description='月度需求→S&OP→双厂MPS→半成品分装→物料→日计划→放行→保供', data_nature='合成数据')],
        'A01X': [
            dict(scenario_code=scn, version_code=f'DV-MA-{ver}', granularity='月', period_start=date(2026, 12, 1), period_end=date(2026, 12, 31), split_profile_code='SP-MA-MONTH', split_basis='月', split_weights=weights, demand_kind='预测', included='否', adjust_type='正常', priority=100, due_time='', sku_code='SKU-125-A', node_code='N-ZA', quantity=demand_a, uom_code='BOX', data_nature='合成数据', source='合成Excel'),
            dict(scenario_code=scn, version_code=f'DV-MA-{ver}', granularity='日', period_start=date(2026, 12, 10), period_end='', split_profile_code='', split_basis='', split_weights='', demand_kind='预测', included='否', adjust_type='正常', priority=100, due_time=_dt(10, 18), sku_code='SKU-125-B', node_code='N-ZA', quantity=demand_b, uom_code='BOX', data_nature='合成数据', source='合成Excel'),
        ],
        'A02': [dict(scenario_code=scn, sku_code='SKU-125-A', node_code='N-ZA', supply_type='现货', quantity=100, available_date=date(2026, 12, 1), uom_code='BOX', source='合成Excel', data_nature='合成数据')],
        'A03X': [
            dict(scenario_code=scn, factory_code='F01', line_code='L01', sku_code='SKU-125-A', qualified='是', capacity_rate=cap_a, rate_uom_code='KG', shift_hours=8, downtime_minutes=0, effective_from=date(2026, 12, 1), effective_to=date(2026, 12, 31), min_batch_qty=50, continuous_hours=0.5, data_nature='演示假设'),
            dict(scenario_code=scn, factory_code='F01', line_code='L01', sku_code='SKU-125-B', qualified='是', capacity_rate=0.2, rate_uom_code='TON', shift_hours=8, downtime_minutes=0, effective_from=date(2026, 12, 1), effective_to=date(2026, 12, 31), min_batch_qty=50, continuous_hours=0.25, data_nature='演示假设'),
            dict(scenario_code=scn, factory_code='F01', line_code='L02', sku_code='SKU-125-B', qualified='是', capacity_rate=120, rate_uom_code='BOX', shift_hours=8, downtime_minutes=0, effective_from=date(2026, 12, 1), effective_to=date(2026, 12, 31), min_batch_qty=50, continuous_hours=0.25, data_nature='演示假设'),
        ],
        'A04X': [],
        'A05X': [],
        'A05': [],
        'A06': [
            dict(scenario_code=scn, semi_code='SF-MASTER', semi_name='MASTER 发酵乳基料（合成）', semi_uom='KG', min_batch=100, max_batch=500, continuous_hours=0.5, yield_rate='0.95', production_rate=400, line_code='L03', sku_code='SKU-125-A', qty_per_unit=2, split_ratio='0.6', ratio_adjustable='是', min_ratio='0.0', max_ratio='1.0', batch_enabled='是', data_nature='演示假设'),
            dict(scenario_code=scn, semi_code='SF-MASTER', semi_name='MASTER 发酵乳基料（合成）', semi_uom='KG', min_batch=100, max_batch=500, continuous_hours=0.5, yield_rate='0.95', production_rate=400, line_code='L03', sku_code='SKU-125-B', qty_per_unit=2, split_ratio='0.4', ratio_adjustable='是', min_ratio='0.0', max_ratio='1.0', batch_enabled='是', data_nature='演示假设'),
        ],
        'A07': [dict(scenario_code=scn, override_type='放行参数', target_key='全部', param_value='8' if ver == 'V1' else '4', unit='小时', confirmation_status='演示假设', note='MASTER-A 质量放行周期', data_nature='演示假设')],
    }
    for day in range(1, 15):
        for code in ('L01', 'L02', 'L03'):
            line = dict(scenario_code=scn, factory_code='F01', line_code=code, sku_code='', plan_date=date(2026, 12, day), shift_code='D1', start_time=_dt(day, 8), end_time=_dt(day, 16), calendar_type='生产', downtime_minutes=0, frozen_qty='', release_time='', source_doc_no='', source_line_no='', batch_no='', supply_node_code='', data_nature='合成数据')
            if code == 'L01' and day == 10:
                line.update(sku_code='SKU-125-A', frozen_qty=50, release_time=_dt(10, 20), source_doc_no='FD-MASTER-A', source_line_no='1', batch_no='BFD-MA-1')
            rows['A04X'].append(line)
    mats = [('MAT-MA-A', 'MASTER A包材（合成）', 'SKU-125-A')]
    mat_rows = []
    if ver == 'V0':
        mat_rows = [('MAT-MA-A', 400, date(2026, 12, 1), _dt(1, 8), 'B1'), ('MAT-MA-B', 300, date(2026, 12, 1), _dt(1, 8), 'B1')]
    elif ver == 'V1':
        mat_rows = [('MAT-MA-A', 250, date(2026, 12, 1), _dt(1, 8), 'B1'), ('MAT-MA-A', 150, date(2026, 12, 13), _dt(13, 8), 'B2'), ('MAT-MA-B', 250, date(2026, 12, 1), _dt(1, 8), 'B1')]
    else:
        mat_rows = [('MAT-MA-A', 300, date(2026, 12, 1), _dt(1, 8), 'B1'), ('MAT-MA-A', 250, date(2026, 12, 10), _dt(10, 8), 'B2'), ('MAT-MA-B', 300, date(2026, 12, 1), _dt(1, 8), 'B1')]
    for code, qty, day, at, batch in mat_rows:
        idx = 1 if code.endswith('B') else 0
        rows['A05X'].append(dict(scenario_code=scn, factory_code='F01', node_code='N-WH01', material_code=code, material_name='MASTER包材（合成）', quantity=qty, uom_code='SET', doc_no=f'PO-MA-{ver}-{code}', line_no='1', batch_no=batch, available_at=at, data_nature='合成数据'))
    for sku, code, qty in [('SKU-125-A', 'MAT-MA-A', 500), ('SKU-125-B', 'MAT-MA-B', 400)]:
        rows['A05'].append(dict(scenario_code=scn, sku_code=sku, material_code=code, material_name='MASTER包材（合成）', qty_per_unit=1, uom_code='SET', available_qty=qty, expected_arrival=_dt(1, 8), data_nature='合成数据'))
    return rows


def master_b_rows(ver):
    scn = f'MASTER-B-{ver}'
    dv = f'DV-MB-{ver}'
    rel = _dt(9, 8) if ver != 'V1' else _dt(10, 15)
    rel_status = '已放行' if ver != 'V1' else '待放行'
    rows = {
        'C01': [dict(scenario_code=scn, scenario_name=f'MASTER-B {ver} 低温C端动态保供合成场景', chain='低温调拨', case_type='基准' if ver == 'V0' else ('异常' if ver == 'V1' else '演练'), description='战区目标→既有抵扣→批次→双来源→拼车/直发/两段独立中转→异常改派→恢复', data_nature='合成数据')],
        'B05X': [dict(sku_code='SKU-125-A', gross_weight_kg='2.5', box_volume_m3='0.02', min_shelf_days=7, data_nature='演示假设'), dict(sku_code='SKU-125-B', gross_weight_kg='2.4', box_volume_m3='0.019', min_shelf_days=7, data_nature='演示假设')],
        'B01X': [
            dict(scenario_code=scn, version_code=dv, zone_code='Z-A', target_node_code='N-ZA', sku_code='SKU-125-A', demand_date=date(2026, 12, 10), due_time=_dt(10, 18), demand_qty=60, stage='常规', priority=10, target_qty=60, uom_code='BOX', data_nature='合成数据'),
            dict(scenario_code=scn, version_code=dv, zone_code='Z-A', target_node_code='N-ZA', sku_code='SKU-125-B', demand_date=date(2026, 12, 10), due_time=_dt(10, 18), demand_qty=50, stage='常规', priority=20, target_qty=50, uom_code='BOX', data_nature='合成数据'),
            dict(scenario_code=scn, version_code=dv, zone_code='Z-B', target_node_code='N-ZB', sku_code='SKU-125-A', demand_date=date(2026, 12, 10), due_time=_dt(10, 18), demand_qty=40, stage='常规', priority=15, target_qty=40, uom_code='BOX', data_nature='合成数据'),
        ],
        'B02X': [
            dict(scenario_code=scn, node_code='N-ZA', sku_code='SKU-125-A', batch_no='MB-LOCAL-A', production_date=date(2026, 12, 5), expiry_date=date(2026, 12, 25), qty=10, reserved_qty=0, frozen_qty=0, release_status='已放行', expected_release_time='', actual_release_time=_dt(9, 8), data_cutoff=_dt(7, 0), temp_zone='冷藏', data_nature='合成数据'),
            dict(scenario_code=scn, node_code='N-ZB', sku_code='SKU-125-A', batch_no='MB-LOCAL-B', production_date=date(2026, 12, 5), expiry_date=date(2026, 12, 25), qty=10, reserved_qty=0, frozen_qty=0, release_status='已放行', expected_release_time='', actual_release_time=_dt(9, 8), data_cutoff=_dt(7, 0), temp_zone='冷藏', data_nature='合成数据'),
            dict(scenario_code=scn, node_code='N-WH02', sku_code='SKU-125-A', batch_no='MB-MAIN-A', production_date=date(2026, 12, 5), expiry_date=date(2026, 12, 25), qty=100, reserved_qty=0, frozen_qty=0, release_status=rel_status, expected_release_time=(rel if ver == 'V1' else ''), actual_release_time=('' if ver == 'V1' else rel), data_cutoff=_dt(7, 0), temp_zone='冷藏', data_nature='合成数据'),
            dict(scenario_code=scn, node_code='N-WH02', sku_code='SKU-125-B', batch_no='MB-MAIN-B', production_date=date(2026, 12, 5), expiry_date=date(2026, 12, 25), qty=100, reserved_qty=0, frozen_qty=0, release_status='已放行', expected_release_time='', actual_release_time=_dt(9, 8), data_cutoff=_dt(7, 0), temp_zone='冷藏', data_nature='合成数据'),
            dict(scenario_code=scn, node_code='N-WH01', sku_code='SKU-125-A', batch_no='MB-BAK-A', production_date=date(2026, 12, 5), expiry_date=date(2026, 12, 26), qty=30, reserved_qty=0, frozen_qty=0, release_status='已放行', expected_release_time='', actual_release_time=_dt(9, 8), data_cutoff=_dt(7, 0), temp_zone='冷藏', data_nature='合成数据'),
        ],
        'B03X': [
            dict(scenario_code=scn, record_type='直发', doc_no='MB-DIRECT-1', doc_line='1', zone_code='Z-A', source_node_code='N-WH01', target_node_code='N-ZA', sku_code='SKU-125-B', batch_no='MB-DIRECT-B', qty=10, ship_time=_dt(9, 8), arrival_time=_dt(10, 10), actual_arrival_time='', business_status='在途', is_in_stock='否', deduct_target='是', data_cutoff=_dt(7, 0), temp_zone='冷藏', data_nature='合成数据'),
            dict(scenario_code=scn, record_type='调拨在途', doc_no='MB-STOCK-1', doc_line='1', zone_code='Z-B', source_node_code='N-WH01', target_node_code='N-ZB', sku_code='SKU-125-A', batch_no='MB-STK-A', qty=5, ship_time=_dt(9, 8), arrival_time=_dt(10, 9), actual_arrival_time='', business_status='在途', is_in_stock='是', deduct_target='是', data_cutoff=_dt(7, 0), temp_zone='冷藏', data_nature='合成数据'),
        ],
        'B07X': [
            dict(scenario_code=scn, zone_code='Z-A', source_node_code='N-WH02', sku_code='', priority=10, effective_from=date(2026, 12, 1), enabled='是', data_nature='演示假设'),
            dict(scenario_code=scn, zone_code='Z-A', source_node_code='N-WH01', sku_code='', priority=20, effective_from=date(2026, 12, 1), enabled='是', data_nature='演示假设'),
            dict(scenario_code=scn, zone_code='Z-B', source_node_code='N-WH02', sku_code='', priority=10, effective_from=date(2026, 12, 1), enabled='是', data_nature='演示假设'),
            dict(scenario_code=scn, zone_code='Z-B', source_node_code='N-WH01', sku_code='', priority=20, effective_from=date(2026, 12, 1), enabled='是', data_nature='演示假设'),
        ],
        'B06X': [],
        'B04X': [],
    }
    def trip_row(route_code, route_name, rtype, origin, dest, leg_no, leg_hours, handling, leg_temp, veh_code, veh_name, veh_type, trip_code, dep, arr, cap_kg, cap_m3, occ_kg, occ_m3, dws, dwe, rws, rwe, temp, ven, ten, tstatus, group='', tleg='', leg1='', leg2='', trip_transit=0, leg_temp2=None):
        return dict(scenario_code=scn, route_code=route_code, route_name=route_name, route_type=rtype, leg_no=leg_no, origin_code=origin, destination_code=dest,
                    leg_transit_hours=leg_hours, handling_hours=handling, leg_temp_zones=leg_temp or '冷藏', vehicle_code=veh_code, vehicle_name=veh_name, vehicle_type=veh_type,
                    trip_code=trip_code, depart_time=dep, arrival_time=arr, leg1_arrival_time=leg1, leg2_depart_time=leg2, trip_transit_hours=trip_transit,
                    capacity_kg=cap_kg, capacity_m3=cap_m3, occupied_kg=occ_kg, occupied_m3=occ_m3, depart_window_start=dws, depart_window_end=dwe,
                    receive_window_start=rws, receive_window_end=rwe, temp_zones=temp, vehicle_enabled=ven, trip_enabled=ten, trip_status=tstatus,
                    transit_group=group, trip_leg_no=tleg, data_cutoff=_dt(7, 0), data_nature='合成数据')
    B = rows['B04X']
    B.append(trip_row('R-MB-POOL', 'MASTER-B 等车合发', '等车合发', 'N-WH02', 'N-ZA', '', '', '', '冷藏', 'V-MB-POOL', 'MASTER-B拼车', '冷藏车', 'TR-MB-POOL', _dt(10, 8), _dt(10, 12), 180, '1.4', 0, 0, _dt(10, 7), _dt(10, 9), _dt(10, 10), _dt(10, 18), '冷藏', '是', '是', '正常'))
    B.append(trip_row('R-MB-SMALL', 'MASTER-B 小车直发', '直送', 'N-WH02', 'N-ZA', '', '', '', '冷藏', 'V-MB-SMALL', 'MASTER-B小车', '冷藏车', 'TR-MB-SMALL', _dt(10, 9), _dt(10, 13), 100, '0.6', 0, 0, _dt(10, 8), _dt(10, 10), _dt(10, 11), _dt(10, 18), '冷藏', '是', '是', '正常'))
    B.append(trip_row('R-MB-BAK', 'MASTER-B 备选仓→战区A', '直送', 'N-WH01', 'N-ZA', '', '', '', '冷藏', 'V-MB-BAK', 'MASTER-B备选车', '冷藏车', 'TR-MB-BAK', _dt(10, 9), _dt(10, 14), 150, '1.5', 0, 0, _dt(10, 8), _dt(10, 10), _dt(10, 12), _dt(10, 18), '冷藏', '是', '是', '正常'))
    B.append(trip_row('R-MB-BAKB', 'MASTER-B 备选仓→战区B', '直送', 'N-WH01', 'N-ZB', '', '', '', '冷藏', 'V-MB-BAKB', 'MASTER-B备选车B', '冷藏车', 'TR-MB-BAKB', _dt(10, 9, 30), _dt(10, 14, 30), 150, '1.5', 0, 0, _dt(10, 8), _dt(10, 10), _dt(10, 12), _dt(10, 18), '冷藏', '是', '是', '正常'))
    # 两段独立车次中转：第一段大车 + 第二段小车（独立车次容量）
    B.append(trip_row('R-MB-TRANSIT', 'MASTER-B 中心仓两段独立中转', '中转', 'N-WH02', 'N-WH03', 1, '2.5', 0, '冷藏', 'V-MB-BIG', 'MASTER-B第一段大车', '冷藏车', 'TR-MB-L1', _dt(10, 8, 30), _dt(10, 11), 200, '2.0', 0, 0, _dt(10, 7, 30), _dt(10, 9), _dt(10, 11), _dt(10, 18), '冷藏', '是', '是', '正常', group='TG-MB1', tleg=1, trip_transit='1.0'))
    B.append(trip_row('R-MB-TRANSIT', 'MASTER-B 中心仓两段独立中转', '中转', 'N-WH03', 'N-ZA', 2, '1.5', 0, '冷藏', 'V-MB-SMALL2', 'MASTER-B第二段小车', '冷藏车', 'TR-MB-L2', _dt(10, 12), _dt(10, 13, 30), 75, '0.75', 0, 0, _dt(10, 11), _dt(10, 13), _dt(10, 12), _dt(10, 18), '冷藏', '是', '是', '正常', group='TG-MB1', tleg=2))
    if ver == 'V1':
        rows['B06X'].append(dict(scenario_code=scn, vehicle_code='V-MB-POOL', enabled='否', max_weight_kg='', max_volume_m3='', note='V1 拼车车辆停用'))
    if ver == 'V2':
        rows['B06X'].append(dict(scenario_code=scn, vehicle_code='V-MB-POOL', enabled='否', max_weight_kg='', max_volume_m3='', note='V2 保持拼车停用'))
        B.append(trip_row('R-MB-SMALL', 'MASTER-B 小车直发', '直送', 'N-WH02', 'N-ZA', '', '', '', '冷藏', 'V-MB-SMALL3', 'MASTER-B新增小车', '冷藏车', 'TR-MB-SMALL2', _dt(10, 8, 30), _dt(10, 12, 30), 100, '0.6', 0, 0, _dt(10, 8), _dt(10, 9), _dt(10, 10), _dt(10, 18), '冷藏', '是', '是', '正常'))
    return rows


class Command(BaseCommand):
    help = 'Generate DEV-04 standard templates and MASTER-A/B synthetic import workbooks.'
    def handle(self, *args, **options):
        out = Path(settings.BASE_DIR) / 'docs/dev04/templates'; out.mkdir(parents=True, exist_ok=True)
        ext_codes = ['A01X','A03X','A04X','A05X','A06','A07','B01X','B02X','B03X','B04X','B05X','B06X','B07X']
        blank = {code: [] for code in ext_codes}
        write_wb(out / 'DEV04_标准扩展空白模板.xlsx', blank)
        sample = {code: [] for code in ext_codes}
        write_wb(out / 'DEV04_脱敏合成样例模板.xlsx', sample)
        for ver in ('V0', 'V1', 'V2'):
            write_wb(out / f'MASTER-A_{ver}.xlsx', master_a_rows(ver))
            write_wb(out / f'MASTER-B_{ver}.xlsx', master_b_rows(ver))
        self.stdout.write(self.style.SUCCESS('DEV-04 templates + MASTER-A/B V0/V1/V2 workbooks generated in docs/dev04/templates/'))
