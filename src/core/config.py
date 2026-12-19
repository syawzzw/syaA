# -*- coding: utf-8 -*-
"""界面配置 gui_config.json 的读写（默认值 / 加载 / 保存）。不依赖 Tk。"""
import json
import os
import sys

# 配置文件路径
CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "gui_config.json")

# 默认配置（首次启动或配置文件丢失时使用）
DEFAULT_CONFIG = {
    "base_url": "plwt.kpqq4.com",
    "crawl_begin": "3369770",
    "crawl_end": "3380551",
    "crawl_threads": "10",
    "cookie_path": "F:/workbuddy/视频下载器_tengxun/10dd.7qxz7.net_cookies.txt",
    "db_115_path": "Z:/115open/Hp/",
    "file_path": "Z:/115open/云下载/",
    "small_file_mb": "50",
    "file_dst_path": "Z:/115open/Hp/",
    "low_grade_val": "50",
    "keyword_val": "",
    "collect_grade": "90",
    "collect_dst_path": "",
    "book_root": "https://www.sudugu.org/",
    "book_start": "45",
    "book_end": "99999",
    "bili_save_dir": "",
    "bili_cookie": "",
    "bili_quality": "1080p",
    "douyin_save_dir": "",
    "rename_path": "",
    "theme": "light",
    "window_geometry": "",
    "log_height": 224,          # 底部日志面板高度（逻辑像素，可拖拽分隔条调整）
}


def load_config():
    """加载配置文件，返回字典"""
    config_path = os.path.normpath(CONFIG_FILE)
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                saved = json.load(f)
            # 合并：已保存的值覆盖默认值，新增字段用默认值
            merged = dict(DEFAULT_CONFIG)
            merged.update(saved)
            return merged
        except Exception:
            pass
    return dict(DEFAULT_CONFIG)


def save_config(config_dict):
    """保存配置到文件。返回是否成功；失败不再静默吞掉，便于排查。"""
    config_path = os.path.normpath(CONFIG_FILE)
    try:
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config_dict, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        print("[配置保存失败] {}: {}".format(config_path, e), file=sys.stderr)
        return False
