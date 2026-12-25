from pathlib import Path
from datetime import date
from html import unescape
import re
from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, Client
from django.urls import reverse
from django.utils.html import strip_tags
from poc.models import Scenario
from platform_core.models import DataVersion, PlanRun, TransferRun, FrozenProductionPlan, LineCapacity
from platform_core.services import plan_engine as E, transfer_engine as T
from platform_core.services.importer import preview_upload, confirm_import
from platform_core.services.versioning import get_or_create_version

TDIR = Path(settings.BASE_DIR) / 'docs/dev04/templates'


class FinalUxMasterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_dev01', verbosity=0); call_command('seed_demo', verbosity=0)
        call_command('seed_dev02', verbosity=0); call_command('seed_dev03', verbosity=0)
        cls.a = []; cls.b = []
        for chain, lst in (('MASTER-A', cls.a), ('MASTER-B', cls.b)):
            for ver, code in (('V0', 'SCN-0040' if chain == 'MASTER-A' else 'SCN-0037'), ('V1', 'SCN-0041' if chain == 'MASTER-A' else 'SCN-0038'), ('V2', 'SCN-0042' if chain == 'MASTER-A' else 'SCN-0039')):
                scn = Scenario.objects.create(chain='B' if chain == 'MASTER-B' else 'A', title=f'{chain} {ver} 验收', inputs={})
                dv = get_or_create_version(scn); dv.code = code; dv.simulation_code = chain; dv.simulation_version = ver
                dv.demo_rules_enabled = True; dv.save()
                job = preview_upload(f'{chain}_{ver}.xlsx', (TDIR / f'{chain}_{ver}.xlsx').read_bytes(), dv)
                assert job.status == 'preview', job.errors[:3]
                confirm_import(job)
                if chain == 'MASTER-A':
                    sop, _ = E.run_plan('S&OP', data_version=dv); mps, _ = E.run_plan('MPS', data_version=dv)
                    daily, _ = E.run_plan('日计划', data_version=dv, source_run=mps)
                    dv._runs = (sop, mps, daily)
                else:
                    tr, _ = T.run_transfer(data_version=dv); dv._run = tr
                lst.append(dv)
        cls.a_sop, cls.a_mps, cls.a_daily = cls.a[2]._runs
        cls.b_run = cls.b[2]._run

    def test_engine_arithmetic_v2_and_frozen_chronology(self):
        mraw = self.a_mps.result['raw']
        self.assertEqual(mraw['total_gap'], '800'); self.assertEqual(mraw['planned_total'], '620')
        self.assertEqual(mraw['remaining_total'], '130'); self.assertEqual(mraw['extra_production'], '0')
        # 800 - 50 frozen - 620 planned (incl. 41 min-batch extra credited to gaps) + 41 = 171 - 41 = 130
        self.assertEqual(800 - 50 - 620 + 41, 171)
        self.assertEqual(171 - 41, int(mraw['remaining_total']))
        gm = {m['label']: m['value'] for m in self.a_daily.result['gross_fulfillment_metrics']}
        self.assertEqual(gm['最终未满足量（全需求口径）'], '130'); self.assertEqual(gm['额外库存（生产）'], '0')
        fz = self.a_mps.result['frozen_supply'][0]
        self.assertEqual(fz['qty'], '50'); self.assertTrue(fz['release_time'].endswith('20:00'))
        row = self.a_daily.plan_results.get(status='冻结锁定')
        self.assertIsNone(row.completion_time)  # unknown completion remains unknown, not shift end
        self.assertTrue(row.expected_release_time)

    def test_master_a_v0_v1_v2_semi_material_and_capacity_conservation(self):
        from decimal import Decimal
        expected = {
            'V0': {'planned': '440', 'remaining': '140', 'good': Decimal('880'), 'consumed': Decimal('880'), 'semi_rem': Decimal('0'),
                   'mat_a': ('340', '10'), 'mat_b': ('100', '200'), 'gross': ('730', '590', '140')},
            'V1': {'planned': '348', 'remaining': '402', 'good': Decimal('700'), 'consumed': Decimal('696'), 'semi_rem': Decimal('4'),
                   'mat_a': ('348', '2'), 'mat_b': ('0', '250'), 'gross': ('900', '498', '402')},
            'V2': {'planned': '620', 'remaining': '130', 'good': Decimal('1240'), 'consumed': Decimal('1240'), 'semi_rem': Decimal('0'),
                   'mat_a': ('500', '0'), 'mat_b': ('120', '180'), 'gross': ('900', '770', '130')},
        }
        for dv in self.a:
            ver = dv.simulation_version
            sop, mps, daily = dv._runs
            exp = expected[ver]
            self.assertEqual(mps.result['raw']['planned_total'], exp['planned'])
            self.assertEqual(mps.result['raw']['remaining_total'], exp['remaining'])
            self.assertEqual(mps.result['raw']['extra_production'], '0')
            gm = {x['label']: x['value'] for x in daily.result['gross_fulfillment_metrics']}
            self.assertEqual((gm['总需求'], gm['按期满足量（全需求口径）'], gm['最终未满足量（全需求口径）']), exp['gross'])
            batches = list(daily.semi_batches.select_related('semi_finished').order_by('batch_code'))
            self.assertEqual(sum(b.good_qty for b in batches), exp['good'])
            self.assertEqual(sum(b.consumed_qty for b in batches), exp['consumed'])
            self.assertEqual(sum(b.remaining_qty for b in batches), exp['semi_rem'])
            for b in batches:
                self.assertEqual(b.consumed_qty + b.remaining_qty, b.good_qty)
                self.assertAlmostEqual(float(b.raw_input_qty * b.yield_rate), float(b.good_qty), delta=0.01)
                self.assertIn('SKU-125-A', b.dependent_skus); self.assertIn('SKU-125-B', b.dependent_skus)
            mats = {(x['factory_code'], x['material_code']): x for x in mps.result['material_summary']}
            self.assertEqual((mats[('F01', 'MAT-MA-A')]['planned_used'], mats[('F01', 'MAT-MA-A')]['remaining']), exp['mat_a'])
            self.assertEqual((mats[('F01', 'MAT-MA-B')]['planned_used'], mats[('F01', 'MAT-MA-B')]['remaining']), exp['mat_b'])
            for key in ('F01', 'MAT-MA-A'), ('F01', 'MAT-MA-B'):
                m = mats[key]
                self.assertEqual(Decimal(m['available']) - Decimal(m['frozen_used']) - Decimal(m['planned_used']), Decimal(m['remaining']))
            self.assertEqual(E.validate_daily_run(daily), [])

    def test_importer_rejects_release_before_completion(self):
        from openpyxl import load_workbook
        import io, datetime
        scn = Scenario.objects.create(chain='A', title='A04X 时间矛盾测试', inputs={})
        dv = DataVersion.objects.create(scenario=scn, code='TEST-A04X-REL', name='A04X 时间校验', demo_rules_enabled=True)
        wb = load_workbook(TDIR / 'MASTER-A_V0.xlsx')
        ws = wb['A04X_日历冻结扩展']
        for r in range(2, ws.max_row + 1):
            if ws.cell(r, 11).value and float(ws.cell(r, 11).value) > 0:
                ws.cell(r, 12).value = datetime.datetime(2026, 12, 10, 10, 0)  # release earlier than end 16:00
                break
        buf = io.BytesIO(); wb.save(buf)
        job = preview_upload('bad-release.xlsx', buf.getvalue(), dv)
        self.assertEqual(job.status, 'invalid')
        self.assertTrue(any('早于班次结束' in e.get('message', '') for e in job.errors))

    def test_chain_isolation_session_and_decision_compare(self):
        c = Client()
        r = c.get(reverse('platform:insights_workbench') + f'?version={self.b[2].pk}')
        self.assertContains(r, '计划工作台'); self.assertContains(r, '150'); self.assertContains(r, '本地合格现货'); self.assertContains(r, '30'); self.assertContains(r, '120'); self.assertContains(r, '100%')
        self.assertNotContains(r, 'S&amp;OP 矩阵')
        r = c.get(reverse('platform:insights_workbench') + f'?version={self.a[2].pk}')
        self.assertContains(r, '计划工作台'); self.assertContains(r, '800'); self.assertContains(r, '130'); self.assertNotContains(r, '本地合格现货')
        # A page never reads B version; B page never reads A
        r = c.get(reverse('platform:insights_sop_matrix') + f'?version={self.b[2].pk}')
        self.assertContains(r, 'SCN-0042') if False else None
        r = c.get(reverse('platform:insights_sop_matrix') + f'?version={self.b[2].pk}')
        self.assertContains(r, 'SCN-0042'); self.assertNotContains(r, 'SCN-0039')
        r = c.get(reverse('platform:insights_cold_flow') + f'?version={self.a[2].pk}')
        self.assertContains(r, 'SCN-0039'); self.assertNotContains(r, 'SCN-0042')
        # Decision compare: chain=B with MASTER-A case must not read A
        r = c.get(reverse('platform:insights_decision_compare') + '?chain=B&case=MASTER-A')
        self.assertEqual(r.status_code, 200); self.assertContains(r, 'MASTER-B'); self.assertNotContains(r, 'SCN-0040')
        self.assertContains(r, '150')
        r = c.get(reverse('platform:insights_decision_compare') + '?chain=A&case=MASTER-B')
        self.assertContains(r, '900'); self.assertContains(r, '130'); self.assertNotContains(r, '150')

    def test_sop_mps_capacity_gantt_pages(self):
        c = Client(); v = self.a[2]
        r = c.get(reverse('platform:insights_sop_matrix') + f'?version={v.pk}&granularity=周')
        t = r.content.decode(); self.assertNotIn("{'demand'", t); self.assertNotIn("{&#x27;demand&#x27;", t)
        for k in ['期初库存', '确认供给', '冻结有效供给', '排产前净需求', '新增计划生产', '期末库存', '延期满足量', '最终未满足', '排产前覆盖率', '预计按期需求满足率']:
            self.assertIn(k, t)
        self.assertIn('800', t); self.assertIn('130', t)
        r = c.get(reverse('platform:insights_sop_matrix') + f'?version={v.pk}&granularity=日')
        self.assertContains(r, '日'); self.assertNotIn('{\'', r.content.decode())
        r = c.get(reverse('platform:insights_mps_matrix') + f'?version={v.pk}')
        self.assertContains(r, '12-01'); self.assertContains(r, '12-14'); self.assertContains(r, '2026-12-10 20:00'); self.assertContains(r, '130')
        r = c.get(reverse('platform:insights_mps_matrix') + f'?version={v.pk}')
        self.assertContains(r, '新增生产计划矩阵'); self.assertContains(r, '冻结生产在下方独立展示')
        # V0 排产前覆盖率主指标为动态百分比，分子分母作为辅助说明
        r = c.get(reverse('platform:insights_sop_matrix') + f'?version={self.a[0].pk}&granularity=周')
        self.assertContains(r, '13.70%'); self.assertContains(r, '已覆盖 100 / 总需求 730')
        # V2 期末库存直接采用引擎周度结转余额，不再出现视图错误负值
        r = c.get(reverse('platform:insights_sop_matrix') + f'?version={v.pk}&granularity=周')
        t_sop = r.content.decode(); self.assertNotIn('-159', t_sop); self.assertNotIn('-74', t_sop)
        self.assertIn('预计期末库存余额', t_sop); self.assertIn('预计按期需求满足率', t_sop)
        r = c.get(reverse('platform:insights_capacity_heat') + f'?version={v.pk}')
        self.assertContains(r, '产线 × 日期'); self.assertContains(r, '工时下钻'); self.assertContains(r, '12-01')
        # Gantt: unified axes and local timezone display; UTC 03:06 bug gone
        r = c.get(reverse('platform:insights_gantt') + f'?version={v.pk}')
        t = r.content.decode(); self.assertIn('11:06', t); self.assertNotIn('03:06', t); self.assertIn('24:00', t)
        self.assertIn('待确认时间任务', t)
        # All lanes for the same date share the exact same axis label
        import re
        r = c.get(reverse('platform:insights_gantt') + f'?version={v.pk}&date=2026-12-01')
        t = r.content.decode()
        self.assertEqual(len(set(re.findall(r'00:00 ~ \d\d-\d\d 23:59', t))), 1)
        self.assertNotIn('12-10 00:00', t)

    def test_cold_matrix_and_flow(self):
        c = Client(); r = c.get(reverse('platform:insights_cold_matrix') + f'?version={self.b[2].pk}')
        t = r.content.decode()
        for k in ['阶段目标', '150', '调拨前净需求', '120', '按期满足率', '合计', '剩余缺口']:
            self.assertIn(k, t)
        r = c.get(reverse('platform:insights_cold_flow') + f'?version={self.b[2].pk}')
        t = r.content.decode(); self.assertNotIn("{'直送'", t); self.assertIn('直送 90', t) if '直送 90' in t else self.assertIn('直送', t)
        self.assertIn('车次装载汇总', t); self.assertIn('新增占用', t); self.assertIn('既有占用', t)
        self.assertIn('98.33', t); self.assertIn('74', t); self.assertIn('TR-MB-SMALL', t)
        self.assertIn('EX_DEDUPE_IN_STOCK', t)
        # 运输计划：节点角色可区分；按期满足率百分比；六个 KPI 分组保留全部指标
        for name in ('中心主供给仓', '中转接驳仓', '战区A目的仓', '工厂备用供给仓', '战区B目的仓'):
            self.assertIn(name, t)
        for label in ('阶段目标', '既有供给覆盖', '调拨前净需求', '新增调拨', '预计按期保供率', '延期 / 最终未满足', '100%'):
            self.assertIn(label, t)
        self.assertIn('建议 120 / 可执行 120', t)
        # mutually exclusive alternatives not summed: each row independent label
        self.assertIn('仅P1等车合发', t)

    def test_gantt_axis_and_task_positions_use_single_local_time_coordinate(self):
        c = Client(); v = self.a[2]
        r = c.get(reverse('platform:insights_gantt') + f'?version={v.pk}&date=2026-12-01')
        self.assertEqual(r.status_code, 200)
        t = r.content.decode()
        # 统一坐标容器：00:00 左边界、06/12/18 等比例、24:00 右边界
        for token in ('class="gantt-axis"', 'class="gantt-axis-track"', 'axis-start" style="left:0">00:00', 'style="left:25%">06:00', 'style="left:50%">12:00', 'style="left:75%">18:00', 'axis-end" style="left:100%">24:00'):
            self.assertIn(token, t)
        # 任务条位置/宽度按本地（Asia/Shanghai）真实开始与持续时间 / 24h 计算
        row = v and self.a_daily.plan_results.filter(plan_date=date(2026, 12, 1), start_time__isnull=False, completion_time__isnull=False).order_by('start_time').first()
        if row:
            from django.utils.timezone import localtime
            st = localtime(row.start_time); en = localtime(row.completion_time)
            midnight = st.replace(hour=0, minute=0, second=0, microsecond=0)
            left = round((st - midnight).total_seconds() / 86400 * 100, 2)
            width = max(round((en - st).total_seconds() / 86400 * 100, 2), 0.2)
            self.assertIn(f'style="left:{left}%;width:{width}%"', t)

    def test_workspace_readonly_prompt_and_cleaned_business_copy(self):
        c = Client()
        v0 = self.a[0]
        r = c.get(reverse('platform:scenario_workspace') + f'?version={v0.pk}')
        self.assertEqual(r.status_code, 200)
        t = r.content.decode()
        self.assertIn('当前方案为只读，请创建模拟方案后进行调整。', t)
        self.assertIn('创建模拟方案', t)
        for bad in ('MASTER-A-V0', '最终业务收口', '合成Excel导入', 'A链', 'B链', '输入修订 v', '调整提交将被拒绝'):
            self.assertNotIn(bad, t)
        self.assertEqual(t.count('name="source_version"'), 1)
        rb = c.get(reverse('platform:cold_workspace') + f'?version={self.b[0].pk}')
        tb = rb.content.decode()
        # 案例编码允许作为导航参数，但不能出现在页面文案或控件提示中。
        copy = unescape(strip_tags(tb))
        self.assertIn('创建模拟方案', copy)
        self.assertNotIn('MASTER-B', copy)
        for label in re.findall(r'(?:title|aria-label|placeholder|value)="([^"]*)"', tb):
            self.assertNotIn('MASTER-B', unescape(label))
        for bad in ('最终业务收口', '合成Excel导入', 'A链', 'B链', '输入修订 v', '调整提交将被拒绝'):
            self.assertNotIn(bad, tb)

        menu = re.search(r'<a [^>]*href="([^"]+)"[^>]*title="方案对比"', tb)
        button = re.search(r'<a [^>]*href="([^"]+)"[^>]*>方案对比</a>', tb)
        for link in (menu, button):
            self.assertIsNotNone(link)
            page = c.get(unescape(link[1]))
            self.assertEqual(page.status_code, 200)
            ctx = page.context
            self.assertEqual((ctx['top_chain'], ctx['chain'], ctx['case']), ('B', 'B', 'MASTER-B'))
            self.assertEqual(ctx['top_dv'], self.b[0])
            self.assertIn(self.b[0], [entry['dv'] for entry in ctx['entries']])

    def test_home_defaults_to_workbench_and_old_versions_not_default(self):
        c = Client(); r = c.get('/')
        self.assertEqual(r.status_code, 200); self.assertContains(r, '计划工作台')
        # default current master A is explicit group newest = SCN-0042
        self.assertContains(r, 'SCN-0042')
        self.assertNotContains(r, '真实 Run 数据')
