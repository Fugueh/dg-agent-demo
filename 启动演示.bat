@echo off
chcp 936 >nul
setlocal
cd /d "%~dp0"
title 配体取代 ΔG 智能体演示

set "PY="
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if defined PY goto run
python -c "import sys" >nul 2>nul && set "PY=python"
if defined PY goto run
if exist "%LocalAppData%\Programs\Python\Python313\python.exe" set PY="%LocalAppData%\Programs\Python\Python313\python.exe"
if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set PY="%LocalAppData%\Programs\Python\Python312\python.exe"
if exist "%LocalAppData%\Programs\Python\Python311\python.exe" set PY="%LocalAppData%\Programs\Python\Python311\python.exe"
if exist "%LocalAppData%\Programs\Python\Python310\python.exe" set PY="%LocalAppData%\Programs\Python\Python310\python.exe"
if defined PY goto run

echo.
echo 没有找到 Python 3.9 及以上版本。
echo 请先安装 Python（安装时勾选 Add Python to PATH）：
echo   https://www.python.org/downloads/
echo 装好后重新双击本文件即可。
echo.
start "" https://www.python.org/downloads/
pause
exit /b 1

:run
%PY% launcher.py %*
if errorlevel 1 pause
