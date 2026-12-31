"""Local, versioned planning workspace. No writes to the source or team database."""

import hashlib
import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from datetime import datetime
from math import isfinite
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook

from .milk_policy import EXTRA, GROUPS, SETTINGS, defaults, dependency
from .milkground import change, day, dispatch, net_demand, normal, packing, plan

# Exported sheets are also the import contracts. Column order is checked on upload.
SCHEMA = {
    "sku": ("产品与包装", "SKU 产品 净重kg 毛重kg 体积m³", 2),
    "line": ("产线与资格", "工厂 线组 SKU 首选 日产吨 日工时", 3),
    "mat": ("包材到货", "序号 物料 到货EA 可用日 状态", 2),
    "zone": ("仓库与战区", "战区 本仓编码", 1),
    "trip": ("路线与车次", "序号 车次 始发 目的 载重kg 容积m³ 已占kg 已占m³ 最低装载率%", 4),
    "plant": ("工厂资源", "工厂 产线组 资格SKU数 工时系数%", 3),
    "bom": ("包材用量", "SKU 关键物料 每箱EA", 2),
    "warehouse": ("库存节点", "仓库 批次行数 安全预留%", 2),
    "window": ("车次时窗", "序号 车次 状态 出发 到仓 最早收货 最晚收货", 2),
    "forecast": ("销售预测", "需求行 版本 SKU 渠道 需求日 需求箱 优先级 变更说明", 0),
    "target": ("战区目标", "版本 战区 SKU 目标日 目标箱 优先级 含直发", 0),
    "order": ("调拨与直发", "类型 行号 原单 战区 SKU 单据量 已收 状态 到仓日 已入库存", 0),
}
MASTERS = list(SCHEMA)[:9]
SOURCES = {"A": ["forecast"], "B": ["target", "order"]}
ROLES = {"admin": "演示管理员", "planner": "计划员", "review": "审批人", "read": "观察员"}
RIGHTS = {"admin": "config run approve", "planner": "run", "review": "approve", "read": ""}
STEPS = {
    "A": ["预测导入", "需求核对", "净需求计算", "分厂与排产", "方案评审", "审批发布", "发布记录"],
    "B": ["目标与订单接入", "目标核对", "单据与库存抵扣", "路由与拼车", "方案评审", "审批发布", "发布记录"],
}
# label, initial, bounds or choices, explanation
RULES = {
    "A": {
        "adjust": ("变更口径", "原量", ["原量", "叠加增减"], "按 A01 变更说明提取增减箱数"),
        "sort": ("抵扣顺序", "日期优先", ["日期优先", "优先级优先"], "同 SKU 共享库存，先到期先抵扣"),
        "reserve": ("库存保留比例 %", 0, (0, 100), "逐批预留后向下取整，待放行不参与"),
        "days": ("补排天数", 10, (1, 45), "从最后需求日的次日开始补排"),
        "utilization": ("可用工时 %", 100, (1, 100), "工厂与线组共用工时，按优先工厂排入"),
        "strict": ("关键包材", "预警", ["预警", "硬约束"], "硬约束仅使用开工前确认可用的包材"),
        "units": ("单箱包材 EA", 1, (1, 100), "同物料跨 SKU、跨厂共享，假设期初为零"),
    },
    "B": {
        "version": ("目标版本", "V1", ["V0", "V1"], "V1 按战区与 SKU 覆盖 V0 的对应行"),
        "shelf": ("最低剩余保质期（天）", 7, (0, 365), "本仓看目标日，调拨看到仓日，仅用已放行批次"),
        "mode": (
            "广州路由",
            "原车次",
            ["原车次", "释放运力", "放行延误", "芝然改派"],
            "释放运力将首车映射到主供仓，改派另加芝然至广州车辆",
        ),
        "free_pct": ("主车释放比例 %", 15, (0, 100), "释放运力时同时改变主车可用重量和体积"),
        "min_load": ("最低装载率 %", -1, (-1, 100), "−1 沿用车次门槛，增援车默认 98%。重量或体积达标即可"),
    },
}
for chain, extra in EXTRA.items():
    RULES[chain].update(extra)
