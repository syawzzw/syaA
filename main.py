# -*- coding: utf-8 -*-
"""syaA 工具箱的启动入口（默认启动 Qt 版界面，需要 PySide6）。

``py -3.12 main.py``    Qt 版界面（src/ui_qt）
``py -3.12 main_tk.py`` 旧版 Tk 界面（src/url/gui_app.py），保留备用

两个界面共用同一份配置（gui_config.json）和数据库（syaA.db）。
"""
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from src.ui_qt.main import MainWindow
from src.ui_qt.theme import build_qss, resolve_font


def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    resolve_font()
    win = MainWindow()
    app.setStyleSheet(build_qss())
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
