from io import BytesIO
from django.test import TestCase,Client
from django.core.management import call_command
from django.urls import reverse
from openpyxl import load_workbook
from .forms import A,B,OVERRIDES
from .engine import calculate
from .models import Scenario,Run
class POC(TestCase):
    @classmethod
    def setUpTestData(cls): call_command('seed_demo',verbosity=0)
    def test_cases(self):
        for chain,inputs,key,expected in [('A',A,'按期缺口',30),('B',B,'战区A按期缺口',70)]:
            with self.subTest(chain=chain):
                self.assertEqual(calculate(chain,inputs)['metrics'][key],0)
                self.assertEqual(calculate(chain,{**inputs,**OVERRIDES[chain]})['metrics'][key],expected)
    def test_capacity_freeze(self):
        a=calculate('A',{**A,'line_hours':0})
        self.assertEqual(a['metrics']['按期缺口'],30)
        self.assertEqual(a['rows'][1][2],60)
    def test_dedup_and_transport(self):
        b=calculate('B',{**B,'transit_in_stock':True,'disabled_route':'P-M','backup_qty':100})
        self.assertEqual(b['metrics']['战区A既有覆盖'],30)
        self.assertEqual(b['metrics']['战区A新增调拨'],33)
        self.assertEqual(b['metrics']['战区A按期缺口'],77)
        self.assertTrue(any('中转处理时间不足' in x[4] for x in b['rows']))
    def test_home_and_seed_idempotent(self):
        call_command('seed_demo',verbosity=0)
        self.assertEqual(Scenario.objects.count(),4); self.assertEqual(Run.objects.count(),4)
        self.assertTrue(Scenario.objects.filter(chain='A', title='V1 包材延期').exists())
        self.assertTemplateUsed(self.client.get('/'), 'portal/insights_workbench.html')
    def test_baseline_csrf_and_invalid(self):
        b=Scenario.objects.get(chain='A',baseline=True)
        self.assertEqual(self.client.post(reverse('page',args=[b.pk]),{}).status_code,403)
        self.assertEqual(Client(enforce_csrf_checks=True).post(reverse('action',args=[b.pk,'copy'])).status_code,403)
        c=Scenario.objects.get(chain='A',baseline=False)
        res=self.client.post(reverse('page',args=[c.pk]),{**A,'demand':-1,'revision':1}); self.assertEqual(res.status_code,200)
        c.refresh_from_db(); self.assertEqual(c.revision,1)
    def test_workflow(self):
        for chain,inputs,key,gap in [('A',A,'按期缺口',30),('B',B,'战区A按期缺口',70)]:
            b=Scenario.objects.get(chain=chain,baseline=True)
            href=self.client.post(reverse('action',args=[b.pk,'copy']),{}).url
            new=Scenario.objects.get(pk=int(href.strip('/').split('/')[-1])); url=lambda op: reverse('action',args=[new.pk,op])
            self.assertContains(self.client.get(href),'datetime-local')
            self.assertEqual(self.client.post(url('run'),{'revision':1}).status_code,302)
            old=new.runs.get(); self.assertEqual(self.client.post(href,{**inputs,**OVERRIDES[chain],'revision':1}).status_code,302)
            self.assertEqual(self.client.post(href,{**inputs,'revision':1}).status_code,409)
            self.assertEqual(self.client.get(reverse('export',args=[old.pk])).status_code,409)
            self.assertContains(self.client.get(href+'?run='+str(old.pk)),'历史结果')
            self.assertEqual(self.client.post(url('run'),{'revision':2}).status_code,302)
            self.assertEqual(self.client.post(url('run'),{'revision':2}).status_code,302)
            self.assertEqual(new.runs.count(),2)
            current=new.runs.get(revision=2); self.assertEqual(current.result['metrics'][key],gap)
            self.assertEqual(self.client.post(url('confirm'),{'run':current.pk}).status_code,302)
            x=self.client.get(reverse('export',args=[current.pk])); self.assertEqual(x.status_code,200)
            wb=load_workbook(BytesIO(x.content),read_only=True); rows=dict(wb['结果摘要'].values)
            self.assertEqual(rows['计算编号'],current.pk); self.assertEqual(rows[key],gap); self.assertEqual(rows['确认状态'],'已确认'); wb.close()
