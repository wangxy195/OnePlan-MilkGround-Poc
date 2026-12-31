from pathlib import Path
from zipfile import BadZipFile

from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from ..services import milk_flow as mf
from ..services import milk_pg
from ..services.milkground import load
from .milkground import replay

TEAM = Path(settings.BASE_DIR) / "milk_demo/00原始数据"
WORK = Path(settings.DATABASES["default"]["NAME"]).parent
ROOT = TEAM if WORK.name == "milkdemo" else Path(settings.BASE_DIR) / ".oneplan/milkground"
LABELS = {"A": "集成生产计划", "B": "订单与调度"}
TEXT = {
    "A": [
        (
            "导入销售预测",
            "从 A01 读取销售提报，或上传下面的标准模板。不同版本按行保留，订单已含在预测中的部分不重复叠加。",
            "校验并导入预测",
        ),
        (
            "确认生效需求",
            "逐行核对销售调整是否已经计入原量。可修改输入行，或在 MPS 规则中切换变更口径。",
            "确认需求版本",
        ),
        (
            "计算净需求",
            "按需求日筛选已放行且未过期的批次，按到期顺序逐笔抵扣。净需求 = 生效需求 − 已分配库存。",
            "执行库存抵扣",
        ),
        (
            "模拟分厂与日排产",
            "按 SKU 合并净需求，优先首选工厂。小时产量 = 日产吨 × 1000 ÷ 额定工时 ÷ 单箱净重。补排晚于需求日。",
            "运行排产模拟",
        ),
        (
            "评审排产方案",
            "比较已排与未排量，核对产能、包材和冻结范围。可返回上一步保留首版并追加模拟。",
            "提交审批",
        ),
        (
            "确认生产建议",
            "审核未排量、缺料和逾期风险。批准后保存本地计划快照，不生成实际生产指令。",
            "批准并发布",
        ),
        (
            "生产计划已发布",
            "已封存本次输入、规则、计算明细和审批意见。可导出执行建议或开始下一个周期。",
            "开启新一轮",
        ),
    ],
    "B": [
        (
            "接入目标和单据",
            "载入 B01 与 B03。业务单据按类型和行号去重，B-REF 历史行仅供查阅。模板支持补录调拨、直发。",
            "校验并接入",
        ),
        (
            "确认战区目标",
            "按战区和 SKU 匹配新旧目标。缺失目标日按 12 月 31 日，未映射战区不抵本仓库存。",
            "确认目标与单据",
        ),
        (
            "计算调拨需求",
            "先抵已收及符合条件的在途，再扣本仓已放行库存。调前缺口 = 目标 − 单据覆盖 − 本仓分配。",
            "计算战区缺口",
        ),
        (
            "模拟路由与拼车",
            "校验出发、到仓时窗和放行，再按优先级分批装车。可装箱数受重量和容积共同限制，装载率不足则回退分配。",
            "运行路由模拟",
        ),
        (
            "评审调拨建议",
            "选择可执行的车次与批次组合。可回到路由页模拟释放运力、放行延误或备用车改派。",
            "提交审批",
        ),
        (
            "审批调拨方案",
            "检查未覆盖战区和车辆限制。批准后生成本地调拨建议，不发起锁库或真实发运。",
            "批准并发布",
        ),
        ("调拨建议已发布", "本次路由、批次和审批意见已归档。可导出执行建议或启动下一轮调度。", "开启新一轮"),
    ],
}
BASE = [
    ("home", "运行工作台", "dashboard"),
    ("monitor", "数据与接口", "database"),
    ("quality", "数据质量与校验", "check"),
    ("workflow", "工作流与审批", "plan"),
    ("roles", "角色与权限", "lock"),
    ("jobs", "任务与版本监控", "gauge"),
    ("log", "操作审计", "history"),
]
MASTER_GROUPS = [
    ("产品与物料", "package", ["sku", "bom", "mat"]),
    ("生产资源", "factory", ["plant", "line"]),
    ("仓储与运输", "warehouse", ["warehouse", "zone", "trip", "window"]),
]
NODES = {
    "A": ["forecast", "demand", "net", "schedule", "compare", "approval", "release"],
    "B": ["orders", "targets", "coverage", "routing", "compare", "approval", "release"],
}
EVIDENCE = {
    "A": [
        ("销售预测模板、A01", "可核对的需求行"),
        ("需求行与变更口径", "确认的 SKU、需求日与生效量"),
        ("生效需求、库存和预留规则", "净需求及逐批抵扣记录"),
        ("净需求、工厂、工时和包材", "日排产、工时负荷及缺料清单"),
        ("候选方案和未排原因", "所选方案及缺口处理意见"),
        ("提交版本及评审意见", "审批意见或退回任务"),
        ("审批通过的版本", "生产计划快照与执行建议"),
    ],
    "B": [
        ("战区目标、调拨与直发", "核对用的目标及单据明细"),
        ("目标版本、仓区映射", "按战区与 SKU 合并的生效目标"),
        ("单据、批次和目标日", "本仓分配与调前缺口"),
        ("战区缺口、运力和时窗", "候选车次、拟装量与批次余额"),
        ("路由试算和剩余缺口", "所选方案及未覆盖战区处理意见"),
        ("提交版本及评审意见", "审批意见或退回任务"),
        ("审批通过的版本", "调拨建议与批次快照"),
    ],
}