SIM = {"A": ["days", "utilization", "strict", "units"], "B": ["mode", "free_pct", "min_load"]}


def catalog(data):
    weights, ea = packing(data)
    dims = {r[2]: r[7:9] for r in data["C02"] if r[7] and r[8]}
    sku = {r[3]: r[4] for r in data["A03"]}
    line = {(r[1], r[2], r[3]): [*r[1:4], r[7], r[10], r[12]] for r in data["A03"]}
    return {
        "sku": [
            [k, v, weights[k], *dims.get(k, [round(weights[k] * 1.2, 5), 0.01612])] for k, v in sku.items()
        ],
        "line": list(line.values()),
        "plant": [
            [plant, group, str(sum(k[:2] == (plant, group) for k in line)), "100"]
            for plant, group in sorted({k[:2] for k in line})
        ],
        "bom": [[k, ea[k][0], "0"] for k in sku],
        "warehouse": [
            [node, str(sum(r[3] == node for r in data["B02"])), "0"]
            for node in sorted({r[3] for r in data["B02"]})
        ],
        "window": [[str(i), r[7], *r[9:14]] for i, r in enumerate(data["B04"], 1)],
        "mat": [
            [str(i), r[3], r[10], r[13][:10], r[14]]
            for i, r in enumerate(data["A05"], 1)
            if r[11] == "EA" and r[1] == "到货"
        ],
        "zone": [
            [k, data["routing"]["zones"].get(k, "未映射")] for k in dict.fromkeys(r[2] for r in data["B01"])
        ],
        "trip": [
            [str(i), r[7], r[4], r[5], r[16], r[17], r[19], r[20], r[22].strip("%")]
            for i, r in enumerate(data["B04"], 1)
        ],
        "forecast": [[r[2], r[1], r[3], r[4], r[7][:10], r[8], r[10], r[12]] for r in data["A01"]],
        "target": [[r[1], r[2], r[4], r[5][:10], r[9], r[11], r[12]] for r in data["B01"]],
        "order": [
            [r[1], r[2], r[3], r[6], r[7], r[9], r[10], r[12], (r[15] or r[14])[:10], r[16]]
            for r in data["B03"]
            if r[0] == "B-DEMO"
        ],
    }


def initial():
    return {
        "master": {},
        "settings": {k: defaults(v) for k, v in SETTINGS.items()},
        "events": [],
        "archive": [],
        **{c: {"step": 0, "rules": {k: v[1] for k, v in RULES[c].items()}, "runs": []} for c in STEPS},
    }


