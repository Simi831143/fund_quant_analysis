"""One-off: create dedicated role + database for the project.

Superuser password is read from env PG_SUPER_PASSWORD (never stored).
App credentials are appended to .env.
"""
import os
import secrets
import sys

import psycopg
from psycopg import sql

HOST = os.environ.get("PG_HOST", "localhost")
PORT = int(os.environ.get("PG_PORT", "5432"))
APP_DB = "fund_quant"
APP_USER = "fund_quant"

super_pw = os.environ["PG_SUPER_PASSWORD"]

with psycopg.connect(host=HOST, port=PORT, user="postgres", password=super_pw,
                     dbname="postgres", autocommit=True) as conn:
    print("connected:", conn.execute("select version()").fetchone()[0])
    role_exists = conn.execute("select 1 from pg_roles where rolname=%s", (APP_USER,)).fetchone()
    db_exists = conn.execute("select 1 from pg_database where datname=%s", (APP_DB,)).fetchone()
    if role_exists or db_exists:
        print(f"role exists={bool(role_exists)} db exists={bool(db_exists)}; not touching them.")
        sys.exit(2)

    app_pw = secrets.token_urlsafe(24)
    conn.execute(sql.SQL("create role {} login password {}").format(
        sql.Identifier(APP_USER), sql.Literal(app_pw)))
    conn.execute(sql.SQL("create database {} owner {} encoding 'UTF8' template template0").format(
        sql.Identifier(APP_DB), sql.Identifier(APP_USER)))
    print("created role + database", APP_DB)

with open(".env", "a", encoding="utf-8") as f:
    f.write(f"PG_HOST={HOST}\nPG_PORT={PORT}\nPG_DB={APP_DB}\nPG_USER={APP_USER}\nPG_PASSWORD={app_pw}\n")

with psycopg.connect(host=HOST, port=PORT, user=APP_USER, password=app_pw, dbname=APP_DB) as c:
    print("app login ok:", c.execute("select current_user, current_database()").fetchone())
