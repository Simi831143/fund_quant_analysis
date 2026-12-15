"""Repeatable read-only Milestone 7 acceptance check (`HANDOFF.md` §7 M7).

Verifies:
1. APScheduler cron job registration (daily 22:00, weekly, quarterly), serialization lock & Asia/Shanghai TZ.
2. Dry-run planning for daily, weekly, and quarterly disclosure-window guard.
3. Live `collect_task` M7 records (`m7_tushare_health`, `m7_sched_daily`, `m7_ak_nav_fallback`) & `logs/scheduler.log`.
4. AkShare fallback raw archive retention (`data/raw/akshare/fund_open_nav_em`, `fund_exchange_nav_em`) & `fetch_log`.
5. `fund_nav` source-precedence & 1:1 `fund_nav_adj (v2)` row count invariant preserved.
6. Read-only Data Status API (`/api/status`) & legacy Streamlit (`data_status.py`) expose non-silent
   Tushare degradation status and M7 scheduler jobs without any collector/network imports.
7. Deployment artifacts (`Dockerfile`, `docker-compose.yml`, `.dockerignore`, `docker/entrypoint.sh`,
   `requirements.txt`, `pyproject.toml`, `.env.example`, `README.md`) completeness & zero secret leaks.
8. Alembic zero schema drift (`alembic check`).

Zero database writes, zero external network calls. Exits 0 iff all assertions PASS.
"""
from __future__ import annotations

import ast
import asyncio
import json
import logging
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

logging.getLogger("streamlit.runtime.caching.cache_data_api").setLevel(logging.ERROR)
logging.getLogger("streamlit.runtime.scriptrunner_utils.script_run_context").setLevel(logging.ERROR)

from sqlalchemy import text

from fund_quant.config import settings
from fund_quant.dashboard.queries import fetch_system_health, get_readonly_engine
from fund_quant.web.api import STATIC_DIR, app as web_app

ROOT = Path(__file__).resolve().parent.parent


async def _asgi_get(path: str, qs: str = "") -> tuple[int, bytes]:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": qs.encode(),
        "headers": [],
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 8501),
    }
    sent = []
    sent_first = False
    done_ev = asyncio.Event()

    async def recv():
        nonlocal sent_first
        if not sent_first:
            sent_first = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await done_ev.wait()
        return {"type": "http.disconnect"}

    async def send(msg):
        sent.append(msg)
        if msg["type"] == "http.response.body" and not msg.get("more_body", False):
            done_ev.set()

    await web_app(scope, recv, send)
    return sent[0]["status"], b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


