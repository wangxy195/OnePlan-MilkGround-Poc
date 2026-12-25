#!/usr/bin/env bash
# Shared profiles support --status --preview --sync --export --db-version --db-verify --db-clone --db-restore --db-build.
set -euo pipefail
cd -- "$(dirname -- "$0")"
if [[ -n "${POC_PYTHON:-}" ]]; then
  py="$POC_PYTHON"
elif [[ -x .venv/bin/python ]]; then
  py=.venv/bin/python
else
  py=""
  for name in python3.12 python3.13 python3.14 python3; do
    if command -v "$name" >/dev/null; then py="$name"; break; fi
  done
fi
if [[ -z "$py" ]]; then echo 'Install Python 3.12 first.' >&2; exit 1; fi
exec "$py" -I -X utf8 team_start.py "$@"
