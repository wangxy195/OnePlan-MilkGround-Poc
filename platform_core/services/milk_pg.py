"""PostgreSQL storage for the local MilkGround profile only."""

import json

from django.db import connection, transaction

TABLES = {
    "A01": "a01_demand",
    "A02": "a02_inventory",
    "A03": "a03_capacity",
    "A04": "a04_calendar",
    "A05": "a05_materials",
    "B01": "b01_targets",
    "B02": "b02_batches",
    "B03": "b03_orders",
    "B04": "b04_trips",
    "C02": "c02_products_nodes",
}


def load_sources():
    data = {}
    with transaction.atomic(), connection.cursor() as cur:
        for key, table in TABLES.items():
            cur.execute(f"SELECT * FROM milk.{table} ORDER BY row_no")
            data[key] = tuple(row[1:] for row in cur.fetchall())
        cur.execute("SELECT zone,node FROM milk.zone_map ORDER BY row_no")
        zones = dict(cur.fetchall())
        cur.execute("SELECT main_node,backup_node FROM milk.routing WHERE id=1")
        primary, backup = cur.fetchone()
    data["routing"] = {"zones": zones, "primary": primary, "backup": backup}
    return data


def read_state():
    with connection.cursor() as cur:
        cur.execute("SELECT rev,body::text FROM milk.workspace WHERE id=1")
        rev, body = cur.fetchone()
    return rev, json.loads(body)


def save_state(rev, state):
    with connection.cursor() as cur:
        cur.execute(
            "UPDATE milk.workspace SET rev=rev+1,body=%s::jsonb WHERE id=1 AND rev=%s",
            [json.dumps(state, ensure_ascii=False, allow_nan=False), rev],
        )
        if cur.rowcount != 1:
            raise ValueError("其他窗口已更新，请刷新后重试")
