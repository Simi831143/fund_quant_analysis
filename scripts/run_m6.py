"""Cross-platform launcher for the Milestone 6 FinBase Read-Only Dashboard.

Default: Modern React + Tailwind + ECharts SPA served by Starlette + Uvicorn (100% offline).
Legacy fallback: `--legacy-streamlit` launches the retained Streamlit + Plotly `app.py`.

Usage:
    python -X utf8 scripts/run_m6.py
    python -X utf8 scripts/run_m6.py --port 8501 --address 127.0.0.1
    python -X utf8 scripts/run_m6.py --legacy-streamlit --port 8502
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import webbrowser
from pathlib import Path
from threading import Timer

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser(description="Launch M6 read-only FinBase dashboard")
    ap.add_argument("--port", type=int, default=8501, help="HTTP port (default: 8501)")
    ap.add_argument("--address", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    ap.add_argument("--headless", action="store_true", help="Do not open OS browser automatically")
    ap.add_argument("--legacy-streamlit", action="store_true", help="Launch retained legacy Streamlit app.py")
    args = ap.parse_args()

    if args.legacy_streamlit:
        cmd = [
            sys.executable, "-m", "streamlit", "run", str(ROOT / "app.py"),
            "--server.port", str(args.port),
            "--server.address", args.address,
            "--browser.gatherUsageStats", "false",
        ]
        if args.headless:
            cmd.extend(["--server.headless", "true"])
        return subprocess.call(cmd, cwd=str(ROOT))

    url = f"http://{args.address}:{args.port}"
    print(f"FinBase Read-Only Research Terminal starting at {url}")
    if not args.headless:
        Timer(1.2, lambda: webbrowser.open(url)).start()

    cmd = [
        sys.executable, "-m", "uvicorn", "fund_quant.web.api:app",
        "--host", args.address,
        "--port", str(args.port),
        "--log-level", "info",
    ]
    return subprocess.call(cmd, cwd=str(ROOT))


if __name__ == "__main__":
    raise SystemExit(main())
