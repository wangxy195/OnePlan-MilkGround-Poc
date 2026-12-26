"""Run with this checkout's venv. Creates only fresh, named, disposable profiles."""
from pathlib import Path
import os
import secrets
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
assert sys.flags.optimize == 0
prefix = 'verify-' + secrets.token_hex(4)
a, b = prefix + 'a', prefix + 'b'
print('Profiles', a, b, flush=True)
env = dict(os.environ, DJANGO_SETTINGS_MODULE='config.settings')
env.pop('POC_DB_PATH', None)


def db(user):
    return ROOT / '.oneplan' / user / 'demo.sqlite3'


def launch(user, *args, failure=None):
    proc = subprocess.run([sys.executable, '-I', 'team_start.py', '--profile', user, *args],
                          text=True, encoding='utf-8', env=env, capture_output=True)
    out = proc.stdout + proc.stderr
    if failure:
        assert proc.returncode and failure in out, out[-1200:]
    else:
        assert proc.returncode == 0, out[-1200:]
    return out


def query(user, code):
    prelude = """
import django
django.setup()
from platform_core import models as m
from platform_core.services.team_sync import calculate
from platform_core.services.team_data import snapshot, digest
from platform_core.services.versioning import clone_scenario_data
from platform_core.business_context import decision_compare_url
from django.test import Client
from poc.models import Scenario
def clone():
    src = m.DataVersion.objects.get(code='DEMO-RICH-B-V0')
    sc = Scenario.objects.create(chain='B',source=src.scenario,title='private',inputs={})
    return clone_scenario_data(src.scenario,sc)
def compare(dv):
    response = Client().get(decision_compare_url(dv))
    assert response.status_code == 200 and dv.code in response.content.decode()
"""
    return subprocess.check_output([sys.executable, '-c', prelude + code],
                                   env=dict(env, POC_DB_PATH=str(db(user))), text=True).strip()


def draft(user, patch):
    return str(Path('.oneplan') / user / ('proposal-1.1.' + str(patch)))


def counts(user):
    return query(user, """print([M.objects.count() for M in
        [m.SKU,m.DemandLine,m.DataVersion,m.PlanRun,m.TransferRun]])""")


for member in (a, b):
    assert not db(member).parent.exists()
    launch(member, '--init-only')
    launch(member, '--check')
    assert counts(member) == '[12, 678, 12, 9, 9]'
    print(member, query(member, """
for code in ['DEMO-RICH-A-V2','DEMO-RICH-B-V0']:
    dv=m.DataVersion.objects.get(code=code)
    compare(dv)
    print(code,calculate(dv,False).get('sop') or calculate(dv,False)['transfer'])
"""), flush=True)

scene = 'DEMO-RICH-A-V0'
line = "line=m.DemandLine.objects.filter(demand_version__data_version__code='DEMO-RICH-A-V0', source='DEMO-RICH-D000').get()\n"
private = """
dv=m.DataVersion.objects.get(scenario__title='private')
rows=snapshot([dv.source.code,dv.code])[0]
print(digest({n:{k:r for k,r in records.items() if k.split('/')[0]==dv.code}
              for n,records in rows.items()}))
"""
query(a, line + """
clone()
line.pk=None
line.demand_date=line.demand_date.replace(day=10)
line.due_time=line.due_time.replace(day=10)
line.quantity=17
line.source='DEMO-RICH-TEAM17'
line.save()
""")
original = query(a, private)
launch(a, '--export', '--scene', scene, '--dataset', '1.1.1', '--approve-synthetic')
p1 = ('--package', draft(a, 1))
before = db(b).read_bytes()
assert 'add DemandLine' in launch(b, '--preview', *p1)
assert db(b).read_bytes() == before
for member in (a, b):
    launch(member, '--sync', *p1)
    launch(member, '--check', *p1)
    assert query(member, "print(calculate(m.DataVersion.objects.get(code='DEMO-RICH-A-V0'),False)['sop']['total_demand'])") == '8487'
