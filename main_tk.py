# -*- coding: utf-8 -*-
"""旧版 Tk 界面的启动入口（默认入口 main.py 已改为 Qt 版界面）。"""
from src.url.gui_app import SyaApp

if __name__ == "__main__":
    app = SyaApp()
    app.run()