def flow_path(c, i):
    return f"/process/{c}/{NODES[c][i]}/"


def rule_path(c, key="overview"):
    return f"/policy/{c}/{key}/"


def navigation(c, page, section=None, i=None):
    groups = []
    crumbs = [{"label": "首页", "url": "/"}]

    def link(label, icon, url, active=False):
        return {"label": label, "icon": icon, "url": url, "active": active}

    def branch(label, icon, children):
        return dict(
            link(label, icon, children[0]["url"], any(r["active"] for r in children)), children=children
        )

    def group(label, icon, items):
        groups.append({"id": f"milk-section-{len(groups)}", "label": label, "icon": icon, "items": items})
        for item in items:
            if item["active"]:
                crumbs.extend([{"label": label}, {"label": item["label"]}])
                if item.get("children"):
                    crumbs.append({"label": next(r["label"] for r in item["children"] if r["active"])})

    group(
        "基础设置",
        "database",
        [link(label, sym, f"/?p={key}&c={c}", page == key) for key, label, sym in BASE],
    )
    group(
        "主数据",
        "box",
        [
            branch(
                label,
                icon,
                [link(mf.SCHEMA[key][0], "dot", f"/?p={key}&c={c}", page == key) for key in items],
            )
            for label, icon, items in MASTER_GROUPS
        ],
    )
    rules = []
    processes = []
    for k, label, symbol in (("A", "MPS 计算规则", "factory"), ("B", "订单路由规则", "route")):
        inside = c == k and page == "rules"
        links = [link("规则总览", "grid", rule_path(k), inside and section == "overview")]
        links.extend(
            link(name, "dot", rule_path(k, key), inside and key == section) for key, name, *_ in mf.GROUPS[k]
        )
        rules.append(branch(label, symbol, links))
        processes.append(
            branch(
                "生产计划流程" if k == "A" else "订单调度流程",
                symbol,
                [
                    link(f"{n + 1:02}　{title}", "dot", flow_path(k, n), page == "flow" and c == k and i == n)
                    for n, title in enumerate(mf.STEPS[k])
                ],
            )
        )
    group("规则配置", "rule", rules)
    group(
        "业务流程",
        "plan",
        processes
        + [
            link("发布档案", "list", f"/?c={c}&p=history", page == "history"),
            link("参考案例 · 8 个场景", "compare", "/?case=base" if c == "A" else "/?case=v0"),
        ],
    )
    return groups, crumbs


