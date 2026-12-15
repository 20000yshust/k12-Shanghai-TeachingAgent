#!/bin/sh
# 作者: Niles Yang，商用必究
# 改代码的时候用：同时启动后端（8000）和前端开发服务器（5173），改了代码自动重载。按 Ctrl-C 两个一起停。
# 平时用根目录的「启动辅导应用.command」双击启动，只起后端，界面也由它提供。
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"

(cd "$ROOT/backend" && exec uv run uvicorn "app.main:build_app" --factory --port 8000 --reload) &
BACKEND=$!
(cd "$ROOT/frontend" && exec npm run dev -- --host 127.0.0.1 --port 5173) &
FRONTEND=$!

trap 'kill $BACKEND $FRONTEND 2>/dev/null' INT TERM
echo "后端：http://127.0.0.1:8000    页面：http://localhost:5173"
wait
