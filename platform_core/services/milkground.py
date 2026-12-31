"""Read-only replay of the two Milkground workbooks. Quantities are in cases."""

import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
from math import floor

from openpyxl import load_workbook


def load(folder):
    paths = [folder / f"MILKGROUND_POC_DataTemplate-{name}.xlsx" for name in ("计划", "订单调度")]
    data = _read(tuple((p, p.stat().st_mtime_ns) for p in paths))
    routing = json.loads((folder / "routing.json").read_text(encoding="utf-8"))
    return {**data, "routing": routing}


@lru_cache(maxsize=2)
def _read(files):
    data = {}
    for (path, _), keys in zip(
        files, [("A01", "A02", "A03", "A04", "A05"), ("B01", "B02", "B03", "B04", "C02")]
    ):
        book = load_workbook(path, data_only=True)
        for key in keys:
            sheet = next(s for s in book if s.title.startswith(key + "_"))
            data[key] = tuple(
                tuple(normal(x) for x in row)
                for row in sheet.iter_rows(min_row=3, values_only=True)
                if any(row)
            )
        book.close()
    # A03 contains an extra product description before semi-finished code.
    if data["A03"][0][11] != "吨" or len(data["B04"][0]) != 26:
        raise ValueError("模板列发生变化")
    return data


def normal(x):
    if isinstance(x, datetime):
        return x.isoformat(" ")
    return "" if x is None else str(x).strip()


def day(x):
    return date.fromisoformat(x[:10])


def change(reason):
    m = re.search(r"需求(增加|减少)(\d+)箱", reason)
    return (1 if m[1] == "增加" else -1) * int(m[2]) if m else 0


def packing(data):
    # Use the printed pack size first. EA rates provide a fallback estimate.
    ea = {r[4]: (r[3], float(r[5])) for r in data["A05"] if r[1] == "用量关系" and r[6] == "EA"}
    weights = {}
    for r in data["A03"]:
        m = re.search(r"(\d+)(kg|g)×(\d+)", r[4].lower())
        weights[r[3]] = (
            float(m[1]) * int(m[3]) / (1000 if m[2] == "g" else 1) if m else round(500 / ea[r[3]][1], 2)
        )
    for r in data["C02"]:
        if r[1] == "SKU" and r[6]:
            weights[r[2]] = float(r[6])
    return weights, ea


def available(data, node, qty, reserve):
    local = data.get("warehouse", {}).get(node, 0)
    return floor(float(qty) * (100 - reserve) * (100 - local) / 10000)


def net_demand(data, adjusted=False, reserve=0, priority=False):
    demand, batches = [], []
    policy = data.get("policy", {})
    stock = {r[1]: available(data, r[4], r[8], reserve) for r in data["A02"]}
    lots = sorted(data["A02"], key=lambda b: b[10] if policy.get("lot_sort") == "先可用" else b[11])

    for r in sorted(
        data["A01"], key=lambda r: (int(r[10]), r[7], r[2]) if priority else (r[7], int(r[10]), r[2])
    ):
        sku, qty = r[3], int(r[8])
        delta = change(r[12]) if adjusted else 0
        need = qty + delta
        for b in lots:
            if int(r[10]) > policy.get("priority_limit", 999):
                break
            if b[3] == sku and (day(b[11]) - day(r[7])).days < policy.get("life", 0):
                continue
            if b[3] != sku or b[7] != "已放行" or not day(b[10]) <= day(r[7]) <= day(b[11]):
                continue
            take = min(need, floor(stock[b[1]]))
            if take:
                stock[b[1]] -= take
                need -= take
                batches.append([r[2], sku, b[1], b[4], b[5], b[11][:10], take])
        demand.append(
            [r[2], r[1], sku, r[4], r[7][:10], qty, delta, qty + delta, qty + delta - need, need, r[12]]
        )
    return demand, batches