def trial(data, cat, c, f, proposed):
    # Always recompute both sides on identical input. Never append to workflow runs.
    source = f["source"] if f["step"] in range(1, 6) else {key: cat[key] for key in mf.SOURCES[c]}

    def run(rules):
        work = {"rules": rules, "source": source}
        d = mf.materialize(data, cat, work, c)
        work["confirmed"] = mf.reconcile(d, c, rules)
        work["net"] = mf.net_step(d, c, work)
        result = mf.simulate(
            mf.materialize(data, cat, work, c), c, work, {k: rules[k] for k in mf.SIM[c]}, "预演"
        )
        return result, [round(sum(row[6] for row in work["confirmed"][2]), 4), *result["metrics"]]

    first, old = run(f["rules"])
    second, new = run(proposed)
    headers = (
        ["生效需求", "净需求", "已排产", "未排产"]
        if c == "A"
        else ["生效目标", "调前缺口", "可调拨", "剩余缺口"]
    )
    return [(k, a, b, round(b - a, 4)) for k, a, b in zip(headers, old, new)], mf.differences(
        c, [first, second], 1
    )[2]


def fields(c, rules, keys):
    spec = mf.RULES[c] if c in mf.RULES else mf.SETTINGS[c]
    for key in keys:
        title, _, choices, hint = spec[key]
        yield (
            key,
            title,
            rules[key],
            choices if isinstance(choices, list) else None,
            choices[0],
            choices[-1],
            hint,
        )


def source_table(key, values):
    return [mf.SCHEMA[key][0], mf.SCHEMA[key][1], values[key]]


def download(tables, filename):
    book = Workbook()
    book.remove(book.active)
    for name, cols, rows in tables:
        sheet = book.create_sheet(name)
        headers = cols.split()
        for i, row in enumerate([headers, *rows], 1):
            for j, value in enumerate(row, 1):
                cell = sheet.cell(i, j, value)
                if cell.data_type == "f":
                    cell.data_type = "s"
        sheet.freeze_panes = "B2"
        sheet.auto_filter.ref = sheet.dimensions
        for i in range(len(headers)):
            sheet.column_dimensions[get_column_letter(i + 1)].width = min(
                65, max(16, max([len(str(r[i])) for r in [headers, *rows]]) * 1.65)
            )
    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="OnePlan-{filename}.xlsx"'
    book.save(response)
    return response


def report(c, f, archive=None, index=None):
    runs = f["runs"]
    idx = f.get("selected", len(runs) - 1) if index is None else index
    run = runs[idx]
    rows = [
        ["业务域", LABELS[c]],
        ["方案", run["name"]],
        ["来源", str(f["origins"])],
        ["导入时间", f["imported"]],
        ["决策意见", f.get("review", "尚未提交")],
        ["发布编号", f.get("release", "试算草稿")],
    ]
    if archive:
        for key, values in archive.get("settings", {}).items():
            rows.extend([mf.SETTINGS[key][k][0], v] for k, v in values.items())
        rows.extend([["审批意见", archive["note"]], ["发布时间", archive["time"]], ["角色", archive["role"]]])
    rows.extend([mf.RULES[c][k][0], v] for k, v in (f["rules"] | run["params"]).items())
    tables = [
        ["方案依据", "项目 内容", rows],
        mf.compare(c, runs),
        mf.differences(c, runs, idx),
        mf.explain(c, f, run),
        *run["tables"],
        *f["net"],
        f["confirmed"],
    ]
    tables.extend(source_table(k, f["source"]) for k in mf.SOURCES[c])
    if archive:
        tables.extend(source_table(k, archive["master"]) for k in mf.MASTERS if k in archive["master"])
    return download(tables, f.get("release", "draft-" + c))


def stage_context(f, c, i, index):
    title, intro, button = TEXT[c][i]
    context = {
        "title": title,
        "intro": intro,
        "button": button,
        "i": i,
        "action": ["import", "confirm", "net", "simulate", "submit", "approve", "restart"][i],
    }
    tables = [f["confirmed"]] if i == 2 else []
    if i == 3:
        tables = f["net"]
        context["params"] = list(fields(c, f["rules"], mf.SIM[c]))
    if i >= 4:
        runs = f["runs"]
        selected = f.get("selected", index)
        run = runs[selected]
        context.update(run=run, selected=selected)
        tables = [
            mf.compare(c, runs),
            mf.differences(c, runs, selected),
            mf.explain(c, f, run),
            *run["tables"],
            *f["net"],
            f["confirmed"],
        ]
    context["tables"] = tables
    return context


