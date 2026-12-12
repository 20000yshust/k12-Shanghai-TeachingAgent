#!/bin/sh
# 双击启动课外辅导应用：起后端（界面也由它提供），等它准备好，打开浏览器。
# 用的时候别关这个终端窗口；关掉窗口，应用就停了。
ROOT="$(cd "$(dirname "$0")" && pwd)"
PORT=8000
URL="http://127.0.0.1:$PORT/"

# 从 Finder 双击时 PATH 很短，常常找不到 uv。把常见的几个位置补上。
PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export PATH

pause() {
  echo
  echo "按回车关掉这个窗口。"
  read -r _
}

fail() {
  echo
  echo "没能启动：$1"
  pause
  exit 1
}

# 已经在跑（比如开发时用 dev.sh 起过）：直接打开浏览器。
if curl -s -m 2 "${URL}api/system/health" >/dev/null 2>&1; then
  open "$URL"
  exit 0
fi

command -v uv >/dev/null 2>&1 || fail "没有找到 uv。先装它：curl -LsSf https://astral.sh/uv/install.sh | sh"

if [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  command -v npm >/dev/null 2>&1 || fail "没有找到 npm。先装 Node.js（https://nodejs.org）"
  echo "第一次启动，先构建界面，要等一两分钟……"
  (cd "$ROOT/frontend" && npm install && npm run build) || fail "界面没有构建成功。到 frontend 目录里跑一次 npm install && npm run build 看看报了什么"
fi

cd "$ROOT/backend" || fail "找不到 backend 目录"

echo "正在启动课外辅导应用……"
echo "用的时候别关这个窗口；关掉窗口应用就停了。"
echo
uv run uvicorn "app.main:build_app" --factory --host 127.0.0.1 --port "$PORT" --no-access-log &
SERVER=$!

# 等健康检查通过再打开浏览器，最多等一分钟。
waited=0
until curl -s -m 1 "${URL}api/system/health" >/dev/null 2>&1; do
  waited=$((waited + 1))
  if [ "$waited" -ge 60 ] || ! kill -0 "$SERVER" 2>/dev/null; then
    kill "$SERVER" 2>/dev/null
    fail "后端没有起来。往上翻，看看报了什么错。"
  fi
  sleep 1
done
open "$URL"

# 关窗口、按 Ctrl-C：把后端一起带走。
trap 'kill "$SERVER" 2>/dev/null; exit 0' INT TERM HUP
wait "$SERVER"
