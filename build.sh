#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
cp src/index.js dist/index.js
python3 -c "import ast,pathlib; ast.parse(pathlib.Path('main.py').read_text(encoding='utf-8')); print('OK: main.py 语法通过')"
echo "OK: src/index.js -> dist/index.js"
