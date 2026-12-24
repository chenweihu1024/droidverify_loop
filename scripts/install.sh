#!/usr/bin/env bash
# 把 dvl 安装到当前用户环境，并提示 PATH。不改 Android 工程的 build.gradle。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
python3 -m pip install -e "$ROOT"
BIN_DIR="${HOME}/.local/bin"
echo
echo "若当前 shell 找不到 dvl，把下面这行加入 ~/.bashrc 或 ~/.zshrc："
echo "  export PATH=\"${BIN_DIR}:\$PATH\""
echo
if command -v dvl >/dev/null 2>&1; then
  echo "已找到 dvl: $(command -v dvl)"
  dvl --help >/dev/null
else
  echo "当前 PATH 还没有 dvl。可先用: python3 -m dvl --help"
  echo "pip 通常把脚本装到: ${BIN_DIR}/dvl"
fi