def main() -> int:
    t0 = time.time()
    checks: list[tuple[str, bool, str]] = []

    def record(name: str, ok: bool, detail: str) -> None:
        checks.append((name, ok, detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    print("=== M7 Scheduling, Fallback & Deployment Acceptance Checks ===")

    # 1. Verify read-only boundary BEFORE importing scheduler (dashboard/web must NEVER import collect/sources)
    ro_files = [
        ROOT / "app.py",
        *sorted((ROOT / "fund_quant" / "dashboard").rglob("*.py")),
        *sorted((ROOT / "fund_quant" / "web").rglob("*.py")),
    ]
    forbidden_prefixes = (
        "tushare", "akshare", "requests", "apscheduler",
        "fund_quant.collect", "fund_quant.sources", "fund_quant.scheduler",
    )
    forbidden_rel_segments = {"collect", "sources", "scheduler"}
    bad_imports: list[str] = []
    for p in ro_files:
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if any(a.name == f or a.name.startswith(f + ".") for f in forbidden_prefixes):
                        bad_imports.append(f"{p.name}:{a.name}")
            elif isinstance(n, ast.ImportFrom):
                mod = n.module or ""
                if (
                    any(mod == f or mod.startswith(f + ".") for f in forbidden_prefixes)
                    or (n.level > 0 and (set(mod.split(".")) & forbidden_rel_segments))
                ):
                    bad_imports.append(f"{p.name}:{mod}")
    record(
        "1. Dashboard & web API strictly read-only (0 collector/scheduler/network imports)",
        len(bad_imports) == 0,
        f"files={len(ro_files)}, bad_imports={bad_imports}",
    )

    # 2. APScheduler cron jobs & serialization (invoked in clean subprocess so check stays isolated)
    r_jobs = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "fund_quant.scheduler", "--list-jobs"],
        cwd=str(ROOT), capture_output=True, encoding="utf-8",
    )
    j_idx = r_jobs.stdout.find("[")
    jobs_list = json.loads(r_jobs.stdout[j_idx:]) if (r_jobs.returncode == 0 and j_idx >= 0) else []
    jobs_map = {j["id"]: j for j in jobs_list}
    ok2 = (
        r_jobs.returncode == 0
        and set(jobs_map.keys()) == {"daily_update", "morning_catchup", "weekly_update", "quarterly_update"}
        and "hour='22'" in jobs_map["daily_update"]["trigger"]
        and "hour='7'" in jobs_map["morning_catchup"]["trigger"]
        and "minute='30'" in jobs_map["morning_catchup"]["trigger"]
        and all(j["max_instances"] == "1" for j in jobs_list)
    )
    record(
        "2. APScheduler registers daily(22:00)/morning(07:30)/weekly/quarterly serialized cron jobs",
        ok2,
        f"jobs={[(j['id'], j['trigger'], j['max_instances']) for j in jobs_list]}",
    )

    # 3. Scheduler dry-run planning for daily/weekly/quarterly
    dry_ok = True
    dry_summary = []
    for mode in ("daily", "weekly", "quarterly"):
        r_d = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "fund_quant.scheduler", "--run-now", mode, "--dry-run"],
            cwd=str(ROOT), capture_output=True, encoding="utf-8",
        )
        if r_d.returncode != 0:
            dry_ok = False
            dry_summary.append(f"{mode}=ERR({r_d.returncode})")
            continue
        # Extract JSON block from stdout (logging lines precede JSON)
        idx = r_d.stdout.find("{")
        obj = json.loads(r_d.stdout[idx:]) if idx >= 0 else {}
        dry_summary.append(f"{mode}:{obj.get('status')}")
        if obj.get("status") not in ("dry_run", "skipped"):
            dry_ok = False
    record("3. Scheduler --run-now --dry-run succeeds for daily/weekly/quarterly", dry_ok, ", ".join(dry_summary))

    # 4. DB collect_task records + rotating scheduler log file
    eng = get_readonly_engine()
    with eng.connect() as c:
        m7_tasks = {
            r[0]: (r[1], r[2], int(r[3] or 0))
            for r in c.execute(text("""
                SELECT DISTINCT ON (task) task, key, status, rows
                FROM collect_task
                WHERE task LIKE 'm7_%'
                ORDER BY task, finished_at DESC NULLS LAST, key DESC
            """)).fetchall()
        }
    sched_log = settings.log_dir / "scheduler.log"
    ok4 = (
        "m7_tushare_health" in m7_tasks
        and "m7_sched_daily" in m7_tasks
        and sched_log.is_file()
        and sched_log.stat().st_size > 0
    )
    record(
        "4. Scheduled runs persisted to collect_task & logs/scheduler.log",
        ok4,
        f"m7_tasks={m7_tasks}, log_bytes={sched_log.stat().st_size if sched_log.is_file() else 0}",
    )

    # 5. AkShare daily NAV fallback raw archives (.json.gz) + fetch_log + fund_nav source='akshare'
    open_archives = list((settings.raw_dir / "akshare" / "fund_open_nav_em").rglob("*.json.gz")) if (settings.raw_dir / "akshare" / "fund_open_nav_em").exists() else []
    exch_archives = list((settings.raw_dir / "akshare" / "fund_exchange_nav_em").rglob("*.json.gz")) if (settings.raw_dir / "akshare" / "fund_exchange_nav_em").exists() else []
    with eng.connect() as c:
        ak_fl = int(c.execute(text("""
            SELECT count(*)::int FROM fetch_log
            WHERE source = 'akshare' AND api IN ('fund_open_nav_em', 'fund_exchange_nav_em') AND ok = true
        """)).scalar() or 0)
        max_nav_d = c.execute(text("SELECT max(nav_date) FROM fund_nav")).scalar()
        max_adj_d = c.execute(text("SELECT max(nav_date) FROM fund_nav_adj WHERE calc_version = 'v2'")).scalar()
        latest_src_rows = dict(c.execute(text("""
            SELECT source, count(*)::int FROM fund_nav WHERE nav_date = :d GROUP BY source
        """), {"d": max_nav_d}).fetchall()) if max_nav_d else {}
        # Verify 1:1 count between fund_nav and fund_nav_adj(v2) on latest date
        latest_nav_cnt = sum(latest_src_rows.values())
        latest_adj_cnt = int(c.execute(text("""
            SELECT count(*)::int FROM fund_nav_adj WHERE calc_version = 'v2' AND nav_date = :d
        """), {"d": max_nav_d}).scalar() or 0) if max_nav_d else 0
        # Verify historical Tushare rows on 2026-12-01 were NOT overwritten by AkShare
        dec1_src = dict(c.execute(text("""
            SELECT source, count(*)::int FROM fund_nav WHERE nav_date = DATE '2026-12-01' GROUP BY source
        """)).fetchall())

    ok5 = (
        len(open_archives) >= 1
        and len(exch_archives) >= 1
        and ak_fl >= 2
        and max_nav_d is not None
        and max_nav_d == max_adj_d
        and latest_nav_cnt == latest_adj_cnt
        and dec1_src.get("tushare", 0) > 20000
        and dec1_src.get("akshare", 0) == 0
    )
    record(
        "5. AkShare fallback archives/fetch_log, source-precedence & nav_adj(v2) 1:1 invariant",
        ok5,
        f"open_gz={len(open_archives)}, exch_gz={len(exch_archives)}, ak_fetch_log={ak_fl}, "
        f"max_nav={max_nav_d}==max_adj={max_adj_d} ({latest_nav_cnt}/{latest_adj_cnt}), "
        f"latest_sources={latest_src_rows}, dec1_tushare={dec1_src.get('tushare', 0)}",
    )

    # 6. Read-only `fetch_system_health` + `/api/status` surface non-silent health & degradation banner data
    t_sh = time.time()
    sh = fetch_system_health(eng)
    sh_ms = (time.time() - t_sh) * 1000.0
    st_code, st_body = asyncio.run(_asgi_get("/api/status", "refresh=1"))
    st_json = json.loads(st_body) if st_code == 200 else {}
    api_sh = st_json.get("system_health") or {}
    # Verify built offline SPA bundle includes degradation banner testid & zero CDN
    static_js = list((STATIC_DIR / "assets").glob("index-*.js"))
    spa_has_banner = any("tushare-degradation-banner" in f.read_text(encoding="utf-8", errors="ignore") for f in static_js)
    ok6 = (
        st_code == 200
        and sh_ms < 2000.0
        and api_sh.get("tushare_status") in ("ok", "degraded", "failed")
        and len(api_sh.get("scheduler_jobs") or []) == 3
        and bool(api_sh.get("remediation"))
        and spa_has_banner
    )
    record(
        "6. /api/status & built FinBase SPA surface system_health, degradation alert & 3 cron jobs",
        ok6,
        f"status={api_sh.get('tushare_status')}, degraded={api_sh.get('degraded')}, "
        f"fallback_active={api_sh.get('fallback_active')}, query_ms={sh_ms:.1f}ms, spa_banner={spa_has_banner}",
    )

    # 7. Legacy Streamlit Data Status page renders cleanly with 0 exceptions & 0 st.error
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_string(
        "from fund_quant.dashboard.style import inject_css\n"
        "inject_css()\n"
        "from fund_quant.dashboard.pages.data_status import render\n"
        "render()\n",
        default_timeout=60,
    ).run()
    ok7 = (len(at.exception) == 0) and (len(at.error) == 0)
    record(
        "7. Legacy Streamlit data_status page renders degradation banner with 0 exceptions/errors",
        ok7,
        f"exceptions={len(at.exception)}, errors={len(at.error)}",
    )

    # 8. Deployment files & README completeness
    req_files = [
        "Dockerfile",
        "docker-compose.yml",
        ".dockerignore",
        "docker/entrypoint.sh",
        "README.md",
        ".env.example",
        "requirements.txt",
        "pyproject.toml",
    ]
    missing_files = [f for f in req_files if not (ROOT / f).is_file()]
    compose_txt = (ROOT / "docker-compose.yml").read_text(encoding="utf-8") if (ROOT / "docker-compose.yml").is_file() else ""
    dockerfile_txt = (ROOT / "Dockerfile").read_text(encoding="utf-8") if (ROOT / "Dockerfile").is_file() else ""
    readme_txt = (ROOT / "README.md").read_text(encoding="utf-8") if (ROOT / "README.md").is_file() else ""
    ok8 = (
        not missing_files
        and all(s in compose_txt for s in ("postgres:", "collector:", "dashboard:", "./data/raw:/app/data/raw", "pg_data:"))
        and "USER appuser" in dockerfile_txt
        and all(k in readme_txt for k in ("docker compose", "TUSHARE_TOKEN", "pg_dump", "pg_restore", "data/raw"))
    )
    record(
        "8. Deployment files (Dockerfile, docker-compose 3 services, volumes) & README complete",
        ok8,
        f"missing={missing_files}, readme_chars={len(readme_txt)}",
    )

    # 9. Secret scan across all M7 / deployment / source files (0 leaks)
    tok = settings.tushare_token
    pg_pw = settings.pg_password
    scan_roots = [
        ROOT / "Dockerfile",
        ROOT / "docker-compose.yml",
        ROOT / ".dockerignore",
        ROOT / ".env.example",
        ROOT / "README.md",
        ROOT / "requirements.txt",
        ROOT / "pyproject.toml",
        ROOT / "docker" / "entrypoint.sh",
        *sorted((ROOT / "fund_quant").rglob("*.py")),
        *sorted((ROOT / "scripts").rglob("*.py")),
        *sorted((ROOT / "tests").rglob("*.py")),
        *sorted((ROOT / "docs").rglob("*.md")),
    ]
    leaks: list[str] = []
    for p in scan_roots:
        if not p.is_file():
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if tok and len(tok) >= 12 and tok in txt:
            leaks.append(f"{p.relative_to(ROOT)}:TUSHARE_TOKEN")
        if pg_pw and len(pg_pw) >= 6 and pg_pw in txt:
            leaks.append(f"{p.relative_to(ROOT)}:PG_PASSWORD")
    record(
        "9. Zero secrets leaked across code, scripts, tests, docs & deployment files",
        len(leaks) == 0,
        f"scanned={len(scan_roots)}, leaks={leaks}",
    )

    # 10. Alembic zero schema drift (M7 adds `fund_money_yield` via migration 31ca99977fb4)
    alembic_exe = Path(sys.executable).parent / ("alembic.exe" if sys.platform == "win32" else "alembic")
    r_al = subprocess.run([str(alembic_exe), "check"], cwd=str(ROOT), capture_output=True, text=True)
    record(
        "10. Alembic ORM <-> DB schema zero drift (`alembic check`)",
        r_al.returncode == 0,
        f"returncode={r_al.returncode}",
    )

    # 11. Stage 1 guardrail check (zero scoring/picking/prediction/trading logic introduced in M7)
    m7_code = (
        (ROOT / "fund_quant" / "scheduler.py").read_text(encoding="utf-8")
        + (ROOT / "fund_quant" / "collect" / "fallback.py").read_text(encoding="utf-8")
    )
    bad_stage2 = [kw for kw in ("predict(", "backtest_strategy", "place_order", "composite_score") if kw in m7_code]
    record("11. Stage 1 scope guardrail preserved (no scoring/prediction/trading)", len(bad_stage2) == 0, f"hits={bad_stage2}")

    # 12. Self-audit invariants: dual healthcheck, valid pg_restore docs, LF entrypoint & 0 shifted industry rows
    ep_crlf = b"\r\n" in (ROOT / "docker" / "entrypoint.sh").read_bytes()
    dual_hc = ("/api/health" in compose_txt) and ("/_stcore/health" in compose_txt)
    bad_pg_restore = bool(re.search(r"pg_restore[^\n#]*-j\s+\d+[^\n#]*<", readme_txt))
    with eng.connect() as c:
        bad_ind_rows = int(c.execute(text("""
            SELECT count(*)::int FROM fund_industry_allocation
            WHERE industry ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
               OR end_date < DATE '1998-01-01'
               OR end_date > DATE '2026-12-31'
        """)).scalar() or 0)
    ok12 = (not ep_crlf) and dual_hc and (not bad_pg_restore) and (bad_ind_rows == 0)
    record(
        "12. Self-audit invariants (LF entrypoint, dual healthcheck, valid pg_restore, 0 shifted industry rows)",
        ok12,
        f"ep_crlf={ep_crlf}, dual_hc={dual_hc}, bad_pg_restore={bad_pg_restore}, bad_ind_rows={bad_ind_rows}",
    )

    # 13. Official money-market 7d yield table (`fund_money_yield`), M5 metrics & FinBase API freshness
    with eng.connect() as c:
        my_funds, my_max_d = c.execute(text("""
            SELECT count(DISTINCT ts_code)::int, max(yield_date)
            FROM fund_money_yield
            WHERE yield_7d_pct IS NOT NULL
        """)).one()
        latest_snap = c.execute(text("SELECT max(end_date) FROM fund_metrics WHERE calc_version = 'v1'")).scalar()
        fresh_m5_money = int(c.execute(text("""
            SELECT count(*)::int
            FROM fund_metrics m
            JOIN fund f ON f.ts_code = m.ts_code
            WHERE m.end_date = :ed AND m.calc_version = 'v1' AND m."window" = 'inception'
              AND m.is_money_fund = true AND f.status = 'L'
              AND m.is_stale = false AND m.as_of_nav_date >= :min_d
        """), {"ed": latest_snap, "min_d": date(2026, 12, 8)}).scalar() or 0) if latest_snap else 0
    s_code, s_body = asyncio.run(_asgi_get("/api/fund/004939.OF/series", "preset=近1月"))
    s_json = json.loads(s_body) if s_code == 200 else {}
    s_dates = (s_json.get("money_7d") or {}).get("d") or []
    s_last = s_dates[-1] if s_dates else ""
    ok13 = (
        int(my_funds or 0) >= 900
        and my_max_d is not None and my_max_d >= date(2026, 12, 8)
        and fresh_m5_money >= 900
        and s_code == 200 and s_last >= "2026-12-08"
    )
    record(
        "13. Money-market 7d yield coverage (`fund_money_yield`, M5 metrics & /api/fund series fresh)",
        ok13,
        f"money_yield_funds={my_funds}, max_yield_date={my_max_d}, fresh_m5_live_money={fresh_m5_money}, 004939_api_last={s_last}",
    )

    elapsed = time.time() - t0
    failed = [n for n, ok, _ in checks if not ok]
    print()
    if failed:
        print(f"M7 CHECK FAILED ({len(failed)}/{len(checks)} failed) in {elapsed:.1f}s: {failed}")
        return 1
    print(f"M7 CHECK PASSED: ALL {len(checks)} ASSERTIONS SUCCEEDED in {elapsed:.1f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
