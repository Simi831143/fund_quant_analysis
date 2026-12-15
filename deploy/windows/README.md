# Windows 本机常驻服务部署（NSSM）

将 `nssm.exe` 放在本目录（`deploy/windows/nssm.exe`，已被 `.gitignore` 忽略）后，直接双击对应 `.bat` 即可（自动弹出 UAC 管理员提权，无需手输命令）：

- **`install_services.bat`**：安装 / 更新并启动 `FinBaseCollector`（定时采集）与 `FinBaseDashboard`（看板 `http://127.0.0.1:8501`），自动配置开机自启、UTF-8 环境变量、崩溃重启及 10 MB 日志轮转。
- **`uninstall_services.bat`**：优雅停止并彻底卸载两个 Windows 服务。

运行日志位于项目根目录 `logs/scheduler.log`、`logs/nssm_collector.log`、`logs/nssm_dashboard.log`。