print('Demand +17, B', counts(b), flush=True)

drill = query(b, """
dv=clone()
trip=m.TransportTrip.objects.get(data_version=dv,trip_code='DEMO-RICH-TR00')
trip.enabled=False
trip.save()
print(dv.code)
""")
launch(b, '--export', '--scene', drill, '--dataset', '1.1.2', '--approve-synthetic', *p1, failure='仅允许')
launch(b, '--export', '--promote', drill, '--label', 'S1', '--dataset', '1.1.2', '--approve-synthetic', *p1)
p2 = ('--package', draft(b, 2))
for path in Path(p2[1]).glob('*'):
    assert b'private' not in path.read_bytes() and b'DRILL-' not in path.read_bytes()
for member in (a, b):
    launch(member, '--sync', *p2)
    launch(member, '--check', *p2)
print('Shared simulation', query(a, """
dv=m.DataVersion.objects.get(code='DEMO-RICH-B-S1')
assert not m.TransportTrip.objects.get(data_version=dv,trip_code='DEMO-RICH-TR00').enabled
compare(dv)
print(calculate(dv,False)['transfer'])
"""), flush=True)
assert original == query(a, private)

for member, value in ((a, 141), (b, 142)):
    query(member, line + f'line.quantity={value}\nline.save()')
launch(b, '--export', '--scene', scene, '--dataset', '1.1.3', '--approve-synthetic', *p2)
p3 = ('--package', draft(b, 3))
launch(a, '--sync', *p3, failure='conflict DemandLine')
qty = line + 'print(int(line.quantity))'
assert query(a, qty) == '141'
launch(a, '--sync', *p3, '--resolve', 'shared', failure='confirm-overwrite')
launch(a, '--sync', *p3, '--resolve', 'shared', '--confirm-overwrite')
assert query(a, qty) == '142'
assert list(db(a).parent.glob('backup-*.sqlite3'))
before = counts(a)
launch(a, '--sync', *p3)
assert before == counts(a)
print('Conflict 141 -> confirmed 142, repeat', before, flush=True)

query(a, """
from platform_core.services.team_data import read, validate, files, CommandError
from pathlib import Path
data,meta,res=read(Path('""" + Path(p3[1]).as_posix() + """'))
r=next(iter(data['DemandLine'].values()))
for f,val in [('uom','KG'),('data_nature','已确认'),('quantity','-1')]:
    old=r[f]
    r[f]=val
    try:
        validate(data)
    except CommandError:
        pass
    else:
        raise AssertionError(f)
    r[f]=old
fk=next(iter(data['TransportTrip'].values()))
old=fk['vehicle']
fk['vehicle']='DEMO-RICH-UNKNOWN'
try:
    validate(data)
except CommandError as exc:
    assert '外键' in str(exc)
else:
    raise AssertionError()
fk['vehicle']=old
r['quantity']='1000.00'
out=Path('""" + Path(draft(a, 4)).as_posix() + """')
out.mkdir()
for name,raw in files(data,'1.1.4',res).items():
    (out/name).write_bytes(raw)
""")
launch(a, '--sync', '--package', draft(a, 4), failure='真实结果与摘要不一致')
launch(a, '--check', *p3)
assert before == counts(a)
assert original == query(a, private)
print('Scope, FK, unit, quantity, rollback and private preservation OK', flush=True)

# A managed line removed by the publisher stays on B until explicit deletion.
query(a, "m.DemandLine.objects.get(source='DEMO-RICH-TEAM17').delete()")
launch(a, '--export', '--scene', scene, '--dataset', '1.1.5', '--approve-synthetic', *p3)
p5 = ('--package', draft(a, 5))
launch(b, '--sync', *p3)
launch(b, '--sync', *p5, failure='delete DemandLine')
assert '679' in counts(b)
launch(b, '--sync', '--confirm-delete', *p5)
assert '678' in counts(b)
launch(b, '--check', *p5)
print('Deletion requires confirmation OK', flush=True)
