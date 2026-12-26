"""产品化界面展示辅助：仅转换用户可见文案，不修改数据库编码与业务身份。"""
from django import template

register = template.Library()

SCENARIO_NAMES = {
    'DEMO-RICH-A': '集成生产计划 · 插单保供', 'DEMO-RICH-B': '低温供应计划 · 车次改派',
    'DEMO-RICH-B-Q': '低温供应计划 · 放行延迟',
    'DEMO-RICH-B-T': '低温供应计划 · 中心仓接驳',
    'MASTER-A': '集成生产计划', 'MASTER-B': '低温供应计划',
    'CASE-A01': '计划案例 A01', 'CASE-A02': '计划案例 A02', 'CASE-A03': '计划案例 A03', 'CASE-A04': '计划案例 A04',
    'CASE-B01': '低温案例 B01', 'CASE-B02': '低温案例 B02', 'CASE-B03': '低温案例 B03', 'CASE-B04': '低温案例 B04', 'CASE-B05': '低温案例 B05',
}
VERSION_NAMES = {'V0': '基准方案', 'V1': '变更方案', 'V2': '调整方案', 'V2R': '调整方案 R'}

from platform_core.business_context import chain_of_version as _dv_chain, version_run_status as _dv_status


@register.simple_tag
def dv_status_text(dv):
    return _dv_status(dv)[0]


@register.simple_tag
def dv_status_class(dv):
    return _dv_status(dv)[1]


@register.filter
def biz_scenario(code):
    code = (code or '').strip()
    if not code:
        return '模拟方案'
    return SCENARIO_NAMES.get(code, code)


@register.filter
def biz_scenario_full(code):
    code = (code or '').strip()
    if not code:
        return '模拟方案'
    name = SCENARIO_NAMES.get(code)
    return f'{name}（{code}）' if name else code


@register.filter
def biz_version(ver):
    ver = (ver or '').strip()
    if not ver:
        return '模拟方案'
    return VERSION_NAMES.get(ver, ver)


@register.filter
def biz_version_full(ver):
    ver = (ver or '').strip()
    if not ver:
        return '模拟方案'
    name = VERSION_NAMES.get(ver)
    return f'{name} {ver}' if name else ver


@register.filter
def biz_title(title):
    import re
    raw = (title or '').strip()
    if raw.startswith('DEMO-RICH-'):
        return raw
    domain = None
    if 'MASTER-A' in raw or '集成生产计划' in raw or raw.startswith('MASTER-A'):
        domain = '集成生产计划'
    elif 'MASTER-B' in raw or '低温供应计划' in raw or raw.startswith('MASTER-B'):
        domain = '低温供应计划'
    ver_match = re.search(r'(?<![A-Za-z0-9])(V2R|V0|V1|V2)(?![A-Za-z0-9])', raw)
    if domain and ver_match:
        return f"{domain}－{VERSION_NAMES.get(ver_match.group(1), ver_match.group(1))}"
    text = raw
    text = re.sub(r'DEV-0\d+\s*', '', text)
    text = re.sub(r'场景\s*#\d+\s*', '', text)
    text = text.replace('MASTER-A', '集成生产计划').replace('MASTER-B', '低温供应计划')
    text = re.sub(r'CASE-A(\d+)', r'计划案例 A\1', text)
    text = re.sub(r'CASE-B(\d+)', r'低温案例 B\1', text)
    for junk in ('（合成Excel导入）', '（合成）', '合成Excel导入', '合成数据', '合成',
                 '最终业务收口', '业务收口', '主场景（样例数据导入）', '主场景'):
        text = text.replace(junk, '')
    text = text.replace('结构化计划演示', '集成生产计划样例').replace('演示', '样例').replace('演练', '模拟')
    text = re.sub(r'\bV0\b', '基准方案 V0', text)
    text = re.sub(r'\bV1\b', '变更方案 V1', text)
    text = re.sub(r'\bV2\b', '调整方案 V2', text)
    text = re.sub(r'\s+', ' ', text).strip(' ·-－')
    return text or '样例场景'


@register.filter
def data_nature(value):
    val = (value or '').strip()
    if val in ('合成数据', '演示假设'):
        return '样例数据'
    return val or '样例数据'


@register.filter
def run_status(value):
    val = (value or '').strip()
    return {'草稿': '草稿', '已确认': '方案已确认'}.get(val, val or '—')


@register.filter
def error_text(text):
    """将原始原因/异常文本中的技术编码保留在括号内，面向业务展示。"""
    return (text or '').replace('真实Run数据', '已计算')


