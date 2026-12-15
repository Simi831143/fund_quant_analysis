@echo off
chcp 65001 >nul
setlocal

:: Auto-elevate to Administrator (UAC) when double-clicked
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

set "DIR=%~dp0"
set "NSSM=%DIR%nssm.exe"

echo ============================================================
echo   FinBase Windows Services Uninstaller (NSSM)
echo   - FinBaseCollector
echo   - FinBaseDashboard
echo ============================================================
echo.
echo Press any key to confirm uninstall, or close this window to cancel...
pause >nul
echo.

if not exist "%NSSM%" (
    echo [ERROR] nssm.exe not found in: %DIR%
    pause
    exit /b 1
)

call :remove_one "FinBaseCollector"
call :remove_one "FinBaseDashboard"

echo.
echo [DONE] Services stopped and removed cleanly.
pause
exit /b 0

:remove_one
set "SVC=%~1"
sc query "%SVC%" >nul 2>&1
if %errorlevel% neq 0 (
    echo [%SVC%] Not installed.
    exit /b 0
)
echo [%SVC%] Stopping...
"%NSSM%" stop "%SVC%" >nul 2>&1
for /L %%i in (1,1,15) do (
    sc query "%SVC%" | findstr /I "STOPPED" >nul 2>&1 && goto :after_rm_stop
    timeout /t 1 /nobreak >nul
)
:after_rm_stop
echo [%SVC%] Removing...
"%NSSM%" remove "%SVC%" confirm
exit /b 0
