# -*- coding: utf-8 -*-
"""外源工具模块的加载：照片重命名核心、B站下载器、抖音下载脚本路径。"""
import os
import sys

TOOLS_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools")
)
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

# 照片重命名核心
try:
    import rename_core as rename_core_mod
    HAS_RENAME_CORE = True
    RENAME_CORE_ERR = ""
except Exception as _e:
    rename_core_mod = None
    HAS_RENAME_CORE = False
    RENAME_CORE_ERR = str(_e)

# B站下载器（异步）
try:
    from bilibili_downloader.downloader.downloader import (
        DownloadConfig,
        download_single_video as bili_download_single,
        download_user_videos as bili_download_user,
    )
    from bilibili_downloader.downloader.api import parse_space_url, parse_video_url
    HAS_BILI = True
    BILI_ERR = ""
except Exception as _e:
    HAS_BILI = False
    BILI_ERR = str(_e)

# 抖音下载器（selenium 独立脚本，以子进程方式运行，避免其改写 stdout）
DOUYIN_SCRIPT = os.path.join(TOOLS_DIR, "douyin_selenium.py")
