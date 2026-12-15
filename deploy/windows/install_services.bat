@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

:: Auto-elevate to Administrator (UAC) when double-clicked
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

set "DIR=%~dp0"
set "NSSM=%DIR%nssm.exe"
for %%I in ("%DIR%..\..") do set "ROOT=%%~fI"
set "PY=%ROOT%\.venv\Scripts\python.exe"
set "LOGDIR=%ROOT%\logs"

echo ============================================================
echo   FinBase Windows Services Installer (NSSM)
echo   Root: %ROOT%
echo ============================================================
echo.

if not exist "%NSSM%" (
    echo [ERROR] nssm.exe not found in: %DIR%
    pause
    exit /b 1
)
if not exist "%PY%" (
    echo [ERROR] Virtualenv Python not found: %PY%
    pause
    exit /b 1
)
if not exist "%LOGDIR%" mkdir "%LOGDIR%"

call :install_one "FinBaseCollector" "FinBase Fund Quant Collector (APScheduler)" "-u -X utf8 -m fund_quant.scheduler" "%LOGDIR%\nssm_collector.log"
if errorlevel 1 goto :fail

call :install_one "FinBaseDashboard" "FinBase Read-Only Research Workbench (Web)" "-u -X utf8 -m uvicorn fund_quant.web.api:app --host 127.0.0.1 --port 8501 --log-level info" "%LOGDIR%\nssm_dashboard.log"
if errorlevel 1 goto :fail

echo.
echo === Final Service Status ===
for %%S in (FinBaseCollector FinBaseDashboard) do (
    for /f "tokens=3,4" %%A in ('sc query %%S ^| findstr /I "STATE"') do echo   %%S : %%B
)
echo.
echo === Dashboard Health Check (http://127.0.0.1:8501/api/health) ===
curl.exe -fsS --max-time 5 http://127.0.0.1:8501/api/health
echo.
echo.
echo [DONE] Both services are installed and running.
pause
exit /b 0

:install_one
set "SVC=%~1"
set "DISP=%~2"
set "ARGS=%~3"
set "LOGF=%~4"

sc query "%SVC%" >nul 2>&1
if %errorlevel% neq 0 goto :do_install

echo [%SVC%] Existing service found; stopping and updating in place...
"%NSSM%" stop "%SVC%" >nul 2>&1
for /L %%i in (1,1,15) do (
    sc query "%SVC%" | findstr /I "STOPPED" >nul 2>&1 && goto :after_stop
    timeout /t 1 /nobreak >nul
)
:after_stop
sc config "%SVC%" binPath= "\"%NSSM%\"" >nul 2>&1
goto :configure_svc

:do_install
echo [%SVC%] Installing new service...
"%NSSM%" install "%SVC%" "%PY%" %ARGS%
if errorlevel 1 exit /b 1

:configure_svc

"%NSSM%" set "%SVC%" Application "%PY%" >nul
"%NSSM%" set "%SVC%" AppParameters %ARGS% >nul
"%NSSM%" set "%SVC%" AppDirectory "%ROOT%" >nul
"%NSSM%" set "%SVC%" DisplayName "%DISP%" >nul
"%NSSM%" set "%SVC%" Start SERVICE_AUTO_START >nul
"%NSSM%" set "%SVC%" AppStdout "%LOGF%" >nul
"%NSSM%" set "%SVC%" AppStderr "%LOGF%" >nul
"%NSSM%" set "%SVC%" AppStdoutCreationDisposition 4 >nul
"%NSSM%" set "%SVC%" AppStderrCreationDisposition 4 >nul
"%NSSM%" set "%SVC%" AppRotateFiles 1 >nul
"%NSSM%" set "%SVC%" AppRotateOnline 1 >nul
"%NSSM%" set "%SVC%" AppRotateBytes 10485760 >nul
"%NSSM%" set "%SVC%" AppEnvironmentExtra PYTHONUTF8=1 PYTHONUNBUFFERED=1 >nul
"%NSSM%" set "%SVC%" AppStopMethodConsole 5000 >nul
"%NSSM%" set "%SVC%" AppThrottle 5000 >nul
"%NSSM%" set "%SVC%" AppExit Default Restart >nul

echo [%SVC%] Starting...
"%NSSM%" start "%SVC%" >nul 2>&1
for /L %%i in (1,1,10) do (
    sc query "%SVC%" | findstr /I "RUNNING" >nul 2>&1 && goto :started_ok
    timeout /t 1 /nobreak >nul
)
echo [WARN] [%SVC%] Did not reach RUNNING within 10s. Check: %LOGF%
exit /b 0
:started_ok
echo [%SVC%] RUNNING (log: %LOGF%)
exit /b 0

:fail
echo.
echo [FAILED] Installation encountered an error. Check output above.
pause
exit /b 1
