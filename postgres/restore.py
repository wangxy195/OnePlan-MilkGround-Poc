"""Restore trusted OnePlan custom archives into fresh local PostgreSQL databases."""

import argparse
import getpass
import hashlib
import hmac
import json
import os
import secrets
import shutil
import subprocess
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--business", type=Path, help="授权的本地真实备份，省略则还原团队样例")
    parser.add_argument("--admin", default=os.environ.get("PGUSER", getpass.getuser()))
    parser.add_argument(
        "--host",
        choices=["/tmp", "localhost", "127.0.0.1"],
        default="/tmp" if os.name != "nt" else "127.0.0.1",
    )
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--ask-password", action="store_true")
    args = parser.parse_args()
    if not shutil.which("pg_restore"):
        raise SystemExit("请将 PostgreSQL 17 的 bin 目录加入 PATH。")
    if args.business:
        file = args.business.resolve()
        profile, name, port = "milkrestore", "oneplan_milkground_restore", 18049
    else:
        file = ROOT / "postgres/oneplan_milkdemo.dump"
        profile, name, port = "milkdemo_pg", "oneplan_milkdemo", 18048
    expected = Path(str(file) + ".sha256").read_text(encoding="utf-8").split()[0]
    with file.open("rb") as f:
        if not hmac.compare_digest(expected, hashlib.file_digest(f, "sha256").hexdigest()):
            raise SystemExit("备份校验未通过，未连接数据库。")
    folder = ROOT / ".oneplan" / profile
    config = folder / "pg.local.json"
    active = folder / "postgres.active"
    if config.exists() or active.exists():
        raise SystemExit(f"{profile} 已存在配置，未覆盖。")
    role = name + "_app"
    admin = {"host": args.host, "port": args.port, "user": args.admin, "dbname": "postgres", "connect_timeout": 8}
    if args.ask_password:
        admin["password"] = getpass.getpass("本机 PostgreSQL 管理员密码（不保存） ")
    password = secrets.token_urlsafe(32)
    cfg = {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": "127.0.0.1",
        "PORT": str(args.port),
        "NAME": name,
        "USER": role,
        "PASSWORD": password,
    }
    with psycopg.connect(**admin, autocommit=True) as conn:
        if (
            conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone()
            or conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
        ):
            raise SystemExit(f"{name} 或 {role} 已存在，未覆盖。")
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        with os.fdopen(
            os.open(config, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8"
        ) as fp:
            json.dump(cfg, fp, indent=2)
        conn.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(password)
            )
        )
        conn.execute(
            sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0 ENCODING 'UTF8'").format(
                sql.Identifier(name), sql.Identifier(role)
            )
        )
        conn.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name)))
    # Use a non-admin login for the restore itself. No passwords in command arguments.
    subprocess.run(
        [
            "pg_restore",
            "--no-owner",
            "--no-acl",
            "--single-transaction",
            "--no-password",
            "-h",
            "127.0.0.1",
            "-p",
            str(args.port),
            "-U",
            role,
            "-d",
            name,
            str(file),
        ],
        env={**os.environ, "PGPASSWORD": password},
        check=True,
    )
    with psycopg.connect(
        host="127.0.0.1", port=args.port, dbname=name, user=role, password=password
    ) as conn:
        counts = conn.execute("""SELECT rev,(SELECT count(*) FROM milk.v_rules),
                               (SELECT count(*) FROM milk.v_releases),
                               (SELECT count(*) FROM milk.original_files) FROM milk.workspace WHERE id=1""").fetchone()
        if not counts or counts[1] != 39 or counts[3] != 3:
            raise SystemExit("数据库已还原，但工作区或规则异常，未启用。")
        print(name, "工作区修订、规则、发布、源文件", counts)
    active.touch(exist_ok=False)
    print(f"启动参数 --profile {profile} --port {port}")


if __name__ == "__main__":
    main()
