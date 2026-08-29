#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FAI 全尺寸检验标注提取工具启动脚本。"""

import os
import subprocess
import sys


ROOT = os.path.dirname(os.path.abspath(__file__))
VENV_PY = os.path.join(ROOT, ".venv", "bin", "python")


def main():
    if not os.path.exists(VENV_PY):
        print("未找到虚拟环境，请先运行：uv venv && uv pip install -r requirements.txt")
        sys.exit(1)
    subprocess.call([VENV_PY, os.path.join(ROOT, "fai_app", "main.py")] + sys.argv[1:])


if __name__ == "__main__":
    main()
