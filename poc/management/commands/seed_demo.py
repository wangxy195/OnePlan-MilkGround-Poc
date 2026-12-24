from django.core.management.base import BaseCommand
from django.db import transaction
from poc.forms import A,B,OVERRIDES
from poc.models import Scenario
from poc.views import create_run
class Command(BaseCommand):
    help='Initialize synthetic baseline and exception; never replaces existing edits.'
    @transaction.atomic
    def handle(self,*args,**options):
        for chain,inputs,label in [('A',A,'包材延期'),('B',B,'主批次延迟')]:
            base,_=Scenario.objects.get_or_create(chain=chain,baseline=True,defaults={'title':'V0 基准','inputs':inputs})
            v1,_=Scenario.objects.get_or_create(chain=chain,source=base,title='V1 '+label,defaults={'inputs':{**inputs,**OVERRIDES[chain]}})
            create_run(base); create_run(v1)
        self.stdout.write(self.style.SUCCESS('Synthetic V0/V1 scenarios ready. Existing data kept.'))
