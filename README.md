# 中国公募基金量化数据底座（第一阶段）

面向中国境内全市场公募基金（场外开放式、场内 ETF / LOF / 封闭式 / REITs、货币基金、已清盘与已转型基金）的高质量、可回测、确定性量化数据底座与只读研究工作台（**FinBase**）。

> **第一阶段范围声明**：本项目严格限定于**数据采集、原始归档、PostgreSQL 存储、确定性指标计算、只读可视化、定时调度与容器部署**；不包含任何选基打分、预测模型或交易执行逻辑。

---

## 1. 系统架构与核心能力（M1–M7）

| 里程碑 | 内容 | 核心表 / 模块 |
|---|---|---|
| **M1 基础主数据** | 交易日历、基金公司、全市场基金列表（含已清盘）、基金经理任职 | `trade_calendar`、`fund_company`、`fund`、`fund_manager`、`fetch_log` |
| **M2 净值与复权** | 全量/增量净值、分红进度、拆分折算、确定性 `v2` 复权净值、质量审计 | `fund_nav`、`fund_dividend`、`fund_split`、`fund_nav_adj`、`data_quality_issue`、`collect_task` |
| **M3 定期报告与谱系** | 份额规模、股票/债券持仓、行业/资产配置、持有人结构、阶梯费率、SCD2 历史、`main_code` / `person_key` / 谱系 | `fund_share_scale`、`fund_stock_holding`、`fund_bond_holding`、`fund_industry_allocation`、`fund_asset_allocation`、`fund_holder_structure`、`fund_fee_schedule`、`fund_history`、`fund_code_lineage`、`fund_meta_supplement` |
| **M4 参考基准与场内行情** | 32 只国内/中债/海外参考指数、Shibor / LPR / 中美国债收益率、全市场场内日线与复权因子、派生折溢价率 | `index_basic`、`index_daily`、`risk_free_rate`、`etf_daily`、`etf_premium_discount` |
| **M5 确定性指标引擎** | 10 个滚动窗口收益/年化/波动/最大回撤/夏普/索提诺/卡玛/Beta/Alpha/跟踪误差/信息比率/月度胜率、逐年收益、同类排名、PIT 费用/持仓/任期/规模（详见 [docs/metrics.md](docs/metrics.md)） | `fund_metrics`、`fund_yearly_return` |
| **M6 只读研究工作台** | **FinBase v3**（Starlette 只读 GET API + React 19 / Tailwind v4 / ECharts 100% 离线单页应用，无外部 CDN）与旧版 Streamlit 兼容入口 | `fund_quant/web/`、`fund_quant/web/static/`、`fund_quant/dashboard/repo/`、`app.py` |
| **M7 定时调度与部署** | APScheduler 4 任务串行调度（晚间日更 / 盘前补全 / 周更 / 季报披露期）+ PID 互斥锁、Tushare 故障自动降级 AkShare + 数据状态页显式告警横幅、货基官方 7 日年化与 A/H 股名称字典、Docker Compose 生产部署 | `fund_money_yield`、`stock_basic`、`fund_quant/scheduler.py`、`fund_quant/collect/fallback.py`、`fund_quant/collect/money_yield.py`、`Dockerfile`、`docker-compose.yml` |

### 设计红线
- **原始响应永久留存**：所有 Tushare / AkShare 请求均经 `tushare_client.query` / `akshare_client.call` 压缩归档至 `data/raw/<source>/<api>/<YYYYMMDD>/*.json.gz` 并写入 `fetch_log`。
- **防前视偏差与幸存者偏差**：定期报告表同时存储 `end_date` 与 `ann_date`（或法定最晚披露日估算 `ann_date_est`）；完整保留已清盘基金；名称/费率/状态变更走 `fund_history` SCD2。
- **原始值与派生值分离**：原始表不篡改上游数值；复权净值、折溢价率、滚动指标独立落表并标记 `calc_version`。
- **看板严格只读**：PostgreSQL 连接强制 `default_transaction_read_only=on`，API 仅暴露 `GET` 路由，零采集/网络依赖。

---

## 2. 本地开发运行

### 2.1 环境准备
需要 Python 3.11+ 和 PostgreSQL 15+（使用非超级用户 `fund_quant`）。

```bash
# 1. 创建并激活虚拟环境
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux / macOS:      source .venv/bin/activate

# 2. 安装依赖与本包
pip install -r requirements.txt
pip install -e .

# 3. 配置环境变量（严禁提交 .env 到 git）
cp .env.example .env
# 编辑 .env，填入 PG_PASSWORD 和 TUSHARE_TOKEN

# 4. 执行数据库迁移
alembic upgrade head
```

