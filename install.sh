#!/usr/bin/env bash
# 对齐 iLoop：clone 之后执行本脚本即可安装。默认安装离线 CLI + 在线 Agent 说明书。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
command -v python3 >/dev/null 2>&1 || {
  echo "DVL 需要 Python 3.10 或更高版本。" >&2
  exit 2
}
python3 -m pip install -e "$ROOT"
export PATH="${HOME}/.local/bin:${PATH}"
exec python3 -m dvl install --source "$ROOT" --skip-pip ${1+"$@"}
