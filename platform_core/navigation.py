"""左侧菜单与面包屑配置（OnePlan 业务信息架构：客户主导航仅保留自然业务入口；历史/内部路由全部保留）。"""

NAV = [
    {'id': 'workspace', 'label': '计划工作台', 'icon': 'dashboard', 'items': [
        {'id': 'workbench', 'label': '计划工作台', 'url': ('platform:insights_workbench',), 'icon': 'dashboard'},
        {'id': 'risks', 'label': '供需预警', 'url': ('platform:risks',), 'icon': 'alert'},
    ]},
    {'id': 'master', 'label': '基础数据', 'icon': 'database', 'items': [
        {'id': 'master-products', 'label': '产品与SKU', 'url': ('platform:crud_list', 'skus'), 'icon': 'box'},
        {'id': 'master-factory', 'label': '工厂与产线', 'url': ('platform:crud_list', 'factories'), 'icon': 'factory'},
        {'id': 'master-warehouse', 'label': '仓库与战区', 'url': ('platform:crud_list', 'warehouses'), 'icon': 'warehouse'},
        {'id': 'master-uom', 'label': '计量单位', 'url': ('platform:crud_list', 'uoms'), 'icon': 'ruler'},
        {'id': 'master-rules', 'label': '业务规则', 'url': ('platform:crud_list', 'business-rules'), 'icon': 'rule'},
    ]},
    {'id': 'sop', 'label': 'S&OP计划', 'icon': 'chart', 'items': [
        {'id': 'sop-demand', 'label': '需求版本', 'url': ('platform:dataset', 'demand-versions'), 'icon': 'layers'},
        {'id': 'sop-diff', 'label': '需求差异', 'url': ('platform:sop_diff',), 'icon': 'diff'},
        {'id': 'sop-matrix', 'label': '供需平衡', 'url': ('platform:insights_sop_matrix',), 'icon': 'balance'},
        {'id': 'sop-guarantee', 'label': '保供分析', 'url': ('platform:sop_guarantee',), 'icon': 'shield'},
    ]},
    {'id': 'mps', 'label': 'MPS计划', 'icon': 'factory', 'items': [
        {'id': 'mps-pro-matrix', 'label': '主生产计划', 'url': ('platform:insights_mps_matrix',), 'icon': 'plan'},
        {'id': 'mps-allocation', 'label': '工厂分配', 'url': ('platform:mps_allocation',), 'icon': 'split'},
        {'id': 'capacity-heat', 'label': '产能分析', 'url': ('platform:insights_capacity_heat',), 'icon': 'heat'},
        {'id': 'mps-material', 'label': '物料齐套', 'url': ('platform:mps_material',), 'icon': 'package'},
    ]},
    {'id': 'daily', 'label': '工厂日计划', 'icon': 'calendar', 'items': [
        {'id': 'daily-calendar', 'label': '生产日历', 'url': ('platform:dataset', 'production-calendars'), 'icon': 'calendar'},
        {'id': 'daily-frozen', 'label': '冻结排产', 'url': ('platform:dataset', 'frozen-plans'), 'icon': 'lock'},
        {'id': 'daily-plan', 'label': '日计划建议', 'url': ('platform:daily_plan',), 'icon': 'plan'},
        {'id': 'daily-adjust', 'label': '计划调整', 'url': ('platform:plan_adjust',), 'icon': 'edit'},
        {'id': 'daily-semi', 'label': '组批与分装', 'url': ('platform:daily_semi',), 'icon': 'batch'},
        {'id': 'quality-fulfillment', 'label': '质量放行', 'url': ('platform:quality_fulfillment',), 'icon': 'shield'},
        {'id': 'daily-gantt', 'label': '工厂排产', 'url': ('platform:insights_gantt',), 'icon': 'gantt'},
        {'id': 'material-release', 'label': '物料齐套与放行', 'url': ('platform:insights_material_release',), 'icon': 'package'},
    ]},
    {'id': 'cold', 'label': '低温供应计划', 'icon': 'truck', 'items': [
        {'id': 'cold-matrix', 'label': '战区保供矩阵', 'url': ('platform:insights_cold_matrix',), 'icon': 'grid'},
        {'id': 'cold-batches', 'label': '批次库存', 'url': ('platform:cold_batches',), 'icon': 'box'},
        {'id': 'cold-flow', 'label': '运输计划', 'url': ('platform:insights_cold_flow',), 'icon': 'truck'},
        {'id': 'cold-workspace', 'label': '运力与货源调整', 'url': ('platform:cold_workspace',), 'icon': 'edit'},
        {'id': 'cold-results', 'label': '调拨结果', 'url': ('platform:cold_results',), 'icon': 'check'},
    ]},
    {'id': 'simulation', 'label': '场景模拟', 'icon': 'layers', 'items': [
        {'id': 'scenario-manage', 'label': '方案管理', 'url': ('platform:scenarios',), 'icon': 'list'},
        {'id': 'scenario-workspace', 'label': '模拟调整', 'url': ('platform:scenario_workspace',), 'icon': 'edit'},
        {'id': 'decision-compare', 'label': '方案对比', 'url': ('platform:insights_decision_compare',), 'icon': 'compare'},
    ]},
    {'id': 'data', 'label': '数据管理', 'icon': 'upload', 'items': [
        {'id': 'data-import', 'label': '数据导入', 'url': ('platform:import_home',), 'icon': 'upload'},
        {'id': 'data-validation', 'label': '数据校验', 'url': ('platform:validation',), 'icon': 'check'},
        {'id': 'data-export', 'label': '数据导出', 'url': ('platform:export_home',), 'icon': 'download'},
        {'id': 'data-records', 'label': '导入记录', 'url': ('platform:import_records',), 'icon': 'history'},
    ]},
]

PENDING = {}


def all_items():
    result = []
    for group in NAV:
        for item in group['items']:
            result.append((group, item))
    return result


def find_item(item_id):
    for group, item in all_items():
        if item['id'] == item_id:
            return group, item
    return None, None