### 2.2 启动可视化工作台

```bash
# 默认启动新版 FinBase v3（React + ECharts，100% 离线）
python -X utf8 scripts/run_m6.py --address 127.0.0.1 --port 8501

# 如需旧版 Streamlit 兼容界面
python -X utf8 scripts/run_m6.py --legacy-streamlit --address 127.0.0.1 --port 8502
```

访问 `http://127.0.0.1:8501`。

### 2.3 本地运行调度器

```bash
# 查看已注册的 cron 计划
python -X utf8 -m fund_quant.scheduler --list-jobs

# 手动试跑一次（--dry-run 仅打印目标日期，不调接口不写库）
python -X utf8 -m fund_quant.scheduler --run-now daily --dry-run

# 手动立即执行某一项调度任务
python -X utf8 -m fund_quant.scheduler --run-now daily
python -X utf8 -m fund_quant.scheduler --run-now weekly
python -X utf8 -m fund_quant.scheduler --run-now quarterly --force

# 启动常驻定时调度守护进程（日志写入 logs/scheduler.log）
python -X utf8 -m fund_quant.scheduler
```

---

## 3. Linux 服务器 Docker Compose 部署步骤

项目采用 `postgres` + `collector` + `dashboard` 三服务编排，数据库卷持久化至 `pg_data`，原始归档与日志通过宿主目录 `./data/raw` 与 `./logs` 持久化挂载。

### 3.1 准备服务器与目录

```bash
# 1. 在 Linux 服务器安装 Docker Engine 与 Docker Compose 插件（Ubuntu 示例）
#    docker --version && docker compose version

# 2. 克隆代码仓库
git clone https://github.com/Simi831143/fund_quant_analysis.git
cd fund_quant_analysis

# 3. 创建持久化挂载目录（容器内非 root 用户 UID 1000 写入）
mkdir -p data/raw logs
sudo chown -R 1000:1000 data/raw logs

# 4. 配置生产环境变量
cp .env.example .env
chmod 600 .env
nano .env
```

`.env` 中至少填写以下关键项（其余均有默认值）：

```ini
TUSHARE_TOKEN=你的真实Tushare_Token
TUSHARE_HTTP_URL=https://t.xiaodefa.top/
TUSHARE_WORKERS=8
AKSHARE_MIN_INTERVAL=0.7

PG_DB=fund_quant
PG_USER=fund_quant
PG_PASSWORD=强随机数据库密码

TZ=Asia/Shanghai
DASHBOARD_PORT=8501
DASHBOARD_MODE=finbase
```

> **提示**：在 Docker Compose 内，`collector` 和 `dashboard` 会自动通过 `PG_HOST=postgres` 连接内部数据库容器，因此 `.env` 中的 `PG_HOST` 保持 `localhost` 不影响容器互联。请勿将 PostgreSQL `5432` 端口暴露到公网。

### 3.2 构建并启动服务

```bash
# 1. 构建镜像并后台启动 postgres、collector、dashboard
docker compose up -d --build

# 2. 查看服务健康状态
docker compose ps

# 3. 检查 collector 迁移与调度启动日志
docker compose logs -f collector

# 4. 检查看板健康端点
curl -fsS http://127.0.0.1:8501/api/health
```

启动后访问 `http://<服务器IP>:8501`（建议前置 Nginx / Caddy 配置 HTTPS 与基础鉴权）。

### 3.3 常用容器运维命令

```bash
# 手动触发一次每日增量更新（不干扰常驻守护进程，建议错开 22:00）
docker compose exec collector python -X utf8 -m fund_quant.scheduler --run-now daily

# 切换旧版 Streamlit 看板（修改 .env 中 DASHBOARD_MODE=streamlit 后）
docker compose up -d dashboard

# 查看调度日志
tail -n 100 logs/scheduler.log
```

---

## 4. 如何更换 / 续期 Tushare Token

当 Tushare 试用或正式 token 过期时，**不需要重新构建 Docker 镜像**：

### 4.1 Docker Compose 环境
1. 编辑项目根目录 `.env`，将 `TUSHARE_TOKEN=` 更新为新 token（如切换回官方接口，同时将 `TUSHARE_HTTP_URL=` 留空）。
2. 重建并重启 `collector` 容器使其加载新环境变量（`postgres` 与 `dashboard` 无需重启）：
   ```bash
   docker compose up -d --force-recreate collector
   ```
