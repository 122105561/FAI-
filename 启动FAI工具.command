#!/bin/bash
# FAI 全尺寸检验标注提取工具 双击启动（出错时保留日志）
cd "$(dirname "$0")"
LOG="$HOME/Library/Logs/FAI标注提取工具.log"
if [ ! -x ".venv/bin/python" ]; then
  echo "首次使用：请先双击 安装环境.command 完成依赖安装"
  read -r -p "按回车键退出..."
  exit 1
fi
echo "=== $(date '+%F %T') 启动 ===" >> "$LOG"
./.venv/bin/python fai_app/main.py >> "$LOG" 2>&1
rc=$?
if [ $rc -ne 0 ]; then
  echo "程序异常退出（$rc），日志：$LOG"
  read -r -p "按回车键关闭窗口..."
fi
