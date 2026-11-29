#!/usr/bin/env bash
# 一键运行后端与前端离线测试
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
PYTHON="${PYTHON:-python3}"
NODE="${NODE:-node}"

export PYTHONDONTWRITEBYTECODE=1
PYTHONPATH=. "$PYTHON" -m unittest discover -s tests -p 'test_*.py' -v
env -u NODE_OPTIONS "$NODE" tests/test_frontend.js
