@echo off
setlocal EnableExtensions
rem OnePlan V1.0.1-POC local Windows launcher.
rem Only operates in this project directory; default 127.0.0.1:8010.
rem Never stops other services, never deletes/overwrites an existing database.
rem NOTE: This script was authored for Windows and has not been executed on a Windows machine in this environment.
cd /d "%~dp0"
set "PROJECT_DIR=%CD%"

rem Optional local environment template: copy .env.example to .env and edit if needed.
if exist ".env" (
  for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
    if not "%%A"=="" set "%%A=%%B"
  )
)
set "PORT=8010"
if defined POC_PORT set "PORT=%POC_PORT%"

rem Port check: do not stop other projects.
netstat -ano | findstr /R /C:":%PORT% .*LISTENING" >nul 2>nul
if not errorlevel 1 (
  echo 端口 %PORT% 已被占用。脚本不会停止任何服务；请先确认占用进程归属，或设置 POC_PORT=8011 后重试。
  exit /b 1
)

set "VENV_PY=%PROJECT_DIR%\.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
  set "SYS_PY="
  where py >nul 2>nul && set "SYS_PY=py -3"
  if not defined SYS_PY where python >nul 2>nul && set "SYS_PY=python"
  if not defined SYS_PY (
    echo 未找到 Python。请安装 Python 3.12+ 并重新打开终端。
    exit /b 1
  )
  %SYS_PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" || (
    echo 需要 Python 3.12+；当前 Python 版本不受支持。
    exit /b 1
  )
  echo 正在创建当前工程虚拟环境 .venv ...
  %SYS_PY% -m venv .venv || exit /b 1
)

"%VENV_PY%" -c "import django, openpyxl" >nul 2>nul
if errorlevel 1 (
  echo 正在按 requirements.txt 安装当前工程依赖（不修改全局 Python）...
  "%VENV_PY%" -m pip install -r requirements.txt || exit /b 1
)

set "DB_PATH=%PROJECT_DIR%\poc.sqlite3"
if defined POC_DB_PATH set "DB_PATH=%POC_DB_PATH%"
if not "%DB_PATH:~1,1%"==":" set "DB_PATH=%PROJECT_DIR%\%DB_PATH%"
set "POC_DB_PATH=%DB_PATH%"
if not exist "%DB_PATH%" (
  echo 未找到数据库文件，初始化标准合成样例数据库：%DB_PATH%
  "%VENV_PY%" manage.py migrate --noinput || exit /b 1
  "%VENV_PY%" manage.py seed_release_sample || exit /b 1
) else (
  echo 检测到已有数据库，保留现有数据不清空、不重建：%DB_PATH%
)

echo 启动 OnePlan：http://127.0.0.1:%PORT%/
echo 仅监听本地 127.0.0.1；按 Ctrl+C 停止。
"%VENV_PY%" manage.py runserver 127.0.0.1:%PORT% --noreload
exit /b %ERRORLEVEL%
