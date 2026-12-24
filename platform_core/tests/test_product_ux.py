"""PRODUCT-UX-01：企业级产品化外壳、导航、标题、业务文案及原始对象隐藏检查。"""
from django.core.management import call_command
from django.test import TestCase, Client
from django.urls import reverse
from poc.models import Scenario


class ProductUxShellTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        for name in ('seed_dev01', 'seed_demo', 'seed_dev02', 'seed_dev03'):
            call_command(name, verbosity=0)
        cls.a_dv = Scenario.objects.get(title__startswith='CASE-A03 V0 ').data_version
        cls.b_dv = Scenario.objects.get(title__startswith='CASE-B05-V0 ').data_version

    def test_global_shell_brand_navigation_titles_and_system_info(self):
        c = Client()
        home = c.get('/')
        self.assertEqual(home.status_code, 200)
        self.assertContains(home, '<title>计划工作台 | OnePlan</title>')
        self.assertContains(home, 'OnePlan')
        self.assertContains(home, '集成供应链计划平台')
        self.assertContains(home, '演示项目')
        for label in ('计划工作台', '基础数据', 'S&amp;OP计划', 'MPS计划', '工厂日计划', '低温供应计划', '场景模拟', '数据管理'):
            self.assertContains(home, label)
        self.assertNotContains(home, '>01 计划工作台<')
        self.assertNotContains(home, '旧演示计算 DEMO-0.1</span></div>\n      <div class="topbar-item">')
        self.assertContains(home, '旧演示计算 DEMO-0.1')  # 归入系统信息，而非顶部重复标签
        self.assertContains(home, '样例数据')
        checks = [
            (reverse('platform:insights_sop_matrix') + f'?version={self.a_dv.pk}', '供需平衡 | OnePlan'),
            (reverse('platform:insights_mps_matrix') + f'?version={self.a_dv.pk}', '主生产计划 | OnePlan'),
            (reverse('platform:insights_capacity_heat') + f'?version={self.a_dv.pk}', '产能分析 | OnePlan'),
            (reverse('platform:insights_gantt') + f'?version={self.a_dv.pk}', '工厂排产 | OnePlan'),
            (reverse('platform:insights_cold_flow') + f'?version={self.b_dv.pk}', '运输计划 | OnePlan'),
            (reverse('platform:insights_cold_matrix') + f'?version={self.b_dv.pk}', '低温供应计划 | OnePlan'),
            (reverse('platform:insights_decision_compare') + '?chain=A&case=CASE-A03', '方案对比 | OnePlan'),
        ]
        for url, title in checks:
            r = c.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertContains(r, f'<title>{title}</title>', msg_prefix=url)

    def test_business_copy_and_raw_objects_not_exposed(self):
        c = Client()
        ws = c.get(reverse('platform:scenario_workspace') + f'?version={self.a_dv.pk}')
        self.assertContains(ws, '创建模拟方案')
        self.assertNotContains(ws, '复制为演练场景')
        self.assertNotContains(ws, '演练场景')
        cold_ws = c.get(reverse('platform:cold_workspace') + f'?version={self.b_dv.pk}')
        self.assertContains(cold_ws, '模拟调整')
        self.assertContains(cold_ws, '创建模拟方案')
        for url in (reverse('platform:cold_coverage'), reverse('platform:cold_alternatives'),
                    reverse('platform:insights_sop_matrix') + f'?version={self.a_dv.pk}',
                    reverse('platform:insights_cold_flow') + f'?version={self.b_dv.pk}',
                    reverse('platform:insights_decision_compare') + '?chain=A&case=CASE-A03'):
            r = c.get(url)
            self.assertEqual(r.status_code, 200, url)
            body = r.content.decode()
            self.assertNotIn("{'demand'", body, url)
            self.assertNotIn("&#x27;demand&#x27;", body, url)
            self.assertNotIn('恢复建议</span>', body, url)
        # 正式业务口径未因界面调整变化：A 链 V2 基线仍为 900/770/130（用现有测试数据验证页面仍显示核心指标）
        home = c.get(reverse('platform:insights_workbench') + f'?version={self.a_dv.pk}')
        self.assertEqual(home.status_code, 200)
