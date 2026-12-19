# -*- coding: utf-8 -*-
"""syaA 工具箱 · PySide6 界面。

业务逻辑全部在 :mod:`src.core`，这里只有界面。后台任务（爬虫、下载、文件整理）
仍然在 Python 线程里运行，通过 :class:`~bridge.AppBridge` 提供的日志、进度与
回调接口与界面通信，不直接触碰任何 Qt 控件。
"""
