#!/usr/bin/env bash
# 兼容旧入口，转到仓库根目录的 install.sh。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec bash "$ROOT/install.sh" "$@"
