# -*- coding: utf-8 -*-
"""程序入口。"""

from __future__ import annotations

import os
import sys
import traceback

def _default_log_path() -> str:
    if sys.platform == "win32":
        base = os.getenv("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "FAI-Tools", "FAI标注提取工具.log")
    return os.path.join(os.path.expanduser("~"), "Library", "Logs", "FAI标注提取工具.log")


LOG_PATH = _default_log_path()


def _log(msg: str) -> None:
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except Exception:
        pass


def excepthook(et, ev, tb):
    _log("".join(traceback.format_exception(et, ev, tb)))
    sys.__excepthook__(et, ev, tb)

if __package__ in (None, ""):
    # 直接以脚本方式运行（双击启动器/命令行 python fai_app/main.py）
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QApplication, QMessageBox

from fai_app.core.settings import Settings
from fai_app.ui.main_window import MainWindow


def main() -> int:
    sys.excepthook = excepthook
    try:
        app = QApplication(sys.argv)
        app.setApplicationName("FAI全尺寸检验标注提取工具")
        app.setOrganizationName("FAI-Tools")
        data_dir = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
        config_path = os.path.join(data_dir, "config.json")
        settings = Settings.load(config_path)
        win = MainWindow(settings, config_path)
        win.show()
        _log(f"[{__import__('datetime').datetime.now():%H:%M:%S}] 启动成功")
        if len(sys.argv) > 1 and sys.argv[1].lower().endswith(".pdf"):
            win.load_pdf(sys.argv[1])
        return app.exec()
    except Exception:
        err = traceback.format_exc()
        _log(err)
        try:
            QMessageBox.critical(None, "FAI 工具启动失败", err)
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