RECON_LABELS = {
    'total_target': '阶段目标', 'existing_ontime': '既有按期覆盖', 'existing_delayed': '既有延期覆盖',
    'pre_net_requirement': '调拨前净需求', 'suggested_total': '建议调拨', 'executable_total': '可执行调拨',
    'new_ontime': '按期新增', 'new_delayed': '延期新增', 'on_time_satisfied': '按期满足', 'delayed_satisfied': '延期满足',
    'final_unmet': '最终未满足', 'satisfaction_rate': '按期满足率(%)', 'equation_ok': '对账恒等式',
    'total_demand': '总需求', 'spot_covered_on_time': '现货按期覆盖', 'confirmed_covered_on_time': '确认供给按期覆盖',
    'pre_production_net_requirement': '排产前净需求', 'frozen_counted_supply': '冻结有效供给',
    'requirement_after_frozen': '冻结后待安排', 'new_planned_total': '新增排产', 'mps_remaining_unplanned': '未安排缺口',
    'extra_production_inventory': '额外库存', 'min_batch_extra': '最小批次额外产出',
}


def _fmt_val(v):
    if isinstance(v, bool):
        return '通过' if v else '不通过'
    if isinstance(v, dict):
        return '；'.join(f'{RECON_LABELS.get(k, k)} {_fmt_val(x)}' for k, x in v.items())
    if isinstance(v, list):
        return '；'.join(_fmt_val(x) for x in v)
    return v


@register.filter
def recon_items(value):
    if not isinstance(value, dict):
        return []
    return [{'label': RECON_LABELS.get(k, k), 'value': _fmt_val(v)} for k, v in value.items()]


@register.filter
def dict_text(value):
    if isinstance(value, dict):
        return '；'.join(f'{RECON_LABELS.get(k, k)}：{_fmt_val(v)}' for k, v in value.items()) or '—'
    if isinstance(value, list):
        return '；'.join(str(_fmt_val(x)) for x in value) or '—'
    return value if value not in (None, '') else '—'


RULE_LABELS = {'DEV02-1.0': '结构化计划规则', 'DEV03-1.0': '低温调拨规则', 'DEMO-0.1': '历史基准规则'}


@register.filter
def rule_label(value):
    return RULE_LABELS.get((value or '').strip(), value or '—')


@register.filter
def biz_desc(value):
    import re
    text = (value or '').strip()
    text = re.sub(r'DEV-0\d+\s*[:：]?\s*', '', text)
    text = text.replace('合成数据', '样例数据').replace('合成', '样例').replace('演示假设', '样例规则')
    return text


NODE_NAMES = {
    'N-WH01': '工厂备用供给仓', 'N-WH02': '中心主供给仓', 'N-WH03': '中转接驳仓',
    'N-ZA': '战区A目的仓', 'N-ZB': '战区B目的仓',
}
ROUTE_CODE_NAMES = {
    'R-MB-POOL': '拼车合发', 'R-MB-SMALL': '小型冷藏车直发', 'R-MB-TRANSIT': '中心仓接驳运输',
    'R-MB-BAK': '备选仓直发', 'R-MB-BAKB': '备选仓直发', 'R-MB-BIG': '干线冷藏车',
}
ROUTE_NAMES = {
    'MASTER-B小车直发': '小型冷藏车直发',
    'MASTER-B 小车直发': '小型冷藏车直发',
    'MASTER-B中心仓两段转运': '中心仓接驳运输',
    'MASTER-B 中心仓两段独立中转': '中心仓接驳运输',
    'MASTER-B中心仓两段独立中转': '中心仓接驳运输',
    'MASTER-B等车合发': '拼车合发',
    'MASTER-B 等车合发': '拼车合发',
    'MASTER-B备选仓→战区A': '备选仓直发',
    'MASTER-B 备选仓→战区A': '备选仓直发',
    'MASTER-B备选仓→战区B': '备选仓直发',
    'MASTER-B 备选仓→战区B': '备选仓直发',
    'MASTER-B第一段大车': '干线冷藏车',
    'MASTER-B第二段小车': '小型冷藏车',
    'MASTER-B小车': '小型冷藏车',
    'MASTER-B拼车': '拼车冷藏车',
    'MASTER-B备选车': '备选冷藏车',
    'MASTER-B备选车B': '备选冷藏车B',
}


@register.filter
def biz_node(value):
    name = (value or '').strip()
    if name in NODE_NAMES:
        return NODE_NAMES[name]
    if '中心仓' in name:
        return '中心主供给仓'
    if '工厂' in name:
        return '工厂备用供给仓'
    if '区域仓' in name or '中转' in name:
        return '中转接驳仓'
    if '战区A' in name:
        return '战区A目的仓'
    if '战区B' in name:
        return '战区B目的仓'
    name = name.replace('合成', '').strip()
    return name or '供给节点'


@register.filter
def biz_route(value):
    name = (value or '').strip()
    if name in ROUTE_CODE_NAMES:
        return ROUTE_CODE_NAMES[name]
    if name in ROUTE_NAMES:
        return ROUTE_NAMES[name]
    key = name.replace(' ', '')
    if key in ROUTE_NAMES:
        return ROUTE_NAMES[key]
    name = name.replace('MASTER-B', '').replace('合成', '').strip(' -·')
    return name or '运输路线'