@never_cache
@require_http_methods(["GET", "POST"])
def portal(request, domain=None, node=None, section=None):
    q = request.GET
    if "case" in q:
        return replay(request)
    c = domain or q.get("c", "A")
    page = "rules" if section else "flow" if node else q.get("p", "home")
    section = section or "overview"
    if (
        c not in LABELS
        or (node and node not in NODES[c])
        or section not in ["overview", *[r[0] for r in mf.GROUPS[c]]]
    ):
        return HttpResponse("页面不存在", status=404)
    if c not in LABELS or page not in [
        "home",
        "monitor",
        "jobs",
        "workflow",
        "quality",
        "log",
        "roles",
        "rules",
        "flow",
        "history",
        *mf.MASTERS,
    ]:
        return HttpResponse("页面不存在", status=404)
    path = (WORK if ROOT == TEAM else ROOT) / "workflow.sqlite3"
    rev, state = milk_pg.read_state() if settings.MILK_POSTGRES else mf.read_state(path)
    f = state[c]
    role = request.session.get("mg_role", "admin")
    rights = mf.RIGHTS[role].split()
    if q.get("download") == "archive":
        a = next((r for r in state["archive"] if r["code"] == q.get("id")), None)
        return report(a["chain"], a["flow"], a) if a else HttpResponse("无此发布记录", status=404)
    try:
        data = milk_pg.load_sources() if settings.MILK_POSTGRES else load(ROOT)
        base = mf.catalog(data)
    except (OSError, ValueError, KeyError, IndexError, StopIteration, BadZipFile):
        groups, crumbs = navigation(c, "monitor")
        return render(
            request,
            "portal/milk_flow.html",
            {
                "page": "fault",
                "pg": settings.DATABASES["default"]["NAME"] if settings.MILK_POSTGRES else "",
                "title": "数据源异常",
                "nav_groups": groups,
                "breadcrumbs": crumbs,
                "archive": state["archive"][::-1],
                "rich_demo": False,
                "roles": mf.ROLES,
                "role": role,
                "rev": rev,
                "c": c,
            },
            status=422,
        )
    cat = base | state["master"]
    step = f["step"]
    i = int(q["s"]) if q.get("s") in list("0123456") else step
    if node:
        i = NODES[c].index(node)
    preview = None
    blocked = page == "flow" and i > step
    archived = page == "flow" and step == 6 and i < 6
    group = next((g for g in mf.GROUPS[c] if g[0] == section), None)
    if request.method == "GET" and not domain and page in ("flow", "rules") and not q.get("download"):
        location = flow_path(c, i) if page == "flow" else rule_path(c)
        return HttpResponseRedirect(location + ("?" + q.urlencode() if q.get("tab") or q.get("run") else ""))
    if request.method == "POST":
        post = request.POST
        try:
            if post.get("action") == "role":
                if post.get("role") not in mf.ROLES:
                    raise ValueError("无效角色")
                request.session["mg_role"] = post["role"]
                return HttpResponseRedirect(request.get_full_path())
            if post.get("rev") != str(rev):
                raise ValueError("当前页面已过期，请刷新后重试")
            if blocked or archived:
                raise ValueError("当前步骤尚不可执行")
            if post.get("action") == "preview" and page == "rules" and group:
                proposed = f["rules"] | mf.parameters(c, post, group[3])
                preview = trial(data, cat, c, f, proposed)
            else:
                payload = post.copy()
                payload["_source_pg"] = "1" if settings.MILK_POSTGRES else ""
                dest = mf.act(state, c, role, payload, request.FILES, base, data)
                if settings.MILK_POSTGRES:
                    milk_pg.save_state(rev, state)
                else:
                    mf.save_state(path, rev, state)
                messages.success(request, state["events"][-1][-1])
                if dest == "step":
                    return HttpResponseRedirect(flow_path(c, f["step"]))
                if dest == "rules":
                    return HttpResponseRedirect(rule_path(c, section))
                return HttpResponseRedirect(f"/?c={c}&p={dest}")
        except ValueError as e:
            messages.error(request, str(e))
            return HttpResponseRedirect(request.get_full_path())
    key = q.get("download")
    if key in mf.MASTERS + mf.SOURCES[c]:
        return download([source_table(key, cat)], key)
    if role == "admin" and state["settings"]["workflow"]["approval"] == "仅审批人":
        rights = [r for r in rights if r != "approve"]
    groups, crumbs = navigation(c, page, section, i)
    ctx = {
        "page": page,
        "pg": settings.DATABASES["default"]["NAME"] if settings.MILK_POSTGRES else "",
        "synthetic": ROOT == TEAM or settings.MILK_PROFILE == "milkdemo_pg",
        "section": section,
        "blocked": blocked,
        "i": i,
        "track": [(title, flow_path(c, n)) for n, title in enumerate(mf.STEPS[c])],
        "evidence": EVIDENCE[c][i],
        "resume": flow_path(c, step),
        "settings": state["settings"],
        "active_title": mf.STEPS[c][step],
        "chain_rules": rule_path(c),
        "history_meta": [
            (
                k,
                state[k].get("origins"),
                state[k].get("imported"),
                state[k].get("release"),
                len(state[k]["runs"]),
            )
            for k in LABELS
        ],
        "checks": [
            (r[2], r[4], r[1], r[5][:10] or "日期缺失", dict(cat["zone"]).get(r[2], "未映射"))
            for r in data["B01"]
            if not r[5] or dict(cat["zone"]).get(r[2]) == "未映射"
        ],
        "nav_groups": groups,
        "breadcrumbs": crumbs,
        "title": crumbs[-1]["label"],
        "rich_demo": False,
        "rev": rev,
        "role": role,
        "roles": mf.ROLES,
        "rights": rights,
        "c": c,
        "domain": LABELS[c],
        "step": step,
        "f": f,
        "events": state["events"][::-1],
        "archive": state["archive"][::-1],
        "steps": mf.STEPS[c],
        "tasks": [
            (k, LABELS[k], state[k]["step"], mf.STEPS[k][state[k]["step"]], len(state[k]["runs"]))
            for k in LABELS
        ],
        "sources": [(k, mf.SCHEMA[k][0], len(base[k])) for k in mf.SOURCES[c]],
        "stale": step in range(1, 6) and f.get("fingerprint") != mf.source_revision(data),
        "monitor": [(k, len(v)) for k, v in data.items() if k != "routing"],
        "unmapped": sum(r[1] == "未映射" for r in cat["zone"]),
        "pending": sum(r[12] != "已放行" for r in data["B02"]),
        "missing": sum(not r[5] for r in data["B01"]),
    }
    if page == "rules":
        ctx["cards"] = [
            (
                key,
                title,
                mf.STEPS[c][stage],
                rule_path(c, key),
                [(mf.RULES[c][k][0], f["rules"][k]) for k in keys],
                source,
                how,
            )
            for key, title, stage, keys, source, how in mf.GROUPS[c]
        ]
        if not group:
            ctx["title"] = "MPS 计算规则" if c == "A" else "订单路由规则"
        ctx["rulecount"] = len(mf.RULES[c])
        ctx["changed"] = sum(f["rules"][k] != v[1] for k, v in mf.RULES[c].items())
        if group:
            ctx.update(
                params=list(fields(c, proposed if preview else f["rules"], group[3])),
                origin=group[4],
                formula=group[5],
                affected=mf.STEPS[c][group[2]],
                preview=preview,
                baseline=[(mf.RULES[c][k][0], mf.RULES[c][k][1], f["rules"][k]) for k in group[3]],
            )
    if page in mf.SETTINGS:
        ctx["params"] = list(fields(page, state["settings"][page], mf.SETTINGS[page]))
    if blocked:
        ctx.update(title=TEXT[c][i][0], intro=TEXT[c][i][1])
        return render(request, "portal/milk_flow.html", ctx)
    if page == "jobs":
        ctx["workqueue"] = [
            (k, [(n, label, flow_path(k, n)) for n, label in enumerate(mf.STEPS[k])], state[k]["step"])
            for k in LABELS
        ]
    if page in mf.MASTERS:
        ctx["siblings"] = [
            (key, mf.SCHEMA[key][0], len(cat[key]))
            for _, _, keys in MASTER_GROUPS
            if page in keys
            for key in keys
        ]
        ctx["modified"] = sum(list(map(str, a)) != list(map(str, b)) for a, b in zip(base[page], cat[page]))
    tables = []
    if page in mf.MASTERS:
        tables = [source_table(page, cat)]
        ctx["edit_keys"] = [page]
    if archived:
        snapshot = next(a for a in state["archive"] if a["code"] == f["release"])
        frozen = snapshot["flow"]
        chosen = frozen["runs"][frozen["selected"]]
        proof = [source_table(k, frozen["source"]) for k in mf.SOURCES[c]]
        if i == 1:
            proof = [frozen["confirmed"], *proof]
        if i == 2:
            proof = frozen["net"]
        if i == 3:
            proof = [*chosen["tables"][1:], chosen["tables"][0]]
        if i == 4:
            proof = [
                mf.compare(c, frozen["runs"]),
                mf.differences(c, frozen["runs"], frozen["selected"]),
                mf.explain(c, frozen, chosen),
            ]
        if i == 5:
            proof = [["审批记录", "环节 意见", [["提交", frozen["review"]], ["批准", snapshot["note"]]]]]
        tables = proof
        ctx.update(archived=snapshot, title=mf.STEPS[c][i], intro="已发布版本 · 只读回看", chosen=chosen)
    elif page == "flow":
        idx = len(f["runs"]) - 1
        if q.get("run", "").isdigit() and len(q["run"]) < 6 and int(q["run"]) <= idx:
            idx = int(q["run"])
        if key == "draft" and step in (4, 5):
            return report(c, f, index=f.get("selected", idx))
        ctx.update(stage_context(f, c, i, idx))
        tables = ctx.pop("tables")
        if i == 0:
            tables = [source_table(k, base) for k in mf.SOURCES[c]]
        if i == 1:
            tables = [mf.reconcile(mf.materialize(data, cat, f, c), c, f["rules"])]
            tables.extend(source_table(k, f["source"]) for k in mf.SOURCES[c])
            ctx["edit_keys"] = [None, *mf.SOURCES[c]]
        if i == 2:
            tables.append(
                [
                    "库存快照",
                    "库存行 仓库 SKU 批次 状态 数量 到期日",
                    [[r[1], r[4], r[3], r[5], r[7], r[8], r[11][:10]] for r in data["A02"]]
                    if c == "A"
                    else [[r[1], r[3], r[4], r[5], r[12], r[10], r[7][:10]] for r in data["B02"]],
                ]
            )
        if i == 3:
            ctx["netqty"] = round(sum(r[9 if c == "A" else 7] for r in f["net"][0][2]), 4)
            tables = tables + [
                source_table(k, cat) for k in (["line", "mat"] if c == "A" else ["zone", "trip"])
            ]
    if page == "flow" and not archived and i in (1, 2):
        values = tables[0][2]
        ctx.update(
            confirmed_count=len(values),
            confirmed_total=round(sum(r[6] for r in values), 4),
            delta=round(sum(r[5] for r in values), 4),
        )
    if tables:
        tab = (
            int(q["tab"])
            if q.get("tab", "").isdigit() and len(q["tab"]) < 4 and int(q["tab"]) < len(tables)
            else 0
        )
        _name, cols, rows = tables[tab]
        ctx.update(tab=tab, tabs=[t[0] for t in tables], headers=cols.split(), rows=rows)
        editkeys = ctx.get("edit_keys", [])
        if editkeys and editkeys[tab]:
            ctx.update(editkey=editkeys[tab], fixed=mf.SCHEMA[editkeys[tab]][2])
    return render(request, "portal/milk_flow.html", ctx)