3. 可选：立即手动执行一次每日任务验证恢复，并自动解除数据状态页的降级告警横幅：
   ```bash
   docker compose exec collector python -X utf8 -m fund_quant.scheduler --run-now daily
   ```
   待执行成功写入 `collect_task(m7_tushare_health)` 后，数据状态页顶部的降级告警横幅会自动消除，且之前降级期间由 AkShare 补齐的净值行会在 Tushare 拉取同一日期时自动升级为完整的 `source='tushare'` 记录。

### 4.2 本地开发机环境
直接修改 `.env` 中的 `TUSHARE_TOKEN`，然后重跑同一采集/调度命令即可（所有任务基于 `collect_task` 自动断点续跑）。

---

## 5. 如何从本机迁移数据到 Linux 服务器

为避免在服务器上重新全量回补数千万行历史数据（`fund_nav` 3,896 万行、`fund_stock_holding` 2,309 万行等），建议直接迁移 PostgreSQL 逻辑备份与 `data/raw` 原始压缩归档目录。

### 5.1 在本机导出 PostgreSQL 压缩备份（`pg_dump`）

建议使用自定义压缩格式 `-Fc`（体积最小、支持多线程 `pg_restore -j` 加速恢复）：

```bash
# Windows PowerShell（假设 pg_dump 在 PATH 中，或使用完整路径如 "C:\Program Files\PostgreSQL\15\bin\pg_dump.exe"）
$env:PGPASSWORD = "你的本机PG_PASSWORD"
pg_dump -h localhost -p 5432 -U fund_quant -d fund_quant -Fc --no-owner --no-privileges -f fund_quant_backup.dump
Remove-Item Env:PGPASSWORD
```

```bash
# Linux / macOS 本机
PGPASSWORD="你的本机PG_PASSWORD" pg_dump -h localhost -p 5432 -U fund_quant -d fund_quant -Fc --no-owner --no-privileges -f fund_quant_backup.dump
```

> 校验导出文件完整性：`pg_restore -l fund_quant_backup.dump | head -n 30`。全库 19 GB 经 `-Fc` 压缩后通常为 3–5 GB。

### 5.2 传输备份文件与 `data/raw` 原始归档目录到服务器

```bash
# 1. 传输数据库备份文件
scp fund_quant_backup.dump user@<服务器IP>:/path/to/fund_quant_analysis/

# 2. 增量同步原始响应压缩归档目录 data/raw/（支持断点续传；Windows 可用 WSL rsync 或 tar+scp）
rsync -avh --progress ./data/raw/ user@<服务器IP>:/path/to/fund_quant_analysis/data/raw/
```

若本机为无 `rsync` 的纯 Windows 环境，可打包后传至服务器解压：

```powershell
tar -cf raw_archive.tar data/raw
scp raw_archive.tar user@<服务器IP>:/path/to/fund_quant_analysis/
# 服务器端执行：tar -xf raw_archive.tar && sudo chown -R 1000:1000 data/raw
```

### 5.3 在 Linux 服务器恢复数据库（`pg_restore`）

```bash
cd /path/to/fund_quant_analysis

# 1. 仅先启动 postgres 容器，避免 collector 在恢复期间并发写库
docker compose up -d postgres
docker compose ps postgres   # 确认 status 为 healthy

# 2. 将备份拷贝进 postgres 容器并启用 4 线程并行恢复（注意：pg_restore -j 不支持 stdin 重定向，需读文件路径）
docker compose cp fund_quant_backup.dump postgres:/tmp/fund_quant_backup.dump
docker compose exec postgres pg_restore \
  -U fund_quant -d fund_quant \
  --no-owner --no-privileges --clean --if-exists -j 4 \
  /tmp/fund_quant_backup.dump
docker compose exec postgres rm -f /tmp/fund_quant_backup.dump

# 如不想在容器内暂存临时文件，也可用单线程流式恢复（去掉 -j 4）：
# docker compose exec -T postgres pg_restore -U fund_quant -d fund_quant --no-owner --no-privileges --clean --if-exists < fund_quant_backup.dump

# 3. 刷新统计信息（让看板大表估算行数与查询计划立即准确）
docker compose exec postgres psql -U fund_quant -d fund_quant -c "ANALYZE;"

# 4. 启动 collector（自动核验 alembic upgrade head）与 dashboard
docker compose up -d collector dashboard

# 5. 验收检查（只读）
docker compose exec dashboard python -X utf8 scripts/check_m7.py
docker compose exec dashboard python -X utf8 scripts/check_m6.py
```

