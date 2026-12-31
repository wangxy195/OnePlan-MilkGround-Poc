from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from openpyxl import Workbook

from ..services import milk_pg
from ..services.milkground import dispatch, load, plan

PLAN = [("base", "原始需求"), ("adjust", "需求变更"), ("material", "变更后 · 包材约束")]
ORDER = [
    ("v0", "V0 原表"),
    ("v1", "V1 目标调整"),
    ("open", "释放运力拼车"),
    ("delay", "放行延误"),
    ("backup", "芝然仓改派"),
]


# Keep the workbook navigation separate from the team's synthetic scenarios.
MENU = [
    ("计划工作台", "dashboard", True, [("净需求", "dashboard"), ("方案对比", "compare")]),
    ("MPS计划", "factory", True, [("分厂计划", "split"), ("产能负荷", "grid"), ("包材齐套", "package")]),
    ("工厂日计划", "calendar", True, [("日排产", "plan"), ("冻结核对", "lock"), ("库存追溯", "warehouse")]),
    (
        "订单与调度",
        "truck",
        False,
        [
            ("战区保供", "target"),
            ("车次校验", "route"),
            ("批次分货", "batch"),
            ("单据核对", "check"),
            ("方案对比", "compare"),
        ],
    ),
]


def workspace(scenario, sections, tab):
    is_plan = scenario in dict(PLAN)
    current = next((s for s in sections if s[0] == tab), sections[0])
    groups = []
    crumbs = [{"label": "首页", "url": "?case=base"}]
    for index, (label, icon, plan_group, entries) in enumerate(MENU):
        code = scenario if plan_group == is_plan else ("base" if plan_group else "v0")
        items = []
        for title, symbol in entries:
            active = code == scenario and title == current[0]
            if active:
                crumbs.extend([{"label": label}, {"label": title}])
            items.append(
                {"label": title, "icon": symbol, "active": active, "url": f"?case={code}&tab={title}"}
            )
        groups.append({"id": f"milk-{index}", "label": label, "icon": icon, "items": items})
    return {
        "nav_groups": groups,
        "breadcrumbs": crumbs,
        "rich_demo": False,
        "tab": current[0],
        "headers": current[1],
        "rows": current[2],
    }


def calculate(data, scenario):
    if scenario in dict(PLAN):
        tables = plan(data, scenario != "base", scenario == "material")
        metrics = [("需求量", 0, 7), ("库存抵扣", 0, 8), ("净需求", 0, 9), ("已排产", 1, 3), ("未排产", 1, 4)]
    else:
        tables = dispatch(data, scenario != "v0", scenario)
        metrics = [
            ("战区目标", 0, 4),
            ("单据覆盖", 0, 5),
            ("本仓覆盖", 0, 6),
            ("可调拨", 0, 8),
            ("剩余缺口", 0, 9),
        ]
    return tables, {label: round(sum(r[col] for r in tables[i][2]), 4) for label, i, col in metrics}


@never_cache
def replay(request):
    scenario = request.GET.get("case", "base")
    if scenario not in dict(PLAN + ORDER):
        return HttpResponse("未知演示场景", status=400)
    is_plan = scenario in dict(PLAN)
    options = PLAN if is_plan else ORDER
    try:
        from .milk_flow import ROOT

        data = milk_pg.load_sources() if settings.MILK_POSTGRES else load(ROOT)
        tables, metrics = calculate(data, scenario)
        compare = [(code, label, calculate(data, code)[1]) for code, label in options]
    except (OSError, ValueError, IndexError, KeyError, StopIteration):
        return HttpResponse("请检查当前环境的业务表和列格式。", status=422)
    baseline = compare[0][2]
    cards = [
        (
            k,
            format(v, ",.2f").rstrip("0").rstrip("."),
            format(v - baseline[k], "+,.2f").rstrip("0").rstrip("."),
        )
        for k, v in metrics.items()
    ]
    tables.append(
        ("方案对比", "场景 " + " ".join(metrics), [[label, *m.values()] for _, label, m in compare])
    )
    sections = [(title, header.split(), rows) for title, header, rows in tables]
    notes = (
        [
            "A01 按需求日、优先级抵扣，各版本按行处理。变更场景把文字增减叠加到原量，需确认原量是否已含变更。",
            "11 月 16 日快照跨仓共享，按先到期先出逐批取整，排除待放行。最后需求日之后十天为补排窗口，均晚于原需求日。",
            "A03 按产品描述修正错列。同厂同线组共享工时，按日额定工时连续排产，按 SKU 合批，建议起做量未启用。A04 锁定行与本批工厂和 SKU 不匹配。",
            "箱重取 C02 或包装规格，缺失按 500 ÷ A05 的 EA 用量估算。假设各厂共用包材，每箱 1 EA，无期初，仅计已确认到货。只校验关键包材，其他物料单位待确认。",
        ]
        if is_plan
        else [
            "B01 按战区和 SKU 匹配，V1 覆盖匹配的目标。缺日期按 12 月 31 日，保留目标小数。B03 仅计 B-DEMO，B-REF 只供查阅。",
            "假设库存从 11 月 16 日延续到 12 月 7 日 08:00。按到期顺序使用已放行整箱库存，剩余保质期至少 7 天。未映射战区缺口待核实。",
            "仓区假设见 routing.json。物流参数优先使用 C02，其他按净重 × 1.2 和 0.01612 m³/箱估算。",
            "拼车模拟将广州主车货源映射到主供仓，原占用降至 85%。延误时该货源不可用。改派另加芝然仓至广州 增援车，模拟最低装载率 98%。按重量或体积较高者判断，待拼车不计覆盖。",
        ]
    )
    if request.GET.get("export") == "xlsx":
        book = Workbook()
        book.active.title = "演示口径"
        book.active.append(["妙可蓝多 · 演示测算", dict(options)[scenario]])
        book.active.column_dimensions["A"].width = 160
        for note in notes:
            book.active.append([note])
        for title, header, rows in sections:
            sheet = book.create_sheet(title)
            for row in [header, *rows]:
                sheet.append(row)
                for cell in sheet[sheet.max_row]:
                    if cell.data_type == "f":
                        cell.data_type = "s"
            sheet.freeze_panes = "B2"
            sheet.auto_filter.ref = sheet.dimensions
            for col in sheet.columns:
                sheet.column_dimensions[col[0].column_letter].width = 22
        response = HttpResponse(
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response["Content-Disposition"] = f'attachment; filename="milkground-{scenario}.xlsx"'
        book.save(response)
        return response
    return render(
        request,
        "portal/milkground.html",
        {
            **workspace(scenario, sections, request.GET.get("tab")),
            "pg": settings.DATABASES["default"]["NAME"] if settings.MILK_POSTGRES else "",
            "is_plan": is_plan,
            "options": options,
            "scenario": scenario,
            "cards": cards,
            "sections": sections,
            "notes": notes,
            "headline": dict(options)[scenario],
        },
    )
