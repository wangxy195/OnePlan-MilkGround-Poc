from datetime import datetime, timedelta
from decimal import Decimal, ROUND_FLOOR

RULE_VERSION='DEMO-0.1'

def stamp(x): return datetime.fromisoformat(x)
def slot(day,hour): return datetime.fromisoformat(f'2026-12-{day:02d}T{hour:02d}:00')
def row(item,resource,qty,timing,note): return [item,resource,qty,timing,note]

def planning(d):
    # The frozen run already has its own packaging. Inventory never contains the frozen output.
    demand=d['demand']; demand2=d['demand_other']; stock=d['stock']; frozen=60
    due=slot(10,16); start=slot(9,8); release=slot(10,9)
    net=max(0,demand-stock); residual=max(0,net-frozen)
    kg_box=Decimal('10'); kg_hour=Decimal('1065')
    line_cap=int((Decimal(d['line_hours'])*kg_hour/kg_box).to_integral_value(rounding=ROUND_FLOOR))
    material=d['packs'] if stamp(d['pack_date'])<=start else 0
    qty=min(residual,line_cap,material) if release<=due else 0
    covered=min(demand,stock+frozen+qty); covered2=min(demand2,25)
    reason=('PACK_NOT_READY：包材超过开工截点' if residual>0 and stamp(d['pack_date'])>start else
            'CAPACITY_LIMIT：有效线时不足' if qty<residual and line_cap<=material else
            'PACK_LIMIT：包材数量不足' if qty<residual else '按期可满足')
    return {'metrics':{'总需求':demand+demand2,'抵扣现货后净需求':net+max(0,demand2-25),'按期覆盖':covered+covered2,'按期缺口':demand+demand2-covered-covered2},
            'rows':[row('A-125','现货',min(stock,demand),'截点可用','不含冻结产出'),row('A-125','Z07 / 冻结',frozen,'12-09 09:00 放行','不改动，独立预留包材'),row('A-125','Z07 / 增量',qty,'12-10 09:00 放行' if qty else '未安排',reason),row('A-125','交期缺口',demand-covered,'12-10 16:00',reason),row('A-450','现货 / 缺口',demand2-covered2,'12-11','数量列为缺口；现货覆盖 '+str(covered2)+' 箱')],
            'notes':['增量首版仅使用 Z07 指定白班；T01 跨厂资格待确认，不用于补产。','原表起做量及组批比例未启用；不视为正式工厂规则。']}

# Each candidate is an explicit departure; no implied vehicle or infinite inventory.
ROUTES=[('P-M','main',slot(9,10),slot(10,12),270,'1.20','主来源直送'),('P-B','backup',slot(10,13),slot(10,15),100,'0.55','备选小车直发'),('P-W','main',slot(11,9),slot(11,12),500,'3','等车合发'),('P-C','main',slot(9,12),slot(10,15),300,'2','中心仓中转')]

def transfer(d):
    due=stamp(d['deadline']); release={'main':stamp(d['main_release']),'backup':slot(7,9)}
    stock={'main':d['main_qty'],'backup':d['backup_qty']}; remaining=dict(stock)
    # Source IDs are distinct. When BT-01 is already included in local stock, omit its in-transit credit.
    existing=d['local_qty']+(d['transit_qty'] if not d['transit_in_stock'] and slot(9,11)<=due else 0)+(d['direct_qty'] if slot(9,15)<=due else 0)
    gap=max(0,d['target']-existing); initial=gap
    details=[]; valid=[]
    disabled=d['disabled_route']
    expiry=slot(30,0)
    for pid,src,dep,arr,kg,cube,label in ROUTES:
        causes=[]
        if pid==disabled: causes.append('车次停用')
        if release[src]>dep: causes.append('发车前未放行')
        if arr>due: causes.append('超过目标截止')
        if pid=='P-C' and slot(10,12)+timedelta(hours=2)>slot(10,13): causes.append('中转处理时间不足')
        if (expiry.date()-arr.date()).days<7: causes.append('到仓货龄不足')
        cap=min(kg//3,int(Decimal(cube)//Decimal('0.01612')))
        if causes: details.append(row('战区A',pid+' / '+label,0,arr.strftime('%m-%d %H:%M'),'；'.join(causes)))
        else: valid.append((arr,pid,src,cap,label))
    for arr,pid,src,cap,label in sorted(valid):
        qty=min(gap,remaining[src],cap); remaining[src]-=qty; gap-=qty
        details.append(row('战区A',pid+' / '+label,qty,arr.strftime('%m-%d %H:%M'),'按期推荐' if qty else '已覆盖或库存不足'))
    coverage=min(existing,d['target'])+initial-gap
    return {'metrics':{'战区A目标':d['target'],'战区A既有覆盖':min(existing,d['target']),'战区A新增调拨':initial-gap,'战区A按期覆盖':coverage,'战区A按期缺口':gap},
            'rows':details+[row('战区A','未满足',gap,due.strftime('%m-%d %H:%M'),'无可行供给时保留缺口'),row('战区B','现货已覆盖',20,'12-10','独立现货覆盖20；不共享战区A候选车')],
            'notes':['当前路径表、车次、箱毛重和方数均为演示假设；不做成本最优或实际下单。','同一货源分配使用共享余额；到货截止不得晚于本样本收货窗口。']}

def calculate(chain,d):
    return {'A':planning,'B':transfer}[chain](d)