---

## 6. 定时调度与 Tushare 降级机制说明

### 6.1 调度任务清单（APScheduler，时区 `Asia/Shanghai`，单执行器串行防超 8 线程 + `logs/scheduler.pid` OS 互斥锁防重复拉起）

| 任务 ID | 默认计划 | `collect_task` 记录名 | 更新内容 |
|---|---|---|---|
| `daily_update` | 每日 `22:00` | `m7_sched_daily` | Tushare 增量 5 交易日 `fund_nav` + `etf_daily`（`fund_daily`/`fund_adj`）+ 核心国内/海外指数 + `shibor` + 每日分红；AkShare 独立更新中债/纳指100/中美国债收益率与全市场货基官方 7 日年化（`fund_money_yield`）；增量自愈扩展 `fund_nav_adj (v2)`、重算折溢价率与交易日锚定 M5 快照（自动保留近 5 期+月末） |
| `morning_catchup` | 周二至周六 `07:30` | `m7_sched_daily` | 锚定 `as_of = T-1` 盘前补全：补齐前一交易日 22:00–02:00 晚发净值（QDII/FOF/公募晚发份额）、隔夜欧美指数收盘、并刷新完整 M5 快照，确保 09:30 开盘前全库 100% 齐备 |
| `weekly_update` | 每周日 `03:00` | `m7_sched_weekly` | 交易日历、基金公司、基金列表（自动触发 `fund_history` SCD2 版本留存）、近 14 日分红与基金经理增量、A/H 股票名称字典（`stock_basic`）、近 90 日 `shibor_lpr`、AkShare 全市场拆分，以及 `main_code` / `person_key` / 谱系与近期分红拆分基金复权重算 |
| `quarterly_update` | 每周六 `04:00` | `m7_sched_quarterly` | 仅在法定定期报告披露窗口（1/1–2/5、3/15–5/5、7/1–9/5、10/1–11/5）运行（窗口外记 `status='skipped'`；可用 `--force` 强制运行）：增量 Tushare `fund_share` / `fund_portfolio` + 持仓排名 + AkShare 市场规模/持有人/巨潮配置汇总 + 费率冲突检测 |

### 6.2 Tushare 不可用自动降级规则（绝不静默失败）

1. **立即熔断**：遇到 `TushareAuthError`（token 过期/无效/未配置）、`TusharePermissionError` 或中转连续网络/5xx/超时不可用时，立即停止本轮剩余所有 Tushare 请求（不逐 key 重试），错误信息自动经 `redact_secret()` 脱敏。
2. **自动降级 AkShare 日频净值**：`daily_update` 自动调用 `akshare_client.call("fund_open_nav_em")` + `akshare_client.call("fund_exchange_nav_em")`（仅 2 次全市场接口调用，约 15 秒覆盖 26,000+ 存续场内外基金最近 2 个交易日净值），保留原始 `.json.gz` 与 `fetch_log`。
3. **来源优先级保护**：AkShare 降级写入 `fund_nav` 时使用 `ON CONFLICT ... WHERE fund_nav.source IS DISTINCT FROM 'tushare'`，**绝不覆盖**已有的 Tushare 完整记录；待 Tushare 恢复后，Tushare 再次拉取同一日期会自动升级替换回 `source='tushare'`。
4. **前端醒目告警**：降级状态写入 `collect_task(task='m7_tushare_health', key='current')`，并交叉核查最新 `fetch_log`。新版 FinBase 数据状态页与旧版 Streamlit 数据状态页顶部均会渲染醒目的 **Tushare 降级告警横幅**，展示故障类别、脱敏原因、起始时间、AkShare 降级补位行数/日期以及 token 更换恢复指引。

---

## 7. 常用 CLI 与验收脚本

```bash
# 运行全部离线单元测试（零连库零联网）
pytest -q

# 各里程碑可重复验收脚本（均只读或幂等校验）
python -X utf8 scripts/check_m1.py
python -X utf8 scripts/check_m2.py
python -X utf8 scripts/check_m3.py
python -X utf8 scripts/check_m4.py
python -X utf8 scripts/check_m5.py
python -X utf8 scripts/check_m6.py
python -X utf8 scripts/check_m7.py

# 手动 CLI 采集示例
python -X utf8 -m fund_quant.cli nav_fallback_ak
python -X utf8 -m fund_quant.cli m7_money_yield_daily
python -X utf8 -m fund_quant.cli sched_daily
python -X utf8 -m fund_quant.cli m5_metrics
```
