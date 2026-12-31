"""Import a local backup into an empty milk schema. Never replace a live workspace."""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
import django

django.setup()
from django.conf import settings
from django.db import connection, transaction
from openpyxl import load_workbook

from platform_core.services import milk_flow as mf
from platform_core.services import milk_pg as pg
from platform_core.services.milkground import load


def migrate():
    if not settings.MILK_POSTGRES:
        raise RuntimeError("PostgreSQL profile required")
    synthetic = settings.MILK_PROFILE == "milkdemo_pg"
    folder = settings.BASE_DIR / ("milk_demo/00原始数据" if synthetic else ".oneplan/milkground/pre_pg")
    data = load(folder)
    if not synthetic and not (folder / "workflow.sqlite3").is_file():
        raise RuntimeError("Missing workspace")
    rev, state = (0, mf.initial()) if synthetic else mf.read_state(folder / "workflow.sqlite3")
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("CREATE SCHEMA milk")
        cur.execute(
            "CREATE TABLE milk.original_files (filename text primary key, content bytea not null)"
        )
        for path in [*folder.glob("MILK*.xlsx"), folder / "routing.json"]:
            cur.execute("INSERT INTO milk.original_files VALUES (%s,%s)", [path.name, path.read_bytes()])
        for filename, keys in [("计划", "A01 A02 A03 A04 A05"), ("订单调度", "B01 B02 B03 B04 C02")]:
            book = load_workbook(
                folder / f"MILKGROUND_POC_DataTemplate-{filename}.xlsx", read_only=True, data_only=True
            )
            for key in keys.split():
                sheet = next(s for s in book if s.title.startswith(key + "_"))
                names = list(next(sheet.iter_rows(min_row=2, max_row=2, values_only=True)))
                if key == "A03" and names[-1] is None:
                    names.insert(4, "产品描述")
                    names.pop()
                cols = ",".join(connection.ops.quote_name(str(n)) + " text NOT NULL" for n in names)
                table = pg.TABLES[key]
                cur.execute(f"CREATE TABLE milk.{table}(row_no integer PRIMARY KEY,{cols})")
                cur.executemany(
                    f"INSERT INTO milk.{table} VALUES (" + ",".join(["%s"] * (len(names) + 1)) + ")",
                    [(i, *row) for i, row in enumerate(data[key], 1)],
                )
                print(key, len(data[key]))
            book.close()
        cur.execute(
            "CREATE TABLE milk.zone_map(row_no integer unique not null, zone text primary key,node text not null)"
        )
        cur.executemany(
            "INSERT INTO milk.zone_map VALUES(%s,%s,%s)",
            [(i, k, v) for i, (k, v) in enumerate(data["routing"]["zones"].items(), 1)],
        )
        cur.execute(
            "CREATE TABLE milk.routing(id integer primary key check(id=1),main_node text not null,backup_node text not null)"
        )
        cur.execute(
            "INSERT INTO milk.routing VALUES(1,%s,%s)",
            [data["routing"]["primary"], data["routing"]["backup"]],
        )
        cur.execute(
            "CREATE TABLE milk.workspace(id integer primary key check(id=1),rev bigint not null,body jsonb not null)"
        )
        cur.execute(
            "INSERT INTO milk.workspace VALUES (1,%s,%s::jsonb)",
            [rev, json.dumps(state, ensure_ascii=False)],
        )
        cur.execute(
            "CREATE TABLE milk.rule_dictionary(domain text, parameter text, label text, group_name text, description text, primary key(domain,parameter))"
        )
        cur.executemany(
            "INSERT INTO milk.rule_dictionary VALUES(%s,%s,%s,%s,%s)",
            [
                (c, k, mf.RULES[c][k][0], group[1], mf.RULES[c][k][3])
                for c in mf.GROUPS
                for group in mf.GROUPS[c]
                for k in group[3]
            ],
        )
        cur.execute(
            """CREATE VIEW milk.v_rules AS SELECT d.*,w.body->d.domain->'rules'->>d.parameter AS current_value FROM milk.rule_dictionary d CROSS JOIN milk.workspace w"""
        )
        cur.execute(
            """CREATE VIEW milk.v_releases AS SELECT a->>'code' code,a->>'chain' domain,a->>'time' released_at,a->>'role' approver,a->>'note' note,a->'flow' flow FROM milk.workspace w, jsonb_array_elements(w.body->'archive') a"""
        )
        cur.execute(
            """CREATE VIEW milk.v_events AS SELECT n,ev->>0 event_time,ev->>1 actor,ev->>2 domain,ev->>3 detail FROM milk.workspace w,jsonb_array_elements(w.body->'events') WITH ORDINALITY AS t(ev,n)"""
        )
        cur.execute(
            """CREATE VIEW milk.v_plans AS SELECT c domain,body->c->>'step' step, r->>'name' scenario,(r->'metrics'->>0)::numeric initial_gap,(r->'metrics'->>1)::numeric allocated,(r->'metrics'->>2)::numeric remaining,r->'params' parameters,r->'tables' details FROM milk.workspace w CROSS JOIN (VALUES ('A'),('B')) d(c) LEFT JOIN LATERAL jsonb_array_elements(body->c->'runs') r ON true"""
        )
        for name in ["settings", "master"]:
            cur.execute(
                f"CREATE VIEW milk.v_{name} AS SELECT key,value FROM milk.workspace,jsonb_each(body->'{name}')"
            )
        if pg.load_sources() != data or pg.read_state() != (rev, state):
            raise ValueError("round trip failed")
        print("verified", rev, len(state["archive"]))


if __name__ == "__main__":
    migrate()
