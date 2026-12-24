#!/usr/bin/env bash
# OnePlan V1.0.1-POC local macOS/Linux launcher.
# Only operates in this project directory; default 127.0.0.1:8010.
# Never stops other services, never deletes/overwrites an existing database.
set -euo pipefail
cd "$(dirname "$0")"
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi
PORT="${POC_PORT:-8010}"
DIR="$(pwd)"

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "端口 $PORT 已被占用。脚本不会停止任何服务；请先确认占用进程归属，或使用 POC_PORT=8011 ./start-poc.sh 启动到其他端口。"
  lsof -nP -iTCP:"$PORT" -sTCP:LISTEN || true
  exit 1
fi

PY="$DIR/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "未找到当前工程虚拟环境，正在创建 .venv（仅当前工程）..."
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' || {
    echo "需要 Python 3.12+；请先安装并确保 python3 指向受支持版本。"; exit 1; }
  python3 -m venv .venv
fi
if ! "$PY" -c "import django, openpyxl" >/dev/null 2>&1; then
  echo "正在按 requirements.txt 安装当前工程依赖（不修改全局 Python）..."
  "$PY" -m pip install -r requirements.txt
fi

DB_PATH="${POC_DB_PATH:-$DIR/poc.sqlite3}"
case "$DB_PATH" in
  /*) ;;
  *) DB_PATH="$DIR/$DB_PATH" ;;
esac
export POC_DB_PATH="$DB_PATH"
if [ ! -f "$DB_PATH" ]; then
  echo "未找到数据库文件，初始化标准合成样例数据库：$DB_PATH"
  "$PY" manage.py migrate --noinput
  "$PY" manage.py seed_release_sample
else
  echo "检测到已有数据库，保留现有数据不清空、不重建：$DB_PATH"
  "$PY" manage.py migrate --check >/dev/null 2>&1 || echo "提示：已有数据库的迁移状态可能需要人工检查（未自动修改）。"
fi

echo "启动 OnePlan：http://127.0.0.1:${PORT}/"
echo "当前工程：$DIR  数据库：$DB_PATH"
echo "仅监听本地 127.0.0.1；按 Ctrl+C 停止。"
exec "$PY" manage.py runserver "127.0.0.1:${PORT}" --noreload