def read_state(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS workspace(id INTEGER PRIMARY KEY, rev INTEGER, body TEXT)")
        db.execute("INSERT OR IGNORE INTO workspace VALUES(1,0,?)", (json.dumps(initial()),))
        rev, body = db.execute("SELECT rev,body FROM workspace WHERE id=1").fetchone()
        state = json.loads(body)
        state.setdefault("settings", initial()["settings"])
        for c in STEPS:
            state[c]["rules"] = defaults(RULES[c]) | state[c]["rules"]
        return rev, state


def save_state(path, rev, state):
    with closing(sqlite3.connect(path)) as db, db:
        if not db.execute(
            "UPDATE workspace SET rev=rev+1,body=? WHERE id=1 AND rev=?",
            (json.dumps(state, ensure_ascii=False, allow_nan=False), rev),
        ).rowcount:
            raise ValueError("其他窗口已更新，请刷新后再操作")


def upload(file, key):
    if file.size > 4000000 or not file.name.lower().endswith(".xlsx"):
        raise ValueError("请使用 4 MB 以内的 xlsx 模板")
    try:
        with ZipFile(file) as z:
            if sum(i.file_size for i in z.infolist()) > 24000000:
                raise ValueError
        file.seek(0)
        book = load_workbook(file, read_only=True)
        try:
            sheet = book.active
            if sheet.max_row > 3001 or sheet.max_column > 20:
                raise ValueError
            rows = [[normal(x) for x in row] for row in sheet.values if any(v is not None for v in row)]
        finally:
            book.close()
    except (
        BadZipFile,
        ValueError,
        OSError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        RuntimeError,
        SyntaxError,
    ) as e:
        raise ValueError("文件无法读取或超过 3000 行，请检查模板") from e
    if len(rows) < 2 or rows[0] != SCHEMA[key][1].split():
        raise ValueError("表头或数据为空，请下载当前模板填写，保留列顺序")
    return rows[1:]


def number(x, lo=0, hi=100000000, integer=False):
    try:
        n = float(x)
        if not isfinite(n) or not lo <= n <= hi or (integer and not n.is_integer()):
            raise ValueError
        return int(n) if integer else n
    except (TypeError, ValueError) as e:
        raise ValueError(f"应为 {lo} 至 {hi} 的有效数值" + ("（整数）" if integer else "")) from e


def check(key, rows, base, data):
    fixed = SCHEMA[key][2]
    if fixed and [list(map(str, r[:fixed])) for r in rows] != [r[:fixed] for r in base[key]]:
        raise ValueError("主数据需保留原有业务键及行序，请使用最新导出模板")
    seen = set()
    pools = {}
    sku = {r[0] for r in base["sku"]}
    zones = {r[0] for r in base["zone"]}
    nodes = {r[3] for r in data["B02"]} | {"未映射"}
    for i, r in enumerate(rows, 2):
        try:
            if any(str(x).startswith("=") or len(str(x)) > 180 for x in r):
                raise ValueError("请粘贴值，单元格不能含公式或超过 180 字")
            if key == "sku":
                for x in r[2:]:
                    number(x, 0.000001)
                if float(r[3]) < float(r[2]):
                    raise ValueError("毛重不能小于净重")
            elif key == "line":
                number(r[4], 0.001)
                h = number(r[5], 0.01, 24)
                if pools.setdefault(tuple(r[:2]), h) != h or r[3] not in ("是", "否"):
                    raise ValueError("同厂线组工时须一致，首选填是或否")
            elif key == "mat":
                number(r[2])
                day(r[3])
                if r[4] not in ("已确认", "待发货"):
                    raise ValueError("到货状态无效")
            elif key in ("warehouse", "plant", "bom"):
                number(r[-1], 0, 100, True)
            elif key == "window":
                depart, arrive, early, late = map(datetime.fromisoformat, r[3:])
                if (
                    r[2] not in ("可用", "停用")
                    or any(dt.tzinfo for dt in (depart, arrive, early, late))
                    or arrive < depart
                    or late < early
                ):
                    raise ValueError("状态须为可用或停用，请检查出发、到仓与收货时窗先后关系")
            elif key == "zone":
                if r[1] not in nodes:
                    raise ValueError("本仓编码不在 B02，缺失请填未映射")
            elif key == "trip":
                number(r[6], 0, number(r[4], 0.01))
                number(r[7], 0, number(r[5], 0.01))
                number(r[8], 0, 100)
            else:
                if key == "forecast":
                    identity = r[0]
                    code = r[2]
                    day(r[4])
                    if not r[1] or not r[3] or number(r[5], integer=True) + change(r[7]) < 0:
                        raise ValueError("请核对版本、渠道和变更后数量")
                    number(r[6], 1, 999, True)
                elif key == "target":
                    identity = tuple(r[:3])
                    code = r[2]
                    if not 2020 <= day(r[3] or "2026-12-31").year <= 2099:
                        raise ValueError("请核对目标日期")
                    number(r[4])
                    number(r[5], 1, 999, True)
                    if r[1] not in zones or r[0] not in ("V0", "V1") or r[6] not in ("是", "否"):
                        raise ValueError("请核对版本、战区和直发口径")
                else:
                    identity = tuple(r[:2])
                    code = r[4]
                    number(r[6], 0, number(r[5], integer=True), True)
                    day(r[8])
                    if (
                        not r[1]
                        or r[0] not in ("调拨", "直发")
                        or r[3] not in zones
                        or r[7] not in ("已完成", "待收货", "待发货")
                        or r[9] not in ("是", "否")
                    ):
                        raise ValueError("请核对单号、类型、战区和状态")
                if key == "forecast" and not 2020 <= day(r[4]).year <= 2099:
                    raise ValueError("请核对需求日期")
                if code not in sku or not identity or identity in seen:
                    raise ValueError("SKU 未建档、业务键为空或重复")
                seen.add(identity)
        except (ValueError, IndexError) as e:
            raise ValueError(f"{SCHEMA[key][0]} 第 {i} 行 · {e}") from e
    if key == "target" and not any(r[0] == "V0" for r in rows):
        raise ValueError("至少需要一行 V0 基准目标")


def materialize(data, catalogue, flow, chain):
    d = {k: [list(r) for r in v] for k, v in data.items() if k != "routing"}
    d["routing"] = data["routing"]
    d["policy"] = flow["rules"]
    d["plants"] = {tuple(row[:2]): int(float(row[3])) for row in catalogue["plant"]}
    d["warehouse"] = {row[0]: int(float(row[2])) for row in catalogue["warehouse"]}
    d["bom"] = {row[0]: int(float(row[2])) for row in catalogue["bom"]}
    for r, window in zip(d["B04"], catalogue["window"]):
        r[9:14] = window[2:]
    d["weights"] = {r[0]: float(r[2]) for r in catalogue["sku"]}
    d["dims"] = {r[0]: (float(r[3]), float(r[4])) for r in catalogue["sku"]}
    d["mapping"] = {k: v for k, v in catalogue["zone"] if v != "未映射"}
    lines = {tuple(r[:3]): r for r in catalogue["line"]}
    for r in d["A03"]:
        r[7], r[10], r[12] = lines[tuple(r[1:4])][3:]
    for i, _, qty, dt, status in catalogue["mat"]:
        row = d["A05"][int(i) - 1]
        row[10], row[13], row[14] = qty, dt, status
    for r, v in zip(d["B04"], catalogue["trip"]):
        r[16], r[17], r[19], r[20], r[22] = v[4:]
    if chain == "A":
        d["A01"] = []
        for ident, ver, sku, channel, dt, qty, priority, note in flow["source"]["forecast"]:
            d["A01"].append(
                [
                    "A-DEMO",
                    ver,
                    ident,
                    sku,
                    channel,
                    "共识需求",
                    "",
                    dt[:10],
                    number(qty, integer=True),
                    "箱",
                    int(float(priority)),
                    "",
                    note,
                ]
            )
    else:
        d["B01"] = [
            ["B-DEMO", v, z, "", s, dt[:10], "", "箱", "", q, "", int(float(priority)), direct]
            for v, z, s, dt, q, priority, direct in flow["source"]["target"]
        ]
        d["B03"] = [r for r in d["B03"] if r[0] != "B-DEMO"]
        for kind, ident, doc, zone, sku, qty, got, status, dt, counted in flow["source"]["order"]:
            d["B03"].append(
                [
                    "B-DEMO",
                    kind,
                    ident,
                    doc,
                    "",
                    "",
                    zone,
                    sku,
                    "",
                    qty,
                    got,
                    "箱",
                    status,
                    "",
                    dt[:10],
                    "",
                    counted,
                    "冲减战区目标",
                ]
            )
    return d


def parameters(chain, values, keys):
    spec = RULES[chain] if chain in RULES else SETTINGS[chain]
    result = {}
    for k in keys:
        label, _, limits, _ = spec[k]
        x = values.get(k, "")
        if isinstance(limits, list):
            if x not in limits:
                raise ValueError(label + "选项无效")
            result[k] = x
        else:
            result[k] = number(x, *limits, integer=True)
    return result


def reconcile(d, c, rules):
    if c == "A":
        rows = []
        for r in d["A01"]:
            delta = change(r[12]) if rules["adjust"] == "叠加增减" else 0
            effective = ((r[8] + delta) * rules["demand_pct"] + 50) // 100
            rows.append([r[2], r[3], r[4], r[7], r[8], effective - r[8], effective, r[12]])
        return ["需求核对", "需求行 SKU 渠道 需求日 原量 本次增减 生效量 说明", rows]
    old = {(r[2], r[4]): r for r in d["B01"] if r[1] == "V0"}
    selected = old.copy()
    if rules["version"] == "V1":
        selected.update({(r[2], r[4]): r for r in d["B01"] if r[1] == "V1"})
    rows = []
    for key, r in selected.items():
        prev = float(old[key][9]) if key in old else 0
        effective = round(float(r[9]) * rules["target_pct"] / 100, 4)
        rows.append(
            [
                *key,
                r[1],
                r[5] or "2026-12-31",
                prev,
                round(effective - prev, 4),
                effective,
                d["mapping"].get(key[0], "未映射"),
            ]
        )
    return ["目标核对", "战区 SKU 版本 目标日 V0量 本次增减 生效量 本仓", rows]


def net_step(d, c, flow):
    rules = flow["rules"]
    confirmed = flow["confirmed"][2]
    if c == "A":
        amounts = {r[0]: r for r in confirmed}
        for r in d["A01"]:
            r[8] = amounts[r[2]][6]
        demand, lots = net_demand(d, reserve=rules["reserve"], priority=rules["sort"] == "优先级优先")
        for row in demand:
            row[5:7] = amounts[row[0]][4:6]
        return [
            ["净需求", "行号 版本 SKU 渠道 需求日 原量 增减 生效量 抵扣 净需求 说明", demand],
            ["库存追溯", "需求行 SKU 库存行 仓库 批次 到期日 抵扣", lots],
        ]
    chosen = {(r[0], r[1]): r[2] for r in confirmed}
    d["B01"] = [r for r in d["B01"] if chosen.get((r[2], r[4])) == r[1]]
    quantities = {(r[0], r[1]): r[6] for r in confirmed}
    for row in d["B01"]:
        row[9] = quantities[row[2], row[4]]
    coverage, allocations, docs = dispatch(d, True, shelf=rules["shelf"], before_routes=True)
    return [
        ["战区缺口", "战区 SKU 版本 目标日 目标箱 单据抵扣 本仓 调前缺口", coverage],
        ["本仓抵扣", "车次 战区 SKU 货源 库存行 批次 到期日 分配箱 扣后余量", allocations],
        ["单据判定", "案例 类型 行号 原单 战区 SKU 状态 单据量 已收 可抵扣 口径", docs],
    ]


def simulate(d, c, flow, params, name):
    args = deepcopy([table[2] for table in flow["net"]])
    if c == "B":
        quantities = {(r[0], r[1]): r[6] for r in flow["confirmed"][2]}
        for row in d["B01"]:
            row[9] = quantities.get((row[2], row[4]), row[9])
    if c == "A":
        tables = plan(
            d,
            inputs=args,
            days=params["days"],
            utilization=params["utilization"],
            strict=params["strict"] == "硬约束",
            units=params["units"],
        )
        rows = tables[1][2]
        metrics = [sum(row[i] for row in rows) for i in (2, 3, 4)]
        details = [
            [
                "缺口清单",
                "SKU 净需求 已排 未排 关联包材",
                [[r[0], r[2], r[3], r[4], r[5]] for r in rows if r[4]],
            ],
            *tables[1:5],
            tables[6],
        ]
    else:
        mode = dict(zip(RULES["B"]["mode"][2], ["full", "open", "delay", "backup"]))[params["mode"]]
        tables = dispatch(
            d,
            flow["rules"]["version"] == "V1",
            mode,
            shelf=flow["rules"]["shelf"],
            inputs=args,
            free_pct=params["free_pct"],
            min_load=None if params["min_load"] == -1 else params["min_load"],
        )
        rows = tables[0][2]
        metrics = [round(sum(row[i] for row in rows), 4) for i in (7, 8, 9)]
        details = [
            [
                "缺口清单",
                "战区 SKU 调前缺口 可调拨 剩余缺口 本仓",
                [[r[0], r[1], *r[7:]] for r in rows if r[9]],
            ],
            *tables[:3],
        ]
    if abs(metrics[0] - metrics[1] - metrics[2]) > 0.0001:
        raise ValueError("数量不平衡，请核对输入")
    return {"name": name, "params": params, "metrics": metrics, "tables": details}


def compare(c, runs):
    rows = []
    for run in runs:
        params = " · ".join(f"{RULES[c][k][0]} {v}" for k, v in run["params"].items())
        rows.append(
            [run["name"], *run["metrics"], round(run["metrics"][1] - runs[0]["metrics"][1], 4), params]
        )
    return [
        "方案对比",
        "方案 初始缺口 " + ("已排 未排" if c == "A" else "可调拨 剩余缺口") + " 较首版增加 试算参数",
        rows,
    ]


def differences(c, runs, index):
    def values(run):
        rows = run["tables"][1][2]
        return {(r[0] if c == "A" else r[0] + " / " + r[1]): r[3 if c == "A" else 8] for r in rows}

    first, current = values(runs[0]), values(runs[index])
    return [
        "变化明细",
        "对象 首版方案 当前方案 数量变化",
        [
            [k, first.get(k, 0), current.get(k, 0), round(current.get(k, 0) - first.get(k, 0), 4)]
            for k in first | current
            if current.get(k, 0) != first.get(k, 0)
        ],
    ]


def invalidate(f, step):
    if step <= 3:
        f["runs"] = []
    for k, n in [("selected", 4), ("review", 4), ("release", 5), ("net", 2), ("confirmed", 1), ("source", 0)]:
        if step <= n:
            f.pop(k, None)
    f["step"] = min(f["step"], step)


def source_revision(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def explain(chain, flow, run):
    """Reconcile every recommendation against its own upstream demand and evidence."""
    trace = []
    if chain == "A":
        inputs = flow["net"][0][2]
        materials = {r[0]: r for r in run["tables"][4][2]}
        jobs = run["tables"][2][2]
        for sku, weight, qty, scheduled, missing, mat, plants, _ in run["tables"][1][2]:
            demand = [r for r in inputs if r[2] == sku]
            total = sum(r[7] for r in demand)
            used = sum(r[8] for r in demand)
            material = materials[mat]
            route = " / ".join(dict.fromkeys(r[1] for r in jobs if r[3] == sku)) or "无派工"
            if not missing:
                action = "库存已覆盖" if not qty else "已补排，核实交期"
            elif run["params"]["strict"] == "硬约束" and material[3]:
                action = f"核对 {mat} 到货日，共享包材缺 {material[3]:g} EA"
            else:
                action = f"核查 {plants} 线组工时或延长补排窗口"
            trace.append(
                [
                    sku,
                    f"{total:g} − {used:g} = {qty:g}",
                    f"{qty:g} − {scheduled:g} = {missing:g}",
                    route,
                    action,
                    " / ".join(r[0] for r in demand),
                ]
            )
        return ["计算追溯", "SKU 生效量−库存=净需求 净需求−排产=未排 实际工厂 处理建议 需求行", trace]
    for zone, sku, _, _, total, docs, stock, gap, allocated, remaining, node in run["tables"][1][2]:
        trips = " / ".join(
            dict.fromkeys(
                r[0] for r in run["tables"][3][2] if r[1] == zone and r[2] == sku and r[0] != "本仓"
            )
        )
        action = (
            "目标已覆盖"
            if not remaining
            else "先补充战区本仓映射"
            if node == "未映射"
            else "核对剩余运力、货源和时窗"
        )
        trace.append(
            [
                zone,
                sku,
                f"{total:g} − {docs:g} − {stock:g} = {gap:g}",
                f"{gap:g} − {allocated:g} = {remaining:g}",
                trips or "无新增车次",
                action,
            ]
        )
    return ["计算追溯", "战区 SKU 目标−单据−本仓=调前缺口 调前缺口−调拨=剩余 车次 处理建议", trace]


def act(state, chain, role, post, files, base, data):
    f = state[chain]
    op = post.get("action", "")
    required = {
        "settings": "config",
        "master": "config",
        "rules": "config",
        "approve": "approve",
        "reject": "approve",
    }.get(op, "run")
    if required not in RIGHTS[role].split():
        raise ValueError("当前演示角色无此操作权限")
    controls = state["settings"]
    workflow = controls["workflow"]
    if required == "approve" and workflow["approval"] == "仅审批人" and role != "review":
        raise ValueError("请由审批人操作")
    step = f["step"]
    if (
        step in range(1, 6)
        and op not in ("import", "rules", "master", "reject", "settings")
        and f.get("fingerprint") != source_revision(data)
    ):
        raise ValueError("源工作簿已更新，请返回第 1 步重新接入。审批中的方案需先退回")
    note = post.get("note", "").strip()[:300]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    target = "step"
    if step == 5 and op not in ("approve", "reject", "rules", "master", "settings"):
        raise ValueError("请先退回审批再更改业务输入")
    if op == "settings":
        target = post.get("section")
        if target not in SETTINGS:
            raise ValueError("未知设置")
        values = parameters(target, post, SETTINGS[target])
        changed = [k for k in values if values[k] != controls[target][k]]
        if not changed:
            raise ValueError("设置未变化")
        event = "基础设置 · " + "，".join(
            f"{SETTINGS[target][k][0]} {controls[target][k]} → {values[k]}" for k in changed
        )
        controls[target] = values
        if (
            target == "quality"
            and any(k in changed for k in ("mapping", "dates"))
            and state["B"]["step"] != 6
        ):
            invalidate(state["B"], 1)
        if target == "workflow" and any(k in changed for k in ("minimum", "opinion")):
            for domain in STEPS:
                if state[domain]["step"] == 5:
                    invalidate(state[domain], 4)
    elif op == "master":
        key = post.get("key")
        if key not in MASTERS:
            raise ValueError("主数据类型无效")
        rows = (
            upload(files["file"], key) if files.get("file") else deepcopy(state["master"].get(key, base[key]))
        )
        if not files.get("file"):
            i = number(post.get("row"), 0, len(rows) - 1, True)
            for n in range(SCHEMA[key][2], len(rows[i])):
                rows[i][n] = post.get(f"v{n}", "").strip()
        check(key, rows, base, data)
        previous = state["master"].get(key, base[key])
        changed_rows = [(a, b) for a, b in zip(previous, rows) if list(map(str, a)) != list(map(str, b))]
        changes = len(changed_rows)
        if not changes:
            raise ValueError("没有检测到主数据变更")
        state["master"][key] = rows
        for domain, stage in {
            "sku": [("A", 3), ("B", 3)],
            "plant": [("A", 3)],
            "bom": [("A", 3)],
            "warehouse": [("A", 2), ("B", 2)],
            "window": [("B", 3)],
            "line": [("A", 3)],
            "mat": [("A", 3)],
            "zone": [("B", 1)],
            "trip": [("B", 3)],
        }[key]:
            if state[domain]["step"] != 6:
                invalidate(state[domain], stage)
        event = f"{SCHEMA[key][0]}更新 {changes} 行，受影响的草稿需重算"
        if changes == 1:
            old, new = changed_rows[0]
            event += (
                " · "
                + " / ".join(map(str, old[: SCHEMA[key][2]]))
                + " · "
                + ", ".join(
                    f"{col} {a} → {b}"
                    for col, a, b in zip(SCHEMA[key][1].split(), old, new)
                    if str(a) != str(b)
                )
            )
        target = key
    elif op == "rules":
        section = post.get("section")
        keys = (
            next((group[3] for group in GROUPS[chain] if group[0] == section), None)
            if section
            else RULES[chain]
        )
        if not keys:
            raise ValueError("未知规则分组")
        rules = f["rules"] | parameters(chain, post, keys)
        changed = [k for k, v in rules.items() if v != f["rules"][k]]
        if not changed:
            raise ValueError("规则未改变")
        if step != 6:
            invalidate(f, min(dependency(chain, k) for k in changed))
        event = "规则更新 · " + "，".join(
            f"{RULES[chain][k][0]} {f['rules'][k]} → {rules[k]}" for k in changed
        )
        f["rules"] = rules
        target = "rules"
    elif op == "restart" and step == 6:
        f.pop("rejection", None)
        invalidate(f, 0)
        event = "开启新一轮，原发布记录保留"
    elif step == 6:
        raise ValueError("已发布方案不可修改，请开启新一轮")
    elif op == "import":
        rows = {}
        for key in SOURCES[chain]:
            rows[key] = upload(files[key], key) if files.get(key) else deepcopy(base[key])
            check(key, rows[key], base, data)
        f.pop("rejection", None)
        invalidate(f, 0)
        f.update(
            source=rows,
            fingerprint=source_revision(data),
            step=1,
            imported=now,
            origins={
                k: files[k].name
                if files.get(k)
                else ("PostgreSQL 源表" if "routing" in data and post.get("_source_pg") else "本地业务工作簿")
                for k in rows
            },
        )
        event = "接入 " + " / ".join(f"{SCHEMA[k][0]} {len(v)} 行" for k, v in rows.items())
    elif op == "edit" and step >= 1:
        key = post.get("key")
        if key not in SOURCES[chain]:
            raise ValueError("输入类型错误")
        rows = f["source"][key]
        i = number(post.get("row"), 0, len(rows) - 1, True)
        for n in range(len(rows[i])):
            rows[i][n] = post.get(f"v{n}", "").strip()
        check(key, rows, base, data)
        invalidate(f, 1)
        event = f"调整{SCHEMA[key][0]}第 {i + 1} 条，需重新核对"
    elif op == "confirm" and step >= 1:
        invalidate(f, 1)
        f["confirmed"] = reconcile(materialize(data, base | state["master"], f, chain), chain, f["rules"])
        if chain == "B":
            quality = controls["quality"]
            if quality["mapping"] == "阻止确认" and any(
                r[7] == "未映射" and r[6] > 0 for r in f["confirmed"][2]
            ):
                raise ValueError("目标大于零的战区存在未映射本仓，请检查仓库与战区")
            selected = {(r[2], r[0], r[1]) for r in f["confirmed"][2]}
            if quality["dates"] == "阻止确认" and any(
                not r[3] and tuple(r[:3]) in selected for r in f["source"]["target"]
            ):
                raise ValueError("生效目标缺少目标日，请修正后确认")
        f["step"] = 2
        event = f"确认 {len(f['confirmed'][2])} 行，生效 {sum(r[6] for r in f['confirmed'][2]):,.2f} 箱"
    elif op == "net" and step >= 2:
        invalidate(f, 2)
        f["net"] = net_step(materialize(data, base | state["master"], f, chain), chain, f)
        f["step"] = 3
        event = f"完成抵扣 · {len(f['net'][1][2])} 条批次分配"
    elif op == "simulate" and step in (3, 4):
        params = parameters(chain, post, SIM[chain])
        name = post.get("name", "").strip()[:40] or f"方案 {len(f['runs']) + 1}"
        if name in [run["name"] for run in f["runs"]]:
            raise ValueError("方案名已存在，请更名后再试算")
        result = simulate(materialize(data, base | state["master"], f, chain), chain, f, params, name)
        f["runs"].append(result)
        f["step"] = 4
        event = f"{name} 试算完成 · 剩余缺口 {result['metrics'][2]} 箱"
    elif op == "submit" and step == 4:
        if len(f["runs"]) < workflow["minimum"]:
            raise ValueError(f"请至少试算 {workflow['minimum']} 个方案")
        if len(note) < workflow["opinion"]:
            raise ValueError(f"评审意见至少 {workflow['opinion']} 字")
        f["selected"] = number(post.get("selected"), 0, len(f["runs"]) - 1, True)
        f["review"] = note
        f.pop("rejection", None)
        f["step"] = 5
        event = "提交 " + f["runs"][f["selected"]]["name"] + " · " + note
    elif op == "reject" and step == 5 and note:
        invalidate(f, 4)
        f["rejection"] = note
        event = "退回评审 · " + note
    elif op == "approve" and step == 5 and note:
        code = f"MG-{chain}-{len(state['archive']) + 1:04}"
        f.update(step=6, release=code)
        state["archive"].append(
            {
                "code": code,
                "chain": chain,
                "time": now,
                "note": note,
                "role": ROLES[role],
                "flow": deepcopy(f),
                "settings": deepcopy(controls),
                "master": deepcopy({k: state["master"].get(k, base[k]) for k in MASTERS}),
            }
        )
        event = code + " 本地发布 · " + note
    else:
        raise ValueError("请按当前进度操作并填写审批意见")
    state["events"].append([now, ROLES[role], chain, event])
    return target
