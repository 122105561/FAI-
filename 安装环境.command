#!/bin/bash
# FAI 工具 首次安装（需要联网）
cd "$(dirname "$0")"
command -v uv >/dev/null 2>&1 || { echo "未找到 uv，请先安装：curl -LsSf https://astral.sh/uv/install.sh | sh"; read -r -p "按回车键退出..."; exit 1; }
if [ ! -d ".venv" ]; then
  uv venv .venv --python 3.9 || true
fi
export UV_CACHE_DIR="${TMPDIR}uv-cache"
uv pip install --python .venv/bin/python -r requirements.txt
echo "安装完成，现在可以双击 启动FAI工具.command 打开程序"
read -r -p "按回车键退出..."