def plan(data, adjusted=False, strict=False, *, inputs=None, days=10, utilization=100, units=1):
    demand, batches = inputs if inputs is not None else net_demand(data, adjusted)
    weights, ea = packing(data)
    weights.update(data.get("weights", {}))
    policy = data.get("policy", {})

    def limit_for(dt, factory, line, hours):
        weekdays = {"周一至周五": 5, "周一至周六": 6}.get(policy.get("week"), 7)
        if dt.weekday() >= weekdays:
            return 0
        return max(
            0,
            hours * utilization / 100 * data.get("plants", {}).get((factory, line), 100) / 100
            - policy.get("clean", 0) / 60,
        )

    def usage(sku):
        return data.get("bom", {}).get(sku) or units

    jobs, materials = [], []
    net = defaultdict(int)
    for row in demand:
        net[row[2]] += row[9]
    lines = defaultdict(dict)
    for r in data["A03"]:
        lines[r[3]][r[1]] = r
    sequence = policy.get("sequence")
    order = sorted(
        net, key=lambda s: -net[s] if sequence == "大单优先" else net[s] if sequence == "小单优先" else 0
    )
    inspection = timedelta(days=policy.get("inspection", 0))
    # Forward recovery schedule after the last demand date, one shared line group per factory.
    start = max(day(r[7]) for r in data["A01"]) + timedelta(days=1 + policy.get("start_delay", 0))
    hours, consumed = defaultdict(float), defaultdict(int)
    left = net.copy()
    for offset in range(days):
        dt = start + timedelta(days=offset)
        for sku in order:
            mat = ea[sku][0]
            supply = sum(
                float(r[10])
                for r in data["A05"]
                if r[1] == "到货"
                and r[3] == mat
                and r[14] == "已确认"
                and r[11] == "EA"
                and day(r[13]) + inspection <= dt
            )
            candidates = sorted(
                lines[sku].items(),
                key=lambda item: (
                    -float(item[1][10]) if policy.get("factory_order") == "高日产优先" else item[1][7] != "是"
                ),
            )
            if policy.get("split") == "仅第一候选":
                candidates = candidates[:1]
            for factory, r in candidates:
                key = dt, factory, r[2]
                rate = float(r[10]) * 1000 / float(r[12]) / weights[sku]
                qty = min(
                    left[sku], floor((limit_for(dt, factory, r[2], float(r[12])) - hours[key]) * rate + 1e-8)
                )
                if strict:
                    qty = min(qty, (floor(supply) - consumed[mat]) // usage(sku))
                qty -= qty % policy.get("batch", 1)
                if qty < policy.get("min_batch", 1):
                    continue
                hours[key] += qty / rate
                left[sku] -= qty
                consumed[mat] += qty * usage(sku)
                jobs.append(
                    [
                        dt.isoformat(),
                        factory,
                        r[2],
                        sku,
                        r[5],
                        qty,
                        round(qty * weights[sku] / 1000, 3),
                        round(qty / rate, 3),
                        mat,
                        max(0, consumed[mat] - floor(supply)),
                        r[4],
                    ]
                )
    summary = []
    for sku, qty in net.items():
        mat = ea[sku][0]
        summary.append(
            [
                sku,
                weights[sku],
                qty,
                qty - left[sku],
                left[sku],
                mat,
                " / ".join(lines[sku]),
                next(iter(lines[sku].values()))[4],
            ]
        )
    for mat in sorted({ea[s][0] for s in net}):
        required = sum(net[s] * usage(s) for s in net if ea[s][0] == mat)
        arrivals = [r for r in data["A05"] if r[1] == "到货" and r[3] == mat and r[11] == "EA"]
        avail = sum(
            float(r[10])
            for r in arrivals
            if r[14] == "已确认" and day(r[13]) + inspection < start + timedelta(days=days)
        )
        materials.append(
            [
                mat,
                required,
                avail,
                max(0, required - avail),
                consumed[mat],
                " / ".join(r[13][:10] + " " + r[14] for r in arrivals),
            ]
        )
    pools = {(r[1], r[2]): float(r[12]) for r in data["A03"]}
    calendar = []
    for offset in range(days):
        dt = start + timedelta(days=offset)
        for (factory, line), nominal in pools.items():
            limit = limit_for(dt, factory, line, nominal)
            used = hours[dt, factory, line]
            orders = [r for r in jobs if r[:3] == [dt.isoformat(), factory, line]]
            calendar.append(
                [
                    dt.isoformat(),
                    factory,
                    line,
                    round(100 * used / limit, 1) if limit else 0,
                    round(used, 2),
                    round(limit - used, 2),
                    sum(r[5] for r in orders),
                    " / ".join(r[3] for r in orders) or "空闲",
                ]
            )
    return [
        ("净需求", "行号 版本 SKU 渠道 需求日 原量 增减 调整后 库存抵扣 净需求 变更说明", demand),
        ("分厂计划", "SKU kg/箱 净需求 已排 未排 关键包材 候选工厂 产品", summary),
        ("日排产", "生产日 工厂 线组 SKU 半成品 箱数 吨 工时 包材 截至本批缺料EA 产品", jobs),
        ("产能负荷", "日期 工厂 线组 负荷% 已用工时 剩余工时 箱数 SKU", calendar),
        ("包材齐套", "物料 需求EA 期内确认 缺口EA 排产耗用 可用日与状态", materials),
        ("库存追溯", "需求行 SKU 供给行 仓库 批次 到期日 抵扣箱数", batches),
        (
            "冻结核对",
            "工厂 产线 生产日 计划行 SKU 锁定量 处理",
            [
                [r[2], r[3], r[4][:10], r[11], r[12], int(r[13]), "范围外保留，不抵扣"]
                for r in data["A04"]
                if r[1] == "锁定计划"
            ],
        ),
    ]


def dispatch(
    data, revised=False, mode="full", *, shelf=7, free_pct=15, min_load=None, before_routes=False, inputs=None
):
    mapping = data.get("mapping", data["routing"]["zones"])
    targets = {(r[2], r[4]): r for r in data["B01"] if r[1] == "V0"}
    if revised:
        targets.update({(r[2], r[4]): r for r in data["B01"] if r[1] == "V1"})
    policy = data.get("policy", {})
    rotation = policy.get("rotation")
    lots = sorted(
        data["B02"],
        key=lambda r: r[6] if rotation == "先生产" else -float(r[10]) if rotation == "大批次优先" else r[7],
    )
    balance = {r[1]: available(data, r[3], r[10], policy.get("hold", 0)) for r in lots}
    allocations, trips, coverage, documents = [], [], [], []
    cutoff = datetime(2026, 12, 7, 8)
    weights, _ = packing(data)
    weights.update(data.get("weights", {}))
    dims = {r[2]: (float(r[7]), float(r[8])) for r in data["C02"] if r[7] and r[8]}
    dims.update(data.get("dims", {}))
    gaps, dates, covered = {}, {}, defaultdict(int)

    def allocate(key, node, trip, depart, arrive, capacity):
        zone, sku = key
        if trip != "本仓":
            depart -= timedelta(hours=policy.get("lead", 0))
        total = 0
        for b in lots:
            if b[3] != node or b[4] != sku or b[12] != "已放行" or not b[14]:
                continue
            if datetime.fromisoformat(b[14]) > depart or (day(b[7]) - arrive.date()).days < shelf:
                continue
            qty = min(balance[b[1]], gaps[key], capacity - total)
            if qty > 0:
                balance[b[1]] -= qty
                gaps[key] -= qty
                total += qty
                allocations.append([trip, zone, sku, node, b[1], b[5], b[7][:10], qty, balance[b[1]]])
        return total

    def rank(k):
        r = targets[k]
        priority, due = int(r[11]), r[5] or "2026-12-31"
        if policy.get("zone_order") == "目标日":
            return due, priority
        if policy.get("zone_order") == "大目标优先":
            return -float(r[9]), priority
        return priority, due

    ordered = sorted(targets, key=rank)
    if inputs is not None:
        coverage, allocations, documents = inputs
        for row in coverage:
            key = tuple(row[:2])
            dates[key], gaps[key] = day(row[3]), row[7]
        for row in allocations:
            balance[row[4]] -= row[7]
    else:
        for r in data["B03"]:
            key = r[6], r[7]
            reason = "历史参考"
            qty = 0
            if r[0] == "B-DEMO" and key in targets:
                due = day(targets[key][5] or "2026-12-31") - timedelta(days=policy.get("buffer", 0))
                if r[16] != "否" or r[17] != "冲减战区目标":
                    reason = "库存已含或不冲减"
                elif r[1] == "直发" and (targets[key][12] != "是" or policy.get("direct") == "不抵扣"):
                    reason = "目标不含直发"
                elif r[12] == "已完成" and day(r[15] or r[14]) <= due:
                    qty = int(float(r[10]))
                    reason = "已收"
                elif r[12] == "待收货" and day(r[14]) <= due:
                    qty = max(0, floor((float(r[9]) - float(r[10])) * policy.get("transit", 100) / 100))
                    reason = "在途"
                else:
                    reason = "状态或日期不符"
                covered[key] += qty
            documents.append([r[0], r[1], r[2], r[3], r[6], r[7], r[12], r[9], r[10], qty, reason])

        for key in ordered:
            r = targets[key]
            dates[key] = day(r[5] or "2026-12-31")
            target = round(float(r[9]), 6)
            gaps[key] = max(0, target - covered[key])
            local = allocate(
                key,
                mapping.get(key[0]),
                "本仓",
                cutoff,
                datetime.combine(dates[key], datetime.min.time()),
                round(gaps[key] * policy.get("local_limit", 100) / 100, 4),
            )
            coverage.append(
                [*key, r[1], str(dates[key]), target, min(covered[key], target), local, gaps[key]]
            )

    if before_routes:
        return coverage, allocations, documents
    routes = list(data["B04"])
    if mode == "backup":
        # Independent replacement truck at 芝然仓, using its released inventory.
        extra = list(routes[1])
        extra[4:8] = [data["routing"]["backup"], routes[0][5], "", "增援车"]
        extra[10:14] = [
            "2026-12-14 08:00:00",
            "2026-12-16 08:00:00",
            "2026-12-16 00:00:00",
            "2026-12-17 16:00:00",
        ]
        extra[19:21] = ["0", "0"]
        extra[22] = "98%"
        routes.append(extra)
    indexed = list(enumerate(routes, 1))
    if policy.get("trip_order") == "早到优先":
        indexed.sort(key=lambda x: x[1][11])
    if policy.get("trip_order") == "大车优先":
        indexed.sort(key=lambda x: -float(x[1][16]))
    for i, r in indexed:
        trip = f"{i:02}·{r[7]}"
        depart, arrive, early, late = map(datetime.fromisoformat, r[10:14])
        origin, dest = r[4][:7], r[5][:7]
        kg, cube = float(r[16]), float(r[17])
        free = mode in ("open", "delay", "backup") and i == 1
        w, v = (
            (kg * free_pct / 100, cube * free_pct / 100) if free else (kg - float(r[19]), cube - float(r[20]))
        )
        errors = []
        if (policy.get("route_type") == "仅直送" and r[1] == "P-C") or (
            policy.get("route_type") == "仅中转" and r[1] != "P-C"
        ):
            errors.append("路径类型不符")
        if r[9] != "可用" or depart < cutoff:
            errors.append("不可用或已发车")
        if not early <= arrive <= late or arrive < depart:
            errors.append("时窗不符")
        if r[1] == "P-C" and (r[6] or r[7] == "TR-C1"):
            errors.append("缺可核实二程")
        if w <= 0 or v <= 0:
            errors.append("满载")
        if i == 1 and free:
            origin = data["routing"]["primary"]
            if mode in ("delay", "backup"):
                errors.append("模拟放行晚于发车")
        shipped = 0
        first = len(allocations)
        initial_w, initial_v = w, v
        if not errors:
            for key in ordered:
                zone, sku = key
                if (
                    mapping.get(zone) != dest
                    or arrive.date() + timedelta(days=policy.get("delivery", 0)) > dates[key]
                    or not zone.startswith("低温")
                ):
                    continue
                gross, volume = dims.get(sku, (weights[sku] * 1.2, 0.01612))
                qty = allocate(key, origin, trip, depart, arrive, min(floor(w / gross), floor(v / volume)))
                shipped += qty
                w -= qty * gross
                v -= qty * volume
                if qty and policy.get("multi") == "单一SKU":
                    break
            ratios = (1 - w / kg, 1 - v / cube)
            rate = {"仅重量": ratios[0], "仅体积": ratios[1], "双项达标": min(ratios)}.get(
                policy.get("load_basis"), max(ratios)
            )
            if not shipped:
                errors.append("无匹配货源或需求")
            elif rate < (float(r[22].strip("%")) if min_load is None else min_load) / 100:
                errors.append("低于最低装载率，待拼车")
                for a in allocations[first:]:
                    balance[a[4]] += a[7]
                    gaps[a[1], a[2]] += a[7]
                del allocations[first:]
        trips.append(
            [
                trip,
                "、".join(errors) or "可发",
                round(shipped, 4),
                r[4] if origin != data["routing"]["primary"] else origin,
                r[6] or r[5],
                r[10][:16],
                r[11][:16],
                round(initial_w, 3),
                round(initial_v, 3),
                round(initial_w - w, 2),
                round(initial_v - v, 3),
            ]
        )
    for row in coverage:
        gap = gaps[tuple(row[:2])]
        row.extend([round(row[-1] - gap, 4), round(gap, 4), mapping.get(row[0], "未映射")])
        row[7] = round(row[7], 4)
    return [
        ("战区保供", "战区 SKU 版本 目标日 目标箱 单据覆盖 本仓 调前缺口 可调拨 剩余缺口 本仓编码", coverage),
        ("车次校验", "车次 判定 拟装箱 始发 目的 发车 到仓 可用kg 可用m³ 装载kg 装载m³", trips),
        ("批次分货", "车次 战区 SKU 货源 库存行 批次 到期日 分配箱 扣后余量", allocations),
        ("单据核对", "案例 类型 行号 原单 战区 SKU 状态 单据量 已收 可抵扣 口径", documents),
    ]
