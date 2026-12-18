"""
syaA GUI 统一界面
基于 getUrl.py 所有功能重写的 Tkinter GUI 应用
所有耗时操作均在子线程中运行，不会阻塞 UI
"""

import requests
import requests.adapters as adapters
import re
import time
import sqlite3
import os
import sys
import asyncio
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
import threading
import shutil
import queue
import json
import random
import math
import io
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlparse, urlunparse


# ============================================================
#  高 DPI 适配
#  默认的 DPI Unaware 进程会被 Windows 按 96DPI 渲染后整体拉伸到系统缩放比例
#  （本机 4K + 200% → 放大 2 倍），字体边缘与 1px 描边全部被插值糊掉。
#  下面三件事必须在创建任何 Tk 窗口之前完成：
#    1) 声明 System DPI Aware，让 Tk 直接按物理像素渲染
#    2) 算出 UI_SCALE（屏幕DPI / 96）
#    3) 用 _px() 把"按 96DPI 设计"的逻辑像素换算成物理像素
# ============================================================
def _enable_dpi_awareness():
    """把进程设为 System DPI Aware。

    选 System(1) 而非 Per-Monitor(2)：本机接了虚拟显示器（OrayIddDriver /
    LuminonCore IDDCX），Per-Monitor 模式在跨屏拖动时会触发 Tk 8.6
    处理不了的重排（scaling 不会跟着变，控件会忽大忽小）。
    """
    if os.name != "nt":
        return False
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return True
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
            return True
        except Exception:
            return False


def _detect_ui_scale():
    """返回 屏幕DPI / 96，即「逻辑像素 → 物理像素」的换算系数（1.0 / 1.25 / 1.5 / 2.0）"""
    if os.name != "nt":
        return 1.0
    try:
        import ctypes
        hdc = ctypes.windll.user32.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)  # LOGPIXELSX
        ctypes.windll.user32.ReleaseDC(0, hdc)
        return max(1.0, float(dpi) / 96.0)
    except Exception:
        return 1.0


_enable_dpi_awareness()
UI_SCALE = _detect_ui_scale()


def _px(v):
    """把按 96DPI 设计的逻辑像素换算成当前缩放下的物理像素。

    支持标量与元组（padx=(10, 0) 这类写法），其余类型原样返回。
    """
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return int(round(v * UI_SCALE))
    if isinstance(v, (tuple, list)):
        return tuple(_px(x) for x in v)
    return v


def _install_layout_scaler():
    """统一缩放 pack / grid / place 的 padx / pady / ipadx / ipady。

    全文件有 160+ 处 padx/pady 字面量，逐个改既容易漏、后续新增代码也会忘记。
    在布局入口统一换算，业务代码里的数值保持"按 96DPI 设计"的原样，
    改缩放比例时只需要动 UI_SCALE。
    """
    keys = ("padx", "pady", "ipadx", "ipady")

    def _wrap(orig):
        def _layout(self, cnf=None, **kw):
            if isinstance(cnf, dict):
                cnf = {k: (_px(v) if k in keys else v) for k, v in cnf.items()}
            for k in keys:
                if k in kw:
                    kw[k] = _px(kw[k])
            if cnf is None:
                return orig(self, **kw)
            return orig(self, cnf, **kw)
        return _layout

    for _name in ("pack", "grid", "place"):
        _orig = getattr(tk.Widget, _name, None)
        if _orig is not None:
            setattr(tk.Widget, _name, _wrap(_orig))


_install_layout_scaler()


def _geom(w, h, x=None, y=None):
    """生成按当前缩放换算后的 geometry 字符串（参数均为 96DPI 逻辑像素）"""
    s = "{}x{}".format(_px(w), _px(h))
    if x is not None and y is not None:
        s += "+{}+{}".format(_px(x), _px(y))
    return s


_GEOM_RE = re.compile(r"^(\d+)x(\d+)(?:([+-])(\d+)([+-])(\d+))?$")


def _geom_scale(geom_str, factor):
    """按系数缩放 geometry 字符串（"1047x780+620+213"）。

    配置文件里的 window_geometry 始终按 96DPI 逻辑像素记录，
    这样换屏幕 / 改缩放比例时不会把窗口尺寸带跑偏。
    """
    m = _GEOM_RE.match((geom_str or "").strip())
    if not m:
        return geom_str
    out = "{}x{}".format(int(round(int(m.group(1)) * factor)),
                         int(round(int(m.group(2)) * factor)))
    if m.group(3):
        out += "{}{}{}{}".format(
            m.group(3), int(round(int(m.group(4)) * factor)),
            m.group(5), int(round(int(m.group(6)) * factor)))
    return out


# ============================================================
#  全局配置
# ============================================================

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
}

# ============================================================
#  外源工具模块（照片重命名 / B站下载器 / 抖音下载器）
# ============================================================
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

# ============================================================
#  主题配色方案（暖夜琥珀方向：暗调暖炭 + 琥珀金强调，亮色为同族暖纸）
# ============================================================
THEMES = {
    "light": {
        "bg": "#F0EAE0",          # 外壳底色（暖纸）
        "fg": "#231F1A",
        "frame_bg": "#FBF8F2",    # 卡片底色
        "text_bg": "#FBF8F2",
        "text_fg": "#231F1A",
        "button_bg": "#EFE9DD",
        "button_fg": "#231F1A",
        "entry_bg": "#FFFFFF",
        "entry_fg": "#231F1A",
        "log_bg": "#FBF8F2",
        "log_fg": "#231F1A",
        "separator": "#E2DACC",
        "accent": "#A66912",       # 琥珀（压暗至白字 4.5:1 达标，WCAG AA）
        "accent_fg": "#FFFFFF",    # 琥珀实心填充上的文字
        "accent_hover": "#A06B1F", # 主按钮悬停
        "brand_bg": "#F3E7CE",     # 导航品牌小卡
        "section_title": "#9F6511",
        "tag_black": "#B8433C",
        "tag_good": "#5F7A22",
        "tag_none": "#787163",
        # ---- 语义色 ----
        "nav_bg": "#F5F0E6",
        "nav_fg": "#5B5343",
        "nav_active_bg": "#F3E4C6",
        "nav_group_fg": "#766D5A",
        "border": "#DFD7C6",
        "heading_bg": "#F3EEE3",
        "heading_fg": "#6B6250",
        "hover": "#F5EBD8",
        "muted": "#6E6553",
        "danger": "#B7413C",
        # ---- 文本三级：label / secondaryLabel / tertiaryLabel（对齐 HIG）----
        "secondary": "#554D3F",   # 次级文本：页头说明、卡片副标题（比 muted 更靠近正文）
        # ---- 语义状态色（表格 / 文本区 tag 用，随主题切换）----
        "ok": "#5F7A22",
        "ok2": "#687A27",        # 次一档的"好"（评分 80-89 段）
        "warn": "#9E6500",
        "bad": "#B8433C",
        "info": "#2A6FA8",
    },
    "dark": {
        "bg": "#14100D",           # 外壳暖炭黑
        "fg": "#EFE7D8",            # 奶油色文字
        "frame_bg": "#1B1712",      # 卡片
        "text_bg": "#161210",       # 文本区（比卡片深一档）
        "text_fg": "#EFE7D8",
        "button_bg": "#262019",
        "button_fg": "#D9CEBB",
        "entry_bg": "#12100C",
        "entry_fg": "#EFE7D8",
        "log_bg": "#161210",
        "log_fg": "#D9CEBB",
        "separator": "#322A20",
        "accent": "#E8A33D",         # 琥珀金
        "accent_fg": "#241A08",      # 金底上配深褐文字
        "accent_hover": "#F2B85C",
        "brand_bg": "#211A12",
        "section_title": "#F2B85C",
        "tag_black": "#E5695E",
        "tag_good": "#9CB567",
        "tag_none": "#8D8371",
        "nav_bg": "#181410",
        "nav_fg": "#C4B79F",
        "nav_active_bg": "#33270F",   # 琥珀 tint
        "nav_group_fg": "#8A7D64",
        "border": "#2E2619",
        "heading_bg": "#231D15",
        "heading_fg": "#C9BCA4",
        "hover": "#241D13",
        "muted": "#9C9078",
        "danger": "#E5695E",
        # ---- 文本三级：label / secondaryLabel / tertiaryLabel（对齐 HIG）----
        "secondary": "#C4B79F",   # 次级文本：页头说明、卡片副标题（比 muted 更靠近正文）
        # ---- 语义状态色（表格 / 文本区 tag 用，随主题切换）----
        "ok": "#9CB567",
        "ok2": "#7E9A4E",        # 次一档的"好"（评分 80-89 段）
        "warn": "#E8A33D",
        "bad": "#E5695E",
        "info": "#6FA8DC",
    },
}

# ============================================================
#  UI 设计令牌（统一字体 / 间距，避免散落的魔法数字）
# ============================================================
UI_FONT = "Microsoft YaHei UI"   # 界面文字（含中文）；启动时自动升级为 MiSans
# 字号分层（对齐 Apple HIG：macOS 正文 13pt / 最小 10pt，本工具信息密度高，取 10/9/14 三档）
UI_FONT_SIZE = 10               # 正文 / 按钮 / 表格 / 输入
UI_FONT_SMALL = 9               # 辅助说明、分组标题、提示（不低于 9pt，避免高分屏下发虚）
UI_FONT_TITLE = 14              # 页头标题
MONO_FONT = "Consolas"           # 番号 / 磁力 / 路径 / 日志
MONO_FONT_SIZE = 10             # 等宽正文
MONO_FONT_SMALL = 9             # 等宽辅助
PAD_ROW = _px(8)                 # 同一区块内行间距
PAD_SECTION = _px(12)            # 区块与区块之间
NAV_WIDTH = _px(176)             # 左侧导航宽度
PAGE_PAD = _px(16)               # 页面内容内边距

# 字体升级候选：几何感更强，本机有则替换雅黑（顺序即优先级）
_FONT_CANDIDATES = ("MiSans", "HarmonyOS Sans SC")


def _resolve_ui_font(root):
    """运行时检测更好的界面字体，替换默认的微软雅黑（副作用：改写全局 UI_FONT）"""
    global UI_FONT
    try:
        from tkinter import font as tkfont
        families = set(tkfont.families(root))
        for name in _FONT_CANDIDATES:
            if name in families:
                UI_FONT = name
                return name
    except Exception:
        pass
    return UI_FONT

# 小说下载索引文件（记录每本书的已下载状态，用于增量更新）
BOOK_INDEX_FILE = os.path.join(".", "output", "book", "book_index.json")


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

# SQLite 数据库路径（放云盘上，其他电脑也能访问）
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "syaA.db")

# 115 文件白名单
WHITE_LIST = ["电脑文件备份", "本地照片视频库", "手机备份", "手机相册"]

# 拍平目录：照片/视频扩展名
FLATTEN_PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".jfif"}
FLATTEN_VIDEO_EXTS = {
    ".mp4", ".mkv", ".avi", ".wmv", ".mov", ".ts", ".m2ts", ".flv", ".webm",
    ".rmvb", ".rm", ".mpg", ".mpeg", ".3gp", ".m4v", ".vob",
}
FLATTEN_MEDIA_EXTS = FLATTEN_PHOTO_EXTS | FLATTEN_VIDEO_EXTS

# 垃圾文件名列表
DEL_FILE_NAME_LIST = [
    "x u u 6 2 . c o m.mp4",
    "台 妹 子 線 上 現 場 直 播 各 式 花 式 表 演.mp4",
    "最 新 位 址 獲 取.txt",
    "社 區 最 新 情 報.mp4",
    "聚 合 全 網 H 直 播.html",
    "uur9 3.com.mp4",
    "鮑_魚_直_播_盒_子_，聚_合_全_网_H_直_播_和_高_清_視_頻.html",
    "新 片 首 發 每 天 更 新 同 步 日 韓.mp4",
    "最 新 位 址 獲 取.txt",
    "楼风最全资源.html",
    "安卓二维码.png",
    "鲍鱼直播盒子，免费探花直播和高清视频.html",
    "社区最新情报.mp4",
    "有趣的台湾妹妹直播.mp4",
    "最新地址获取.txt",
    "有 趣 的 臺 灣 妹 妹 直 播.mp4",
    "社 區 最 新 情 報(1).mp4",
    "鮑 魚 直 播 盒 子，免 費 探 花 直 播 和 高 清 視 頻(1).html",
    "有 趣 的 臺 灣 妹 妹 直 播(1).mp4",
    "最 新 位 址 獲 取(1).txt",
]

# ============================================================
#  数据库工具函数
# ============================================================

# 显式列名常量，避免 SELECT * 导致的列索引偏移问题
AV_COLUMNS = "numbers_name, name, magnet, hot_num, performer, size, mosaic, view, reply, designation, film_name, grade, exist_in_115, local_path, zzz, created_at, updated_at, last_action"
# 列索引常量，按 AV_COLUMNS 顺序
IDX_NUMBERS_NAME = 0
IDX_NAME = 1
IDX_MAGNET = 2
IDX_HOT_NUM = 3
IDX_PERFORMER = 4
IDX_SIZE = 5
IDX_MOSAIC = 6
IDX_VIEW = 7
IDX_REPLY = 8
IDX_DESIGNATION = 9
IDX_FILM_NAME = 10
IDX_GRADE = 11
IDX_EXIST_IN_115 = 12
IDX_LOCAL_PATH = 13
IDX_ZZZ = 14
IDX_CREATED_AT = 15
IDX_UPDATED_AT = 16
IDX_LAST_ACTION = 17

def _init_db():
    """初始化 SQLite 数据库：建表（如果不存在）"""
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS av (
            numbers_name TEXT PRIMARY KEY,
            name TEXT,
            magnet TEXT,
            hot_num INTEGER,
            performer TEXT,
            size TEXT,
            mosaic TEXT,
            view INTEGER,
            reply INTEGER,
            designation TEXT,
            film_name TEXT,
            grade INTEGER,
            exist_in_115 INTEGER,
            local_path TEXT,
            zzz INTEGER,
            created_at TEXT,
            updated_at TEXT,
            last_action TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS black_table (
            name TEXT PRIMARY KEY
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS good_performer (
            name TEXT PRIMARY KEY
        )
    """)
    # 为常用查询创建索引
    cur.execute("CREATE INDEX IF NOT EXISTS idx_av_performer ON av(performer)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_av_designation ON av(designation)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_av_local_path ON av(local_path)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_av_grade ON av(grade)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_av_mosaic ON av(mosaic)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_av_magnet_extra ON av(magnet_extra)")
    # 为旧数据库添加新字段（已存在则跳过）
    try:
        cur.execute("ALTER TABLE av ADD COLUMN created_at TEXT")
    except Exception:
        pass
    try:
        cur.execute("ALTER TABLE av ADD COLUMN updated_at TEXT")
    except Exception:
        pass
    try:
        cur.execute("ALTER TABLE av ADD COLUMN last_action TEXT")
    except Exception:
        pass
    con.commit()
    cur.close()
    con.close()


def get_db_conn(timeout=30):
    """获取 SQLite 数据库连接，timeout 为等待锁的超时秒数"""
    con = sqlite3.connect(DB_PATH, timeout=timeout, check_same_thread=False)
    con.row_factory = None  # 使用默认 tuple
    return con


import contextlib

@contextlib.contextmanager
def db_conn(timeout=30):
    """数据库连接上下文管理器，自动关闭连接。
    用法：
        with db_conn() as con:
            cur = con.cursor()
            cur.execute(...)
            con.commit()
    """
    con = get_db_conn(timeout=timeout)
    try:
        yield con
    finally:
        con.close()


def _append_auto_fields(sql, val, action=None):
    """对 UPDATE av 语句自动追加 updated_at = 当前时间 和 last_action = 动作，返回 (新sql, 新val)。
    如果语句已包含 updated_at 或不是 UPDATE av，则原样返回。
    action: 可选的动作标签字符串，如 "评分"、"删除"、"移动" 等。

    注意：新字段插入在 WHERE 之前的 SET 子句中，因此对应的参数值也必须
    插在原 val 中 SET 参数之后、WHERE 参数之前，而非简单追加到末尾。
    """
    if not sql.strip().upper().startswith("UPDATE AV "):
        return sql, val
    if "updated_at" in sql:
        return sql, val
    sql_upper = sql.upper()
    where_pos = sql_upper.rfind(" WHERE ")
    if where_pos > 0:
        # 计算原 SQL 中 SET 部分有多少个 ?（即在 WHERE 之前的 ? 数量）
        set_part = sql[:where_pos]
        set_placeholder_count = set_part.count("?")
        additions = ", updated_at = ?"
        add_vals = [time.strftime("%Y-%m-%d %H:%M:%S")]
        if action:
            additions += ", last_action = ?"
            add_vals.append(action)
        sql = sql[:where_pos] + additions + sql[where_pos:]
        # 将新增参数插到 SET 参数之后、WHERE 参数之前
        val_list = list(val)
        new_val = val_list[:set_placeholder_count] + add_vals + val_list[set_placeholder_count:]
        val = tuple(new_val)
    return sql, val


def link_db_cmd(sql, val=(), retries=10, action=None):
    """执行单条 SQL 并返回结果，带重试机制。
    对于 UPDATE av 语句，自动追加 updated_at = 当前时间 和 last_action = 动作。
    action: 可选的动作标签字符串。

    重试机制：
    - 默认重试 10 次，每次等待时间递增（0.5s → 1s → 1.5s ... → 5s）
    - 总等待时间约 27.5 秒，足够应对普通爬取的长事务写入
    - 如果仍然失败，会抛出 sqlite3.OperationalError 给调用方处理
    """
    sql, val = _append_auto_fields(sql, val, action=action)
    for attempt in range(retries):
        try:
            con = get_db_conn(timeout=30)
            cur = con.cursor()
            cur.execute(sql, val)
            ret = cur.fetchall()
            con.commit()
            cur.close()
            con.close()
            return ret
        except sqlite3.OperationalError as e:
            if "locked" in str(e) and attempt < retries - 1:
                import time
                wait_time = 0.5 * (attempt + 1)
                time.sleep(wait_time)
                continue
            raise



# ============================================================
#  操作历史记录（功能9：评分历史/撤销）
# ============================================================

class ActionHistory:
    """记录最近的操作，支持撤销。"""

    def __init__(self, max_size=50):
        self._history = []
        self._max_size = max_size

    def push(self, action_type, key, old_data):
        """记录一条操作。
        action_type: 'grade', 'delete', 'black_add', 'black_remove', 'good_add', 'good_remove'
        key: numbers_name
        old_data: 撤销所需的数据（dict），如 {'grade': old_grade, 'local_path': old_path, ...}
        """
        self._history.append({
            "action": action_type,
            "key": key,
            "old_data": dict(old_data),
            "time": time.strftime("%H:%M:%S"),
        })
        if len(self._history) > self._max_size:
            self._history.pop(0)

    def pop(self):
        """弹出最近一条操作记录，用于撤销。"""
        if self._history:
            return self._history.pop()
        return None

    def last(self):
        """查看最近一条操作，不弹出。"""
        if self._history:
            return self._history[-1]
        return None

    def is_empty(self):
        return len(self._history) == 0


def _clean_performer(performer_raw):
    """清理 performer 字段中的 HTML 残留"""
    if not performer_raw:
        return ""
    # 复用类方法中的清洗逻辑
    return SyaApp._clean_html_value(performer_raw)


def judge_performer(performer):
    """判断演员是否在黑名单（精确匹配，不拆分多演员）。
    低频场景使用（单次查询）；磁力生成等高频场景请用 SyaApp 实例的 _is_black 方法。
    """
    con = get_db_conn()
    cur = con.cursor()
    clean = _clean_performer(performer)
    cur.execute("SELECT 1 FROM black_table WHERE name = ?", (clean,))
    if cur.fetchone() is not None:
        cur.close()
        con.close()
        return True
    if performer and performer.strip() != clean:
        cur.execute("SELECT 1 FROM black_table WHERE name = ?", (performer.strip(),))
        if cur.fetchone() is not None:
            cur.close()
            con.close()
            return True
    cur.close()
    con.close()
    return False


def judge_performer_is_good(performer):
    """判断演员是否在关注名单（精确匹配，不拆分多演员）。
    低频场景使用（单次查询）；磁力生成等高频场景请用 SyaApp 实例的 _is_good 方法。
    """
    con = get_db_conn()
    cur = con.cursor()
    clean = _clean_performer(performer)
    cur.execute("SELECT 1 FROM good_performer WHERE name = ?", (clean,))
    if cur.fetchone() is not None:
        cur.close()
        con.close()
        return True
    if performer and performer.strip() != clean:
        cur.execute("SELECT 1 FROM good_performer WHERE name = ?", (performer.strip(),))
        if cur.fetchone() is not None:
            cur.close()
            con.close()
            return True
    cur.close()
    con.close()
    return False


def judge_current_film_is_exist(designation):
    """按 designation（番号）判断影片是否已存在，返回已有记录 (numbers_name, magnet, magnet_extra) 或 None。
    同一 designation 不管有码/无码都视为同一条影片，防止重复入库。
    """
    con = get_db_conn()
    cur = con.cursor()
    cur.execute("SELECT numbers_name, magnet, magnet_extra FROM av WHERE designation = ?", (designation,))
    record = cur.fetchone()
    cur.close()
    con.close()
    return record


def extract_fanhao_candidates(filename):
    """从文件名/标题中提取候选番号列表。

    比原始正则 r"[0-9a-zA-Z]+-[0-9a-zA-Z]+" 更强：
    - 先去掉常见水印前缀（489155.com@ 等）
    - 去掉 -C / -UC / -C1 / -C2 等后缀干扰
    - 容忍番号中的空格（如 "MEYD- 893" → "MEYD-893"）
    - 容忍 FC2PPV-xxxxxxx 格式（FC2PPV 后跟数字，中间可能有也可能没有连字符）

    返回去重后的候选列表，按出现顺序。
    """
    name = filename
    # 去掉扩展名
    name = re.sub(r'\.\w{2,4}$', '', name)
    # 去掉水印前缀
    name = re.sub(r'^[\w.-]+\.(com|net|org)@', '', name, flags=re.IGNORECASE)

    candidates = []
    seen = set()

    # 策略1：FC2-PPV / FC2PPV 格式（优先匹配，避免被策略2拆碎）
    # 如 FC2-PPV-4694056, FC2PPV-2800788, FC2PPV2800788
    for m in re.finditer(r'FC2[-]?PPV[-]?(\d{5,8})', name, re.IGNORECASE):
        cand1 = 'FC2-PPV-{}'.format(m.group(1))
        cand2 = 'FC2PPV-{}'.format(m.group(1))
        for c in (cand1, cand2):
            if c not in seen:
                seen.add(c)
                candidates.append(c)

    # 策略2：标准日文番号格式（容忍空格）
    # 如 ABP-171, MEYD- 893, SSIS-062
    # 排除已被 FC2 策略匹配的部分（PPV-xxx 不单独匹配）
    for m in re.finditer(r'([A-Za-z]{2,8})\s*-\s*(\d{2,8})', name):
        prefix = m.group(1).upper()
        if prefix in ('PPV', 'FC2'):
            continue  # 已由策略1处理
        cand = '{}-{}'.format(prefix, m.group(2))
        if cand not in seen:
            seen.add(cand)
            candidates.append(cand)

    # 策略3：数字开头+字母+连字符+数字（如 300mium-699, 116shh-024, 553aplt-003）
    for m in re.finditer(r'(\d{2,4}[A-Za-z]{2,5})\s*-\s*(\d{2,5})', name):
        cand = '{}-{}'.format(m.group(1), m.group(2))
        if cand not in seen:
            seen.add(cand)
            candidates.append(cand)

    # 策略5：原始正则兜底（确保不漏）
    for m in re.finditer(r'[0-9a-zA-Z]+-[0-9a-zA-Z]+', name):
        cand = m.group(0)
        # 去掉 -C / -UC 后缀
        cand = re.sub(r'-(?:UC|C\d?)$', '', cand)
        if cand not in seen:
            seen.add(cand)
            candidates.append(cand)

    return candidates


def _normalize_fanhao(s):
    """番号归一化：去所有非字母数字字符并转小写。

    用于 115 扫描的兜底匹配，消除以下分隔差异导致的等值查询失败：
    - 文件名连字符 vs DB 空格：`052725-001-CARIB-C` vs `052725-001 CARIB`
    - 下划线 vs 连字符：`062720_322-paco` vs `062720-322-paco`
    """
    return re.sub(r'[^0-9a-z]', '', (s or '').lower())


def _build_norm_fanhao_index(con):
    """构建全表番号归一化索引：{归一化番号: [numbers_name, ...]}

    一次扫描只构建一次（约 3 万条，耗时可忽略），之后每文件 O(1) 查询。
    同一归一化键对应多条记录时（如 -C/-UC 不同后缀）全部保留，与
    _check_115_recursive 原有"更新所有同番号记录"的行为一致。
    """
    idx = {}
    cur = con.cursor()
    cur.execute("SELECT numbers_name, designation FROM av")
    for nn, dg in cur.fetchall():
        key = _normalize_fanhao(dg)
        if key:
            idx.setdefault(key, []).append(nn)
    cur.close()
    return idx


def _fanhao_subject_keys(filename, candidates):
    """从文件名生成归一化候选键列表（按优先级排序）。

    依次尝试：文件名主体（去水印/扩展名/码制后缀）→ 各提取候选。
    """
    name = re.sub(r'\.\w{2,4}$', '', filename)
    name = re.sub(r'^[\w.-]+\.(com|net|org)@', '', name, flags=re.IGNORECASE)
    # 循环去结尾的码制后缀：-C / -C1 / -C2 / -UC（如 `...-CARIB-C` 只去最后的 -C）
    for _ in range(2):
        name = re.sub(r'-(?:UC|C\d?)$', '', name)
    keys = []
    seen = set()
    nkey = _normalize_fanhao(name)
    if nkey and nkey not in seen:
        seen.add(nkey)
        keys.append(nkey)
    for c in candidates:
        k = _normalize_fanhao(c)
        if k and k not in seen:
            seen.add(k)
            keys.append(k)
    return keys


def is_western_designation(designation):
    """判断番号是否为欧美片。返回 True 表示应跳过，False 表示保留。

    识别逻辑（严格避免误判日文片）：
    0. 去掉水印前缀（489155.com@ 等）
    1. 日文番号格式 XX-NNN（如 ABP-171, MIAA-006）→ 绝不是欧美
    2. 字母+点分隔+日期（如 deeper.21.12.30, Beauty4k.25.08.03）→ 欧美
    3. 字母2+开头+点（如 dm.xxx, nb.xxx, gdp.xxx）→ 欧美（需配合已知短前缀）
    4. 纯数字5位+番号 → 欧美
    5. 已知欧美厂牌前缀（含 xxx4k 系列）→ 欧美
    6. 英文句子标题（3+大写开头单词连排，无中日文字符）→ 欧美
    7. 欧美题材关键词（stepmom/daddy4k等，仅对非日文格式标题）→ 欧美
    """
    if not designation:
        return False
    des = designation.strip()
    des_lower = des.lower()

    # 0. 去掉常见水印前缀，避免干扰匹配
    #    如 "489155.com@tushy.16.06.30..." → "tushy.16.06.30..."
    m = re.match(r'^[\w.-]+\.(com|net|org)@', des_lower)
    if m:
        des = des[m.end():]
        des_lower = des_lower[m.end():]

    # 1. 日文番号格式：2-6个大写字母 + 连字符 + 2-6位数字
    #    如 ABP-171, MIAA-006, SSIS-062, FC2-PPV-1234567
    #    这是铁证，匹配此格式的一律不是欧美
    if re.match(r'^[A-Z]{2,6}-\d{2,6}', des):
        return False
    if re.match(r'^FC2', des, re.IGNORECASE):
        return False
    # 300mium-699 这种数字开头+字母+数字的日文番号
    if re.match(r'^\d{3,}[a-z]{2,}-\d', des_lower):
        return False

    # 2. 字母+点分隔+日期格式：brand.YY.MM.DD.name（不区分大小写）
    #    如 deeper.21.12.30, Beauty4k.25.08.03, tushy.16.06.30
    if re.match(r'^[A-Za-z]{2,}\.\d{2}\.\d{2}', des):
        return True

    # 3. 已知短前缀+点（1-3字母的欧美厂牌缩写）
    #    如 b.15.10.08(babes), dm.19.03.19(digitalplayground), nb.16.09.19,
    #    gdp.e242(girlsdoporn), pc.20.10.12, jp.18.07.09
    short_prefixes = ['b.', 'dm.', 'nb.', 'gdp.', 'pc.', 'jp.']
    for sp in short_prefixes:
        if des_lower.startswith(sp):
            return True

    # 3b. 字母4+开头+点（欧美厂牌.系列格式，不区分大小写）
    #    如 analonly.xxx, bangbus.xxx, Beauty4k.xxx, Hunt4k.xxx
    if re.match(r'^[A-Za-z]{4,}\.', des):
        return True

    # 4. 纯数字番号5位以上
    if re.match(r'^\d{5,}$', des):
        return True

    # 5. 已知欧美厂牌前缀（精确匹配，避免误判日文番号）
    western_brands = [
        # 大厂
        'brazzers', 'bangbros', 'realitykings', 'naughtyamerica', 'mofos',
        'deeper', 'vixen', 'tushy', 'blacked', 'blackedraw', 'tushyraw',
        'evilangel', 'wicked', 'sweetheart', 'girlsway', 'adulttime',
        'sinfulxxx', 'dorcelclub', 'newsensations', 'legallporno',
        'privatemedia', 'private.', 'roccosiffredi',
        # 系列/子品牌
        'bangbrosclips', 'bangbus', 'bbcpie', 'babes',
        'allanal', 'analvids', 'analmom', 'analonly',
        'bigtitcreampie', 'bananafever', 'archangel',
        'daddy4k', 'cum4k', 'tiny4k', 'holed', 'exotic4k',
        'puremature', 'pornpros', 'passion-hd',
        'shoplyfter', 'shoplyft', 'mylf', 'pervmom', 'pervcity',
        'sislovesme', 'brolovesme', 'daughterswap', 'momswap', 'dadcrush',
        'sexart', 'joymii', 'thewhiteboxxx', 'porndoe', 'letsdoeit',
        'fakehub', 'fakehostel', 'propertysex', 'publicsex',
        'clubseventeen', 'julesjordan', 'teamskeet',
        'helplessteens', 'hussie', 'hussiemit', 'aziani',
        'castingcouch-x', 'backroomcastingcouch', 'netgirl', 'netvideo',
        'immorallive', 'brattymilf', 'toughlovex',
        'familystrokes', 'doctoradventures', 'pure18',
        'gloryhole', 'nfbusty', 'therealworkout', 'bellesaplus',
        # xxx4k 系列（欧美厂牌常见命名）
        'beauty4k', 'black4k', 'bride4k', 'cuck4k', 'debt4k',
        'facials4k', 'hunt4k', 'loan4k', 'mature4k', 'pie4k',
        'rim4k', 'swap4k', 'tutor4k',
        # 品牌-前缀匹配（如 blacked-xxx, vixen-xxx）
        'blacked-', 'blackedraw-', 'tushy-', 'tushyraw-', 'vixen-',
        'deeper-', 'bangbros-', 'bangbus-',
    ]
    for brand in western_brands:
        if des_lower.startswith(brand):
            return True

    # 6. 英文句子标题：无中日文字符 + 全英文标题特征
    #    6a. 3+个首字母大写单词连排（如 "Ava Nicks - Mommy Is Such A Whore"）
    if re.match(r'^[A-Z][a-z]+(\s+[A-Z][a-z]+){2,}', des):
        if not re.search(r'[\u4e00-\u9fff\u3040-\u309f\u30a0-\u30ff]', des):
            return True

    #    6b. "名字 - 英文标题" 格式：含 " - " 分隔，无中日文字符，3+ 大写词
    #        如 "Ava Sinclaire - The Good Student", "Marc Dorcel - Mariska, Desires..."
    if ' - ' in des and not re.search(r'[\u4e00-\u9fff\u3040-\u309f\u30a0-\u30ff]', des):
        cap_words = re.findall(r'[A-Z][a-z]+', des)
        if len(cap_words) >= 3:
            return True

    #    6c. 已知欧美系列名开头（含 " - " 分隔的标题）
    #        如 "NaughtyOffice - ...", "FakeDrivingSchool - ...", "Marc Dorcel - ..."
    western_series = [
        'naughtyoffice', 'fakedrivingschool', 'marc dorcel', 'meana wolf',
        'defloration', 'emily willis',
    ]
    for ws in western_series:
        if des_lower.startswith(ws):
            return True

    # 7. 欧美题材关键词（保守选择，仅日文标题中极不可能出现的词）
    #    如 stepmom, stepdad, mommy, daddy4k, milf
    #    注意：anal, creampie, pov 等词在日文标题中也可能出现，不用
    western_indicators = [
        'stepmom', 'stepdad', 'step-mom', 'step-dad',
        'step-sister', 'step-brother', 'stepsister', 'stepbrother',
        'mommy', 'milf', 'daddy4k',
    ]
    for w in western_indicators:
        if w in des_lower:
            return True

    return False


# ============================================================
#  Cookie / HTTP 工具
# ============================================================

def txt_to_table(inp_path):
    """从 tab 分隔的 txt 读取 cookie（旧格式）"""
    cookie = {}
    with open(inp_path, "r", encoding="utf-8") as f:
        for line in f.read().splitlines():
            pos1 = line.find("\t")
            if pos1 == -1:
                continue
            key = line[:pos1]
            rest = line[pos1 + 1:]
            pos2 = rest.find("\t")
            value = rest[:pos2] if pos2 != -1 else rest
            cookie[key] = value
    return cookie


def parse_cookie_file(inp_path):
    """
    自动识别并解析 Cookie 文件，支持两种格式：
    1. Netscape HTTP Cookie 格式（浏览器导出）：
       域名 \t 子域 \t 路径 \t 安全 \t 过期 \t key \t value
    2. 旧版 tab 分隔格式：key \t value \t ...
    """
    cookie = {}
    with open(inp_path, "r", encoding="utf-8") as f:
        lines = f.read().splitlines()

    # 判断是否为 Netscape 格式：第一行是否以 # 开头或含有多 tab 且第一列是域名
    is_netscape = False
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split("\t")
        # Netscape 格式至少7列，且第6列是 cookie name，第7列是 value
        if len(parts) >= 7:
            is_netscape = True
            break
        # 旧格式只有2-3列
        if len(parts) >= 2:
            break

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split("\t")
        if is_netscape and len(parts) >= 7:
            # Netscape: 域名 / 子域 / 路径 / 安全 / 过期 / key / value
            key = parts[5].strip()
            value = parts[6].strip()
            if key:
                cookie[key] = value
        elif len(parts) >= 2:
            # 旧格式: key / value [/ ...]
            key = parts[0].strip()
            value = parts[1].strip()
            if key:
                cookie[key] = value

    return cookie


HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36"
}

# ============================================================
#  网络层：独立 Session + 连接池管理 + SSL 错误恢复
# ============================================================

# 模块级 Session（替代 requests.get() 全局连接池）
# 好处：
#   1. 可在 SSL 错误时主动清理连接池，避免复用陈旧连接
#   2. 可统一配置 pool_connections / pool_maxsize / retries
#   3. 连接状态可观测、可控
_http_session = requests.Session()
# 连接池：同一主机最多保持2个连接，总池大小10（单线程够用）
_http_session.mount('https://', adapters.HTTPAdapter(
    pool_connections=10, pool_maxsize=10, max_retries=0))
_http_session.mount('http://', adapters.HTTPAdapter(
    pool_connections=10, pool_maxsize=10, max_retries=0))

# SSL 错误风暴计数器（跨请求共享）
_ssl_error_streak = 0       # 连续 SSL 错误次数
_last_ssl_error_time = 0    # 上次 SSL 错误时间戳


def _classify_error(e):
    """对异常进行分类，返回 (分类名称, 是否为SSL/连接级错误) 元组。
    
    用于日志输出和自动恢复决策：
    - SSL/连接级错误 → 需要清理连接池 + 可能冷却
    - 超时 → 重试即可
    - HTTP 错误 → 服务端问题
    """
    e_str = str(e)
    err_type = type(e).__name__

    # SSL / 连接池陈旧
    if 'SSLError' in err_type or 'SSLEOFError' in err_type:
        return 'SSL连接错误', True
    if 'IncompleteRead' in err_type:
        return 'IncompleteRead(连接中断)', True
    if 'Connection broken' in e_str:
        return '连接断开(Connection broken)', True
    if 'NewConnectionError' in err_type or 'ConnectionRefused' in e_str:
        return '连接被拒绝', True
    # 反爬重定向
    if 'AntiCaptchaRedirect' in err_type:
        return '反爬重定向(验证码/Google)', True
    if 'ConnectTimeoutError' in err_type or 'timeout' in err_type.lower():
        return '连接超时', False
    if 'ReadTimeout' in err_type or 'read timed out' in e_str:
        return '读取超时', False
    # HTTP 状态码类
    if hasattr(e, 'response') and e.response is not None:
        return 'HTTP {}'.format(e.response.status_code), False
    return '{}'.format(err_type), False


def _cleanup_stale_connections():
    """关闭 Session 连接池中所有陈旧连接。
    
    在检测到 SSL/连接断开后调用，强制下次请求建立全新连接。
    """
    try:
        _http_session.close()
    except Exception:
        pass


def _get_cooldown_seconds():
    """根据连续 SSL 错误情况计算冷却秒数。
    
    策略：
      - 前2次：正常重试间隔（由调用方控制）
      - 第3次起：每次额外加 3s（3s → 6s → 9s ... 上限15s）
      - 距离上次 SSL 错误超过 60s 则重置计数器
    """
    global _ssl_error_streak, _last_ssl_error_time
    now = time.time()

    # 超过60s没有SSL错误，重置计数
    if now - _last_ssl_error_time > 60:
        _ssl_error_streak = 0

    _ssl_error_streak += 1
    _last_ssl_error_time = now

    if _ssl_error_streak <= 2:
        return 0  # 前两次不额外冷却
    extra = min((_ssl_error_streak - 2) * 3, 15)
    return extra


def _is_safe_page_html(html):
    """检测HTML是否为论坛反爬safe验证页（模块级工具函数）"""
    if not html:
        return False
    if "static/safe/js/" in html and "safeid" in html:
        return True
    if "mainv2.js" in html and len(html) < 2000:
        return True
    return False


def get_url_txt(url_inp, cookie):
    """请求页面并返回HTML文本。
    
    内置safe页自动重试：如果第一次拿到safe验证页，等待1秒后重试，
    最多重试2次。safe页是论坛JS反爬机制，有时重试就能拿到正常页面。
    """
    for attempt in range(3):
        html = _http_session.get(url_inp, allow_redirects=True,
                                  headers=HEADERS, cookies=cookie).text
        if not _is_safe_page_html(html):
            return html
        # 拿到safe页，等待后重试
        if attempt < 2:
            time.sleep(1 + attempt)  # 1秒、2秒
    return html  # 3次都是safe页，返回safe页让调用方处理


def get_url_txt_without_cookie(url_inp):
    """普通页面请求（非流式）。

    内部自动处理 SSL 错误恢复：连续 SSL 失败时会清理连接池并适当冷却。
    新增反爬检测：检测到可疑重定向（google.com/验证码/cf挑战）时抛出 AntiCaptchaRedirect 异常。
    """
    global _ssl_error_streak
    for attempt in range(3):
        try:
            resp = _http_session.get(
                url_inp, allow_redirects=True, headers=HEADERS, timeout=30)
            resp.raise_for_status()

            # === 反爬重定向检测 ===
            # 检查重定向链：如果最终URL不是目标域名，可能是被反爬重定向了
            final_url = resp.url.lower()
            suspicious_hosts = ['google.com', 'google', 'challenges.cloudflare.com']
            for host in suspicious_hosts:
                if host in final_url:
                    redirect_chain = [r.url for r in resp.history] + [resp.url]
                    raise AntiCaptchaRedirect(
                        "检测到反爬重定向: {} → 最终: {}".format(
                            url_inp, resp.url))

            # 成功则重置计数
            _ssl_error_streak = 0
            return resp.text
        except AntiCaptchaRedirect:
            raise  # 直接抛出，不重试（反爬重试也没用）
        except Exception as e:
            cat, is_conn = _classify_error(e)
            if is_conn:
                _cleanup_stale_connections()
            cooldown = _get_cooldown_seconds() if is_conn else 0
            wait = max(2, cooldown)

            if attempt < 2:
                tag = "[SSL风暴+{}s冷却]".format(cooldown) if cooldown > 0 else ""
                print("[网络] get_url 请求失败(第{}/3次) | {} | {} | {}s后重试...".format(
                    attempt + 1, cat, e, wait))
                time.sleep(wait)
            else:
                print("[网络] get_url 彻底失败(3次) | {} | URL: {} | {}".format(
                    cat, url_inp, e))
                raise
    return ""  # 不应到达


class AntiCaptchaRedirect(Exception):
    """反爬重定向异常：被网站防护系统重定向到验证码/google等页面"""
    pass


def get_url_txt_streaming(url_inp, timeout=120, progress_callback=None):
    """流式下载大文件TXT，分块读取避免连接中断导致IncompleteRead。

    适用于 sudugu.org 等 TXT 直链下载场景（单文件可达数MB）。
    参数:
        url_inp: 下载地址
        timeout: 读超时(秒)，两次数据包间的最大等待时间。默认120秒。
                实测该站 ~12KB/s，8KB块约0.7s/块，120s足够容忍短暂卡顿。
        progress_callback: 可选回调函数 fn(downloaded_bytes, elapsed_sec)，
                          每读取一个chunk后调用。用于实时汇报下载进度。
    返回:
        str: 文本内容
    抛出:
        requests.RequestException: 连接/读取失败
    """
    # connect_timeout=30s 给服务端足够响应时间（实测TTFB约2.7s）
    # read_timeout 控制在两次chunk之间，只要持续有数据就不会触发
    resp = _http_session.get(
        url_inp,
        allow_redirects=True,
        headers=HEADERS,
        timeout=(30, timeout),
        stream=True,
    )
    resp.raise_for_status()

    # === 反爬重定向检测（与 get_url_txt_without_cookie 一致）===
    final_url = resp.url.lower()
    for host in ['google.com', 'google', 'challenges.cloudflare.com']:
        if host in final_url:
            raise AntiCaptchaRedirect(
                "检测到反爬重定向(流式): {} → 最终: {}".format(
                    url_inp, resp.url))

    chunks = []
    total = 0
    t0 = time.time()
    for chunk in resp.iter_content(chunk_size=8192):
        if chunk:
            chunks.append(chunk)
            total += len(chunk)
            if progress_callback:
                progress_callback(total, time.time() - t0)
    raw = b''.join(chunks)
    return raw.decode('utf-8', errors='replace')


# ============================================================
#  主 GUI 类
# ============================================================

# ============================================================
#  页面类型常量（用于 _classify_page_type 精确分类）
# ============================================================
# 正常帖子页面：包含帖子内容区域（postlist、磁力链接等）
PAGE_NORMAL = "normal"
# 需要登录的帖子：权限不足，需要登录后才能访问（跳过，不计入Cookie失效）
PAGE_LOGIN_REQUIRED = "login_required"
# 帖子已删除/不存在/审核中（跳过，不计入Cookie失效）
PAGE_DELETED = "deleted"
# safe反爬验证页：这是真正的Cookie失效信号！（应停止爬取并提示更新Cookie）
PAGE_SAFE_BLOCK = "safe_block"
# 页面过短且无法判断类型（跳过，不计入Cookie失效）
PAGE_UNKNOWN_SHORT = "unknown_short"


# ============================================================
#  页面元信息：分组 + 一句话说明（导航分组与页头副标题的唯一来源）
# ============================================================
_PAGE_META = {
    "论坛爬取":   ("抓取", "按页码范围抓取论坛帖子，自动识别码制与磁力并入库去重"),
    "小说爬取":   ("抓取", "流式抓取小说分卷章节，支持分卷级与章节级双层增量"),
    "B站下载":    ("抓取", "视频 / UP 空间 / 合集下载，支持画质、弹幕与字幕"),
    "抖音下载":   ("抓取", "借助浏览器会话抓取抖音无水印视频"),
    "播放视频":   ("媒体", "播放本地视频，评分、加黑名单/关注，查看番号详情"),
    "磁力生成":   ("媒体", "把番号批量转换成磁力链接"),
    "照片重命名": ("媒体", "按拍摄时间归档到「年-月」目录，重名自动加后缀"),
    "拍平目录":   ("媒体", "把子目录里的照片/视频移到顶层，并删除空目录"),
    "数据库管理": ("数据", "查询、统计、去重与批量维护 syaA.db"),
    "文件整理":   ("数据", "按关键词或评分清理文件，高分收集与搬运"),
}


# ============================================================
#  左侧分组导航（替代原来 10 个 Tab 平铺一行）
# ============================================================
class _SideNav(tk.Frame):
    """左侧导航：按分组列出页面，选中项带强调色左边条"""

    def __init__(self, master, colors, on_select):
        tk.Frame.__init__(self, master, width=NAV_WIDTH, bd=0, highlightthickness=0)
        self.pack_propagate(False)
        self.colors = colors
        self.on_select = on_select
        self._items = {}      # name -> {row, bar, label}
        self._headers = []    # 分组标题 Label
        self._last_group = None
        self._current = None
        self._build_brand()
        self._list = tk.Frame(self, bd=0, highlightthickness=0)
        self._list.pack(fill=tk.BOTH, expand=True)
        self.repaint()

    def _build_brand(self):
        # 品牌区：accent 左条 + 内边距，做成小卡片（视觉锚点）
        self._brand = tk.Frame(self, bd=0, highlightthickness=0)
        self._brand.pack(fill=tk.X, padx=12, pady=(14, 8))
        self._brand_bar = tk.Frame(self._brand, width=_px(3), bd=0, highlightthickness=0)
        self._brand_bar.pack(side=tk.LEFT, fill=tk.Y)
        self._brand_box = tk.Frame(self._brand, bd=0, highlightthickness=0)
        self._brand_box.pack(side=tk.LEFT, fill=tk.X, expand=True,
                             padx=(10, 10), pady=(6, 6))
        self._brand_title = tk.Label(self._brand_box, text="syaA", anchor="w",
                                     font=(UI_FONT, UI_FONT_TITLE, "bold"))
        self._brand_title.pack(fill=tk.X)
        self._brand_desc = tk.Label(self._brand_box, text="本地媒体工具箱", anchor="w",
                                    font=(UI_FONT, UI_FONT_SMALL))
        self._brand_desc.pack(fill=tk.X)

    def add(self, name, group="其他"):
        """追加一个导航项；group 变化时自动插入分组标题"""
        if group != self._last_group:
            header = tk.Label(self._list, text=group, anchor="w", font=(UI_FONT, UI_FONT_SMALL))
            header.pack(fill=tk.X, padx=18, pady=(10, 2))
            self._headers.append(header)
            self._last_group = group

        row = tk.Frame(self._list, bd=0, highlightthickness=0)
        row.pack(fill=tk.X, padx=8, pady=1)
        bar = tk.Frame(row, width=_px(3), bd=0, highlightthickness=0)
        bar.pack(side=tk.LEFT, fill=tk.Y)
        label = tk.Label(row, text=name, anchor="w", padx=10, pady=6,
                         font=(UI_FONT, UI_FONT_SIZE), cursor="hand2",
                         takefocus=1)   # 进入 Tab 序列，纯键盘可切换页面
        label.pack(side=tk.LEFT, fill=tk.X, expand=True)

        for w in (row, label):
            w.bind("<Button-1>", lambda e, n=name: self.select(n))
        label.bind("<Enter>", lambda e, n=name: self._hover(n, True))
        label.bind("<Leave>", lambda e, n=name: self._hover(n, False))

        # ---- 键盘可达性（HIG：仅用键盘即可导览 App）----
        label.bind("<Return>", lambda e, n=name: self.select(n))
        label.bind("<space>", lambda e, n=name: self.select(n))
        label.bind("<Down>", lambda e, n=name: self._move_focus(n, +1))
        label.bind("<Up>", lambda e, n=name: self._move_focus(n, -1))
        # 焦点必须有可见指示，否则键盘用户不知道当前在哪一项
        label.bind("<FocusIn>", lambda e, n=name: self._focus_ring(n, True))
        label.bind("<FocusOut>", lambda e, n=name: self._focus_ring(n, False))

        self._items[name] = {"row": row, "bar": bar, "label": label}
        if self._current is None:
            self.select(name)
        else:
            self.repaint()

    def _move_focus(self, name, delta):
        """方向键在导航项之间移动焦点"""
        names = list(self._items.keys())
        if name not in names:
            return "break"
        i = (names.index(name) + delta) % len(names)
        try:
            self._items[names[i]]["label"].focus_set()
        except Exception:
            pass
        return "break"

    def _focus_ring(self, name, focused):
        """键盘焦点环：1px accent 描边，与鼠标悬停底色区分开"""
        item = self._items.get(name)
        if not item:
            return
        c = self.colors
        try:
            item["label"].configure(
                highlightthickness=1 if focused else 0,
                highlightbackground=c["accent"],
                highlightcolor=c["accent"])
        except Exception:
            pass

    def _hover(self, name, entering):
        if name == self._current:
            return
        item = self._items.get(name)
        if not item:
            return
        c = self.colors
        bg = c["hover"] if entering else c["nav_bg"]
        item["row"].configure(bg=bg)
        item["label"].configure(bg=bg, fg=c["fg"] if entering else c["nav_fg"])

    def select(self, name):
        if name not in self._items:
            return
        self._current = name
        self.repaint()
        if self.on_select:
            self.on_select(name)

    def apply_colors(self, colors):
        self.colors = colors
        self.repaint()

    def repaint(self):
        c = self.colors
        self.configure(bg=c["nav_bg"])
        self._brand.configure(bg=c["brand_bg"])
        self._brand_bar.configure(bg=c["accent"])
        self._brand_box.configure(bg=c["brand_bg"])
        self._brand_title.configure(bg=c["brand_bg"], fg=c["fg"])
        self._brand_desc.configure(bg=c["brand_bg"], fg=c["muted"])
        self._list.configure(bg=c["nav_bg"])
        for h in self._headers:
            h.configure(bg=c["nav_bg"], fg=c["nav_group_fg"])
        for name, item in self._items.items():
            active = (name == self._current)
            bg = c["nav_active_bg"] if active else c["nav_bg"]
            item["row"].configure(bg=bg)
            item["bar"].configure(bg=c["accent"] if active else bg)
            item["label"].configure(bg=bg,
                                    # 选中态用正文色而非 accent：与 macOS 侧边栏一致，
                                    # 选中由左侧 accent 竖条 + 底色 tint + 加粗共同表达，
                                    # accent 作小字色在亮色下只有 2.99:1
                                    fg=c["fg"] if active else c["nav_fg"],
                                    font=(UI_FONT, UI_FONT_SIZE, "bold" if active else "normal"))


# ============================================================
#  右侧内容区：承载页面卡片，兼容原 ttk.Notebook 的 add() 接口
# ============================================================
class _PageHost(ttk.Frame):
    """页面宿主。

    对外保持 `add(frame, text=...)` 签名，因此 10 个 _build_*_tab 无需改动；
    内部把每个页面包成一张卡片，并自动插入页头（标题 + 一句话说明）。
    """

    def __init__(self, master, colors, nav):
        ttk.Frame.__init__(self, master, style="Shell.TFrame")
        self.colors = colors
        self.nav = nav
        self.pages = {}
        self._headers = {}   # name -> (header, title, desc)
        self._current = None

    def add(self, tab, text=None, **kw):
        name = text or "页面"
        group, desc = _PAGE_META.get(name, ("其他", ""))

        tab.configure(bg=self.colors["frame_bg"],
                      highlightthickness=1,
                      highlightbackground=self.colors["border"],
                      highlightcolor=self.colors["border"])

        header = tk.Frame(tab, bg=self.colors["frame_bg"])
        title = tk.Label(header, text=name, anchor="w",
                         bg=self.colors["frame_bg"], fg=self.colors["fg"],
                         font=(UI_FONT, UI_FONT_TITLE, "bold"))
        title.pack(fill=tk.X)
        # 标题下的 accent 短下划线：页头与正文的视觉分隔锚点
        uline = tk.Frame(header, height=_px(2), width=_px(28), bd=0, highlightthickness=0,
                         bg=self.colors["accent"])
        uline.pack(anchor="w", pady=(3, 0))
        uline.pack_propagate(False)
        sub = tk.Label(header, text=desc, anchor="w",
                       bg=self.colors["frame_bg"], fg=self.colors["secondary"],
                       font=(UI_FONT, UI_FONT_SMALL))
        sub.pack(fill=tk.X, pady=(2, 0))
        header.pack(fill=tk.X, padx=10, pady=(10, 8))

        self.pages[name] = tab
        self._headers[name] = (header, title, sub, uline)
        self.nav.add(name, group)
        return tab

    def select(self, name):
        if name not in self.pages:
            return
        if self._current and self._current in self.pages:
            self.pages[self._current].pack_forget()
        self.pages[name].pack(fill=tk.BOTH, expand=True,
                              padx=PAGE_PAD, pady=(PAGE_PAD, PAGE_PAD - 4))
        self._current = name

    def apply_colors(self, colors):
        self.colors = colors
        for name, page in self.pages.items():
            page.configure(bg=colors["frame_bg"],
                           highlightbackground=colors["border"],
                           highlightcolor=colors["border"])
            header, title, sub, uline = self._headers[name]
            header.configure(bg=colors["frame_bg"])
            title.configure(bg=colors["frame_bg"], fg=colors["fg"])
            sub.configure(bg=colors["frame_bg"], fg=colors["secondary"])
            uline.configure(bg=colors["accent"])


# ============================================================
#  布局构件：_Card / _Form / _BtnBar
#  页面内部统一用这三个构件排版，替代手工 pack 行 + LabelFrame。
#  业务代码只调工厂方法，对齐 / 间距 / 主题切换全部由构件负责。
# ============================================================

# 构件初始配色（_apply_theme 会更新并触发 _Card.restyle）
_THEME_REF = THEMES["light"]


class _Card(tk.Frame):
    """内容卡片：1px 描边 + 标题栏（标题 / 右侧灰色小注）+ 内容区。

    替代 ttk.LabelFrame（clam 主题下边框几乎不可见、分组感弱）。
    主题切换时由 _Card.restyle() 统一重绘，页面代码无需关心配色。
    """

    _ALL = []   # 全部实例（随页面常驻，无需弱引用）

    def __init__(self, master, title, sub=""):
        c = _THEME_REF
        tk.Frame.__init__(self, master, bd=0, highlightthickness=1,
                          bg=c["frame_bg"],
                          highlightbackground=c["border"],
                          highlightcolor=c["border"])
        _Card._ALL.append(self)

        self._header = tk.Frame(self, bd=0, highlightthickness=0, bg=c["frame_bg"])
        self._header.pack(fill=tk.X, padx=14, pady=(10, 8))
        # 标题前 3px accent 竖条：扫一眼就能定位分区
        self._tick = tk.Frame(self._header, width=_px(3), bd=0, highlightthickness=0,
                              bg=c["accent"])
        self._tick.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8))
        self._title = tk.Label(self._header, text=title, anchor="w", bg=c["frame_bg"],
                               fg=c["fg"], font=(UI_FONT, UI_FONT_SIZE, "bold"))
        self._title.pack(side=tk.LEFT)
        self._sub = None
        if sub:
            self._sub = tk.Label(self._header, text=sub, anchor="e", bg=c["frame_bg"],
                                 fg=c["secondary"], font=(UI_FONT, UI_FONT_SMALL))
            self._sub.pack(side=tk.RIGHT)

        self._sep = tk.Frame(self, height=_px(1), bd=0, highlightthickness=0,
                             bg=c["border"])
        self._sep.pack(fill=tk.X, padx=14)

        self.body = tk.Frame(self, bd=0, highlightthickness=0, bg=c["frame_bg"])
        self.body.pack(fill=tk.BOTH, expand=True, padx=14, pady=(10, 12))

    # ---- 便捷工厂：往内容区里放表单 / 动作条 ----
    def form(self):
        f = _Form(self.body)
        f.pack(fill=tk.X)
        return f

    def btnbar(self):
        b = _BtnBar(self.body)
        b.pack(fill=tk.X, pady=(PAD_ROW + 2, 0))
        return b

    def footer(self):
        """卡片底部固定行（放进度条等，不随内容伸缩）"""
        f = ttk.Frame(self.body, style="Card.TFrame")
        f.pack(fill=tk.X, pady=(2, 0))
        return f

    @classmethod
    def restyle(cls, colors):
        for card in cls._ALL:
            try:
                card.configure(bg=colors["frame_bg"],
                               highlightbackground=colors["border"],
                               highlightcolor=colors["border"])
                card._header.configure(bg=colors["frame_bg"])
                card._tick.configure(bg=colors["accent"])
                card._title.configure(bg=colors["frame_bg"], fg=colors["fg"])
                if card._sub is not None:
                    card._sub.configure(bg=colors["frame_bg"], fg=colors["secondary"])
                card._sep.configure(bg=colors["border"])
                card.body.configure(bg=colors["frame_bg"])
            except tk.TclError:
                continue


class _Form(ttk.Frame):
    """表单：每行一个子框架，行内 label 统一取宽、右对齐。

    用法：
        form = card.form()
        self.a = form.entry("起始帖号", 12, value="3369770")
        self.b = form.entry("结束帖号", 12, value="3380551")
        form.br()                       # 换行
        form.hint("说明文字")            # 灰色小注
    注意不要用整表 grid：不同行的输入框宽度差异会把共享列撑爆，
    导致其他行控件被推出可视区（已踩坑），所以按行独立排布。
    """

    def __init__(self, master):
        super().__init__(master, style="Card.TFrame")
        self._row = None      # 当前行容器
        self._labels = []     # 当前行已放置的 label（br() 时统一宽度）

    @staticmethod
    def _dispw(text):
        """估算显示宽度（CJK 记 2），用于统一 label 宽度"""
        return sum(2 if ord(ch) > 127 else 1 for ch in text)

    def _ensure_row(self):
        if self._row is None:
            self._row = ttk.Frame(self, style="Card.TFrame")
            self._row.pack(fill=tk.X, pady=(0, 4))
        return self._row

    def br(self):
        """换行：先把当前行所有 label 调成行内最大宽度再收行"""
        if self._labels:
            w = max(int(l.cget("width")) for l in self._labels)
            for l in self._labels:
                l.configure(width=w)
        self._row = None
        self._labels = []

    def label(self, text):
        lbl = ttk.Label(self._ensure_row(), text=text, anchor="e",
                        width=max(self._dispw(text), 1))
        lbl.pack(side=tk.LEFT, padx=(0, 6))
        self._labels.append(lbl)
        return lbl

    def _put(self, w, padx=(0, PAD_ROW)):
        w.pack(side=tk.LEFT, padx=padx)
        return w

    def entry(self, label, width, value="", mono=False):
        """label + 输入框。label 传空串则只有输入框。"""
        if label:
            self.label(label)
        kw = {"width": width}
        if mono:
            kw["font"] = (MONO_FONT, UI_FONT_SIZE)
        e = ttk.Entry(self._ensure_row(), **kw)
        if value:
            e.insert(0, value)
        return self._put(e)

    def combo(self, label, width, values, default):
        if label:
            self.label(label)
        cb = ttk.Combobox(self._ensure_row(), width=width,
                          values=list(values), state="readonly")
        cb.set(default if default in values else values[0])
        return self._put(cb)

    def check(self, text, var):
        cb = ttk.Checkbutton(self._ensure_row(), text=text, variable=var)
        return self._put(cb)

    def button(self, text, command):
        b = ttk.Button(self._ensure_row(), text=text, command=command)
        return self._put(b)

    def hint(self, text):
        lbl = ttk.Label(self._ensure_row(), text=text, style="Hint.TLabel")
        return self._put(lbl, padx=(4, 0))

    def custom(self, widget, padx=(0, PAD_ROW)):
        """放置任意自定义控件"""
        widget.pack(in_=self._ensure_row(), side=tk.LEFT, padx=padx)
        return widget


class _BtnBar(ttk.Frame):
    """动作条：主按钮居左、危险按钮统一收右，中间可插分隔。

    一张卡片只应有一个 primary（蓝色主操作），让视线有明确落点；
    删除类按钮放 danger()，靠右聚集，扫一眼就知道哪些是危险区。
    """

    def __init__(self, master):
        super().__init__(master, style="Card.TFrame")
        self._right = ttk.Frame(self, style="Card.TFrame")
        self._right.pack(side=tk.RIGHT)
        self._left = ttk.Frame(self, style="Card.TFrame")
        self._left.pack(side=tk.LEFT)

    def _btn(self, parent, text, command, style, padx):
        b = ttk.Button(parent, text=text, command=command)
        if style:
            b.configure(style=style)
            if style == "Accent.TButton":
                # 显式声明的主操作：分组去重时优先保留，不被自动推断的按钮抢走
                b._sya_explicit_primary = True
        b.pack(side=tk.LEFT, padx=padx)
        return b

    def primary(self, text, command):
        """主操作：蓝色实心，一卡一个"""
        return self._btn(self._left, text, command, "Accent.TButton", (0, 10))

    def add(self, text, command):
        """普通次按钮（样式由文案层级自动归类）"""
        return self._btn(self._left, text, command, None, (0, 8))

    def ghost(self, text, command):
        """轻按钮：快捷入口、低频操作"""
        return self._btn(self._left, text, command, "Ghost.TButton", (0, 8))

    def danger(self, text, command):
        """危险操作：红色文字、悬停红底，统一收在动作条右侧"""
        return self._btn(self._right, text, command, "Danger.TButton", (8, 0))

    def sep(self):
        """左右区之间的竖分隔线"""
        s = ttk.Separator(self._left, orient=tk.VERTICAL)
        s.pack(side=tk.LEFT, fill=tk.Y, padx=(4, 10))
        return s

    def entry(self, width, value=""):
        e = ttk.Entry(self._left, width=width)
        if value:
            e.insert(0, value)
        e.pack(side=tk.LEFT, padx=(0, 6))
        return e

    def label(self, text):
        lbl = ttk.Label(self._left, text=text, style="Muted.TLabel")
        lbl.pack(side=tk.LEFT, padx=(2, 4))
        return lbl


def _fmt_dur(sec):
    """秒数 → 人类可读时长"""
    sec = max(0, int(sec))
    if sec < 60:
        return "{}s".format(sec)
    m, s = divmod(sec, 60)
    if m < 60:
        return "{}m{:02d}s".format(m, s)
    h, m = divmod(m, 60)
    return "{}h{:02d}m".format(h, m)


class _ProgressRow(ttk.Frame):
    """一行实时进度：进度条 + 状态文字。

    worker 线程不直接操作 Tk：状态由 SyaApp._progress_update 写进共享 dict，
    主线程轮询后调用 render() 渲染。这样 Z 盘上一个文件读 30 秒时，
    界面也能持续显示「正在处理第 N 个」和已用时间，而不是干等。
    """

    def __init__(self, master, bar_length=200):
        super().__init__(master)
        self.bar = ttk.Progressbar(self, orient=tk.HORIZONTAL, mode="determinate",
                                   length=_px(bar_length), maximum=100, value=0)
        self.label = ttk.Label(self, text="", style="Hint.TLabel")
        self._seq = -1
        self._animating = False
        self._shown = True
        self.bar.pack(side=tk.LEFT)
        self.label.pack(side=tk.LEFT, padx=(10, 0))

    def _set_visible(self, visible):
        """HIG：进度指示符是瞬态的，仅在操作进行时显示，完成后消失。

        空闲时把进度条与文字都 pack_forget，外层 Frame 高度随之塌成 0，
        不会在页面上常年挂一条空槽。
        """
        if visible == self._shown:
            return
        self._shown = visible
        if visible:
            self.bar.pack(side=tk.LEFT)
            self.label.pack(side=tk.LEFT, padx=(10, 0))
        else:
            self.bar.pack_forget()
            self.label.pack_forget()

    def _to_determinate(self):
        if self._animating:
            self.bar.stop()
            self._animating = False
        self.bar.configure(mode="determinate")

    def _to_indeterminate(self):
        if not self._animating:
            self.bar.configure(mode="indeterminate")
            self.bar.start(18)
            self._animating = True

    def render(self, st):
        seq = st.get("seq", 0)
        changed = seq != self._seq
        self._seq = seq

        phase = st.get("phase", "idle")
        cur = st.get("cur", 0)
        total = st.get("total", 0)
        note = st.get("text", "")
        t0 = st.get("t0") or 0
        elapsed = (time.time() - t0) if t0 else 0

        if phase == "idle":
            if changed:
                self._to_determinate()
                self.bar["value"] = 0
                self.label.configure(text="")
            self._set_visible(False)
            return

        self._set_visible(True)

        if phase == "done":
            if changed:
                self._to_determinate()
                self.bar["maximum"] = max(total, 1)
                self.bar["value"] = total if total else 1
                msg = st.get("done") or "完成"
                if elapsed:
                    msg += " · 耗时 {}".format(_fmt_dur(elapsed))
                self.label.configure(text=msg)
            return

        # phase == "run"
        if changed:
            if total <= 0:
                self._to_indeterminate()
            else:
                self._to_determinate()
                self.bar["maximum"] = total
                self.bar["value"] = cur

        # 文字每帧重算：单个文件在网盘上卡住时，"已用 25s"仍在走，
        # 用户能据此判断程序没死，而不是盯着一条不动的日志猜。
        parts = []
        if total > 0:
            parts.append("{}/{}".format(cur, total))
        else:
            parts.append("扫描中…")
        if note:
            parts.append(note)
        if elapsed and cur:
            parts.append("已用 {}".format(_fmt_dur(elapsed)))
            avg = elapsed / cur
            stale = time.time() - st.get("upd", time.time())
            if total > cur:
                if avg > 0 and stale > max(avg * 5, 5):
                    # 当前文件明显超出平均耗时：ETA 会一路暴涨，不如直说
                    parts.append("当前文件较慢，剩余 {} 个".format(total - cur))
                else:
                    parts.append("剩余约 {}".format(_fmt_dur(avg * (total - cur))))
        elif elapsed:
            parts.append("已用 {}".format(_fmt_dur(elapsed)))
        self.label.configure(text=" · ".join(parts))


class SyaApp:
    def __init__(self):
        # 初始化 SQLite 数据库（自动建表）
        _init_db()

        self.root = tk.Tk()
        self.root.title("syaA 工具箱")

        # DPI 感知后 Tk 会自动把 scaling 设成 DPI/72；个别环境读不到真实 DPI 时兜底校正，
        # 否则字体会按 96DPI 渲染，在 4K 屏上小到看不清。
        try:
            _want_scaling = UI_SCALE * 96.0 / 72.0
            if abs(float(self.root.tk.call("tk", "scaling")) - _want_scaling) > 0.05:
                self.root.tk.call("tk", "scaling", _want_scaling)
        except Exception:
            pass

        # 加载持久化配置
        self.config = load_config()

        # 恢复窗口大小和位置（默认值按左侧导航布局加宽）
        # 最小高度 780：论坛爬取页三张卡片 + 底部常驻日志区需要约 780px 才能
        # 全部舒展，否则 Tk 会压缩卡片导致离线爬取按钮被裁掉。[FIX 2026-11-09]
        win_geom = self.config.get("window_geometry", "")
        if win_geom:
            try:
                # 配置里存的是 96DPI 逻辑像素，这里换算成物理像素再应用
                self.root.geometry(_geom_scale(win_geom, UI_SCALE))
                self.root.update_idletasks()
                if self.root.winfo_height() < _px(780):
                    # 只抬高度，保留用户保存的宽度与位置
                    self.root.geometry("{}x{}+{}+{}".format(
                        self.root.winfo_width(), _px(780),
                        self.root.winfo_x(), self.root.winfo_y()))
            except Exception:
                self.root.geometry(_geom(1280, 820))
        else:
            self.root.geometry(self._default_geometry())
        self.root.minsize(_px(1040), _px(780))

        # 主题（工业深空：暗色优先）
        self.current_theme = self.config.get("theme", "dark")
        self.theme_colors = THEMES.get(self.current_theme, THEMES["dark"])
        # 界面字体升级：本机有 MiSans / HarmonyOS Sans 就替换默认的微软雅黑
        _resolve_ui_font(self.root)
        self._apply_theme()
        # Windows 系统标题栏跟随主题（暗色下不再是刺眼的白条）
        self._apply_dark_titlebar()

        # 窗口关闭时保存配置
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # 当前视频状态（播放视频 Tab 用）
        self.cur_video = {
            "key": "",
            "path": "",
            "fanhao": "",
            "performer": "",
            "video_name": "",
            "mosaic": "",
            "grade": "",
        }

        # 操作历史（功能9：撤销）
        self.action_history = ActionHistory(max_size=50)

        # 日志队列：子线程写，主线程读
        self.log_queue = queue.Queue()

        # ---- 实时进度 ----
        # worker 线程只写 _progress_state（加锁），主线程 _poll_progress 读取并渲染，
        # 避免在子线程里直接操作 Tk 控件。
        self._progress_state = {}
        self._progress_rows = {}
        self._prog_lock = threading.Lock()
        # worker 线程要执行的 UI 操作（由主线程轮询消费，避免跨线程碰 Tk）
        self._ui_tasks = queue.Queue()
        # 全局递增序号：避免同一个 key 第二次运行时序号归零、和上一次撞号而不刷新
        self._prog_seq = 0
        # 照片重命名执行：worker 把「已完成的行」写这里，主线程刷到表格
        self._rename_live = {}
        self._rename_row_by_name = {}
        # 日志节流：key -> 上次输出时间
        self._throttle = {}
        # 日志文件写盘缓冲（避免每条日志都 open/write）
        self._logfile_buf = []
        self._logfile_lock = threading.Lock()
        self._logfile_last = 0.0

        # 运行标志：用于中断爬虫
        self.crawl_running = False
        # 爬取期间把实时日志同步镜像到「爬取进度与统计」卡片
        self._crawl_live = False

        # 小说爬取运行标志
        self.book_running = False

        # 爬取统计
        self.crawl_stats = {"new": 0, "exist": 0, "non_cn": 0, "no_magnet": 0, "fail": 0, "other": 0}

        # Cookie失效检测：连续遇到登录页的计数（线程共享）
        self._cookie_invalid_count = 0
        self._cookie_invalid_lock = threading.Lock()
        self._cookie_invalid_threshold = 3  # 连续3次登录页则判定失效

        # Cookie失效交叉验证：利用多线程并发信息避免误判
        # 当多个线程并发爬取时，个别线程遇到坏帖子(404/删帖/权限不足)可能被
        # _is_login_page() 误判为登录页。如果最近有其他线程成功处理帖子，
        # 说明Cookie仍然有效，不应判定为失效。
        self._last_success_time_lock = threading.Lock()
        self._last_success_time = 0  # 最近一次任意线程成功处理帖子的时间戳
        self._cookie_invalid_window = 10  # 时间窗口（秒）：窗口内有成功则不判定Cookie失效

        # safe页（反爬JS验证）连续计数 — 与Cookie失效分开统计
        # safe页是临时拦截，不应判定Cookie失效终止爬取
        self._safe_page_count = 0
        self._safe_page_lock = threading.Lock()
        self._safe_page_threshold = 15  # 连续15次safe页才认为被严重限流

        # [FIX 2026-12-04] 网络熔断：连续多次请求异常（SSL/连接失败）说明
        # 目标站点从当前网络不可达（代理掉线/节点失效/DNS污染），
        # 继续跑只会白扫几万帖并制造无效统计。连续 N 次失败自动停止。
        self._net_fail_count = 0
        self._net_fail_lock = threading.Lock()
        self._net_fail_threshold = 20  # 连续20次网络异常触发熔断

        # 爬取进度追踪（线程安全）
        self._crawl_processed = 0  # 已处理帖子数
        self._crawl_total = 0  # 总帖子数
        self._crawl_processed_lock = threading.Lock()

        # 普通爬取已爬取记录（JSON文件，支持断点续爬）
        self._crawled_lock = threading.Lock()  # 爬取记录线程安全锁

        # 离线爬取专用
        self._offline_dl_lock = threading.Lock()  # 离线爬取线程安全锁
        self._crawl_verify_post_id = None  # Cookie二次验证用帖号
        # _last_success_time 和 _last_success_time_lock 已在上方Cookie失效交叉验证区域定义（L988-990）
        # 离线爬取也复用此变量：60秒内跳过二次验证
        self._crawl_stop_reason = ""  # 爬取终止原因

        # 黑名单/白名单缓存（避免每次查询都开DB连接）
        self._black_set = None
        self._good_set = None
        self._list_cache_time = 0  # 上次缓存时间
        self._list_cache_ttl = 30  # 缓存30秒

        # 115扫描计数器
        self._check_115_count = 0

        self._hydrate_ui()
        self._bind_autosave()   # [FIX 2026-12-04] 输入框失焦即存 + 60s 定时兜底
        self._poll_log()
        self._poll_progress()

    # --------------------------------------------------------
    #  主题管理（功能12：暗色主题）
    # --------------------------------------------------------
    def _apply_theme(self):
        """应用当前主题：统一字体、控件留白、表格与按钮层级"""
        c = self.theme_colors
        style = ttk.Style()
        style.theme_use("clam")  # clam 主题支持自定义颜色

        # ---- 全局基础 ----
        style.configure(".", background=c["frame_bg"], foreground=c["fg"],
                        font=(UI_FONT, UI_FONT_SIZE), borderwidth=0, focuscolor=c["accent"])

        style.configure("TFrame", background=c["frame_bg"])
        style.configure("Card.TFrame", background=c["frame_bg"])
        style.configure("Shell.TFrame", background=c["bg"])
        style.configure("Nav.TFrame", background=c["nav_bg"])

        style.configure("TLabel", background=c["frame_bg"], foreground=c["fg"])
        style.configure("Muted.TLabel", background=c["frame_bg"],
                        foreground=c["muted"], font=(UI_FONT, UI_FONT_SIZE))
        # 次级文本：比 muted 更靠近正文，用于页头说明 / 卡片副标题
        style.configure("Secondary.TLabel", background=c["frame_bg"],
                        foreground=c["secondary"], font=(UI_FONT, UI_FONT_SMALL))
        style.configure("PageTitle.TLabel", background=c["bg"],
                        foreground=c["fg"], font=(UI_FONT, UI_FONT_TITLE, "bold"))
        style.configure("PageDesc.TLabel", background=c["bg"],
                        foreground=c["secondary"], font=(UI_FONT, UI_FONT_SMALL))
        style.configure("Hint.TLabel", background=c["frame_bg"],
                        foreground=c["muted"], font=(UI_FONT, UI_FONT_SMALL))
        style.configure("Mono.TLabel", background=c["frame_bg"],
                        foreground=c["fg"], font=(MONO_FONT, UI_FONT_SIZE))

        # ---- 按钮：默认(次) / Accent(主) / Danger(危险) / Ghost(轻) ----
        style.configure("TButton", background=c["button_bg"], foreground=c["button_fg"],
                        bordercolor=c["border"], relief="flat", padding=_px((10, 5)))
        style.map("TButton",
                  background=[("pressed", c["border"]), ("active", c["hover"])],
                  foreground=[("disabled", c["muted"])],
                  bordercolor=[("active", c["accent"])])

        style.configure("Accent.TButton", background=c["accent"], foreground=c["accent_fg"],
                        bordercolor=c["accent"], relief="flat", padding=_px((12, 5)),
                        font=(UI_FONT, UI_FONT_SIZE, "normal"))
        style.map("Accent.TButton",
                  background=[("disabled", c["border"]), ("pressed", c["accent"]),
                              ("active", c["accent_hover"])],
                  foreground=[("disabled", c["muted"])])

        style.configure("Danger.TButton", background=c["button_bg"], foreground=c["danger"],
                        bordercolor=c["border"], relief="flat", padding=_px((10, 5)))
        style.map("Danger.TButton",
                  background=[("active", c["danger"])],
                  foreground=[("active", "#FFFFFF"), ("disabled", c["muted"])])

        style.configure("Ghost.TButton", background=c["frame_bg"], foreground=c["muted"],
                        bordercolor=c["border"], relief="flat", padding=_px((8, 4)))
        style.map("Ghost.TButton",
                  background=[("active", c["hover"])],
                  foreground=[("active", c["fg"])])

        # ---- 输入控件 ----
        style.configure("TEntry", fieldbackground=c["entry_bg"], foreground=c["entry_fg"],
                        bordercolor=c["border"], insertcolor=c["fg"],
                        padding=_px((6, 4)), relief="flat")
        style.map("TEntry", bordercolor=[("focus", c["accent"])])
        style.configure("TCombobox", fieldbackground=c["entry_bg"], background=c["button_bg"],
                        foreground=c["entry_fg"], bordercolor=c["border"],
                        arrowcolor=c["fg"], padding=_px((6, 3)), relief="flat")
        style.map("TCombobox",
                  fieldbackground=[("readonly", c["entry_bg"])],
                  bordercolor=[("focus", c["accent"])])

        # ---- 分组容器 ----
        style.configure("TLabelframe", background=c["frame_bg"], bordercolor=c["border"],
                        relief="solid", borderwidth=1)
        style.configure("TLabelframe.Label", background=c["frame_bg"],
                        foreground=c["heading_fg"], font=(UI_FONT, UI_FONT_SIZE, "bold"))

        # ---- 表格（之前完全没配，是"土"的主因）----
        style.configure("Treeview",
                        background=c["frame_bg"], fieldbackground=c["frame_bg"],
                        foreground=c["fg"], rowheight=_px(26), borderwidth=0,
                        bordercolor=c["border"], lightcolor=c["frame_bg"],
                        darkcolor=c["frame_bg"],
                        font=(UI_FONT, UI_FONT_SIZE))
        # clam 主题的 Treeview 外框由 field 元素绘制，不配 bordercolor 会漏出近白色描边
        try:
            style.configure("Treeview.field", bordercolor=c["border"],
                            lightcolor=c["frame_bg"], darkcolor=c["frame_bg"],
                            fieldbackground=c["frame_bg"])
        except tk.TclError:
            pass
        style.map("Treeview",
                  background=[("selected", c["accent"])],
                  foreground=[("selected", c["accent_fg"])])
        style.configure("Treeview.Heading",
                        background=c["heading_bg"], foreground=c["heading_fg"],
                        relief="flat", borderwidth=0, padding=_px((8, 6)),
                        font=(UI_FONT, UI_FONT_SIZE, "bold"))
        style.map("Treeview.Heading", background=[("active", c["hover"])])

        style.configure("TCheckbutton", background=c["frame_bg"], foreground=c["fg"],
                        indicatorcolor=c["entry_bg"], padding=_px((2, 3)))
        style.map("TCheckbutton",
                  background=[("active", c["frame_bg"])],
                  indicatorcolor=[("selected", c["accent"])])
        style.configure("TRadiobutton", background=c["frame_bg"], foreground=c["fg"])
        style.configure("TSeparator", background=c["border"])

        # ---- 进度条 / 滚动条 ----
        style.configure("TProgressbar", troughcolor=c["entry_bg"], background=c["accent"],
                        bordercolor=c["entry_bg"], thickness=_px(8))
        for orient in ("Vertical", "Horizontal"):
            style.configure("{}.TScrollbar".format(orient),
                            background=c["button_bg"], troughcolor=c["text_bg"],
                            bordercolor=c["text_bg"], arrowcolor=c["muted"],
                            lightcolor=c["button_bg"], darkcolor=c["button_bg"],
                            relief="flat", width=_px(10), arrowsize=_px(10))
            style.map("{}.TScrollbar".format(orient),
                      background=[("active", c["hover"])])

        self.root.configure(bg=c["bg"])
        # 构件初始配色引用更新 + 已创建的卡片重绘
        global _THEME_REF
        _THEME_REF = c
        _Card.restyle(c)
        # 导航与页面卡片由自定义控件绘制，切换主题时同步重绘
        if hasattr(self, "nav"):
            self.nav.apply_colors(c)
        if hasattr(self, "nb") and hasattr(self.nb, "apply_colors"):
            self.nb.apply_colors(c)

    def _toggle_theme(self):
        """切换亮/暗主题"""
        if self.current_theme == "light":
            self.current_theme = "dark"
        else:
            self.current_theme = "light"
        self.theme_colors = THEMES.get(self.current_theme, THEMES["dark"])
        self._apply_theme()
        self._apply_dark_titlebar()

        # 更新所有经典 tk 控件（Text / Scrollbar）
        c = self.theme_colors
        self._polish_widgets()

        # 表格 / 文本区的状态 tag 统一跟随主题语义色
        self._style_status_tags()

        self._log("[主题] 切换为{}主题".format("暗色" if self.current_theme == "dark" else "亮色"))
        self._save_config_now("切换主题")

        # 更新主题按钮文字（不用 emoji：Tk 8.6 上会显示成方块）
        if hasattr(self, "btn_theme"):
            self.btn_theme.configure(
                text="◐ 暗色主题" if self.current_theme == "light" else "◑ 亮色主题")

    # --------------------------------------------------------
    #  Windows 深色标题栏（DWM API，Win10 1809+ / Win11）
    # --------------------------------------------------------
    def _apply_dark_titlebar(self):
        """让系统标题栏跟随应用主题：暗色主题下不再是突兀的白条。
        失败静默降级（老系统 / 非 Windows 不影响使用）。"""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            # DWMWA_USE_IMMERSIVE_DARK_MODE：新版本=20，老构建=19，逐个试
            val = ctypes.c_int(1 if self.current_theme == "dark" else 0)
            for attr in (20, 19):
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                    break
        except Exception:
            pass

    # --------------------------------------------------------
    #  控件遍历（供统一套用配色/样式）
    # --------------------------------------------------------
    def _walk_widgets(self, widget):
        """深度遍历所有子控件（生成器）"""
        yield widget
        try:
            children = widget.winfo_children()
        except Exception:
            return
        for child in children:
            for w in self._walk_widgets(child):
                yield w

    def _swap_scrollbars(self):
        """把 ScrolledText 自带的 tk.Scrollbar 换成 ttk 版本。

        Windows 上经典横向/竖向滚动条由系统主题绘制，configure(bg=...) 无效，
        暗色主题下会留下一条白条；换 ttk 后才会跟随配色。
        """
        for w in list(self._walk_widgets(self.root)):
            if not isinstance(w, scrolledtext.ScrolledText):
                continue
            if getattr(w, "_sya_sb_swapped", False):
                continue
            old = getattr(w, "vbar", None)
            if old is None:
                continue
            try:
                master = old.master
                side = old.pack_info().get("side", tk.RIGHT)
                old.pack_forget()
                old.destroy()
                new = ttk.Scrollbar(master, orient=tk.VERTICAL, command=w.yview)
                new.pack(side=side, fill=tk.Y)
                w.configure(yscrollcommand=new.set)
                w.vbar = new
                w._sya_sb_swapped = True
            except Exception:
                continue

    def _polish_widgets(self, root_widget=None):
        """经典 tk 控件（Text / Scrollbar）不认 ttk 样式，统一手动上色。

        新页面里大量使用 ScrolledText，它的滚动条是 tk.Scrollbar，
        不处理的话切暗色主题后会留一条扎眼的白条。
        """
        c = self.theme_colors
        root_widget = root_widget or self.root
        for w in self._walk_widgets(root_widget):
            cls = w.winfo_class()
            if cls == "Text":
                try:
                    w.configure(bg=c["text_bg"], fg=c["text_fg"],
                                insertbackground=c["text_fg"],
                                selectbackground=c["accent"], selectforeground=c["accent_fg"],
                                relief=tk.FLAT, borderwidth=0,
                                highlightthickness=1,
                                highlightbackground=c["border"],
                                highlightcolor=c["border"],
                                padx=8, pady=6)
                    # ScrolledText 的内部容器默认是系统灰，露在滚动条旁边很难看
                    if isinstance(w.master, tk.Frame):
                        w.master.configure(bg=c["text_bg"])
                except Exception:
                    pass
            elif cls == "Scrollbar":
                try:
                    # tk.Scrollbar：background 是滑槽底色，troughcolor 才是滑块
                    w.configure(bg=c["text_bg"], troughcolor=c["button_bg"],
                                activebackground=c["hover"],
                                borderwidth=0, highlightthickness=0)
                except Exception:
                    pass

    # --------------------------------------------------------
    #  按钮层级：按文案自动归类（主操作/危险/轻操作）
    # --------------------------------------------------------
    _BTN_EXACT_STYLE = {
        "清空日志": "Ghost.TButton",
        "爬取": "TButton",
        "随机NoZZZ": "TButton",
        "随机All": "TButton",
        "浏览...": "Ghost.TButton",
        "关闭": "Ghost.TButton",
        "取消": "Ghost.TButton",
        "复制磁力链接": "Ghost.TButton",
        "保存到文件": "Ghost.TButton",
        "导出JSON": "Ghost.TButton",
        "导入JSON": "Ghost.TButton",
        "选择Cookie文件...": "Ghost.TButton",
        "★加关注": "Ghost.TButton",
        "⚠加黑名单": "Danger.TButton",
        "移出黑名单": "Ghost.TButton",
        "移出关注": "Ghost.TButton",
        "↩撤销": "Ghost.TButton",
        "停止": "Danger.TButton",
        "清空": "Danger.TButton",
        # 同组里已有「开始爬取」作主操作，这两个是并列的批量/增量入口，降为次按钮
        "全站爬取": "TButton",
        "更新小说": "TButton",
    }
    _BTN_DANGER_HINTS = ("删除", "清理", "去重", "移除", "停止")
    _BTN_PRIMARY_HINTS = ("开始", "爬取", "生成磁力", "执行", "预览", "方案", "一键整理",
                          "高分收集", "刷新115", "评分", "播放", "全部白名单",
                          "全站", "更新小说")

    def _style_for_button(self, text):
        """根据按钮文案推断层级样式"""
        text = (text or "").strip()
        if text in self._BTN_EXACT_STYLE:
            return self._BTN_EXACT_STYLE[text]
        if any(h in text for h in self._BTN_DANGER_HINTS):
            return "Danger.TButton"
        if any(h in text for h in self._BTN_PRIMARY_HINTS):
            return "Accent.TButton"
        return "TButton"

    def _btn_group_key(self, w):
        """按钮所属的"操作组"：最近的 _Card，其次所在页面（_PageHost 的直接子容器）。

        HIG：强调色只用于主操作，一张卡片 / 一个页面里只应有一个视觉落点，
        所以按组去重，而不是按单个按钮文案各自判断。
        """
        direct = w.master
        p = direct
        while p is not None:
            if isinstance(p, _Card):
                return id(p)
            m = getattr(p, "master", None)
            if isinstance(m, _PageHost):
                return id(p)
            p = m
        return id(direct)

    def _apply_button_hierarchy(self, root_widget=None):
        """给窗口内所有按钮套用层级样式（单一规则，新增页面自动生效）

        每组只保留一个 Accent 主操作：显式 primary() 优先，其次按创建顺序取第一个
        文案命中主操作词的按钮；同组其余候选降级为普通按钮。
        """
        root_widget = root_widget or self.root
        groups = {}
        for w in self._walk_widgets(root_widget):
            if isinstance(w, ttk.Button):
                groups.setdefault(self._btn_group_key(w), []).append(w)

        for btns in groups.values():
            primary = None
            for b in btns:                       # 1) 显式声明的主操作优先
                if getattr(b, "_sya_explicit_primary", False):
                    primary = b
                    break
            if primary is None:                  # 2) 否则取组内第一个命中主操作词的
                for b in btns:
                    try:
                        if self._style_for_button(b.cget("text")) == "Accent.TButton":
                            primary = b
                            break
                    except Exception:
                        continue
            for b in btns:
                try:
                    style = self._style_for_button(b.cget("text"))
                    if b is primary:
                        style = "Accent.TButton"
                    elif style == "Accent.TButton":
                        style = "TButton"
                    if style != "TButton":
                        b.configure(style=style)
                except Exception:
                    pass

    def _set_placeholder(self, widget, text):
        """给空的结果区放一行占位提示。

        HIG 渐进显示 / 可感知性：空态不该是一整块空白，用户需要知道下一步点哪里。
        各结果区的写入路径都会先 delete(1.0, END)，所以占位只在初始空态出现。
        """
        try:
            widget.tag_configure("_placeholder",
                                 foreground=self.theme_colors["muted"],
                                 font=(MONO_FONT, MONO_FONT_SIZE))
            widget.insert(tk.END, text, "_placeholder")
        except Exception:
            pass

    def _style_status_tags(self):
        """把各页面表格 / 文本区的状态 tag 统一刷成当前主题的语义色。

        HIG：语义色不得硬编码，亮/暗两套都要给足对比度；同一颜色不能表达不同含义。
        状态列本身已带文字（等待/完成/失败/跳过），颜色只做辅助，不单独承载信息。
        """
        c = self.theme_colors

        def cfg(widget, tag, color, bold=False):
            try:
                if bold:
                    widget.tag_configure(tag, foreground=color,
                                         font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
                else:
                    widget.tag_configure(tag, foreground=color)
            except Exception:
                pass

        # 照片重命名：等待 / 完成 / 失败 / 跳过
        w = getattr(self, "rename_tree", None)
        if w is not None:
            for tag, key in (("wait", "muted"), ("done", "ok"), ("fail", "bad"),
                             ("skip", "warn"), ("empty", "muted")):
                cfg(w, tag, c[key])

        # 播放视频：信息区 tag
        w = getattr(self, "vid_info", None)
        if w is not None:
            cfg(w, "section_title", c["section_title"], True)
            cfg(w, "tag_black", c["tag_black"], True)
            cfg(w, "tag_good", c["tag_good"], True)
            cfg(w, "tag_none", c["tag_none"])
            cfg(w, "sep", c["separator"])
            cfg(w, "extra_msg", c["warn"], True)
            cfg(w, "pgrade_below60", c["bad"], True)

        # 数据库管理：分隔线
        w = getattr(self, "db_result", None)
        if w is not None:
            cfg(w, "sep", c["separator"])

        # 空态占位行（各结果区共用一个 tag）
        for name in ("crawl_result", "vid_info", "magnet_text", "db_result", "book_result"):
            w = getattr(self, name, None)
            if w is not None:
                cfg(w, "_placeholder", c["muted"])

    def _apply_treeview_hover(self, root_widget=None):
        """表格悬停高亮：没有 zebra 也能看出当前行"""
        root_widget = root_widget or self.root
        c = self.theme_colors
        for w in self._walk_widgets(root_widget):
            if not isinstance(w, ttk.Treeview):
                continue
            if getattr(w, "_sya_hover_bound", False):
                continue
            w._sya_hover_bound = True
            w.tag_configure("_sya_hover", background=c["hover"])

            def on_motion(event, tree=w):
                row = tree.identify_row(event.y)
                for item in getattr(tree, "_sya_hover_rows", ()): 
                    if item != row:
                        try:
                            tree.item(item, tags=[t for t in tree.item(item, "tags") if t != "_sya_hover"])
                        except Exception:
                            pass
                if row:
                    try:
                        tags = list(tree.item(row, "tags"))
                        if "_sya_hover" not in tags:
                            tags.append("_sya_hover")
                            tree.item(row, tags=tags)
                    except Exception:
                        pass
                    if tree.cget("cursor") != "hand2":
                        tree.configure(cursor="hand2")
                tree._sya_hover_rows = [row] if row else []

            def on_leave(event, tree=w):
                for item in getattr(tree, "_sya_hover_rows", []):
                    try:
                        tree.item(item, tags=[t for t in tree.item(item, "tags") if t != "_sya_hover"])
                    except Exception:
                        pass
                tree._sya_hover_rows = []

            w.bind("<Motion>", on_motion, add="+")
            w.bind("<Leave>", on_leave, add="+")


    # --------------------------------------------------------
    #  UI 构建
    # --------------------------------------------------------
    # --------------------------------------------------------
    #  黑名单/白名单缓存（性能优化）
    # --------------------------------------------------------
    def _refresh_list_cache(self):
        """刷新黑名单/白名单缓存（带 TTL）"""
        now = time.time()
        if self._black_set is not None and (now - self._list_cache_time) < self._list_cache_ttl:
            return  # 缓存未过期
        con = get_db_conn()
        cur = con.cursor()
        cur.execute("SELECT name FROM black_table")
        self._black_set = {row[0] for row in cur.fetchall()}
        cur.execute("SELECT name FROM good_performer")
        self._good_set = {row[0] for row in cur.fetchall()}
        cur.close()
        con.close()
        self._list_cache_time = now

    def _is_black(self, performer):
        """判断演员是否在黑名单（使用缓存，O(1)查找，适合批量场景）"""
        self._refresh_list_cache()
        clean = _clean_performer(performer)
        if clean in self._black_set:
            return True
        if performer and performer.strip() != clean and performer.strip() in self._black_set:
            return True
        return False

    def _is_good(self, performer):
        """判断演员是否在关注名单（使用缓存，O(1)查找，适合批量场景）"""
        self._refresh_list_cache()
        clean = _clean_performer(performer)
        if clean in self._good_set:
            return True
        if performer and performer.strip() != clean and performer.strip() in self._good_set:
            return True
        return False

    def _default_geometry(self):
        """默认窗口尺寸：按屏幕可用尺寸取，避免小屏被裁或大屏太窄"""
        try:
            # DPI 感知后 winfo_screen* 返回物理像素，先还原成 96DPI 逻辑值再算
            sw = self.root.winfo_screenwidth() / UI_SCALE
            sh = self.root.winfo_screenheight() / UI_SCALE
        except Exception:
            return _geom(1280, 820)
        w = max(1040, min(1440, sw - 220))
        h = max(780, min(920, sh - 180))
        return _geom(w, h)

    def _new_page(self):
        """创建一个页面卡片（tk.Frame 便于设置 1px 描边，外观由 _PageHost 统一配置）"""
        return tk.Frame(self.nb, bd=0, highlightthickness=0,
                        bg=self.theme_colors["frame_bg"])

    def _hydrate_ui(self):
        """构建界面，并在构建完成后统一套用设计规则（按钮层级/表格悬停/控件配色）"""
        self._build_ui()
        # 统一套用按钮层级、表格悬停与经典控件配色
        self._apply_button_hierarchy()
        self._apply_treeview_hover()
        self._swap_scrollbars()
        self._polish_widgets()
        self._style_status_tags()

    def _build_ui(self):
        # ---- 外壳：左导航 + 右内容区 ----
        shell = ttk.Frame(self.root, style="Shell.TFrame")
        shell.pack(fill=tk.BOTH, expand=True)

        self.nav = _SideNav(shell, self.theme_colors, self._on_nav_select)
        self.nav.pack(side=tk.LEFT, fill=tk.Y)

        # 右列：页面卡片 + 底部日志（日志同属右列，左侧导航才能一竖到底）
        self._right = ttk.Frame(shell, style="Shell.TFrame")
        self._right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.nb = _PageHost(self._right, self.theme_colors, self.nav)

        # 构建顺序 === 导航分组顺序（抓取 / 媒体 / 数据）
        self._build_crawl_tab()
        self._build_book_tab()
        self._build_bili_tab()
        self._build_douyin_tab()
        self._build_video_tab()
        self._build_magnet_tab()
        self._build_rename_tab()
        self._build_flatten_tab()
        self._build_db_tab()
        self._build_file_tab()

        # ---- 底部日志区（可折叠，不再挤占半屏）----
        # 先贴底 pack 锁定空间：若让 expand 的页面区先 pack，日志框会被压成 0 高
        # （表现为爬取时看不到实时日志）。[FIX 2026-11-09]
        log_frame = ttk.LabelFrame(self._right, text="运行日志", padding=_px((8, 2, 8, 6)))
        log_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=PAGE_PAD, pady=(0, 8))

        self._log_body = ttk.Frame(log_frame)
        self._log_body.pack(fill=tk.X)
        # 常驻可见：这里是全站实时日志的唯一出口。改版后 _PageHost 会把页面
        # 自然高度向上传播，日志区若默认折叠或后 pack，爬取时就"看不到日志"。
        # 折叠按钮仍保留，用户可自行收起。[FIX 2026-11-09]
        self.log_text = scrolledtext.ScrolledText(self._log_body, height=3, state=tk.DISABLED,
                                                   font=(MONO_FONT, MONO_FONT_SMALL), relief=tk.FLAT,
                                                   borderwidth=0)
        self.log_text.pack(fill=tk.BOTH, expand=True)
        self._log_collapsed = False

        log_bar = ttk.Frame(log_frame)
        log_bar.pack(fill=tk.X, pady=(4, 0))
        self._log_bar = log_bar
        self._btn_log_toggle = ttk.Button(log_bar, text="收起", width=6,
                                          style="Ghost.TButton", command=self._toggle_log)
        self._btn_log_toggle.pack(side=tk.RIGHT)
        ttk.Button(log_bar, text="清空日志", style="Ghost.TButton",
                   command=self._clear_log).pack(side=tk.RIGHT, padx=(0, 4))

        # 页面区最后 pack，占据日志区与状态栏之外的全部剩余空间
        self.nb.pack(fill=tk.BOTH, expand=True)

        # ---- 状态栏 ----
        self._build_statusbar()

    def _toggle_log(self):
        """收起/展开底部日志"""
        if self._log_collapsed:
            self._log_body.pack(fill=tk.X, before=self._log_bar)
            self._btn_log_toggle.configure(text="收起")
            self._log_collapsed = False
        else:
            self._log_body.pack_forget()
            self._btn_log_toggle.configure(text="展开")
            self._log_collapsed = True

    def _on_nav_select(self, name):
        """导航切换"""
        self.nb.select(name)

    # --------------------------------------------------------
    #  状态栏
    # --------------------------------------------------------
    def _build_statusbar(self):
        """构建底部状态栏"""
        bar = ttk.Frame(self.root, relief=tk.FLAT, padding=_px((0, 4)))
        bar.pack(side=tk.BOTTOM, fill=tk.X, padx=0, pady=0)

        self._sb_video = tk.StringVar(value="当前: 无")
        self._sb_tag = tk.StringVar(value="")
        self._sb_stats = tk.StringVar(value="")

        # 左侧：当前视频信息
        ttk.Label(bar, textvariable=self._sb_video, anchor=tk.W,
                  font=(UI_FONT, UI_FONT_SIZE)).pack(side=tk.LEFT, padx=(10, 6))

        # 中部：分隔线 + 演员标签状态（整体一个容器，标签为空时整体隐藏，
        # 否则会留下两条孤立分隔线显示成 "当前: 无 | |"）
        self._sb_mid = ttk.Frame(bar)
        self._sb_mid.pack(side=tk.LEFT)
        ttk.Separator(self._sb_mid, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=2)
        self._sb_tag_label = ttk.Label(self._sb_mid, textvariable=self._sb_tag, anchor=tk.W,
                                        font=(UI_FONT, UI_FONT_SIZE, "bold"))
        self._sb_tag_label.pack(side=tk.LEFT, padx=(4, 2))
        ttk.Separator(self._sb_mid, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=2)

        # 右侧：全局统计
        ttk.Label(bar, textvariable=self._sb_stats, anchor=tk.E,
                  font=(UI_FONT, UI_FONT_SIZE)).pack(side=tk.RIGHT, padx=(6, 12))

        # 初始刷新
        self._refresh_statusbar()

    def _refresh_statusbar(self):
        """刷新状态栏内容"""
        v = self.cur_video
        # 当前视频
        if v.get("fanhao"):
            info = "当前: {}".format(v["fanhao"])
            if v.get("performer"):
                info += " | {}".format(v["performer"])
            if v.get("grade"):
                info += " | {}分".format(v["grade"])
            self._sb_video.set(info)
        else:
            self._sb_video.set("当前: 无")

        # 演员标签（颜色跟随主题语义色）
        _c = self.theme_colors
        if v.get("performer"):
            if judge_performer(v["performer"]):
                self._sb_tag.set("⚠ 黑名单")
                try:
                    self._sb_tag_label.configure(foreground=_c["bad"])
                except Exception:
                    pass
            elif judge_performer_is_good(v["performer"]):
                self._sb_tag.set("★ 关注")
                try:
                    self._sb_tag_label.configure(foreground=_c["ok"])
                except Exception:
                    pass
            else:
                self._sb_tag.set("○ 无标签")
                try:
                    self._sb_tag_label.configure(foreground=_c["muted"])
                except Exception:
                    pass
        else:
            self._sb_tag.set("")
            try:
                self._sb_tag_label.configure(foreground=_c["fg"])
            except Exception:
                pass

        # 标签为空时整段隐藏，避免留下两条孤立分隔线
        mid = getattr(self, "_sb_mid", None)
        if mid is not None:
            try:
                if self._sb_tag.get():
                    mid.pack(side=tk.LEFT)
                else:
                    mid.pack_forget()
            except Exception:
                pass

        # 全局统计
        try:
            con = get_db_conn()
            cur = con.cursor()
            cur.execute("SELECT count(*) FROM av WHERE local_path IS NOT NULL")
            total = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM av WHERE local_path IS NOT NULL AND grade IS NULL")
            ungraded = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM av WHERE local_path IS NOT NULL AND grade IS NULL AND zzz IS NULL")
            nozzz = cur.fetchone()[0]
            cur.close()
            con.close()
            self._sb_stats.set("本地:{} | 未评:{} | NoZZZ未评:{}".format(total, ungraded, nozzz))
        except Exception:
            self._sb_stats.set("")

    # ============ Tab 1: 论坛爬取 ============
    # [ARCH] 如果将来拆分模块，可将 _build_crawl_tab 及其 worker 方法提取到 crawl_tab.py
    def _build_crawl_tab(self):
        tab = self._new_page()
        self.nb.add(tab, text="论坛爬取")

        # ---- 卡片：普通爬取 ----
        card = _Card(tab, "普通爬取", sub="按帖号范围串行抓取，识别码制与磁力后写入 av 表")
        card.pack(fill=tk.X, padx=10, pady=(2, PAD_SECTION))

        form = card.form()
        self.crawl_begin = form.entry(
            "起始帖号", 12, value=self.config.get("crawl_begin", "3369770"))
        self.crawl_end = form.entry(
            "结束帖号", 12, value=self.config.get("crawl_end", "3380551"))
        self.crawl_threads = form.entry(
            "线程数", 5, value=self.config.get("crawl_threads", "10"))

        # 无码爬取开关（默认不勾选=不爬取无码）
        self.crawl_allow_uc = tk.BooleanVar(value=self.config.get("crawl_allow_uc", False))
        form.check("爬取无码", self.crawl_allow_uc)

        form.br()
        self.base_url = form.entry(
            "目标网站", 30, value=self.config.get("base_url", "plwt.kpqq4.com"))
        form.hint("URL格式: https://域名/thread-{帖号}-1-1.html")

        form.br()
        self.cookie_path = form.entry(
            "Cookie文件", 46, value=self.config.get(
                "cookie_path", "F:/workbuddy/视频下载器_tengxun/10dd.7qxz7.net_cookies.txt"))
        form.button("选择Cookie文件...", self._browse_cookie)

        bar = card.btnbar()
        self.btn_crawl_start = bar.primary("开始爬取", self._start_crawl)
        self.btn_crawl_stop = bar.add("停止", self._stop_crawl)
        self.btn_crawl_stop.configure(state=tk.DISABLED)
        bar.sep()
        bar.ghost("爬100页", lambda: self._quick_crawl(100))
        bar.ghost("爬500页", lambda: self._quick_crawl(500))
        bar.ghost("爬1000页", lambda: self._quick_crawl(1000))
        bar.label("自定义:")
        self.crawl_custom_pages = bar.entry(6)
        bar.add("爬取", self._custom_crawl)

        # ---- 卡片：离线爬取（独立帖号，与普通爬取分开记录进度）----
        card_off = _Card(tab, "离线爬取", sub="整帖保存 HTML 镜像，可脱机浏览")
        card_off.pack(fill=tk.X, padx=10, pady=(0, PAD_SECTION))

        form_off = card_off.form()
        self.offline_crawl_begin = form_off.entry(
            "起始帖号", 12, value=self.config.get("offline_crawl_begin", "3369770"))
        self.offline_crawl_end = form_off.entry(
            "结束帖号", 12, value=self.config.get("offline_crawl_end", "3380551"))
        self.offline_concurrent = form_off.combo(
            "并发页数", 4, ["1", "2", "3", "4"],
            self.config.get("offline_concurrent", "1"))
        form_off.hint("独立帖号，不影响普通爬取")

        bar_off = card_off.btnbar()
        self.btn_offline_crawl = bar_off.primary("离线爬取", self._start_offline_crawl)

        # ---- 卡片：进度与统计 ----
        res_card = _Card(tab, "爬取进度与统计", sub="实时进度与本次结果")
        # side=BOTTOM + before 插到 pack 队列最前：窗口高度不足时 Tk 会优先
        # 压缩最后 pack 的 expand slave，这里让统计卡先拿到空间，
        # 避免被压到只剩标题栏（实时日志与统计报告都看不见）。视觉仍在最下方。
        res_card.pack(side=tk.BOTTOM, fill=tk.BOTH, expand=True, padx=10, before=card)

        prog = res_card.footer()
        self.crawl_status = tk.StringVar(value="就绪")
        ttk.Label(prog, textvariable=self.crawl_status).pack(side=tk.LEFT)
        self.crawl_progress = ttk.Progressbar(prog, length=_px(250), mode="determinate")
        self.crawl_progress.pack(side=tk.LEFT, padx=8)
        self.crawl_progress_label = tk.StringVar(value="")
        ttk.Label(prog, textvariable=self.crawl_progress_label).pack(side=tk.LEFT)

        self.crawl_result = scrolledtext.ScrolledText(
            res_card.body, height=3, font=(MONO_FONT, MONO_FONT_SMALL))
        self.crawl_result.pack(fill=tk.BOTH, expand=True)
        self._set_placeholder(self.crawl_result, "点「开始爬取」后，统计与结果会显示在这里")

    def _browse_cookie(self):
        path = filedialog.askopenfilename(
            title="选择Cookie文件",
            filetypes=[
                ("Cookie文件", "*.txt"),
                ("Cookie文件", "*.cookies"),
                ("所有文件", "*.*"),
            ],
        )
        if path:
            self.cookie_path.delete(0, tk.END)
            self.cookie_path.insert(0, path)

    def _custom_crawl(self):
        """自定义页数爬取"""
        try:
            pages = int(self.crawl_custom_pages.get())
        except ValueError:
            messagebox.showerror("输入错误", "请输入有效的整数页数")
            return
        if pages <= 0:
            messagebox.showerror("输入错误", "页数必须大于0")
            return
        self._quick_crawl(pages)

    def _quick_crawl(self, pages):
        """快捷爬取：将结束贴号填入开始贴号，结束贴号+pages，然后开始爬取"""
        try:
            cur_end = int(self.crawl_end.get())
        except ValueError:
            messagebox.showerror("输入错误", "当前结束帖号不是有效整数")
            return
        self.crawl_begin.delete(0, tk.END)
        self.crawl_begin.insert(0, str(cur_end))
        self.crawl_end.delete(0, tk.END)
        self.crawl_end.insert(0, str(cur_end + pages))
        self._start_crawl()

    def _start_crawl(self):
        try:
            begin = int(self.crawl_begin.get())
            end = int(self.crawl_end.get())
            threads = int(self.crawl_threads.get())
        except ValueError:
            messagebox.showerror("输入错误", "帖号和线程数必须为整数")
            return

        if begin >= end:
            messagebox.showerror("输入错误", "起始帖号必须小于结束帖号")
            return

        # [FIX 2026-12-04] 参数校验通过即落盘：快捷爬取推进的帖号、
        # 手改的结束帖号立刻写入配置，不再等正常关窗
        self._save_config_now("开始爬取")

        self.crawl_running = True
        self.crawl_stats = {"new": 0, "exist": 0, "non_cn": 0, "no_magnet": 0, "fail": 0, "other": 0, "uc_skip": 0}
        self._cookie_invalid_count = 0
        self._crawl_processed = 0
        self._crawl_total = end - begin
        self.btn_crawl_start.config(state=tk.DISABLED)
        self.btn_crawl_stop.config(state=tk.NORMAL)
        self.crawl_status.set("爬取中...")
        self.crawl_progress["value"] = 0
        self.crawl_progress_label.set("0/{}".format(self._crawl_total))

        # 清空统计区域
        self._crawl_live = True
        self.crawl_result.config(state=tk.NORMAL)
        self.crawl_result.delete(1.0, tk.END)
        self.crawl_result.insert(tk.END,
            "爬取中…  逐帖实时日志同步显示于本区\n"
            "完整历史见下方「运行日志」区；结束后本区显示统计报告\n")
        self.crawl_result.config(state=tk.DISABLED)

        t = threading.Thread(target=self._crawl_worker, args=(begin, end, threads), daemon=True)
        t.start()

    def _stop_crawl(self):
        self.crawl_running = False
        self.crawl_status.set("正在停止...")

    def _crawl_worker(self, begin, end, thread_num):
        crawled = {}  # [FIX 2026-07-15] 提前初始化，确保 finally 能访问
        total = end - begin
        # 重置爬取状态
        self._crawl_stop_reason = ""
        with self._cookie_invalid_lock:
            self._cookie_invalid_count = 0
        with self._safe_page_lock:
            self._safe_page_count = 0
        with self._net_fail_lock:
            self._net_fail_count = 0
        self._log("开始爬取：{} - {}，共 {} 个帖子，线程数：{}".format(begin, end, total, thread_num))
        try:
            cookie = parse_cookie_file(self.cookie_path.get())
            self._log("Cookie 读取成功，共 {} 条".format(len(cookie)))
        except Exception as e:
            self._log("读取 Cookie 失败：{}".format(e))
            self.root.after(0, self._crawl_done)
            return

        # 爬取前验证 Cookie 是否有效：访问一个帖子，检查页面类型
        self._log("正在验证 Cookie 有效性...")
        # 自动去除协议前缀（防止 https://https:// 重复）
        raw_host = self.base_url.get().strip().rstrip("/")
        if raw_host.startswith("http://") or raw_host.startswith("https://"):
            raw_host = re.sub(r"^https?://", "", raw_host, count=1)
        try:
            test_url = "https://{}/thread-{}-1-1.html".format(raw_host, begin)
            test_html = get_url_txt(test_url, cookie)
            test_type = self._classify_page_type(test_html)
            if test_type == PAGE_SAFE_BLOCK:
                self._log("[Cookie警告] 测试页面返回safe验证页（Cookie失效），请更新Cookie后重试")
                self._log("[Cookie警告] 终止爬取，未处理任何帖子")
                self.root.after(0, self._crawl_done)
                return
            elif test_type in (PAGE_LOGIN_REQUIRED, PAGE_DELETED):
                self._log("[Cookie警告] 测试页面返回{}，爬取将继续".format(
                    "需要登录" if test_type == PAGE_LOGIN_REQUIRED else "帖子已删除"))
            self._log("Cookie 验证通过")
        except Exception as e:
            self._log("[Cookie验证] 请求失败：{}，将继续尝试爬取".format(e))

        # 加载已爬取记录（断点续爬）
        try:
            crawled = self._load_crawled_json()
            all_ids = list(range(begin, end))
            pending_ids = [pid for pid in all_ids if str(pid) not in crawled]
            skipped_crawled = len(all_ids) - len(pending_ids)

            if skipped_crawled > 0:
                self._log("[已爬取] 跳过已处理的 {} 个帖子（从crawled.json加载）".format(skipped_crawled))
                # [FIX 2026-07-17] 将跳过数计入进度条，避免进度从0%开始而非从已处理位置开始
                with self._crawl_processed_lock:
                    self._crawl_processed += skipped_crawled
                skip_pct = self._crawl_processed * 100 // self._crawl_total if self._crawl_total > 0 else 0
                self.root.after(0, self._update_progress, skip_pct, self._crawl_processed, self._crawl_total)
                if len(pending_ids) == 0:
                    self._log("[已爬取] 范围内所有帖子均已处理，无需爬取")
                    self.root.after(0, self._crawl_done)
                    return

            # 智能分配线程：实际线程数不超过待处理帖子数
            actual_threads = min(thread_num, len(pending_ids))
            if actual_threads < thread_num:
                self._log("待处理帖子数({})小于线程数({})，调整为 {} 个线程".format(len(pending_ids), thread_num, actual_threads))

            each_num = len(pending_ids) // actual_threads
            remainder = len(pending_ids) % actual_threads
            threads = []
            curr_idx = 0
            for i in range(actual_threads):
                # 前 remainder 个线程多分配1个帖子，确保不遗漏
                batch_size = each_num + (1 if i < remainder else 0)
                batch_ids = pending_ids[curr_idx:curr_idx + batch_size]
                curr_idx += batch_size
                t = threading.Thread(
                    target=self._crawl_range,
                    args=(batch_ids[0], batch_ids[-1] + 1, cookie, crawled),
                    daemon=True,
                )
                threads.append(t)
                t.start()
                self._log("线程 {} 启动：{} - {}（共{}个）".format(i, batch_ids[0], batch_ids[-1], len(batch_ids)))

            for t in threads:
                t.join()

            # 保存已爬取记录（无论正常结束还是中断都要保存，支持断点续爬）
            self._save_crawled_json(crawled)

            # 判断终止原因
            cookie_invalid = self._cookie_invalid_count >= self._cookie_invalid_threshold

            # 输出统计
            self._log("=" * 50)
            if self._crawl_stop_reason == "network_dead":
                self._log("[网络熔断] 爬取因连续 {} 次请求失败而终止！".format(self._net_fail_threshold))
                self._log("[网络熔断] 目标站点当前不可达，请检查：代理是否开启/节点是否可用/站点是否换域名")
                self._log("[网络熔断] 失败的帖子未标记为已爬取，网络恢复后重跑即可续爬")
            elif cookie_invalid:
                self._log("[Cookie失效] 爬取因Cookie失效而终止！")
                self._log("[Cookie失效] 请更新Cookie文件后重新爬取")
            elif not self.crawl_running:
                self._log("[用户中断] 爬取被用户手动停止")
            else:
                self._log("爬取完成！")
            self._log("新增: {} | 跳过已存在: {} | 非中文: {} | 无磁力: {} | 请求失败: {} | 其他跳过: {} | 无码跳过: {} | 已爬取跳过: {}".format(
                self.crawl_stats["new"],
                self.crawl_stats["exist"],
                self.crawl_stats["non_cn"],
                self.crawl_stats["no_magnet"],
                self.crawl_stats["fail"],
                self.crawl_stats["other"],
                self.crawl_stats.get("uc_skip", 0),
                skipped_crawled,
            ))
            total_processed = sum(self.crawl_stats.values()) + skipped_crawled
            self._log("进度: {}/{} ({}个帖子已处理)".format(total_processed, total, total_processed))
        except Exception as ex:
            self._log("[异常] _crawl_worker 异常退出: {}".format(str(ex)))
            import traceback
            self._log(traceback.format_exc())
        finally:
            # 无论正常结束、用户中断还是异常退出，都保存已爬取记录（支持断点续爬 + 防止关闭窗口丢失数据）[FIX 2026-07-15]
            if crawled:
                save_count = len(crawled)
                self._save_crawled_json(crawled)
                self._log("[已爬取] 已保存 {} 条记录到 crawled.json".format(save_count))
            self.root.after(0, self._crawl_done)

    # 爬取用常量：已知的字段名列表（用于判断值的终止位置）
    _CRAWL_KNOWN_FIELDS = ["影片名称", "出演女优", "影片容量", "是否有码", "种子期限", "下载工具"]

    @staticmethod
    def _clean_html_value(val):
        """统一清洗：去HTML标签、HTML实体、残缺标签、多余空白"""
        if not val:
            return ""
        # 1. 去完整HTML标签 <...>
        val = re.sub(r"<[^>]*>", "", val)
        # 2. 去残缺HTML闭合标签（如 </td></tr></ 这种没有闭合 > 的）
        val = re.sub(r"</[a-zA-Z][^>]*$", "", val)
        # 3. 去残缺HTML开头标签（如 tyle="font-size:14px"> 这种被截断的属性）
        val = re.sub(r'^[a-zA-Z]+=["\'][^"\']*["\']>', "", val)
        # 4. 解码常见HTML实体
        val = val.replace("&nbsp;", " ")
        val = val.replace("&amp;", "&")
        val = val.replace("&lt;", "<")
        val = val.replace("&gt;", ">")
        val = val.replace("&quot;", '"')
        val = val.replace("&#39;", "'")
        # 5. 去HTML实体数字形式 &#NNN;
        val = re.sub(r"&#\d+;", "", val)
        # 6. 去残余的 </ 或 <
        val = re.sub(r"</?$", "", val)
        # 7. 合并多余空白
        val = re.sub(r"\s+", " ", val).strip()
        # 8. 去首尾引号
        val = val.strip('"').strip()
        return val

    @staticmethod
    def _clean_performer_overflow(performer: str) -> str:
        """清洗 performer 字段的 HTML 溢出污染。

        防御措施：
        1. 长度截断: performer 合理上限约 30 字符（日本演员名 2-6 字符，
           多演员空格分隔一般不超过 30），超过时截断到第一个异常边界。
        2. HTML 属性残留检测: 以 " /> 、"/>、/> 等结尾说明有 HTML 溢出，回溯截断。
        3. 字段溢出检测: 包含其他已知字段标记（【影片容、【是否有码、
           【种子期限 等）或 [无码破解] 等标签，说明跨字段吞噬，只保留首段有效片段。
        4. 方括号溢出处理: 【后面跟的不是合法艺名格式（不以 】包裹的完整标签），
           而是其他字段内容时截断。

        Args:
            performer: 原始 performer 字符串（可能已被基础清洗过）

        Returns:
            清洗后的 performer 字符串
        """
        if not performer:
            return performer

        original = performer

        # ── 1. 长度合理性检查与截断 ──
        MAX_REASONABLE_LEN = 30
        if len(performer) <= MAX_REASONABLE_LEN:
            # 短字符串直接返回，无需溢出清洗
            return performer

        # ── 2. HTML 属性残留检测与截断 ──
        # 匹配尾部 " />、' />、"/>、'/>、/>、> 等闭合标记
        html_tail_patterns = [
            r'\s*"\s*/>\s*$',   # " />
            r"'\s*/>\s*$",     # ' />
            r'"\s*/>\s*$',     # " />
            r'"/>\s*$',        # "/>
            r'/?>\s*$',        # > 或 />
        ]
        for pat in html_tail_patterns:
            m = re.search(pat, performer)
            if m:
                # 从残留位置往回找，截断到残留之前
                performer = performer[:m.start()].strip()
                break

        if len(performer) <= MAX_REASONABLE_LEN:
            return performer.strip()

        # ── 3. 字段溢出检测：识别已知后续字段标记并截断 ──
        # 这些标记表明 performer 吞噬了后续字段的文本内容
        overflow_markers = [
            r'【影片容',       # 【影片容量
            r'【是否有码',
            r'【种子期限',
            r'【热度',
            r'\[无码破解\]',   # [无码破解]
            r'\[有码破解\]',
            r'\[中文字幕\]',
            r'98堂',          # 站点名称常出现在 description 溢出中
            r'堂\[原色',      # 如 98堂[原色花堂]
            r'人生勝ち組',     # SNOS-227 样例中的溢出文本特征
        ]

        for marker in overflow_markers:
            m = re.search(marker, performer)
            if m:
                # 截断到标记出现的位置
                performer = performer[:m.start()].strip()
                break

        if len(performer) <= MAX_REASONABLE_LEN:
            return performer.strip()

        # ── 4. 方括号/全角括号溢出处理 ──
        # 如果遇到 【 且后面没有对应的 】形成合法艺名格式，则在此截断
        # 合法艺名格式示例：【藤村兰&ネオペイ】（以】闭合）
        bracket_pos = performer.find('【')
        if bracket_pos > 0:
            # 检查 【之后是否有配对的 】
            after_bracket = performer[bracket_pos + 1:]
            if '】' not in after_bracket or after_bracket.index('】') > 20:
                # 没有 】 或 】距离太远，不是合法艺名，截断
                performer = performer[:bracket_pos].strip()

        if len(performer) <= MAX_REASONABLE_LEN:
            return performer.strip()

        # ── 5. 最终兜底：超过长度限制 ──
        # 优先尝试在词边界（空格）处截断，保留尽可能多的完整演员名；
        # 如果无法在空格处截断（纯超长无空格），则硬截断到合理长度。
        if len(performer) > MAX_REASONABLE_LEN:
            # 查找 MAX_REASONABLE_LEN 之前的最后一个空格，在此处截断
            truncate_at = performer.rfind(" ", 0, MAX_REASONABLE_LEN + 1)
            if truncate_at > 0:
                # 在空格处截断，保留完整的演员名片段
                performer = performer[:truncate_at].strip()
            else:
                # 无空格可利用，硬截断
                performer = performer[:MAX_REASONABLE_LEN].strip()

        return performer

    @staticmethod
    def _extract_field(html, field_name, default="unknown"):
        """从HTML中提取【字段名】：值，四策略逐级降级。"""
        candidates = []

        # 策略1: <font> 标签区域
        pat_font = r"<font[^>]*>\s*【{}】[：:]\s*(.*?)\s*</font>".format(field_name)
        for m in re.findall(pat_font, html, re.DOTALL):
            val = SyaApp._clean_html_value(m)
            if val:
                candidates.append(val)

        # 策略2: 正文纯文本
        pat_body = r"【{}】[：:]\s*(.*?)(?:<br|<BR|\n|【)".format(field_name)
        for m in re.findall(pat_body, html):
            val = SyaApp._clean_html_value(m)
            if val:
                candidates.append(val)

        # 策略3: meta description
        other_fields = [f for f in SyaApp._CRAWL_KNOWN_FIELDS if f != field_name]
        stop_pattern = "|".join(re.escape("【" + f + "】") for f in other_fields)
        if stop_pattern:
            pat_meta = r"【{}】[：:]\s*((?:(?!{}).)*)".format(field_name, stop_pattern)
            for m in re.findall(pat_meta, html):
                val = SyaApp._clean_html_value(m)
                if val:
                    candidates.append(val)

        # 策略4: 简单兜底
        pat_simple = r"【{}】[：:]\s*([^<\"【]+)".format(field_name)
        for m in re.findall(pat_simple, html):
            val = SyaApp._clean_html_value(m)
            if val:
                candidates.append(val)

        # 选最佳值
        for val in candidates:
            if "【" not in val and len(val) <= 80 and "<" not in val:
                return val
        for val in candidates:
            if "【" not in val and len(val) <= 100:
                return val
        for val in candidates:
            if len(val) <= 100:
                return val
        # 所有候选都含【或超长，说明提取有问题，返回默认值
        return default

    def _crawl_range(self, begin, end, cookie, crawled=None):
        """爬取一个范围的帖子

        Args:
            begin: 起始帖号（含）
            end: 结束帖号（不含）
            cookie: Cookie字典
            crawled: 已爬取记录字典 {post_id_str: {status, reason, time}}，用于断点续爬
                     为None时不记录（兼容旧调用）
        """
        thread_id = threading.current_thread().name
        processed = 0
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")

        # 辅助函数：记录已爬取状态（如果crawled字典存在）
        def _record_crawled(post_id, status, reason=""):
            if crawled is not None:
                crawled[str(post_id)] = {
                    "status": status,
                    "reason": reason,
                    "time": now_str,
                }

        for post_id in range(begin, end):
            if not self.crawl_running:
                reason = getattr(self, '_crawl_stop_reason', '')
                if reason == "cookie_invalid":
                    self._log("[{}] Cookie失效，停止爬取".format(thread_id))
                elif reason == "network_dead":
                    self._log("[{}] 网络熔断，停止爬取".format(thread_id))
                else:
                    self._log("[{}] 爬取被用户中断".format(thread_id))
                return

            processed += 1
            # 更新整体进度（线程安全）
            with self._crawl_processed_lock:
                self._crawl_processed += 1
                done = self._crawl_processed
                total = self._crawl_total
            pct = done * 100 // total if total > 0 else 0
            self.root.after(0, self._update_progress, pct, done, total)

            # 自动去除用户可能输入的协议前缀（防止 https://https:// 重复）
            raw_host = self.base_url.get().strip().rstrip("/")
            if raw_host.startswith("http://") or raw_host.startswith("https://"):
                raw_host = re.sub(r"^https?://", "", raw_host, count=1)
            next_url = "https://{}/thread-{}-1-1.html".format(raw_host, post_id)

            # 1. 请求页面
            self._log("[{}] >> 处理 post={} | {}".format(thread_id, post_id, next_url))
            try:
                html = get_url_txt(next_url, cookie)
            except Exception as e:
                self._log("[{}] [FAIL] 请求失败 | {} | 错误: {}".format(thread_id, next_url, e))
                self.crawl_stats["fail"] += 1
                # [FIX 2026-12-04] 网络熔断：连续 N 次请求异常（多为代理失效/
                # DNS污染/站点被封）自动停止，避免白扫整个区间。
                with self._net_fail_lock:
                    self._net_fail_count += 1
                    net_dead = self._net_fail_count >= self._net_fail_threshold
                if net_dead:
                    self.crawl_running = False
                    self._crawl_stop_reason = "network_dead"
                    self._log("[{}] [熔断] 连续 {} 次请求失败，目标站点不可达（检查代理/节点/域名），自动停止爬取".format(
                        thread_id, self._net_fail_threshold))
                    return
                # [FIX 2026-12-04] 失败的帖子不写入 crawled.json：
                # 跳过逻辑只看 post_id 是否存在（不区分 status），写入会导致
                # 该帖子下次被误判"已爬取"而永久漏掉。网络恢复后应重试。
                continue
            else:
                # [FIX 2026-12-04] 任何成功返回内容的响应（含删帖/过短/登录页）
                # 都证明传输层可达，清零网络失败计数。页面级异常另有计数器。
                with self._net_fail_lock:
                    self._net_fail_count = 0

            # 检查页面是否有效（使用精确分类器区分不同异常类型）
            # 核心原则：只有 safe 反爬验证页才算真正的 Cookie 失效需要停止！
            # 登录页/删帖/短页面全部跳过，不计入 Cookie 失效计数。
            page_type = self._classify_page_type(html)

            if page_type == PAGE_SAFE_BLOCK:
                # 🛑 真正的 Cookie 失效！safe反爬验证页 → 停止爬取
                self._report_cookie_invalid(thread_id, next_url, reason="safe_page")
                if not self.crawl_running:
                    self._log("[{}] Cookie已失效，终止爬取 | 已处理 {} 个帖子".format(thread_id, processed))
                    return
                self.crawl_stats["other"] += 1
                _record_crawled(post_id, "safe_block")
                continue

            if page_type in (PAGE_LOGIN_REQUIRED, PAGE_DELETED, PAGE_UNKNOWN_SHORT):
                # ⏭️ 登录页/删帖/短页面 → 全部跳过，不计入Cookie失效计数！
                type_text = {
                    PAGE_LOGIN_REQUIRED: "需要登录",
                    PAGE_DELETED: "帖子已删除",
                    PAGE_UNKNOWN_SHORT: "页面过短",
                }[page_type]
                self._log("[{}] [SKIP] {}（{}字节）| {} | {}".format(
                    thread_id, type_text, len(html), next_url,
                    "仅{}字节".format(len(html)) if page_type == PAGE_UNKNOWN_SHORT else ""))
                self.crawl_stats["other"] += 1
                _record_crawled(post_id, type_text.replace(" ", "_"))
                continue

            # 到这里说明是 PAGE_NORMAL 或其他可处理的页面 → 继续原有逻辑

            # 2. 提取磁力链接
            # 页面有效（到达此步说明通过 _classify_page_type 检查，非异常页面），重置Cookie失效计数和safe页计数
            # 网络失败计数已在请求成功处清零（见 get_url_txt 的 else 分支）
            with self._cookie_invalid_lock:
                self._cookie_invalid_count = 0
            with self._safe_page_lock:
                self._safe_page_count = 0

            # 【交叉验证】更新最近成功时间戳（证明Cookie有效）
            # 位置：确认页面有效且通过 _classify_page_type 检查之后、提取到磁力链接之前
            # 此时已通过 _classify_page_type 检查，说明Cookie能有效访问论坛
            with self._last_success_time_lock:
                self._last_success_time = time.time()

            mag = re.findall(r"magnet:\?xt=urn:btih:[a-zA-Z0-9]+", str(html))
            if not mag:
                self._log("[{}] [SKIP] 无磁力链接 | {}".format(thread_id, next_url))
                self.crawl_stats["no_magnet"] += 1
                _record_crawled(post_id, "no_magnet")
                continue

            # 3. 提取标题
            pos1 = html.find("<title>")
            pos2 = html.find("</title>")
            if pos1 == -1 or pos2 == -1:
                self._log("[{}] [SKIP] 无标题标签 | {}".format(thread_id, next_url))
                self.crawl_stats["other"] += 1
                _record_crawled(post_id, "no_title")
                continue
            title = html[pos1 + 7:pos2]

            # 4. 番号判断
            # 标题格式通常: [中文字幕]番号 描述 [自译征用] - 板块 - 站点
            # 需要跳过 [中文/无码/高清] 等前缀标签，提取真正的番号
            # 先去掉所有前缀方括号标签
            cleaned_title = title
            prefix_tags = ["[中文字幕]", "[无码]", "[高清]", "[原档]", "[破解]", "[字幕]", "[无码破解]", "[FC2]"]
            for tag in prefix_tags:
                if cleaned_title.startswith(tag):
                    cleaned_title = cleaned_title[len(tag):].strip()

            # 在清理后的标题中找第一个 [ ，前面就是番号
            pos1 = cleaned_title.find("[")
            if pos1 == -1:
                # 没有方括号了，整个 cleaned_title 作为番号
                fanhao = cleaned_title.split(" - ")[0].strip()
                if not fanhao:
                    self._log("[{}] [SKIP] 无法提取番号 | {} | 标题: {}".format(thread_id, next_url, title[:80]))
                    self.crawl_stats["other"] += 1
                    _record_crawled(post_id, "no_fanhao")
                    continue
            else:
                fanhao = cleaned_title[:pos1 - 1].strip()

            # 番号太长（>80字符）说明提取有误，跳过
            if len(fanhao) > 80:
                self._log("[{}] [SKIP] 番号异常过长({}字符) | {} | 番号: {}".format(thread_id, len(fanhao), next_url, fanhao[:80]))
                self.crawl_stats["other"] += 1
                _record_crawled(post_id, "fanhao_too_long")
                continue

            designation = fanhao
            cn_type = ""
            if "无码破解" in title:
                fanhao += "-UC"
                cn_type = "无码破解"
            elif "自译征用" in title:
                fanhao += "-C"
                cn_type = "自译征用"
            elif "自提征用" in title:
                fanhao += "-C"
                cn_type = "自提征用"
            else:
                self._log("[非中文] [SKIP] 跳过 | {} | 标题: {}".format(next_url, title[:80]))
                self.crawl_stats["non_cn"] += 1
                _record_crawled(post_id, "non_cn")
                continue

            # 5. 热度
            hot_num = 0
            try:
                hot_num = int(re.findall(r"热度: [0-9]+", html)[0][4:])
            except (IndexError, ValueError):
                pass

            # 6. 演员（额外清洗：去占位符、统一分隔符、去残留字段前缀和尾部标点）
            performer = self._extract_field(html, "出演女优", "unknown")
            if performer and performer != "unknown":
                # 去占位符
                if performer.strip().lower() in ("zzz", "zzz ", " zzz", "未知", "无"):
                    performer = "unknown"
                else:
                    # 去策略2残留下来的【字段名】：前缀
                    performer = re.sub(r"^【[^】]*】[：:]\s*", "", performer)
                    # 去 meta description 溢出的【字段名】标签及后续内容
                    # 但保留以【开头的合法艺名（如【藤村兰&ネオペイ】）
                    if not performer.startswith("【"):
                        performer = re.sub(r"【[^】]*】.*$", "", performer).strip()
                    # 去 HTML 属性残留（如 " />）
                    performer = re.sub(r'["\']?\s*/?>\s*$', '', performer).strip()
                    # 去前缀 - 号（如 -葉山さゆり）
                    performer = performer.lstrip("-").strip()
                    # 统一分隔符：顿号/全角空格/制表符 → 半角空格
                    performer = re.sub(r"[、，,\t　]", " ", performer)
                    # 去尾部残留标点
                    performer = performer.rstrip(".;。、,，/\\")
                    # 合并多余空格
                    performer = re.sub(r"\s+", " ", performer).strip()
                    # ★ 溢出污染防御：检测并截断超长 / HTML 溢出 / 跨字段吞噬的 performer
                    performer = self._clean_performer_overflow(performer)

            # 7. 大小
            size = self._extract_field(html, "影片容量", "unknown")

            # 8. 有码（统一为"有码"/"无码"）
            mosaic = self._extract_field(html, "是否有码", "unknown")
            if mosaic and mosaic != "unknown":
                mosaic_lower = mosaic.lower()
                if any(kw in mosaic_lower for kw in ("有码", "马赛克", "モザイク", "mosaic")):
                    mosaic = "有码"
                elif any(kw in mosaic_lower for kw in ("无码", "無码", "無修正", "无修正", " uncensored", "破解")):
                    mosaic = "无码"

            # 9. 查看 / 回复
            view, reply = 0, 0
            for line in html.splitlines():
                if "查看:" in line:
                    ret = re.findall(r">[0-9]+<", line)
                    if len(ret) >= 2:
                        view = int(ret[0][1:-1])
                        reply = int(ret[1][1:-1])

            # 10. 影片名称
            film_name = self._extract_field(html, "影片名称", "unknown")

            # 提取到的信息汇总日志
            self._log("[{}] [INFO] 番号={} | 类型={} | 演员={} | 影片={} | 大小={} | 码={} | 热度={} | 查看/回复={}/{} | 磁力={}".format(
                thread_id, fanhao, cn_type, performer, film_name[:30], size, mosaic, hot_num, view, reply, mag[0]))

            # 10.5 跳过欧美片（根据番号格式自动识别）
            # 放在写磁力文件之前，避免欧美片磁力写入文件
            if is_western_designation(designation) or is_western_designation(title):
                self._log("[欧美] [SKIP] 跳过欧美片 | {} | 番号: {}".format(next_url, designation))
                self.crawl_stats.setdefault("western_skip", 0)
                self.crawl_stats["western_skip"] += 1
                _record_crawled(post_id, "western_skip", "欧美片: {}".format(designation[:50]))
                continue

            # 10.6 无码视频跳过（GUI开关控制，默认不勾选=不爬取无码）
            if cn_type == "无码破解" and not self.crawl_allow_uc.get():
                self._log("[无码] [SKIP] 跳过无码视频（未开启无码爬取开关）| {} | 番号: {}".format(next_url, fanhao))
                self.crawl_stats["uc_skip"] += 1
                _record_crawled(post_id, "uc_skip", "无码视频: {}".format(fanhao[:50]))
                continue

            # 11. 写磁力文件
            try:
                day_name = time.strftime("%Y-%m-%d")
                os.makedirs("./output/magnet", exist_ok=True)
                with open("./output/magnet/{}-magnet.txt".format(day_name), "a", encoding="utf-8") as f:
                    if "-UC" not in fanhao:
                        if not judge_performer(performer):
                            f.write(mag[0] + "\n")
                        else:
                            self._log("[黑名单] [SKIP] 演员在黑名单，跳过磁力写入 | {} | 演员: {}".format(next_url, performer))
                    else:
                        self._log("[无码] [SKIP] 跳过磁力写入 | {} | 番号: {}".format(next_url, fanhao))
            except Exception as e:
                self._log("[磁力] 写入磁力文件失败 | {} | 错误: {}".format(next_url, e))

            # 12. 判断已存在（按 designation 查重，同番号只保留一条）
            existing = judge_current_film_is_exist(designation)
            if existing:
                existing_key, existing_magnet, existing_extra = existing
                # 磁力不同时，合并到 magnet_extra 字段
                if mag[0] != existing_magnet:
                    extra_entry = "[{}] {}|||{}".format(mosaic, fanhao, mag[0])
                    new_extra = (existing_extra + "\n" + extra_entry) if existing_extra else extra_entry
                    link_db_cmd("UPDATE av SET magnet_extra = ? WHERE numbers_name = ?", (new_extra, existing_key))
                    self._log("[已存在] [合并磁力] 额外磁力已保存到 magnet_extra | {} | 番号: {} | 码制: {}".format(next_url, designation, mosaic))
                    _record_crawled(post_id, "exist_merge", "已存在(合并磁力): {}".format(designation[:50]))
                else:
                    self._log("[已存在] [SKIP] 磁力相同，跳过 | {} | 番号: {}".format(next_url, designation))
                    _record_crawled(post_id, "exist", "已存在: {}".format(designation[:50]))
                self.crawl_stats["exist"] += 1
                continue

            # 13. 保存源文件
            try:
                os.makedirs("./output/高清中文字幕网页源文件", exist_ok=True)
                with open("./output/高清中文字幕网页源文件/{}.txt".format(fanhao), "w", encoding="utf-8") as f:
                    f.write(html)
            except Exception as e:
                self._log("[源文件] 保存失败 | {} | 错误: {}".format(next_url, e))

            # 14. 写数据库
            try:
                os.makedirs("./output", exist_ok=True)
                with open("./output/磁力链接.txt", "a", encoding="utf-8") as f:
                    out = title + "\n" + mag[0] + "\n"
                    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
                    db_params = [fanhao, title, mag[0], hot_num, performer, size, mosaic, view, reply, designation, film_name, now_str, now_str]
                    link_db_cmd(
                        "INSERT INTO av (numbers_name, name, magnet, hot_num, performer, size, mosaic, view, reply, designation, film_name, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        db_params,
                    )
                    f.write(out)
                    self._log("[NEW] 入库成功 | {}".format(next_url))
                    self._log("  +---- 入库参数 -----------------------------------------------------------")
                    self._log("  | numbers_name = {}".format(fanhao))
                    self._log("  | name(title)  = {}".format(title[:80]))
                    self._log("  | magnet       = {}".format(mag[0]))
                    self._log("  | hot_num      = {}".format(hot_num))
                    self._log("  | performer    = {}".format(performer))
                    self._log("  | size         = {}".format(size))
                    self._log("  | mosaic       = {}".format(mosaic))
                    self._log("  | view/reply   = {}/{}".format(view, reply))
                    self._log("  | designation  = {}".format(designation))
                    self._log("  | film_name    = {}".format(film_name[:60]))
                    self._log("  +-------------------------------------------------------------------------")
                    self.crawl_stats["new"] += 1
                    _record_crawled(post_id, "new", "新增入库: {}".format(designation[:50]))
            except sqlite3.IntegrityError:
                # 主键冲突（多线程竞态），尝试合并磁力
                existing = judge_current_film_is_exist(designation)
                if existing:
                    existing_key, existing_magnet, existing_extra = existing
                    if mag[0] != existing_magnet:
                        extra_entry = "[{}] {}|||{}".format(mosaic, fanhao, mag[0])
                        new_extra = (existing_extra + "\n" + extra_entry) if existing_extra else extra_entry
                        link_db_cmd("UPDATE av SET magnet_extra = ? WHERE numbers_name = ?", (new_extra, existing_key))
                        self._log("[DUP-MERGE] 合并磁力 | {} | 番号: {}".format(next_url, designation))
                        _record_crawled(post_id, "dup_merge", "主键冲突(合并磁力): {}".format(designation[:50]))
                    else:
                        self._log("[DUP] 磁力相同，跳过 | {} | 番号: {}".format(next_url, designation))
                        _record_crawled(post_id, "dup", "主键冲突(磁力相同): {}".format(designation[:50]))
                else:
                    self._log("[DUP] 数据库已有 | {} | 番号: {}".format(next_url, fanhao))
                    _record_crawled(post_id, "dup_exist", "主键冲突(已有): {}".format(fanhao[:50]))
                self.crawl_stats["exist"] += 1
            except UnicodeEncodeError:
                self._log("[编码异常] [FAIL] | {} | 标题: {}".format(next_url, title[:40]))
                try:
                    os.makedirs("./output/异常影片", exist_ok=True)
                    with open("./output/异常影片/{}.txt".format(fanhao), "w", encoding="utf-8") as f:
                        f.write(html)
                except Exception:
                    pass
                self.crawl_stats["other"] += 1
                _record_crawled(post_id, "unicode_error", "编码异常: {}".format(title[:40]))
            except Exception as e:
                self._log("[DB错误] [FAIL] 写入失败 | {} | 番号={} | 错误: {}".format(next_url, fanhao, e))
                self.crawl_stats["other"] += 1
                _record_crawled(post_id, "db_error", "DB错误: {}".format(str(e)[:50]))

        self._log("[{}] 完成，处理了 {} 个帖子".format(thread_id, processed))

    def _classify_page_type(self, html):
        """精确分类页面类型，返回 PAGE_xxx 常量

        核心原则：只有 safe 反爬验证页才算真正的 Cookie 失效需要停止！
        其他异常页面（登录页、删帖、短页面）全部跳过即可。

        返回值:
            PAGE_NORMAL          - 正常帖子页面
            PAGE_LOGIN_REQUIRED  - 需要登录的帖子（权限不足）
            PAGE_DELETED        - 删帖/不存在/审核中
            PAGE_SAFE_BLOCK     - safe反爬验证 = 真正的Cookie失效（🛑停止爬取）
            PAGE_UNKNOWN_SHORT   - 过短无法判断
        """
        if not html:
            return PAGE_UNKNOWN_SHORT

        # ✅ 正常帖子特征 → 直接返回正常
        # 包含 Discuz 帖子列表区域或帖子内容区域
        if "postlist" in html or 'id="post_' in html or "ajaxdialog" in html:
            return PAGE_NORMAL
        # 包含磁力链接格式 → 正常帖子内容
        if "magnet:?xt=urn:btih:" in html:
            return PAGE_NORMAL

        # 🛑 safe验证页 → 这是真正的Cookie失效！（~861字节，随机人名title，含 safeid + mainv2.js）
        if self._is_safe_page(html):
            return PAGE_SAFE_BLOCK

        # ⚠️ 删帖/不存在提示 → 跳过即可（必须在 id="ct" 检查之前！
        #   因为 Discuz 的删帖/权限提示页也包含 id="ct" 和 viewthread）
        delete_signs = [
            "指定的主题不存在",
            "已被删除",
            "正在被审核",
            "不存在或已被删除",
        ]
        for sign in delete_signs:
            if sign in html:
                return PAGE_DELETED

        # 包含 Discuz 典型帖子 DOM 结构（此时已排除删帖页，可安全判定为正常）
        if 'id="ct"' in html and ("viewthread" in html or "mod=viewthread" in html):
            return PAGE_NORMAL

        # ⚠️ 需要登录的帖子 / 权限不足页面 → 跳过即可
        title = self._extract_title(html)
        login_signs = ["member.php?mod=logging", "请先登录", "您需要登录", "loginform"]
        has_login_signs = any(s in html for s in login_signs)

        if has_login_signs and (title == "提示信息" or title.startswith("提示信息")):
            # 进一步区分是"删帖提示"还是"需要登录"
            if any(s in html for s in delete_signs):
                return PAGE_DELETED
            return PAGE_LOGIN_REQUIRED

        # 其他情况根据 title 判断
        if title == "提示信息" or title.startswith("提示信息"):
            # 没有明确的删帖文字，但有登录特征 → 归类为需登录
            if has_login_signs:
                return PAGE_LOGIN_REQUIRED
            return PAGE_DELETED  # 默认归为删帖

        # 服务器错误
        if "502 Bad Gateway" in title or "503 Service" in title:
            return PAGE_DELETED

        # 页面过短但没匹配到任何特征
        if len(html) < 500:
            return PAGE_UNKNOWN_SHORT

        return PAGE_NORMAL  # 兜底：默认当正常处理

    def _extract_title(self, html):
        """从 HTML 中提取 <title> 标签内容"""
        pos1 = html.find("<title>")
        pos2 = html.find("</title>")
        if pos1 != -1 and pos2 != -1:
            return html[pos1 + 7:pos2].strip()
        return ""

    def _is_login_page(self, html):
        """兼容接口：保持向后兼容

        内部调用 _classify_page_type()，将非正常页面统一视为"登录页"。
        新代码应优先使用 _classify_page_type() 获取更精确的分类结果。

        注意：PAGE_DELETED 和 PAGE_LOGIN_REQUIRED 在此接口中返回 True，
              但调用处应使用 _classify_page_type() 来区分这两种情况，
              避免将删帖/权限不足误判为 Cookie 失效。
        """
        page_type = self._classify_page_type(html)
        # safe_block、deleted、login_required、unknown_short 都算"非正常"
        return page_type != PAGE_NORMAL

    @staticmethod
    def _is_safe_page(html):
        """检测是否为论坛反爬 safe 验证页（JS验证页）。
        特征：页面短小，含 static/safe/js/ 和 safeid 变量，title为随机人名。
        这种页面不是登录页也不是正常帖子，是反爬拦截。"""
        if not html:
            return False
        # 核心特征：safe JS 验证脚本
        if "static/safe/js/" in html and "safeid" in html:
            return True
        # 辅助特征：页面很短 + mainv2.js
        if "mainv2.js" in html and len(html) < 2000:
            return True
        return False

    def _report_cookie_invalid(self, thread_id, next_url, reason="login_page"):
        """报告Cookie失效，连续达到阈值则终止所有线程

        reason: login_page / safe_page / short_page

        【交叉验证机制】多线程并发时，个别线程遇到坏帖子(404/删帖/权限不足)
        可能被 _is_login_page() 误判为登录页。在判定Cookie真正失效前，检查最近
        是否有其他线程成功处理过帖子：
        - 如果在 _cookie_invalid_window(10秒) 内有任意线程成功 → 说明Cookie有效，
          这只是个别坏帖子，不累加计数（或仅记录警告），避免误判终止爬取
        - 如果超过窗口期没有任何线程成功 → 可能是真的Cookie失效，按原逻辑计数
        """
        # 交叉验证：检查最近是否有其他线程成功处理帖子
        need_cross_check = (reason in ("login_page", "short_page"))
        if need_cross_check:
            with self._last_success_time_lock:
                last_success = self._last_success_time
            elapsed_since_success = time.time() - last_success

            if elapsed_since_success < self._cookie_invalid_window:
                # 窗口期内有其他线程成功 → Cookie有效，这是个别坏帖子，不计入失效计数
                self._log("[Cookie误判防护] {} | {} | 距上次成功仅{:.1f}秒，跳过Cookie失效计数".format(
                    thread_id, next_url, elapsed_since_success))
                return  # 不累加计数，不触发终止

        with self._cookie_invalid_lock:
            self._cookie_invalid_count += 1
            count = self._cookie_invalid_count

        reason_text = {
            "login_page": "遇到登录页",
            "safe_page": "被反爬safe页拦截",
            "short_page": "页面异常过短",
        }.get(reason, "遇到异常页面")

        if count >= self._cookie_invalid_threshold:
            self._log("[Cookie无效] 连续{}次{}，判定Cookie已失效！终止爬取".format(count, reason_text))
            self.crawl_running = False  # 通知所有线程停止
            self._crawl_stop_reason = "cookie_invalid"
        else:
            self._log("[Cookie可疑] 第{}次{} | {} | 继续观察...".format(count, reason_text, next_url))

    def _update_progress(self, pct, done, total):
        """在主线程更新进度条（由 root.after 调用）"""
        self.crawl_progress["value"] = pct
        self.crawl_progress_label.set("{}/{} ({}%)".format(done, total, pct))

    def _crawl_done(self):
        self._crawl_live = False   # 停止实时日志镜像，避免冲掉统计报告
        self.btn_crawl_start.config(state=tk.NORMAL)
        self.btn_offline_crawl.config(state=tk.NORMAL)
        self.btn_crawl_stop.config(state=tk.DISABLED)
        self.crawl_status.set("就绪")
        self.crawl_progress["value"] = 100
        self.crawl_progress_label.set("{}/{} (100%)".format(self._crawl_processed, self._crawl_total))

        # 写入爬取统计区域
        self.crawl_result.config(state=tk.NORMAL)
        self.crawl_result.delete(1.0, tk.END)
        total = sum(self.crawl_stats.values())
        stats_text = (
            "=" * 50 + "\n"
            "爬取统计报告\n"
            "=" * 50 + "\n"
            "处理总数:       {}\n"
            "新增入库:       {}\n"
            "跳过(已存在):   {}\n"
            "跳过(非中文):   {}\n"
            "跳过(无磁力):   {}\n"
            "请求失败:       {}\n"
            "其他跳过:       {}\n"
            "=" * 50 + "\n"
            "时间: {}\n"
        ).format(
            total,
            self.crawl_stats["new"],
            self.crawl_stats["exist"],
            self.crawl_stats["non_cn"],
            self.crawl_stats["no_magnet"],
            self.crawl_stats["fail"],
            self.crawl_stats["other"],
            time.strftime("%Y-%m-%d %H:%M:%S"),
        )
        self.crawl_result.insert(tk.END, stats_text)
        self.crawl_result.config(state=tk.DISABLED)

    # ================================================================
    #  离线爬取：爬取帖子并下载所有资源，保存为可本地浏览的完整网页
    # ================================================================

    # 离线爬取保留分区白名单
    _KEEP_SECTIONS = {
        "高清中文字幕", "综合讨论区", "其他", "TXT小说下载",
        "武侠虚幻", "激情都市", "青春校园", "原创小说", "卡通动漫",
    }

    # 离线网页根目录
    _OFFLINE_ROOT = os.path.join(".", "output", "离线网页")
    _OFFLINE_RES = os.path.join(".", "output", "离线网页", "_res")
    _OFFLINE_DL_JSON = os.path.join(".", "output", "离线网页", "_downloaded.json")
    _OFFLINE_SRC_ROOT = os.path.join(".", "output", "高清中文字幕网页源文件")

    # 普通爬取已爬取记录（JSON文件，支持断点续爬）
    _CRAWLED_JSON_PATH = os.path.join(".", "output", "crawled.json")

    def _load_crawled_json(self):
        """加载普通爬取已爬取记录

        Returns:
            dict: {post_id_str: {status, reason, time}} 格式的字典
                  文件不存在或读取失败时返回空字典
        """
        with self._crawled_lock:
            try:
                if os.path.exists(self._CRAWLED_JSON_PATH):
                    with open(self._CRAWLED_JSON_PATH, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        return data if isinstance(data, dict) else {}
                return {}
            except Exception:
                return {}

    def _save_crawled_json(self, crawled_data):
        """保存普通爬取已爬取记录到JSON文件

        Args:
            crawled_data: {post_id_str: {status, reason, time}} 格式的字典
        """
        with self._crawled_lock:
            try:
                os.makedirs(os.path.dirname(self._CRAWLED_JSON_PATH), exist_ok=True)
                with open(self._CRAWLED_JSON_PATH, "w", encoding="utf-8") as f:
                    json.dump(crawled_data, f, ensure_ascii=False, indent=2)
            except Exception as e:
                self._log("[已爬取] 保存记录失败：{}".format(e))

    @staticmethod
    def _sanitize_dirname(name):
        """清理目录名中的非法字符（Windows + Unicode 特殊字符），并截断到合理长度"""
        # Windows 非法字符: \ / : * ? " < > |
        # Unicode 特殊字符: ❤️ ￥ ~ 等表情符号和符号（保留中文、英文、数字、常用标点）
        cleaned = re.sub(r'[\\/:*?"<>|]', '', name)
        # 去掉 emoji 和特殊 Unicode 符号（保留 CJK、ASCII 可打印字符、常用标点、空格）
        # 注意: []内需要用\\s，因为raw string中\s不会被解释为转义
        cleaned = re.sub(r'[^\w\u4e00-\u9fff\-_.()\[\]{}，。！？、；：""''《》【】\\s]', '', cleaned)
        # 清理多余空白
        cleaned = re.sub(r'\s+', ' ', cleaned).strip().strip('.')
        return cleaned[:80] if len(cleaned) > 80 else cleaned

    @staticmethod
    def _extract_title_summary(title, max_len=30):
        """从标题中提取摘要用于目录名，截断到 max_len 字符"""
        # 去除 HTML 实体和多余空白
        summary = title.replace("&nbsp;", " ").strip()
        summary = re.sub(r'\s+', ' ', summary)
        if len(summary) > max_len:
            summary = summary[:max_len]
        return summary

    def _start_offline_crawl(self):
        """启动离线爬取：爬取帖子并下载所有资源，保存为可本地浏览的完整网页"""
        try:
            begin = int(self.offline_crawl_begin.get())
            end = int(self.offline_crawl_end.get())
            threads = int(self.crawl_threads.get())
        except ValueError:
            messagebox.showerror("输入错误", "帖号和线程数必须为整数")
            return

        if begin >= end:
            messagebox.showerror("输入错误", "起始帖号必须小于结束帖号")
            return

        try:
            offline_concurrent = int(self.offline_concurrent.get())
        except ValueError:
            offline_concurrent = 1
        offline_concurrent = max(1, min(offline_concurrent, 4))

        # [FIX 2026-12-04] 离线爬取参数同样即时落盘
        self._save_config_now("开始离线爬取")

        self.crawl_running = True
        self._crawl_stop_reason = ""
        self._crawl_verify_post_id = begin
        self.crawl_stats = {"fail": 0, "other": 0, "offline_saved": 0}
        self._cookie_invalid_count = 0
        self._last_success_time = 0
        self._crawl_processed = 0
        self._crawl_total = end - begin
        self.btn_crawl_start.config(state=tk.DISABLED)
        self.btn_offline_crawl.config(state=tk.DISABLED)
        self.btn_crawl_stop.config(state=tk.NORMAL)
        self.crawl_status.set("离线爬取中...")
        self.crawl_progress["value"] = 0
        self.crawl_progress_label.set("0/{}".format(self._crawl_total))

        self._crawl_live = True
        self.crawl_result.config(state=tk.NORMAL)
        self.crawl_result.delete(1.0, tk.END)
        self.crawl_result.insert(tk.END,
            "离线爬取中…  逐帖实时日志同步显示于本区\n"
            "完整历史见下方「运行日志」区；结束后本区显示统计报告\n")
        self.crawl_result.config(state=tk.DISABLED)

        t = threading.Thread(
            target=self._offline_crawl_worker,
            args=(begin, end, offline_concurrent),
            daemon=True,
        )
        t.start()

    def _offline_crawl_worker(self, begin, end, concurrent_pages):
        """离线爬取工作线程：并发下载帖子页面及所有资源，保存为本地网页"""
        # 自动去除协议前缀（防止 https://https:// 重复）
        base = self.base_url.get().strip().rstrip("/")
        if base.startswith("http://") or base.startswith("https://"):
            base = re.sub(r"^https?://", "", base, count=1)
        total = end - begin
        self._log("[离线] 开始离线爬取：{} - {}，共 {} 个帖子，并发页数：{}".format(
            begin, end, total, concurrent_pages))

        # 读取 Cookie
        try:
            cookie = parse_cookie_file(self.cookie_path.get())
            self._log("[离线] Cookie 读取成功，共 {} 条".format(len(cookie)))
        except Exception as e:
            self._log("[离线] 读取 Cookie 失败：{}".format(e))
            self.root.after(0, self._offline_crawl_done)
            return

        # 预验证 Cookie
        self._log("[离线] 正在验证 Cookie 有效性...")
        try:
            test_url = "https://{}/thread-{}-1-1.html".format(base, begin)
            test_html = get_url_txt(test_url, cookie)
            test_type = self._classify_page_type(test_html)
            if test_type == PAGE_SAFE_BLOCK:
                self._log("[离线] Cookie无效！测试页面返回safe验证页，请更新Cookie后重试")
                self._crawl_stop_reason = "cookie_invalid"
                self.root.after(0, self._offline_crawl_done)
                return
            self._last_success_time = time.time()
            self._log("[离线] Cookie 验证通过")
        except Exception as e:
            self._log("[离线] Cookie验证请求失败：{}，将继续尝试".format(e))

        # 加载已下载记录（去重）
        downloaded = {}
        try:
            if os.path.exists(self._OFFLINE_DL_JSON):
                with open(self._OFFLINE_DL_JSON, "r", encoding="utf-8") as f:
                    downloaded = json.load(f)
            self._log("[离线] 已加载 {} 条下载记录".format(len(downloaded)))
        except Exception:
            downloaded = {}

        # 确保目录存在
        os.makedirs(self._OFFLINE_ROOT, exist_ok=True)
        os.makedirs(self._OFFLINE_RES, exist_ok=True)
        os.makedirs(self._OFFLINE_SRC_ROOT, exist_ok=True)

        # [FIX 2026-12-04] 重置网络熔断计数
        with self._net_fail_lock:
            self._net_fail_count = 0

        # 构建待处理帖子列表（跳过已保存的）
        all_ids = list(range(begin, end))
        pending_ids = [pid for pid in all_ids if str(pid) not in downloaded or downloaded[str(pid)].get("status") != "saved"]
        skipped_count = len(all_ids) - len(pending_ids)
        if skipped_count > 0:
            self._log("[离线] 跳过已保存的 {} 个帖子".format(skipped_count))

        # 按并发页数分批处理
        batch_size = concurrent_pages
        batches = [pending_ids[i:i + batch_size] for i in range(0, len(pending_ids), batch_size)]

        # 并发进度跟踪
        worker_status = {}  # {worker_idx: {"current": pid, "status": "...", "done": N}}
        last_heartbeat = time.time()

        for batch_idx, batch in enumerate(batches):
            if not self.crawl_running:
                self._log("[离线] 爬取被用户中断")
                break

            if self._crawl_stop_reason == "cookie_invalid":
                self._log("[离线] Cookie失效，终止爬取")
                break

            if self._crawl_stop_reason == "network_dead":
                self._log("[离线] 网络熔断，终止爬取")
                break

            # 使用 ThreadPoolExecutor 并发处理当前批次
            with ThreadPoolExecutor(max_workers=concurrent_pages) as executor:
                futures = {}
                for w_idx, post_id in enumerate(batch):
                    future = executor.submit(
                        self._offline_process_post,
                        post_id, base, cookie, downloaded,
                    )
                    futures[future] = post_id
                    worker_status[w_idx] = {"current": post_id, "status": "processing", "done": 0}

                for future in as_completed(futures):
                    post_id = futures[future]
                    try:
                        future.result()
                    except Exception as e:
                        self._log("[离线] post={} 处理异常: {}".format(post_id, e))

                    # 更新进度
                    with self._crawl_processed_lock:
                        self._crawl_processed += 1
                        done = self._crawl_processed
                        tot = self._crawl_total
                    pct = done * 100 // tot if tot > 0 else 0
                    self.root.after(0, self._update_progress, pct, done, tot)

            # 保存下载记录（每批次后持久化）
            with self._offline_dl_lock:
                try:
                    with open(self._OFFLINE_DL_JSON, "w", encoding="utf-8") as f:
                        json.dump(downloaded, f, ensure_ascii=False, indent=2)
                except Exception as e:
                    self._log("[离线] 保存下载记录失败: {}".format(e))

            # 心跳汇报（并发>1时，每30秒输出一次进度摘要）
            if concurrent_pages > 1 and time.time() - last_heartbeat > 30:
                last_heartbeat = time.time()
                with self._crawl_processed_lock:
                    done = self._crawl_processed
                    tot = self._crawl_total
                self._log("[离线] 心跳 | 进度: {}/{} ({}%) | 已保存: {}".format(
                    done, tot, done * 100 // tot if tot > 0 else 0,
                    self.crawl_stats.get("offline_saved", 0)))

        # 最终保存下载记录
        with self._offline_dl_lock:
            try:
                with open(self._OFFLINE_DL_JSON, "w", encoding="utf-8") as f:
                    json.dump(downloaded, f, ensure_ascii=False, indent=2)
            except Exception:
                pass

        # 生成全量索引
        try:
            self._generate_offline_index()
            self._log("[离线] 主页/分区页已生成")
        except Exception as e:
            self._log("[离线] 生成索引失败: {}".format(e))

        # 输出统计
        self._log("=" * 50)
        if self._crawl_stop_reason == "network_dead":
            self._log("[离线][网络熔断] 连续 {} 次请求失败，目标站点不可达！".format(self._net_fail_threshold))
            self._log("[离线][网络熔断] 请检查代理/节点/域名后重跑，失败的帖子未标记已保存，会自动续爬")
        elif self._crawl_stop_reason == "cookie_invalid":
            self._log("[离线] Cookie失效，爬取终止！")
        elif not self.crawl_running:
            self._log("[离线] 用户手动停止")
        else:
            self._log("[离线] 爬取完成！")
        self._log("[离线] 已保存: {} | 请求失败: {} | 跳过(无效/非白名单): {}".format(
            self.crawl_stats.get("offline_saved", 0),
            self.crawl_stats.get("fail", 0),
            self.crawl_stats.get("other", 0),
        ))
        self._log("[离线] 进度: {}/{}".format(self._crawl_processed, self._crawl_total))

        self.root.after(0, self._offline_crawl_done)

    def _offline_process_post(self, post_id, base, cookie, downloaded):
        """处理单个离线帖子：请求页面 → 验证 → 提取信息 → 下载资源 → 改写HTML → 保存"""
        pid_str = str(post_id)
        thread_id = threading.current_thread().name

        if not self.crawl_running:
            return

        url = "https://{}/thread-{}-1-1.html".format(base, post_id)

        # 1. 请求页面
        try:
            html = get_url_txt(url, cookie)
        except Exception as e:
            self._log("[离线][{}] post={} 请求失败: {}".format(thread_id, post_id, e))
            self.crawl_stats["fail"] += 1
            # [FIX 2026-12-04] 网络熔断 + 失败不写入 _downloaded.json
            with self._net_fail_lock:
                self._net_fail_count += 1
                net_dead = self._net_fail_count >= self._net_fail_threshold
            if net_dead:
                self.crawl_running = False
                self._crawl_stop_reason = "network_dead"
                self._log("[离线][{}] [熔断] 连续 {} 次请求失败，目标站点不可达（检查代理/节点/域名），自动停止".format(
                    thread_id, self._net_fail_threshold))
            return
        else:
            # 任何成功响应都证明传输层可达，清零网络失败计数
            with self._net_fail_lock:
                self._net_fail_count = 0

        # 2. 检查页面有效性（使用精确分类器区分不同异常类型）
        # 核心原则：只有 safe 反爬验证页才算真正的 Cookie 失效！
        page_type = self._classify_page_type(html)

        if page_type == PAGE_SAFE_BLOCK:
            # 🛑 真正的 Cookie 失效！safe反爬验证页
            self._log("[离线][{}] post={} Cookie失效（safe验证页）".format(thread_id, post_id))
            with self._cookie_invalid_lock:
                self._cookie_invalid_count += 1
                if self._cookie_invalid_count >= self._cookie_invalid_threshold:
                    self.crawl_running = False
                    self._crawl_stop_reason = "cookie_invalid"
            self.crawl_stats["other"] += 1
            with self._offline_dl_lock:
                downloaded[pid_str] = {"name": "", "section": "", "date": "", "status": "invalid", "skip_reason": "safe_page"}
            return

        if page_type == PAGE_DELETED:
            # ⏭️ 帖子已删除/不存在 → 跳过，不计入Cookie失效计数
            self._log("[离线][{}] post={} 帖子已删除或不存在，跳过".format(thread_id, post_id))
            self.crawl_stats["other"] += 1
            with self._offline_dl_lock:
                downloaded[pid_str] = {"name": "", "section": "", "date": "", "status": "invalid", "skip_reason": "deleted"}
            return

        if page_type == PAGE_LOGIN_REQUIRED:
            # ⏭️ 需要登录 → 跳过，不计入Cookie失效计数
            self._log("[离线][{}] post={} 需要登录才能访问，跳过".format(thread_id, post_id))
            self.crawl_stats["other"] += 1
            with self._offline_dl_lock:
                downloaded[pid_str] = {"name": "", "section": "", "date": "", "status": "invalid", "skip_reason": "login_required"}
            return

        if page_type == PAGE_UNKNOWN_SHORT:
            # ⏭️ 页面过短 → 跳过，不计入Cookie失效计数
            self._log("[离线][{}] post={} 页面无效（仅{}字节）".format(thread_id, post_id, len(html)))
            self.crawl_stats["other"] += 1
            with self._offline_dl_lock:
                downloaded[pid_str] = {"name": "", "section": "", "date": "", "status": "invalid", "skip_reason": "page_too_short"}
            return

        # 页面有效（通过 _classify_page_type 检查），重置 Cookie 失效计数和 safe 页计数
        # 网络失败计数已在请求成功处清零（见 get_url_txt 的 else 分支）
        with self._cookie_invalid_lock:
            self._cookie_invalid_count = 0
        with self._safe_page_lock:
            self._safe_page_count = 0

        # 3. Cookie二次验证：距上次成功超过60秒则验证
        now = time.time()
        with self._last_success_time_lock:
            last_success = self._last_success_time
        if self._crawl_verify_post_id and now - last_success > 60:
            verify_url = "https://{}/thread-{}-1-1.html".format(base, self._crawl_verify_post_id)
            try:
                verify_html = get_url_txt(verify_url, cookie)
                verify_type = self._classify_page_type(verify_html)
                if verify_type == PAGE_SAFE_BLOCK:  # 只有 safe 页才算 Cookie 失效
                    self._log("[离线][{}] Cookie二次验证失败（safe页）！终止爬取".format(thread_id))
                    self.crawl_running = False
                    self._crawl_stop_reason = "cookie_invalid"
                    with self._offline_dl_lock:
                        downloaded[pid_str] = {"name": "", "section": "", "date": "", "status": "invalid", "skip_reason": "cookie_verify_fail"}
                    return
                # 其他异常类型（deleted/login_required/unknown_short）不计入Cookie失效
                with self._last_success_time_lock:
                    self._last_success_time = time.time()
            except Exception:
                pass  # 验证请求失败不终止，继续

        with self._last_success_time_lock:
            self._last_success_time = time.time()

        # 4. 提取标题 → page_name
        pos1 = html.find("<title>")
        pos2 = html.find("</title>")
        title = ""
        if pos1 != -1 and pos2 != -1:
            title = html[pos1 + 7:pos2].strip()

        # 尝试从标题提取番号
        fanhao = ""
        cleaned_title = title
        prefix_tags = ["[中文字幕]", "[无码]", "[高清]", "[原档]", "[破解]", "[字幕]", "[无码破解]", "[FC2]"]
        for tag in prefix_tags:
            if cleaned_title.startswith(tag):
                cleaned_title = cleaned_title[len(tag):].strip()

        bracket_pos = cleaned_title.find("[")
        if bracket_pos == -1:
            fanhao = cleaned_title.split(" - ")[0].strip()
        else:
            fanhao = cleaned_title[:bracket_pos - 1].strip() if bracket_pos > 0 else cleaned_title.split(" - ")[0].strip()

        # 番号后缀
        if "无码破解" in title:
            fanhao += "-UC"
        elif "自译征用" in title or "自提征用" in title:
            fanhao += "-C"

        # 构建 page_name
        if fanhao and len(fanhao) <= 80:
            summary = self._extract_title_summary(title, 30)
            page_name = "post_{}_{}".format(post_id, fanhao)
            if summary:
                page_name += "_" + summary
        else:
            summary = self._extract_title_summary(title, 30)
            if summary:
                page_name = "post_{}_{}".format(post_id, summary)
            else:
                page_name = "post_{}".format(post_id)

        page_name = self._sanitize_dirname(page_name)

        # 5. 提取发布日期
        pub_date = "未知日期"
        # 格式1: 发表于 2026-03-19
        date_match = re.search(r'发表于\s*(\d{4}-\d{2}-\d{2})', html)
        if date_match:
            pub_date = date_match.group(1)
        else:
            # 格式2: title="2026-04-16"
            date_matches = re.findall(r'title="(\d{4}-\d{2}-\d{2})"', html)
            if date_matches:
                pub_date = date_matches[0]
        date_dir = self._sanitize_dirname(pub_date)

        # 6. 提取分区名（同时支持新老格式）
        # 注意：默认值用 "unknown" 而非 "其他"，避免提取失败时误入白名单
        section_name = "unknown"
        section_matches = re.findall(r'<a[^>]*href="forum\-\d+\-1\.html"[^>]*>([^<]+)</a>', html)
        if not section_matches:
            section_matches = re.findall(r'<a[^>]*href="forum\.php\?mod=forumdisplay[^"]*"[^>]*>([^<]+)</a>', html)
        for s in section_matches:
            if s != "返回列表":
                section_name = s
                break
        section_dir = self._sanitize_dirname(section_name.strip())

        # 7. 分区白名单过滤
        if section_name not in self._KEEP_SECTIONS:
            self._log("[离线][{}] post={} 跳过（分区不在白名单: {}）".format(thread_id, post_id, section_name))
            self.crawl_stats["other"] += 1
            with self._offline_dl_lock:
                downloaded[pid_str] = {
                    "name": page_name, "section": section_name, "date": pub_date,
                    "status": "skipped", "skip_reason": "section_not_in_whitelist",
                }
            return

        # 7.5 欧美片过滤（在下载资源前拦截，避免浪费带宽和磁盘空间）
        # 用标题和番号分别判断，任一命中即跳过
        designation_for_check = fanhao
        # 去掉 -C / -UC 后缀
        if designation_for_check.endswith("-UC"):
            designation_for_check = designation_for_check[:-3]
        elif designation_for_check.endswith("-C"):
            designation_for_check = designation_for_check[:-2]
        if is_western_designation(designation_for_check) or is_western_designation(title):
            self._log("[离线][{}] post={} 跳过（欧美片: {}）".format(thread_id, post_id, designation_for_check[:50]))
            self.crawl_stats["other"] += 1
            with self._offline_dl_lock:
                downloaded[pid_str] = {
                    "name": page_name, "section": section_name, "date": pub_date,
                    "status": "skipped", "skip_reason": "western_video",
                }
            return

        # 8. 创建帖子目录
        post_dir = os.path.join(self._OFFLINE_ROOT, section_dir, date_dir, page_name)
        os.makedirs(post_dir, exist_ok=True)

        # 9. 下载帖子图片（zoomfile + src，带Referer防盗链）
        img_urls = set()
        for m in re.finditer(r'(?:zoomfile|file|src)\s*=\s*["\']([^"\']+\.(?:jpg|jpeg|png|gif|webp|bmp))', html, re.IGNORECASE):
            img_urls.add(m.group(1))

        # 过滤掉 data: URI 和空值
        img_urls = {u for u in img_urls if u and not u.startswith("data:")}

        downloaded_imgs = {}  # {原始URL: 本地相对路径}

        def _download_single_img(img_url):
            """下载单张图片，返回 (原始URL, 本地文件名) 或 None"""
            try:
                # 补全 URL
                if img_url.startswith("//"):
                    full_url = "https:" + img_url
                elif img_url.startswith("/"):
                    full_url = "https://" + base + img_url
                elif img_url.startswith("http"):
                    full_url = img_url
                else:
                    full_url = "https://" + base + "/" + img_url

                # 文件名用 basename
                parsed = urlparse(full_url)
                img_filename = os.path.basename(parsed.path)
                if not img_filename:
                    img_filename = "img_{}.jpg".format(hash(img_url) % 100000)

                img_local_path = os.path.join(post_dir, img_filename)
                if os.path.exists(img_local_path):
                    return (img_url, img_filename)

                resp = requests.get(
                    full_url,
                    headers={"Referer": "https://" + base, "User-Agent": HEADERS["User-Agent"]},
                    timeout=(5, 15),
                )
                if resp.status_code == 200 and len(resp.content) > 0:
                    with open(img_local_path, "wb") as f:
                        f.write(resp.content)
                    return (img_url, img_filename)
            except Exception:
                pass
            return None

        if img_urls:
            with ThreadPoolExecutor(max_workers=4) as img_executor:
                img_futures = {img_executor.submit(_download_single_img, u): u for u in img_urls}
                for future in as_completed(img_futures):
                    result = future.result()
                    if result:
                        downloaded_imgs[result[0]] = result[1]

        # 10. 下载 CSS/JS 到共享目录
        # 正则匹配 .css/.js（含 ?query 后缀），排除 data: URI
        css_js_urls = set()
        for m in re.finditer(r'(?:href|src)\s*=\s*["\']([^"\']+\.(?:css|js)(?:\?[^"\']*)?)', html, re.IGNORECASE):
            css_js_urls.add(m.group(1))

        css_js_urls = {u for u in css_js_urls if u and not u.startswith("data:")}

        downloaded_res = {}  # {原始URL: 本地文件名}

        for res_url in css_js_urls:
            try:
                if res_url.startswith("//"):
                    full_url = "https:" + res_url
                elif res_url.startswith("/"):
                    full_url = "https://" + base + res_url
                elif res_url.startswith("http"):
                    full_url = res_url
                else:
                    full_url = "https://" + base + "/" + res_url

                parsed = urlparse(full_url)
                res_filename = os.path.basename(parsed.path)
                if not res_filename:
                    res_filename = "res_{}".format(hash(res_url) % 100000)

                res_local_path = os.path.join(self._OFFLINE_RES, res_filename)
                if not os.path.exists(res_local_path):
                    resp = requests.get(
                        full_url,
                        headers={"Referer": "https://" + base, "User-Agent": HEADERS["User-Agent"]},
                        timeout=(5, 15),
                    )
                    if resp.status_code == 200 and len(resp.content) > 0:
                        with open(res_local_path, "wb") as f:
                            f.write(resp.content)
                # 无论本次下载是否成功，只要文件已存在就加入改写映射
                if os.path.exists(res_local_path):
                    downloaded_res[res_url] = res_filename
            except Exception:
                pass

        # 额外：扫描 _res 目录，对 HTML 中引用但下载失败（文件名存在于 _res）的资源也做改写
        # 这能修复旧帖子重新爬取时因网络问题漏改写的情况
        try:
            existing_res_files = set(os.listdir(self._OFFLINE_RES))
        except Exception:
            existing_res_files = set()
        for res_url in list(css_js_urls):
            if res_url in downloaded_res:
                continue
            # 从URL中提取文件名（去掉query string）
            try:
                if res_url.startswith("//"):
                    full_url = "https:" + res_url
                elif res_url.startswith("/"):
                    full_url = "https://" + base + res_url
                elif res_url.startswith("http"):
                    full_url = res_url
                else:
                    full_url = "https://" + base + "/" + res_url
                parsed = urlparse(full_url)
                fname = os.path.basename(parsed.path)
                if fname and fname in existing_res_files:
                    downloaded_res[res_url] = fname
            except Exception:
                pass

        # 11. HTML改写
        rewritten_html = html

        # 删 <base href> 标签
        rewritten_html = re.sub(r'<base[^>]*href="[^"]*"[^>]*/?>', '', rewritten_html, flags=re.IGNORECASE)

        # 图片 src 改本地路径
        for orig_url, local_name in downloaded_imgs.items():
            # 构建从帖子目录到图片的相对路径（图片就在帖子目录内）
            local_rel = local_name
            # 替换所有出现该URL的 src/zoomfile/file 属性
            # 先转义URL中的正则特殊字符
            escaped_url = re.escape(orig_url)
            rewritten_html = re.sub(
                r'((?:zoomfile|file|src)\s*=\s*["\'])' + escaped_url + r'(["\'])',
                r'\g<1>' + local_rel + r'\g<2>',  # [FIX 2026-07-13] 使用 \g<> 避免 local_name 以数字开头时反向引用歧义（\1+222→被解析为\122）
                rewritten_html,
                flags=re.IGNORECASE,
            )

        # static/ 开头的路径补全为 https://{domain}/static/
        rewritten_html = re.sub(
            r'((?:href|src)\s*=\s*["\'])/?(static/)',
            r'\1https://' + base + r'/\2',
            rewritten_html,
            flags=re.IGNORECASE,
        )

        # CSS/JS 改相对路径 → ../../../_res/filename
        # 帖子目录: output/离线网页/{section}/{date}/{page_name}/index.html
        # _res 目录: output/离线网页/_res/
        # 相对路径: ../../../_res/（3层 ../）
        res_rel_prefix = "../../../_res/"
        for orig_url, local_name in downloaded_res.items():
            escaped_url = re.escape(orig_url)
            rewritten_html = re.sub(
                r'((?:href|src)\s*=\s*["\'])' + escaped_url + r'(["\'])',
                r'\g<1>' + res_rel_prefix + local_name + r'\g<2>',  # [FIX 2026-07-13] 同上，使用 \g<> 避免歧义
                rewritten_html,
                flags=re.IGNORECASE,
            )

        # 12. 保存 index.html
        index_path = os.path.join(post_dir, "index.html")
        try:
            with open(index_path, "w", encoding="utf-8") as f:
                f.write(rewritten_html)
        except Exception as e:
            self._log("[离线][{}] post={} 保存index.html失败: {}".format(thread_id, post_id, e))

        # 13. 同步保存源文件到 output/高清中文字幕网页源文件/{日期}/
        try:
            src_dir = os.path.join(self._OFFLINE_SRC_ROOT, date_dir)
            os.makedirs(src_dir, exist_ok=True)
            src_path = os.path.join(src_dir, "{}.txt".format(page_name))
            with open(src_path, "w", encoding="utf-8") as f:
                f.write(html)
        except Exception as e:
            self._log("[离线][{}] post={} 保存源文件失败: {}".format(thread_id, post_id, e))

        # 14. 调用 _offline_crawl_insert 同步入库
        try:
            self._offline_crawl_insert(html, page_name, post_id, url)
        except Exception as e:
            self._log("[离线][{}] post={} 入库异常: {}".format(thread_id, post_id, e))

        # 15. 记录到 _downloaded.json
        with self._offline_dl_lock:
            downloaded[pid_str] = {
                "name": page_name,
                "section": section_name,
                "date": pub_date,
                "status": "saved",
                "skip_reason": "",
            }

        self.crawl_stats["offline_saved"] = self.crawl_stats.get("offline_saved", 0) + 1
        self._log("[离线][{}] post={} 已保存 → {}/{}/{}/".format(
            thread_id, post_id, section_dir, date_dir, page_name))

        # 16. 增量更新主页 + 分区页 + 搜索数据
        try:
            self._update_offline_index(section_name, pub_date, page_name, post_dir, post_id)
        except Exception as e:
            self._log("[离线][{}] post={} 更新索引失败: {}".format(thread_id, post_id, e))

    def _offline_crawl_insert(self, html, page_name, post_id, url):
        """离线爬取入库逻辑：复用普通爬取的11步过滤，不符合条件的静默跳过"""
        thread_id = threading.current_thread().name

        # 1. 提取磁力链接
        mag = re.findall(r"magnet:\?xt=urn:btih:[a-zA-Z0-9]+", str(html))
        if not mag:
            return

        # 2. 提取标题
        pos1 = html.find("<title>")
        pos2 = html.find("</title>")
        if pos1 == -1 or pos2 == -1:
            return
        title = html[pos1 + 7:pos2]

        # 3. 番号判断
        cleaned_title = title
        prefix_tags = ["[中文字幕]", "[无码]", "[高清]", "[原档]", "[破解]", "[字幕]", "[无码破解]", "[FC2]"]
        for tag in prefix_tags:
            if cleaned_title.startswith(tag):
                cleaned_title = cleaned_title[len(tag):].strip()

        bracket_pos = cleaned_title.find("[")
        if bracket_pos == -1:
            fanhao = cleaned_title.split(" - ")[0].strip()
            if not fanhao:
                return
        else:
            fanhao = cleaned_title[:bracket_pos - 1].strip()

        if len(fanhao) > 80:
            return

        designation = fanhao
        cn_type = ""
        if "无码破解" in title:
            fanhao += "-UC"
            cn_type = "无码破解"
        elif "自译征用" in title:
            fanhao += "-C"
            cn_type = "自译征用"
        elif "自提征用" in title:
            fanhao += "-C"
            cn_type = "自提征用"
        else:
            # 非中文，跳过
            return

        # 4. 热度
        hot_num = 0
        try:
            hot_num = int(re.findall(r"热度: [0-9]+", html)[0][4:])
        except (IndexError, ValueError):
            pass

        # 5. 演员
        performer = self._extract_field(html, "出演女优", "unknown")
        if performer and performer != "unknown":
            if performer.strip().lower() in ("zzz", "zzz ", " zzz", "未知", "无"):
                performer = "unknown"
            else:
                performer = re.sub(r"^【[^】]*】[：:]\s*", "", performer)
                if not performer.startswith("【"):
                    performer = re.sub(r"【[^】]*】.*$", "", performer).strip()
                performer = re.sub(r'["\']?\s*/?>\s*$', '', performer).strip()
                performer = performer.lstrip("-").strip()
                performer = re.sub(r"[、，,\t　]", " ", performer)
                performer = performer.rstrip(".;。、,，/\\")
                performer = re.sub(r"\s+", " ", performer).strip()
                # ★ 溢出污染防御：检测并截断超长 / HTML 溢出 / 跨字段吞噬的 performer
                performer = self._clean_performer_overflow(performer)

        # 6. 大小
        size = self._extract_field(html, "影片容量", "unknown")

        # 7. 有码
        mosaic = self._extract_field(html, "是否有码", "unknown")
        if mosaic and mosaic != "unknown":
            mosaic_lower = mosaic.lower()
            if any(kw in mosaic_lower for kw in ("有码", "马赛克", "モザイク", "mosaic")):
                mosaic = "有码"
            elif any(kw in mosaic_lower for kw in ("无码", "無码", "無修正", "无修正", " uncensored", "破解")):
                mosaic = "无码"

        # 8. 查看/回复
        view, reply = 0, 0
        for line in html.splitlines():
            if "查看:" in line:
                ret = re.findall(r">[0-9]+<", line)
                if len(ret) >= 2:
                    view = int(ret[0][1:-1])
                    reply = int(ret[1][1:-1])

        # 9. 影片名称
        film_name = self._extract_field(html, "影片名称", "unknown")

        self._log("[离线+入库][{}] post={} | 番号={} | 类型={} | 演员={} | 热度={}".format(
            thread_id, post_id, fanhao, cn_type, performer[:30], hot_num))

        # 10. 写磁力文件
        try:
            day_name = time.strftime("%Y-%m-%d")
            os.makedirs("./output/magnet", exist_ok=True)
            with open("./output/magnet/{}-magnet.txt".format(day_name), "a", encoding="utf-8") as f:
                if "-UC" not in fanhao:
                    if not judge_performer(performer):
                        f.write(mag[0] + "\n")
        except Exception:
            pass

        # 11. 跳过欧美片
        if is_western_designation(designation):
            return

        # 12. 查重
        existing = judge_current_film_is_exist(designation)
        if existing:
            existing_key, existing_magnet, existing_extra = existing
            if mag[0] != existing_magnet:
                extra_entry = "[{}] {}|||{}".format(mosaic, fanhao, mag[0])
                new_extra = (existing_extra + "\n" + extra_entry) if existing_extra else extra_entry
                link_db_cmd("UPDATE av SET magnet_extra = ? WHERE numbers_name = ?", (new_extra, existing_key))
                self._log("[离线+入库][{}] post={} 合并磁力 | 番号={}".format(thread_id, post_id, designation))
            self.crawl_stats.setdefault("exist", 0)
            self.crawl_stats["exist"] += 1
            return

        # 13. 入库
        try:
            now_str = time.strftime("%Y-%m-%d %H:%M:%S")
            db_params = [fanhao, title, mag[0], hot_num, performer, size, mosaic, view, reply, designation, film_name, now_str, now_str]
            link_db_cmd(
                "INSERT INTO av (numbers_name, name, magnet, hot_num, performer, size, mosaic, view, reply, designation, film_name, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                db_params,
            )
            self._log("[离线+入库][{}] post={} 入库成功 | 番号={}".format(thread_id, post_id, fanhao))
            self.crawl_stats.setdefault("new", 0)
            self.crawl_stats["new"] += 1
        except sqlite3.IntegrityError:
            existing = judge_current_film_is_exist(designation)
            if existing:
                existing_key, existing_magnet, existing_extra = existing
                if mag[0] != existing_magnet:
                    extra_entry = "[{}] {}|||{}".format(mosaic, fanhao, mag[0])
                    new_extra = (existing_extra + "\n" + extra_entry) if existing_extra else extra_entry
                    link_db_cmd("UPDATE av SET magnet_extra = ? WHERE numbers_name = ?", (new_extra, existing_key))
            self.crawl_stats.setdefault("exist", 0)
            self.crawl_stats["exist"] += 1
        except Exception as e:
            self._log("[离线+入库][{}] post={} 入库失败: {}".format(thread_id, post_id, e))

    def _offline_crawl_done(self):
        """离线爬取完成回调：恢复按钮状态，写统计报告"""
        self._crawl_live = False   # 停止实时日志镜像，避免冲掉统计报告
        self.btn_crawl_start.config(state=tk.NORMAL)
        self.btn_offline_crawl.config(state=tk.NORMAL)
        self.btn_crawl_stop.config(state=tk.DISABLED)
        self.crawl_status.set("就绪")
        self.crawl_progress["value"] = 100
        self.crawl_progress_label.set("{}/{} (100%)".format(self._crawl_processed, self._crawl_total))

        # 写统计报告
        self.crawl_result.config(state=tk.NORMAL)
        self.crawl_result.delete(1.0, tk.END)

        stats = self.crawl_stats
        report_lines = [
            "=" * 50,
            "离线爬取统计报告",
            "=" * 50,
            "处理总数:       {}".format(self._crawl_processed),
            "已保存网页:     {}".format(stats.get("offline_saved", 0)),
            "请求失败:       {}".format(stats.get("fail", 0)),
            "跳过(无效/非白名单): {}".format(stats.get("other", 0)),
            "入库新增:       {}".format(stats.get("new", 0)),
            "入库已存在:     {}".format(stats.get("exist", 0)),
        ]
        if self._crawl_stop_reason == "cookie_invalid":
            report_lines.append("")
            report_lines.append("⚠ Cookie失效，爬取被终止！请更新Cookie后重新爬取")
        elif not self.crawl_running:
            report_lines.append("")
            report_lines.append("⚠ 爬取被用户手动停止")
        report_lines.append("=" * 50)
        report_lines.append("时间: {}".format(time.strftime("%Y-%m-%d %H:%M:%S")))

        self.crawl_result.insert(tk.END, "\n".join(report_lines) + "\n")
        self.crawl_result.config(state=tk.DISABLED)

    # ----------------------------------------------------------------
    #  离线网页索引生成：主页 + 分区页 + 搜索数据
    # ----------------------------------------------------------------

    @staticmethod
    def _extract_post_meta(index_html_path):
        """从帖子的 index.html 提取元数据（标题、浏览、回复、热度、标签）"""
        meta = {
            "title": "",
            "view": 0,
            "reply": 0,
            "hot": 0,
            "tags": [],
        }
        try:
            with open(index_html_path, "r", encoding="utf-8") as f:
                html = f.read()

            # 标题
            pos1 = html.find("<title>")
            pos2 = html.find("</title>")
            if pos1 != -1 and pos2 != -1:
                meta["title"] = html[pos1 + 7:pos2].strip()

            # 浏览/回复
            for line in html.splitlines():
                if "查看:" in line:
                    ret = re.findall(r">[0-9]+<", line)
                    if len(ret) >= 2:
                        meta["view"] = int(ret[0][1:-1])
                        meta["reply"] = int(ret[1][1:-1])
                    break

            # 热度
            try:
                hot_match = re.findall(r"热度: [0-9]+", html)
                if hot_match:
                    meta["hot"] = int(hot_match[0][4:])
            except (IndexError, ValueError):
                pass

            # 标签（提取 [中文字幕] [无码] 等前缀标签）
            tag_matches = re.findall(r'\[(中文字幕|无码|高清|原档|破解|字幕|无码破解|FC2)\]', html[:500])
            meta["tags"] = list(set(tag_matches))

        except Exception:
            pass
        return meta

    def _collect_offline_posts(self):
        """遍历离线网页目录，收集所有已保存帖子的信息"""
        posts = []  # [{section, date, name, path, post_id, title, view, reply, hot, tags}]
        if not os.path.exists(self._OFFLINE_ROOT):
            return posts

        for section_name in os.listdir(self._OFFLINE_ROOT):
            section_path = os.path.join(self._OFFLINE_ROOT, section_name)
            if not os.path.isdir(section_path) or section_name.startswith("_"):
                continue

            for date_name in os.listdir(section_path):
                date_path = os.path.join(section_path, date_name)
                if not os.path.isdir(date_path):
                    continue

                for page_name in os.listdir(date_path):
                    page_path = os.path.join(date_path, page_name)
                    if not os.path.isdir(page_path):
                        continue

                    index_html = os.path.join(page_path, "index.html")
                    if not os.path.exists(index_html):
                        continue

                    # 从 page_name 提取 post_id
                    post_id = 0
                    m = re.match(r'post_(\d+)_', page_name)
                    if m:
                        post_id = int(m.group(1))

                    meta = self._extract_post_meta(index_html)
                    posts.append({
                        "section": section_name,
                        "date": date_name,
                        "name": page_name,
                        "path": page_path,
                        "post_id": post_id,
                        "title": meta["title"],
                        "view": meta["view"],
                        "reply": meta["reply"],
                        "hot": meta["hot"],
                        "tags": meta["tags"],
                    })

        return posts

    def _update_offline_index(self, section_name, pub_date, page_name, post_dir, post_id):
        """增量更新分区页（单个帖子保存后调用）"""
        section_dir = self._sanitize_dirname(section_name)
        date_dir = self._sanitize_dirname(pub_date)

        # 帖子相对路径（从分区页所在目录到帖子目录）
        # 分区页路径: output/离线网页/{section}/index.html
        # 帖子路径: output/离线网页/{section}/{date}/{page_name}/index.html
        post_rel_path = "{}/{}/index.html".format(date_dir, page_name)

        # 提取帖子元数据
        index_html_path = os.path.join(post_dir, "index.html")
        meta = self._extract_post_meta(index_html_path)

        # 更新搜索数据
        self._update_search_data(section_name, pub_date, page_name, post_rel_path, post_id, meta)

        # 重新生成分区页
        section_index_path = os.path.join(self._OFFLINE_ROOT, section_dir, "index.html")
        self._generate_section_page(section_dir, section_name)

        # 刷新主页
        self._generate_offline_homepage()

    def _generate_section_page(self, section_dir, section_name):
        """生成分区索引页"""
        section_path = os.path.join(self._OFFLINE_ROOT, section_dir)
        if not os.path.exists(section_path):
            return

        # 收集该分区下所有帖子
        posts = []
        for date_name in os.listdir(section_path):
            date_path = os.path.join(section_path, date_name)
            if not os.path.isdir(date_path):
                continue
            for page_name in os.listdir(date_path):
                page_path = os.path.join(date_path, page_name)
                if not os.path.isdir(page_path):
                    continue
                index_html = os.path.join(page_path, "index.html")
                if not os.path.exists(index_html):
                    continue

                post_id = 0
                m = re.match(r'post_(\d+)_', page_name)
                if m:
                    post_id = int(m.group(1))

                meta = self._extract_post_meta(index_html)
                posts.append({
                    "name": page_name,
                    "date": date_name,
                    "rel_path": "{}/{}/index.html".format(date_name, page_name),
                    "post_id": post_id,
                    "title": meta["title"],
                    "view": meta["view"],
                    "reply": meta["reply"],
                    "hot": meta["hot"],
                    "tags": meta["tags"],
                })

        # 按日期降序排列
        posts.sort(key=lambda p: p["date"], reverse=True)

        # 按日期分组
        from collections import OrderedDict
        date_groups = OrderedDict()
        for p in posts:
            d = p["date"]
            if d not in date_groups:
                date_groups[d] = []
            date_groups[d].append(p)

        # 生成按日期分组的 HTML
        groups_html = []
        for date_str, group_posts in date_groups.items():
            cards_html = []
            for p in group_posts:
                tags_html = ""
                if p["tags"]:
                    tags_html = " ".join('<span class="tag">{}</span>'.format(t) for t in p["tags"])
                cards_html.append(
                    '<div class="post-card">'
                    '<span class="tags">{}</span>'
                    '<a href="{}" class="title">{}</a>'
                    '<span class="stats">浏览:{} 回复:{} 热度:{}</span>'
                    '</div>'.format(
                        tags_html,
                        p["rel_path"],
                        p["title"][:80] if p["title"] else p["name"],
                        p["view"], p["reply"], p["hot"],
                    )
                )
            # 默认展开第一个日期组，其余折叠
            is_first = len(groups_html) == 0
            checked = "checked" if is_first else ""
            groups_html.append(
                '<div class="date-group">'
                '<input type="checkbox" id="d_{idx}" class="date-toggle" {checked}>'
                '<label for="d_{idx}" class="date-header">'
                '<span class="date-arrow">▶</span>'
                '<span class="date-text">{date}</span>'
                '<span class="date-count">({count})</span>'
                '</label>'
                '<div class="date-content">'
                '{cards}'
                '</div>'
                '</div>'.format(
                    idx=len(groups_html),
                    checked=checked,
                    date=date_str,
                    count=len(group_posts),
                    cards="\n".join(cards_html),
                )
            )

        html_content = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{section_name} - 离线网页</title>
<style>
body {{ font-family: "Microsoft YaHei", sans-serif; margin: 0; padding: 20px; background: #f5f5f5; }}
h1 {{ color: #333; border-bottom: 2px solid #3366CC; padding-bottom: 10px; }}
.back-link {{ margin-bottom: 16px; }}
.back-link a {{ color: #3366CC; text-decoration: none; }}
.count {{ color: #888; margin-bottom: 16px; }}

/* 日期折叠组 */
.date-group {{ margin-bottom: 8px; }}
.date-toggle {{ display: none; }}
.date-header {{
    display: flex; align-items: center; cursor: pointer;
    background: #e8e8e8; padding: 8px 14px; border-radius: 4px;
    font-size: 15px; font-weight: bold; color: #333;
    user-select: none; transition: background 0.15s;
}}
.date-header:hover {{ background: #d0d0e8; }}
.date-arrow {{ display: inline-block; width: 16px; transition: transform 0.2s; font-size: 12px; color: #666; }}
.date-text {{ margin-right: 8px; }}
.date-count {{ color: #888; font-weight: normal; font-size: 13px; }}
.date-content {{ display: none; padding: 4px 0 4px 16px; }}
.date-toggle:checked + .date-header .date-arrow {{ transform: rotate(90deg); }}
.date-toggle:checked + .date-header {{ background: #d0d0e8; }}
.date-toggle:checked ~ .date-content {{ display: block; }}

.post-card {{ display: flex; align-items: center; background: #fff; margin: 4px 0; padding: 8px 14px; border-radius: 4px; box-shadow: 0 1px 2px rgba(0,0,0,0.08); }}
.post-card .tags {{ flex-shrink: 0; margin-right: 10px; }}
.post-card .tag {{ display: inline-block; background: #e8f0fe; color: #3366CC; padding: 2px 6px; border-radius: 3px; font-size: 12px; margin-right: 3px; }}
.post-card .title {{ flex: 1; color: #333; text-decoration: none; font-size: 14px; }}
.post-card .title:hover {{ color: #3366CC; }}
.post-card .stats {{ flex-shrink: 0; color: #888; font-size: 12px; margin-left: 10px; }}
</style>
</head>
<body>
<div class="back-link"><a href="../index.html">← 返回主页</a></div>
<h1>{section_name}</h1>
<div class="count">共 {count} 个帖子，{dates} 个日期</div>
{groups}
</body>
</html>""".format(
            section_name=section_name,
            count=len(posts),
            dates=len(date_groups),
            groups="\n".join(groups_html) if groups_html else "<p>暂无帖子</p>",
        )

        section_index_path = os.path.join(section_path, "index.html")
        try:
            with open(section_index_path, "w", encoding="utf-8") as f:
                f.write(html_content)
        except Exception:
            pass

    def _generate_offline_homepage(self):
        """生成离线网页主页（含搜索栏，搜索数据内嵌到 script 标签）"""
        # 收集所有分区
        sections = []
        if os.path.exists(self._OFFLINE_ROOT):
            for name in os.listdir(self._OFFLINE_ROOT):
                if name.startswith("_"):
                    continue
                section_path = os.path.join(self._OFFLINE_ROOT, name)
                if os.path.isdir(section_path):
                    count = 0
                    for date_name in os.listdir(section_path):
                        date_path = os.path.join(section_path, date_name)
                        if os.path.isdir(date_path):
                            count += len([
                                d for d in os.listdir(date_path)
                                if os.path.isdir(os.path.join(date_path, d))
                            ])
                    sections.append({"name": name, "count": count})

        # 收集搜索数据
        search_data = self._load_search_data()

        # 将搜索数据内嵌到 script 标签（file:// 下 fetch 不可用）
        search_json = json.dumps(search_data, ensure_ascii=False)

        sections_html = []
        for s in sections:
            sections_html.append(
                '<div class="section-card">'
                '<a href="{dir}/index.html" class="section-link">{name}</a>'
                '<span class="section-count">{count} 个帖子</span>'
                '</div>'.format(
                    dir=s["name"], name=s["name"], count=s["count"],
                )
            )

        html_content = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>离线网页主页</title>
<style>
body {{ font-family: "Microsoft YaHei", sans-serif; margin: 0; padding: 20px; background: #f5f5f5; max-width: 900px; margin: 0 auto; }}
h1 {{ color: #333; border-bottom: 2px solid #3366CC; padding-bottom: 10px; }}
.search-bar {{ margin: 16px 0; }}
.search-bar input {{ width: 60%; padding: 8px 12px; font-size: 14px; border: 1px solid #ccc; border-radius: 4px; }}
.search-bar button {{ padding: 8px 16px; font-size: 14px; background: #3366CC; color: #fff; border: none; border-radius: 4px; cursor: pointer; }}
.search-results {{ margin: 12px 0; }}
.search-results .post-card {{ display: flex; align-items: center; background: #fff; margin: 6px 0; padding: 10px 16px; border-radius: 4px; box-shadow: 0 1px 3px rgba(0,0,0,0.1); }}
.search-results .post-card .title {{ flex: 1; color: #333; text-decoration: none; font-size: 14px; }}
.search-results .post-card .title:hover {{ color: #3366CC; }}
.search-results .post-card .meta {{ color: #888; font-size: 12px; margin-left: 10px; }}
.section-card {{ display: flex; align-items: center; background: #fff; margin: 6px 0; padding: 12px 16px; border-radius: 4px; box-shadow: 0 1px 3px rgba(0,0,0,0.1); }}
.section-link {{ flex: 1; color: #3366CC; text-decoration: none; font-size: 16px; font-weight: bold; }}
.section-link:hover {{ text-decoration: underline; }}
.section-count {{ color: #888; font-size: 13px; }}
</style>
</head>
<body>
<h1>离线网页</h1>
<div class="search-bar">
<input type="text" id="searchInput" placeholder="搜索帖子标题..." onkeyup="doSearch()">
<button onclick="doSearch()">搜索</button>
</div>
<div class="search-results" id="searchResults"></div>
<h2>分区列表</h2>
{sections}
<script>
var searchData = {search_json};
function doSearch() {{
    var q = document.getElementById('searchInput').value.trim().toLowerCase();
    var container = document.getElementById('searchResults');
    if (!q) {{ container.innerHTML = ''; return; }}
    var results = [];
    for (var i = 0; i < searchData.length; i++) {{
        var item = searchData[i];
        if (item.title && item.title.toLowerCase().indexOf(q) >= 0) {{
            results.push(item);
        }}
    }}
    var html = '';
    for (var i = 0; i < results.length; i++) {{
        var r = results[i];
        html += '<div class="post-card"><a href="' + r.path + '" class="title">' + r.title + '</a><span class="meta">' + r.section + ' | ' + r.date + '</span></div>';
    }}
    container.innerHTML = html || '<p style="color:#888;">未找到匹配结果</p>';
}}
</script>
</body>
</html>""".format(
            sections="\n".join(sections_html) if sections_html else "<p>暂无分区</p>",
            search_json=search_json,
        )

        homepage_path = os.path.join(self._OFFLINE_ROOT, "index.html")
        try:
            with open(homepage_path, "w", encoding="utf-8") as f:
                f.write(html_content)
        except Exception:
            pass

    def _generate_offline_index(self):
        """全量生成主页 + 所有分区页"""
        # 收集所有分区目录
        if not os.path.exists(self._OFFLINE_ROOT):
            return

        section_dirs = []
        for name in os.listdir(self._OFFLINE_ROOT):
            if name.startswith("_"):
                continue
            section_path = os.path.join(self._OFFLINE_ROOT, name)
            if os.path.isdir(section_path):
                section_dirs.append(name)

        # 为每个分区生成分区页
        for section_dir in section_dirs:
            self._generate_section_page(section_dir, section_dir)

        # 生成主页
        self._generate_offline_homepage()

    def _load_search_data(self):
        """加载搜索数据 JSON"""
        search_file = os.path.join(self._OFFLINE_ROOT, "_search_data.json")
        try:
            if os.path.exists(search_file):
                with open(search_file, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
        return []

    def _update_search_data(self, section_name, pub_date, page_name, post_rel_path, post_id, meta):
        """增量更新搜索数据"""
        search_file = os.path.join(self._OFFLINE_ROOT, "_search_data.json")
        search_data = self._load_search_data()

        # 移除已有的同 post_id 记录
        search_data = [item for item in search_data if item.get("post_id") != post_id]

        # 添加新记录
        search_data.append({
            "post_id": post_id,
            "title": meta.get("title", page_name),
            "section": section_name,
            "date": pub_date,
            "path": "{}/{}".format(
                self._sanitize_dirname(section_name), post_rel_path
            ),
            "view": meta.get("view", 0),
            "reply": meta.get("reply", 0),
            "hot": meta.get("hot", 0),
        })

        try:
            with open(search_file, "w", encoding="utf-8") as f:
                json.dump(search_data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ============ Tab 2: 播放视频 ============
    # [ARCH] 如果将来拆分模块，可将 _build_video_tab 及其相关方法提取到 video_tab.py
    def _build_video_tab(self):
        tab = self._new_page()
        self.nb.add(tab, text="播放视频")

        # 左侧控制面板
        left = ttk.Frame(tab, width=_px(240))
        left.pack(side=tk.LEFT, fill=tk.Y, padx=6, pady=6)
        left.pack_propagate(False)

        # ── 随机 + 播放 ──
        row_rand = ttk.Frame(left)
        row_rand.pack(fill=tk.X, pady=1)
        ttk.Button(row_rand, text="随机NoZZZ", command=lambda: self._rand_video(False)).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0,2))
        ttk.Button(row_rand, text="随机All", command=lambda: self._rand_video(True)).pack(side=tk.LEFT, expand=True, fill=tk.X)

        row_play = ttk.Frame(left)
        row_play.pack(fill=tk.X, pady=1)
        ttk.Button(row_play, text="播放视频", command=self._play_video).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0,2))
        ttk.Button(row_play, text="播放≥分数", command=self._play_good_video).pack(side=tk.LEFT, expand=True, fill=tk.X)

        # ── 评分 ──
        sf = ttk.Frame(left)
        sf.pack(fill=tk.X, pady=1)
        ttk.Label(sf, text="分数:").pack(side=tk.LEFT)
        self.vid_grade_combo = ttk.Combobox(sf, width=5, values=[str(i) for i in range(10, 110, 10)])
        self.vid_grade_combo.set("60")
        self.vid_grade_combo.pack(side=tk.LEFT, padx=2)
        ttk.Button(sf, text="评分", command=self._grade_video).pack(side=tk.LEFT, padx=4)

        # ── 删除 + 撤销 ──
        row_del = ttk.Frame(left)
        row_del.pack(fill=tk.X, pady=1)
        # 删除 / 撤销并排且都会撑满整行，间隙太窄容易误点（会丢数据的那个）
        ttk.Button(row_del, text="删除视频", command=self._delete_video).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 6))
        self.btn_undo = ttk.Button(row_del, text="↩撤销", command=self._undo_last_action)
        self.btn_undo.pack(side=tk.LEFT, expand=True, fill=tk.X)
        self.undo_status = tk.StringVar(value="")
        ttk.Label(left, textvariable=self.undo_status, font=(MONO_FONT, MONO_FONT_SMALL)).pack(anchor=tk.W, padx=4)

        ttk.Separator(left, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=4)

        # ── 黑名单/关注（加入/移出并排） ──
        row_black = ttk.Frame(left)
        row_black.pack(fill=tk.X, pady=1)
        ttk.Button(row_black, text="⚠加黑名单", command=lambda: self._toggle_performer("black", True)).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0,2))
        ttk.Button(row_black, text="移出黑名单", command=lambda: self._toggle_performer("black", False)).pack(side=tk.LEFT, expand=True, fill=tk.X)

        row_good = ttk.Frame(left)
        row_good.pack(fill=tk.X, pady=1)
        ttk.Button(row_good, text="★加关注", command=lambda: self._toggle_performer("good", True)).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0,2))
        ttk.Button(row_good, text="移出关注", command=lambda: self._toggle_performer("good", False)).pack(side=tk.LEFT, expand=True, fill=tk.X)

        ttk.Separator(left, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=4)

        # ── 搜索（搜索框 + 类型一行，按钮同行） ──
        search_frame = ttk.Frame(left)
        search_frame.pack(fill=tk.X, padx=4, pady=1)
        self.vid_search_entry = ttk.Entry(search_frame, width=12)
        self.vid_search_entry.pack(side=tk.LEFT, padx=(0, 2))
        self.vid_search_entry.bind("<Return>", lambda e: self._search_video())
        self.vid_search_type = ttk.Combobox(search_frame, width=5,
                                             values=["番号", "演员", "片名", "关键词"])
        self.vid_search_type.set("番号")
        self.vid_search_type.pack(side=tk.LEFT, padx=(0, 2))
        ttk.Button(search_frame, text="搜索", width=6, command=self._search_video).pack(side=tk.LEFT)

        self.vid_search_result_label = tk.StringVar(value="")
        ttk.Label(left, textvariable=self.vid_search_result_label,
                  font=(MONO_FONT, MONO_FONT_SMALL)).pack(anchor=tk.W, padx=4)

        # ── 主题切换 ──
        theme_text = "◐ 暗色主题" if self.current_theme == "light" else "◑ 亮色主题"
        self.btn_theme = ttk.Button(left, text=theme_text, style="Ghost.TButton",
                                    command=self._toggle_theme)
        self.btn_theme.pack(fill=tk.X, pady=(6, 2))

        # 右侧信息区
        right = ttk.Frame(tab)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=6, pady=6)

        # 文字信息区
        self.vid_info = scrolledtext.ScrolledText(right, font=(MONO_FONT, MONO_FONT_SIZE), height=12)
        self.vid_info.pack(fill=tk.BOTH, expand=True)
        self._set_placeholder(
            self.vid_info,
            "点「随机NoZZZ」或「随机All」抽一个视频\n"
            "也可以在上方搜索框输入番号 / 演员后回车")

    def _load_video_from_record(self, rec):
        """从数据库查询结果 rec（tuple）加载到 self.cur_video，消除重复赋值代码。
        rec 应为按 AV_COLUMNS 顺序的查询结果。
        """
        self.cur_video["key"] = rec[IDX_NUMBERS_NAME]
        self.cur_video["path"] = rec[IDX_LOCAL_PATH] or ""
        self.cur_video["fanhao"] = rec[IDX_DESIGNATION]
        self.cur_video["performer"] = rec[IDX_PERFORMER]
        self.cur_video["mosaic"] = rec[IDX_MOSAIC]
        self.cur_video["video_name"] = rec[IDX_FILM_NAME]
        self.cur_video["grade"] = rec[IDX_GRADE] if rec[IDX_GRADE] is not None else ""
        self.cur_video["created_at"] = rec[IDX_CREATED_AT] if len(rec) > IDX_CREATED_AT and rec[IDX_CREATED_AT] else ""
        self.cur_video["updated_at"] = rec[IDX_UPDATED_AT] if len(rec) > IDX_UPDATED_AT and rec[IDX_UPDATED_AT] else ""
        self.cur_video["last_action"] = rec[IDX_LAST_ACTION] if len(rec) > IDX_LAST_ACTION and rec[IDX_LAST_ACTION] else ""

    def _update_video_info(self, extra=""):
        """刷新右侧视频信息"""
        SEP = "-" * 40
        self.vid_info.delete(1.0, tk.END)
        self.vid_info.config(state=tk.NORMAL)
        v = self.cur_video

        # 区块标签样式（跟随主题语义色，切换主题时由 _style_status_tags 同步）
        _c = self.theme_colors
        self.vid_info.tag_configure("section_title", foreground=_c["section_title"], font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
        self.vid_info.tag_configure("tag_black", foreground=_c["tag_black"], font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
        self.vid_info.tag_configure("tag_good", foreground=_c["tag_good"], font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
        self.vid_info.tag_configure("tag_none", foreground=_c["tag_none"], font=(MONO_FONT, MONO_FONT_SIZE))
        self.vid_info.tag_configure("sep", foreground=_c["separator"])
        self.vid_info.tag_configure("extra_msg", foreground=_c["warn"], font=(MONO_FONT, MONO_FONT_SIZE, "bold"))

        # ========== 区块1: 视频信息 ==========
        self.vid_info.insert(tk.END, "[ 视频信息 ]\n", "section_title")
        self.vid_info.insert(tk.END, "番号：{}\n".format(v["fanhao"]))
        self.vid_info.insert(tk.END, "演员：{}\n".format(v["performer"]))
        self.vid_info.insert(tk.END, "码：{}\n".format(v["mosaic"]))
        self.vid_info.insert(tk.END, "影片名称：{}\n".format(v["video_name"]))
        self.vid_info.insert(tk.END, "路径：{}\n".format(v["path"]))
        if v["grade"]:
            self.vid_info.insert(tk.END, "分数：{}\n".format(v["grade"]))
        if v.get("created_at"):
            self.vid_info.insert(tk.END, "存入：{}\n".format(v["created_at"]))
        if v.get("updated_at"):
            action_suffix = ""
            if v.get("last_action"):
                action_suffix = " ({})".format(v["last_action"])
            self.vid_info.insert(tk.END, "更新：{}{}\n".format(v["updated_at"], action_suffix))

        # 演员标签（带颜色）
        if v["performer"]:
            if judge_performer(v["performer"]):
                self.vid_info.insert(tk.END, "[黑名单] ", "tag_black")
                self.vid_info.insert(tk.END, "当前演员在黑名单中：{}\n".format(v["performer"]))
            elif judge_performer_is_good(v["performer"]):
                self.vid_info.insert(tk.END, "[关注] ", "tag_good")
                self.vid_info.insert(tk.END, "当前演员在关注名单中：{}\n".format(v["performer"]))
            else:
                self.vid_info.insert(tk.END, "[无标签] ", "tag_none")
                self.vid_info.insert(tk.END, "当前演员 notag\n")

        # ========== 区块2: 当前演员统计 ==========
        if v["performer"]:
            try:
                clean_p = _clean_performer(v["performer"])
                con2 = get_db_conn(timeout=3)  # 短超时，避免爬取线程锁竞争导致主线程卡死
                cur2 = con2.cursor()
                cur2.execute(
                    "SELECT grade, count(*) FROM av WHERE performer = ? AND grade IS NOT NULL "
                    "GROUP BY grade ORDER BY grade DESC", (clean_p,))
                p_grades = cur2.fetchall()
                cur2.execute("SELECT count(*) FROM av WHERE performer = ? AND local_path IS NOT NULL", (clean_p,))
                p_local = cur2.fetchone()[0]
                cur2.execute("SELECT count(*) FROM av WHERE performer = ?", (clean_p,))
                p_total = cur2.fetchone()[0]
                cur2.close()
                con2.close()

                self.vid_info.insert(tk.END, SEP + "\n", "sep")
                self.vid_info.insert(tk.END, "[ {} - 演员统计 ]\n".format(clean_p), "section_title")

                if p_grades:
                    p_buckets = {}
                    below_60 = 0
                    for g, cnt in p_grades:
                        if g < 60:
                            below_60 += cnt
                        else:
                            band = (g // 10) * 10
                            p_buckets[band] = p_buckets.get(band, 0) + cnt
                    max_cnt = max(max(p_buckets.values()), below_60) if p_buckets else below_60
                    if max_cnt == 0:
                        max_cnt = 1

                    for band in sorted(p_buckets.keys(), reverse=True):
                        label = "100分" if band >= 100 else "{}-{}分".format(band, band + 9)
                        cnt = p_buckets[band]
                        bar_len = max(1, int(cnt / max_cnt * 20))
                        bar = "|" + "=" * bar_len
                        color = self._grade_color(band)
                        tag_name = "pgrade_{}".format(band)
                        self.vid_info.tag_configure(tag_name, foreground=color, font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
                        self.vid_info.insert(tk.END, "  {:>8s} ".format(label))
                        self.vid_info.insert(tk.END, bar, tag_name)
                        self.vid_info.insert(tk.END, " {}部\n".format(cnt))
                    if below_60 > 0:
                        bar_len = max(1, int(below_60 / max_cnt * 20))
                        bar = "|" + "=" * bar_len
                        tag_name = "pgrade_below60"
                        self.vid_info.tag_configure(tag_name, foreground=self.theme_colors["bad"], font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
                        self.vid_info.insert(tk.END, "  {:>8s} ".format("60分以下"))
                        self.vid_info.insert(tk.END, bar, tag_name)
                        self.vid_info.insert(tk.END, " {}部\n".format(below_60))

                self.vid_info.insert(tk.END, "本地视频：{}部 | 全量视频：{}部\n".format(p_local, p_total))
            except sqlite3.OperationalError:
                # DB被爬取线程锁定时，跳过演员统计而不是卡死主线程
                self.vid_info.insert(tk.END, SEP + "\n", "sep")
                self.vid_info.insert(tk.END, "[ 演员统计 - 数据库繁忙 ]\n", "section_title")
            except Exception:
                pass

        # ========== 区块3: 全局统计 ==========
        try:
            con = get_db_conn(timeout=3)  # 短超时，避免爬取线程锁竞争导致主线程卡死
            cur = con.cursor()
            cur.execute("SELECT count(*) FROM av WHERE local_path IS NOT NULL")
            total = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM av WHERE local_path IS NOT NULL AND grade IS NULL")
            ungraded = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM av WHERE local_path IS NOT NULL AND grade IS NULL AND zzz IS NULL")
            nozzz = cur.fetchone()[0]
            cur.execute(
                "SELECT grade, count(*) FROM av WHERE local_path IS NOT NULL AND grade IS NOT NULL AND grade >= 60 "
                "GROUP BY grade ORDER BY grade DESC")
            grade_dist = cur.fetchall()
            cur.close()
            con.close()

            self.vid_info.insert(tk.END, SEP + "\n", "sep")
            self.vid_info.insert(tk.END, "[ 全局统计 ]\n", "section_title")
            self.vid_info.insert(tk.END, "本地视频：{} | 未评分：{} | NoZZZ未评分：{}\n".format(total, ungraded, nozzz))
            if grade_dist:
                buckets = {}
                for g, cnt in grade_dist:
                    band = (g // 10) * 10
                    buckets[band] = buckets.get(band, 0) + cnt
                max_cnt = max(buckets.values()) if buckets else 1
                if max_cnt == 0:
                    max_cnt = 1
                for band in sorted(buckets.keys(), reverse=True):
                    label = "100分" if band >= 100 else "{}-{}分".format(band, band + 9)
                    cnt = buckets[band]
                    bar_len = max(1, int(cnt / max_cnt * 20))
                    bar = "|" + "=" * bar_len
                    color = self._grade_color(band)
                    tag_name = "ggrade_{}".format(band)
                    self.vid_info.tag_configure(tag_name, foreground=color, font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
                    self.vid_info.insert(tk.END, "  {:>8s} ".format(label))
                    self.vid_info.insert(tk.END, bar, tag_name)
                    self.vid_info.insert(tk.END, " {}部\n".format(cnt))
        except Exception:
            pass

        # ========== 额外提示 ==========
        if extra:
            self.vid_info.insert(tk.END, SEP + "\n", "sep")
            self.vid_info.insert(tk.END, extra + "\n", "extra_msg")

        # 刷新状态栏
        self._refresh_statusbar()

    def _grade_color(self, band):
        """评分段对应颜色：高分绿色，中分黄色，低分红色（跟随主题语义色）"""
        c = self.theme_colors
        if band >= 90:
            return c["ok"]
        elif band >= 80:
            return c["ok2"]
        elif band >= 70:
            return c["warn"]
        else:
            return c["bad"]

    def _rand_video(self, include_zzz):
        try:
            con = get_db_conn()
            cur = con.cursor()
            if include_zzz:
                cur.execute("SELECT {} FROM av WHERE local_path IS NOT NULL AND grade IS NULL ORDER BY RANDOM() LIMIT 1".format(AV_COLUMNS))
            else:
                cur.execute("SELECT {} FROM av WHERE local_path IS NOT NULL AND grade IS NULL AND zzz IS NULL ORDER BY RANDOM() LIMIT 1".format(AV_COLUMNS))
            rec = cur.fetchone()
            cur.close()
            con.close()
            if rec is None:
                self._update_video_info("没有符合条件的视频")
                return
            self._load_video_from_record(rec)
            self._update_video_info()
        except Exception as e:
            self._update_video_info("数据库错误：{}".format(e))

    # --------------------------------------------------------
    #  搜索功能（功能10）
    # --------------------------------------------------------
    def _search_video(self):
        """按番号/演员/片名/关键词搜索视频"""
        keyword = self.vid_search_entry.get().strip()
        if not keyword:
            return
        search_type = self.vid_search_type.get()
        try:
            con = get_db_conn()
            cur = con.cursor()
            if search_type == "番号":
                cur.execute("SELECT {} FROM av WHERE designation LIKE ? LIMIT 50".format(AV_COLUMNS),
                            ("%{}%".format(keyword),))
            elif search_type == "演员":
                cur.execute("SELECT {} FROM av WHERE performer LIKE ? LIMIT 50".format(AV_COLUMNS),
                            ("%{}%".format(keyword),))
            elif search_type == "片名":
                cur.execute("SELECT {} FROM av WHERE film_name LIKE ? LIMIT 50".format(AV_COLUMNS),
                            ("%{}%".format(keyword),))
            else:  # 关键词（搜全部）
                cur.execute(
                    "SELECT {} FROM av WHERE designation LIKE ? OR performer LIKE ? OR film_name LIKE ? OR name LIKE ? LIMIT 50".format(AV_COLUMNS),
                    ("%{}%".format(keyword),) * 4)
            results = cur.fetchall()
            cur.close()
            con.close()
        except Exception as e:
            self._log("[搜索] 失败：{}".format(e))
            return

        if not results:
            self.vid_search_result_label.set("无结果")
            self._update_video_info("搜索「{}」无结果".format(keyword))
            return

        self.vid_search_result_label.set("{}条".format(len(results)))

        # 如果只有一条结果，直接选中
        if len(results) == 1:
            rec = results[0]
            self._load_video_from_record(rec)
            self._update_video_info()
            return

        # 多条结果，在 vid_info 中显示列表
        self.vid_info.delete(1.0, tk.END)
        self.vid_info.config(state=tk.NORMAL)
        self.vid_info.tag_configure("section_title", foreground=self.theme_colors["section_title"],
                                     font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
        self.vid_info.insert(tk.END, "[ 搜索结果: {} ] 共{}条\n".format(keyword, len(results)), "section_title")

        for i, rec in enumerate(results[:30]):
            fanhao = rec[IDX_DESIGNATION] or rec[IDX_NUMBERS_NAME]
            performer = rec[IDX_PERFORMER] or ""
            grade = rec[IDX_GRADE] if rec[IDX_GRADE] is not None else "未评"
            has_path = "✓" if rec[IDX_LOCAL_PATH] else "✗"
            line = "{:>2}. [{}] {} | {} | 分:{}\n".format(i + 1, has_path, fanhao,
                                                            performer[:15], grade)
            self.vid_info.insert(tk.END, line)

        if len(results) > 30:
            self.vid_info.insert(tk.END, "... 还有{}条结果\n".format(len(results) - 30))

        self.vid_info.insert(tk.END, "\n提示: 双击列表中的番号可选中该视频\n")
        self.vid_info.config(state=tk.DISABLED)

        # 保存搜索结果供双击选择
        self._search_results = results

        # 绑定双击事件
        self.vid_info.bind("<Double-Button-1>", self._on_search_result_click)

    def _on_search_result_click(self, event):
        """双击搜索结果选中视频"""
        if not hasattr(self, "_search_results") or not self._search_results:
            return
        # 获取点击的行号
        index = self.vid_info.index("@{0},{1}".format(event.x, event.y))
        line_num = int(index.split(".")[0])
        # 搜索结果从第2行开始（第1行是标题）
        result_index = line_num - 2
        if 0 <= result_index < len(self._search_results):
            rec = self._search_results[result_index]
            self._load_video_from_record(rec)
            self.vid_info.unbind("<Double-Button-1>")
            self._update_video_info()

    # --------------------------------------------------------
    #  撤销功能（功能9）
    # --------------------------------------------------------
    def _undo_last_action(self):
        """撤销最近一次操作"""
        record = self.action_history.pop()
        if not record:
            self.undo_status.set("无可撤销")
            return

        action = record["action"]
        key = record["key"]
        old = record["old_data"]

        try:
            if action == "grade":
                # 撤销评分
                if old.get("grade") is not None and old["grade"] != "":
                    link_db_cmd("UPDATE av SET grade = ? WHERE numbers_name = ?",
                                (old["grade"], key), action="撤销评分")
                else:
                    link_db_cmd("UPDATE av SET grade = NULL WHERE numbers_name = ?", (key,), action="撤销评分")
                self._log("[撤销] 评分已恢复：{} => {}".format(key, old.get("grade", "NULL")))

            elif action == "delete":
                # 撤销删除（恢复 local_path 和 exist_in_115）
                if old.get("local_path"):
                    link_db_cmd("UPDATE av SET local_path = ? WHERE numbers_name = ?",
                                (old["local_path"], key), action="撤销删除")
                if old.get("exist_in_115") is not None:
                    link_db_cmd("UPDATE av SET exist_in_115 = ? WHERE numbers_name = ?",
                                (old["exist_in_115"], key), action="撤销删除")
                self._log("[撤销] 删除已恢复：{} (路径恢复，但文件已被物理删除)".format(key))

            elif action == "black_add":
                link_db_cmd("DELETE FROM black_table WHERE name = ?", (old.get("name", ""),))
                self._log("[撤销] 黑名单已移除：{}".format(old.get("name", "")))

            elif action == "black_remove":
                link_db_cmd("INSERT OR IGNORE INTO black_table (name) VALUES (?)", (old.get("name", ""),))
                self._log("[撤销] 黑名单已恢复：{}".format(old.get("name", "")))

            elif action == "good_add":
                link_db_cmd("DELETE FROM good_performer WHERE name = ?", (old.get("name", ""),))
                self._log("[撤销] 关注已移除：{}".format(old.get("name", "")))

            elif action == "good_remove":
                link_db_cmd("INSERT OR IGNORE INTO good_performer (name) VALUES (?)", (old.get("name", ""),))
                self._log("[撤销] 关注已恢复：{}".format(old.get("name", "")))

            # 如果撤销的是当前视频的操作，刷新显示
            if key == self.cur_video.get("key"):
                # 重新从数据库加载当前视频信息
                con = get_db_conn()
                cur = con.cursor()
                cur.execute("SELECT {} FROM av WHERE numbers_name = ?".format(AV_COLUMNS), (key,))
                rec = cur.fetchone()
                cur.close()
                con.close()
                if rec:
                    self._load_video_from_record(rec)
                    self._update_video_info("已撤销：{}".format(action))

            self.undo_status.set("")
        except sqlite3.OperationalError as e:
            if "locked" in str(e):
                messagebox.showwarning("数据库繁忙", "数据库正被爬取线程占用，请稍后再试")
                self._log("[撤销] 失败：数据库锁定")
            else:
                self._log("[撤销] 失败：{}".format(e))
            self.undo_status.set("撤销失败")

    def _play_video(self):
        path = self.cur_video["path"]
        if not path or not os.path.isfile(path):
            link_db_cmd("UPDATE av SET local_path = NULL WHERE numbers_name = ?", (self.cur_video["key"],), action="路径不可达")
            link_db_cmd("UPDATE av SET exist_in_115 = NULL WHERE numbers_name = ?", (self.cur_video["key"],), action="路径不可达")
            link_db_cmd("UPDATE av SET grade = 10 WHERE numbers_name = ?", (self.cur_video["key"],), action="路径不可达")
            self.cur_video["grade"] = 10
            self._update_video_info("路径不可达，已更新数据库，评分设为10")
            return
        # 跨平台打开文件：Windows 用 cmd start，macOS 用 open，Linux 用 xdg-open
        import subprocess
        import sys
        if sys.platform == "win32":
            subprocess.Popen(["cmd", "/c", "start", "", path], shell=False)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path], shell=False)
        else:
            subprocess.Popen(["xdg-open", path], shell=False)

    def _grade_video(self):
        try:
            grade = int(self.vid_grade_combo.get())
        except ValueError:
            messagebox.showerror("错误", "分数必须是整数")
            return
        if not self.cur_video["key"]:
            self._update_video_info("当前没有选中视频")
            return
        # 记录操作历史（功能9）
        old_grade = self.cur_video.get("grade", "")
        self.action_history.push("grade", self.cur_video["key"], {"grade": old_grade})
        self.undo_status.set("可撤销: 评分")
        try:
            link_db_cmd("UPDATE av SET grade = ? WHERE numbers_name = ?", (grade, self.cur_video["key"]), action="评分")
        except sqlite3.OperationalError as e:
            if "locked" in str(e):
                messagebox.showwarning("数据库繁忙", "数据库正被爬取线程占用，请稍后再试")
                self.undo_status.set("")
                return
            raise
        self.cur_video["grade"] = grade
        self._update_video_info("评分完成：{}".format(grade))

    def _play_good_video(self):
        try:
            grade = int(self.vid_grade_combo.get())
        except ValueError:
            messagebox.showerror("错误", "分数必须是整数")
            return
        try:
            con = get_db_conn()
            cur = con.cursor()
            cur.execute("SELECT {} FROM av WHERE local_path IS NOT NULL AND grade >= ? ORDER BY RANDOM() LIMIT 1".format(AV_COLUMNS), (grade,))
            rec = cur.fetchone()
            cur.close()
            con.close()
            if rec is None:
                self._update_video_info("没有>={}分的视频".format(grade))
                return
            self._load_video_from_record(rec)
            self._update_video_info()
        except Exception as e:
            self._update_video_info("数据库错误：{}".format(e))

    def _delete_video(self):
        key = self.cur_video["key"]
        path = self.cur_video["path"]
        if not key:
            self._update_video_info("当前没有选中视频")
            return
        # 确认弹窗
        if not messagebox.askyesno("确认删除", "确定要删除当前视频吗？\n番号: {}".format(self.cur_video.get("fanhao", key))):
            return
        # 记录操作历史（功能9）
        self.action_history.push("delete", key, {
            "local_path": path,
            "exist_in_115": 1,
        })
        self.undo_status.set("可撤销: 删除(文件不可恢复)")
        link_db_cmd("UPDATE av SET local_path = NULL WHERE numbers_name = ?", (key,), action="删除")
        link_db_cmd("UPDATE av SET exist_in_115 = NULL WHERE numbers_name = ?", (key,), action="删除")
        if path and os.path.exists(path):
            os.remove(path)
            self._update_video_info("已删除文件并更新数据库")
        else:
            self._update_video_info("文件不存在，已更新数据库")

    def _toggle_performer(self, list_type, add):
        performer = self.cur_video["performer"]
        if not performer:
            self._update_video_info("当前演员为空")
            return
        # 清理 HTML 残留，避免脏数据入库
        clean_name = _clean_performer(performer)
        if list_type == "black":
            if add:
                if judge_performer(performer):
                    self._update_video_info("演员已在黑名单中")
                    return
                if judge_performer_is_good(performer):
                    self._update_video_info("请先删除白名单：{}".format(clean_name))
                    return
                link_db_cmd("INSERT INTO black_table (name) VALUES (?)", (clean_name,))
                self.action_history.push("black_add", self.cur_video["key"], {"name": clean_name})
                self.undo_status.set("可撤销: +黑名单")
                self._update_video_info("已加入黑名单：{}".format(clean_name))
            else:
                if not judge_performer(performer):
                    self._update_video_info("演员不在黑名单中")
                    return
                # 同时删除清理后和原始的名字，确保脏数据也能清理
                link_db_cmd("DELETE FROM black_table WHERE name = ?", (clean_name,))
                if performer.strip() != clean_name:
                    link_db_cmd("DELETE FROM black_table WHERE name = ?", (performer.strip(),))
                self.action_history.push("black_remove", self.cur_video["key"], {"name": clean_name})
                self.undo_status.set("可撤销: -黑名单")
                self._update_video_info("已从黑名单移除：{}".format(clean_name))
        elif list_type == "good":
            if add:
                if judge_performer_is_good(performer):
                    self._update_video_info("演员已在关注名单中")
                    return
                link_db_cmd("INSERT INTO good_performer (name) VALUES (?)", (clean_name,))
                self.action_history.push("good_add", self.cur_video["key"], {"name": clean_name})
                self.undo_status.set("可撤销: +关注")
                self._update_video_info("已加入关注名单：{}".format(clean_name))
            else:
                if not judge_performer_is_good(performer):
                    self._update_video_info("演员不在关注名单中")
                    return
                link_db_cmd("DELETE FROM good_performer WHERE name = ?", (clean_name,))
                if performer.strip() != clean_name:
                    link_db_cmd("DELETE FROM good_performer WHERE name = ?", (performer.strip(),))
                self.action_history.push("good_remove", self.cur_video["key"], {"name": clean_name})
                self.undo_status.set("可撤销: -关注")
                self._update_video_info("已从关注名单移除：{}".format(clean_name))

    # ============ Tab 3: 磁力生成 ============
    # [ARCH] 如果将来拆分模块，可将 _build_magnet_tab 及其相关方法提取到 magnet_tab.py
    def _build_magnet_tab(self):
        tab = self._new_page()
        self.nb.add(tab, text="磁力生成")

        # 第一行：数量 + 排序 + 筛选
        row1 = ttk.Frame(tab)
        row1.pack(fill=tk.X, padx=10, pady=4)

        ttk.Label(row1, text="生成数量:").pack(side=tk.LEFT)
        self.magnet_num = ttk.Combobox(row1, width=6, values=[str(i) for i in range(10, 210, 10)])
        self.magnet_num.set("60")
        self.magnet_num.pack(side=tk.LEFT, padx=4)

        ttk.Label(row1, text="排序:").pack(side=tk.LEFT, padx=(10, 0))
        self.magnet_sort = ttk.Combobox(row1, width=12, values=["随机", "热度降序", "查看降序", "最新入库"])
        self.magnet_sort.set("随机")
        self.magnet_sort.pack(side=tk.LEFT, padx=4)

        self.magnet_white_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(row1, text="仅白名单演员", variable=self.magnet_white_only).pack(side=tk.LEFT, padx=10)

        self.magnet_show_info = tk.BooleanVar(value=True)
        ttk.Checkbutton(row1, text="显示影片信息", variable=self.magnet_show_info).pack(side=tk.LEFT, padx=10)

        # 第二行：演员搜索 + 类型筛选
        row2 = ttk.Frame(tab)
        row2.pack(fill=tk.X, padx=10, pady=4)

        ttk.Label(row2, text="演员搜索:").pack(side=tk.LEFT)
        self.magnet_performer = ttk.Entry(row2, width=15)
        self.magnet_performer.pack(side=tk.LEFT, padx=4)

        ttk.Label(row2, text="类型:").pack(side=tk.LEFT, padx=(10, 0))
        self.magnet_mosaic = ttk.Combobox(row2, width=10, values=["全部", "有码", "无码"])
        self.magnet_mosaic.set("全部")
        self.magnet_mosaic.pack(side=tk.LEFT, padx=4)

        ttk.Label(row2, text="最小大小:").pack(side=tk.LEFT, padx=(10, 0))
        self.magnet_min_size = ttk.Entry(row2, width=6)
        self.magnet_min_size.insert(0, "0")
        self.magnet_min_size.pack(side=tk.LEFT, padx=4)
        ttk.Label(row2, text="GB").pack(side=tk.LEFT)

        # 第三行：操作按钮
        row3 = ttk.Frame(tab)
        row3.pack(fill=tk.X, padx=10, pady=4)

        ttk.Button(row3, text="生成磁力", command=self._gen_magnet).pack(side=tk.LEFT, padx=4)
        ttk.Button(row3, text="全部白名单磁力", command=self._gen_magnet_whitelist).pack(side=tk.LEFT, padx=4)
        ttk.Button(row3, text="复制磁力链接", command=self._copy_magnet).pack(side=tk.LEFT, padx=4)
        ttk.Button(row3, text="保存到文件", command=self._save_magnet).pack(side=tk.LEFT, padx=4)
        ttk.Button(row3, text="清空", command=lambda: self.magnet_text.delete(1.0, tk.END)).pack(side=tk.LEFT, padx=4)

        # 结果区
        self.magnet_text = scrolledtext.ScrolledText(tab, font=(MONO_FONT, MONO_FONT_SIZE))
        self.magnet_text.pack(fill=tk.BOTH, expand=True, padx=10, pady=6)
        self._set_placeholder(self.magnet_text, "点「生成磁力」后，磁力链接会显示在这里")

    def _gen_magnet(self):
        try:
            num = int(self.magnet_num.get())
        except ValueError:
            messagebox.showerror("错误", "数量必须是整数")
            return

        white_only = self.magnet_white_only.get()
        show_info = self.magnet_show_info.get()
        performer_kw = self.magnet_performer.get().strip()
        mosaic_filter = self.magnet_mosaic.get()
        sort_by = self.magnet_sort.get()
        try:
            min_size_gb = float(self.magnet_min_size.get())
        except ValueError:
            min_size_gb = 0

        try:
            con = get_db_conn()
            cur = con.cursor()

            # 构建 SQL：把过滤条件尽量下推到 SQL 层
            conditions = ["local_path IS NULL", "grade IS NULL", "magnet IS NOT NULL"]
            params = []

            # 排除无码破解（-UC 后缀）
            conditions.append("numbers_name NOT LIKE '%%-UC'")

            # 有码/无码筛选
            if mosaic_filter == "有码":
                conditions.append("mosaic = '有码'")
            elif mosaic_filter == "无码":
                conditions.append("mosaic = '无码'")

            # 演员搜索
            if performer_kw:
                conditions.append("performer LIKE ?")
                params.append("%{}%".format(performer_kw))

            # 最小大小（解析 GB）
            # SQLite 不支持 REGEXP_REPLACE，大小过滤移到 Python 层处理
            # min_size_gb 过滤在结果返回后用 Python 实现

            where_clause = " AND ".join(conditions)

            # 排序
            if sort_by == "热度降序":
                order_clause = "hot_num DESC"
            elif sort_by == "查看降序":
                order_clause = "view DESC"
            elif sort_by == "最新入库":
                order_clause = "zzz DESC"
            else:
                order_clause = "RANDOM()"

            sql = "SELECT numbers_name, performer, magnet, size, hot_num, film_name, mosaic FROM av WHERE {} ORDER BY {} LIMIT ?".format(
                where_clause, order_clause
            )
            params.append(num)

            cur.execute(sql, params)
            records = cur.fetchall()
            cur.close()
            con.close()

            # 生成结果
            self.magnet_text.delete(1.0, tk.END)
            magnets_only = []  # 纯磁力链接列表（用于复制）
            skipped_blacklist = 0
            skipped_white = 0

            for rec in records:
                fanhao, performer, magnet, size, hot_num, film_name, mosaic = rec

                # Python 层大小过滤（SQLite 不支持 REGEXP_REPLACE）
                if min_size_gb > 0:
                    try:
                        num_str = re.sub(r'[^0-9.]', '', size or '0')
                        size_val = float(num_str)
                        # 判断单位：M 还是 G
                        if size and ('M' in size.upper()):
                            size_val = size_val / 1024  # MB → GB
                        if size_val < min_size_gb:
                            continue
                    except (ValueError, ZeroDivisionError):
                        pass

                # 黑名单过滤
                if self._is_black(performer):
                    skipped_blacklist += 1
                    continue

                # 白名单过滤
                if white_only and not self._is_good(performer):
                    skipped_white += 1
                    continue

                magnets_only.append(magnet)

                if show_info:
                    # 带信息格式：磁力链接 + 影片信息
                    info_line = "{} | {} | {} | {} | 热度:{}".format(
                        fanhao, performer, size, film_name[:25] if film_name else "", hot_num
                    )
                    self.magnet_text.insert(tk.END, magnet + "\n")
                    self.magnet_text.insert(tk.END, "  >> " + info_line + "\n\n")
                else:
                    self.magnet_text.insert(tk.END, magnet + "\n")

            # 保存纯磁力列表供复制用
            self._magnets_list = magnets_only

            # 统计汇报
            self._log("[磁力] 查询到 {} 条，黑名单过滤 {} 条，非白名单过滤 {} 条，最终 {} 条".format(
                len(records), skipped_blacklist, skipped_white, len(magnets_only)))

        except Exception as e:
            self._log("[磁力] 生成失败：{}".format(e))

    def _copy_magnet(self):
        """复制纯磁力链接（不含影片信息）到剪贴板"""
        if hasattr(self, '_magnets_list') and self._magnets_list:
            text = "\n".join(self._magnets_list)
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self._log("[磁力] 已复制 {} 条磁力链接到剪贴板".format(len(self._magnets_list)))
        else:
            # 兜底：从文本框提取
            text = self.magnet_text.get(1.0, tk.END).strip()
            if text:
                # 只提取 magnet:? 开头的行
                lines = [l.strip() for l in text.splitlines() if l.strip().startswith("magnet:")]
                if lines:
                    self.root.clipboard_clear()
                    self.root.clipboard_append("\n".join(lines))
                    self._log("[磁力] 已复制 {} 条磁力链接到剪贴板".format(len(lines)))

    def _gen_magnet_whitelist(self):
        """遍历数据库所有记录，仅返回白名单演员的磁力链接。
        优化：先在 SQL 层排除 performer 精确匹配黑名单的记录，再 Python 层精细过滤。
        """
        show_info = self.magnet_show_info.get()

        try:
            # 强制刷新缓存
            self._refresh_list_cache()
            self._list_cache_time = 0  # 强制下次也刷新

            with db_conn() as con:
                cur = con.cursor()

                # SQL 层：排除 performer 精确在黑名单的记录 + 排除-UC
                sql = (
                    "SELECT numbers_name, performer, magnet, size, hot_num, film_name, mosaic "
                    "FROM av WHERE local_path IS NULL AND grade IS NULL AND magnet IS NOT NULL "
                    "AND numbers_name NOT LIKE '%%-UC' "
                    "AND performer NOT IN (SELECT name FROM black_table)"
                )
                cur.execute(sql)
                records = cur.fetchall()
                cur.close()

            self.magnet_text.delete(1.0, tk.END)
            magnets_only = []
            skipped_blacklist = 0
            skipped_not_white = 0

            for rec in records:
                fanhao, performer, magnet, size, hot_num, film_name, mosaic = rec

                # Python 层精细黑名单过滤（处理多演员字段）
                if self._is_black(performer):
                    skipped_blacklist += 1
                    continue

                # 白名单过滤
                if not self._is_good(performer):
                    skipped_not_white += 1
                    continue

                magnets_only.append(magnet)

                if show_info:
                    info_line = "{} | {} | {} | {} | 热度:{}".format(
                        fanhao, performer, size, film_name[:25] if film_name else "", hot_num
                    )
                    self.magnet_text.insert(tk.END, magnet + "\n")
                    self.magnet_text.insert(tk.END, "  >> " + info_line + "\n\n")
                else:
                    self.magnet_text.insert(tk.END, magnet + "\n")

            # 保存纯磁力列表供复制用
            self._magnets_list = magnets_only

            self._log("[白名单磁力] 共 {} 条记录，黑名单过滤 {} 条，非白名单过滤 {} 条，最终 {} 条".format(
                len(records), skipped_blacklist, skipped_not_white, len(magnets_only)))

        except Exception as e:
            self._log("[白名单磁力] 生成失败：{}".format(e))

    def _save_magnet(self):
        """保存磁力链接到文件"""
        text = self.magnet_text.get(1.0, tk.END).strip()
        if not text:
            self._log("[磁力] 没有内容可保存")
            return

        fpath = filedialog.asksaveasfilename(
            title="保存磁力链接",
            defaultextension=".txt",
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
            initialfile="magnet-{}.txt".format(time.strftime("%Y-%m-%d")),
        )
        if fpath:
            try:
                with open(fpath, "w", encoding="utf-8") as f:
                    f.write(text)
                self._log("[磁力] 已保存到：{}".format(fpath))
            except Exception as e:
                self._log("[磁力] 保存失败：{}".format(e))

    # ============ Tab 4: 数据库管理 ============
    # [ARCH] 如果将来拆分模块，可将 _build_db_tab 及其相关方法提取到 db_tab.py
    def _build_db_tab(self):
        tab = self._new_page()
        self.nb.add(tab, text="数据库管理")

        btn_frame = ttk.Frame(tab)
        btn_frame.pack(fill=tk.X, padx=10, pady=6)

        ttk.Button(btn_frame, text="刷新115文件到数据库", command=self._run_check_115).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_frame, text="校验番号格式", command=self._run_check_designation).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_frame, text="清理无效路径", command=self._run_clean_db).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_frame, text="去重无码版本", command=self._run_only_one).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_frame, text="外部视频入库", command=self._run_other_video).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_frame, text="查看统计", command=self._show_db_stats).pack(side=tk.LEFT, padx=4)

        # 第二行：JSON 导入导出 + MySQL 迁移
        btn_frame2 = ttk.Frame(tab)
        btn_frame2.pack(fill=tk.X, padx=10, pady=2)

        ttk.Button(btn_frame2, text="导出JSON", command=self._export_json).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_frame2, text="导入JSON", command=self._import_json).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_frame2, text="从MySQL迁移", command=self._migrate_from_mysql).pack(side=tk.LEFT, padx=4)

        # 路径输入
        path_frame = ttk.Frame(tab)
        path_frame.pack(fill=tk.X, padx=10, pady=2)
        ttk.Label(path_frame, text="115路径:").pack(side=tk.LEFT)
        self.db_115_path = ttk.Entry(path_frame, width=50)
        self.db_115_path.insert(0, self.config.get("db_115_path", "Z:/115open/Hp/"))
        self.db_115_path.pack(side=tk.LEFT, padx=4)

        self.db_result = scrolledtext.ScrolledText(tab, font=(MONO_FONT, MONO_FONT_SIZE))
        self.db_result.pack(fill=tk.BOTH, expand=True, padx=10, pady=6)
        self._set_placeholder(self.db_result, "点「查看统计」生成数据库仪表盘")

    def _run_in_thread(self, func):
        """在子线程中运行函数，避免阻塞 UI"""
        t = threading.Thread(target=func, daemon=True)
        t.start()

    # --------------------------------------------------------
    #  实时进度：worker 只写状态，主线程渲染
    # --------------------------------------------------------
    def _post(self, fn):
        """把 UI 操作投递给主线程执行。

        worker 线程直接调 root.after() 本质是在子线程碰 Tk，
        正常跑 mainloop 时多数能侥幸工作，但没有 mainloop 或时机不巧会抛
        "main thread is not in main loop"。这里统一走队列，由主线程消费。
        """
        self._ui_tasks.put(fn)

    def _progress_attach(self, key, master, bar_length=200):
        """在 master 里创建一行进度条并注册（主线程调用）"""
        row = _ProgressRow(master, bar_length=bar_length)
        self._progress_rows[key] = row
        return row

    def _progress_start(self, key, text="扫描中…"):
        """任务开始：置为运行态，进度条先走不确定动画"""
        with self._prog_lock:
            self._prog_seq += 1
            self._progress_state[key] = {
                "phase": "run", "cur": 0, "total": 0, "text": text,
                "t0": time.time(), "upd": time.time(), "seq": self._prog_seq,
            }

    def _progress_update(self, key, cur=None, total=None, text=None,
                         phase=None, done=None):
        """worker 线程调用：只改共享 dict，绝不碰 Tk 控件"""
        with self._prog_lock:
            self._prog_seq += 1
            st = self._progress_state.setdefault(key, {"t0": time.time()})
            if cur is not None:
                st["cur"] = cur
            if total is not None:
                st["total"] = total
            if text is not None:
                st["text"] = text
            if phase is not None:
                st["phase"] = phase
            if done is not None:
                st["done"] = done
            st["upd"] = time.time()
            st["seq"] = self._prog_seq

    def _progress_finish(self, key, text):
        """任务结束：进度条打满并显示耗时"""
        self._progress_update(key, phase="done", done=text)

    def _poll_progress(self):
        """主线程：渲染进度 + 执行 worker 投递的 UI 操作"""
        # 先跑 worker 投递过来的 UI 操作（预览弹窗、表格填充等）
        while True:
            try:
                fn = self._ui_tasks.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                pass

        now = time.time()
        try:
            for key, row in self._progress_rows.items():
                with self._prog_lock:
                    raw = self._progress_state.get(key)
                    st = dict(raw) if raw else None
                if st:
                    row.render(st)
                    # 心跳：单个文件在网盘上卡住时 worker 不会回调，
                    # 这里替它报一声，避免日志长时间空白让人以为死了。
                    if st.get("phase") == "run":
                        idle_for = now - st.get("upd", now)
                        if idle_for >= 6:
                            self._log_throttled(
                                "hb_" + key,
                                "[仍在处理] {} · 已用 {}（单个文件在网盘上较慢时属正常）".format(
                                    st.get("text") or "…",
                                    _fmt_dur(now - st.get("t0", now))),
                                6.0)
        except Exception:
            pass

        # 照片重命名执行：把刚完成的行实时刷到表格（逐行变绿/变红）
        try:
            with self._prog_lock:
                if self._rename_live:
                    pending, self._rename_live = self._rename_live, {}
                else:
                    pending = None
            if pending:
                self._apply_rename_row_states(pending)
        except Exception:
            pass

        self.root.after(120, self._poll_progress)

    def _apply_rename_row_states(self, mapping):
        """按 {原文件名: (状态, tag)} 更新表格行（主线程调用）"""
        tree = getattr(self, "rename_tree", None)
        if tree is None:
            return
        for name, (state, tag) in mapping.items():
            iid = self._rename_row_by_name.get(name)
            if not iid or not tree.exists(iid):
                continue
            vals = list(tree.item(iid, "values"))
            if not vals:
                continue
            vals[0] = state
            tree.item(iid, values=tuple(vals), tags=(tag,))
            try:
                tree.see(iid)
            except Exception:
                pass

    def _log_throttled(self, key, msg, interval=0.8):
        """按时间节流的日志：同一 key 最多每 interval 秒输出一条。

        不再用「每 20 个报一次」——Z 盘单文件可能卡 30 秒，
        按条数节流会出现长时间零反馈；按时间节流则保证每秒都有动静。
        """
        now = time.time()
        if now - self._throttle.get(key, 0) < interval:
            return False
        self._throttle[key] = now
        self._log(msg)
        return True

    def _log_flush(self):
        """把攒着的日志一次写盘"""
        with self._logfile_lock:
            if not self._logfile_buf:
                return
            buf, self._logfile_buf = self._logfile_buf, []
            self._logfile_last = time.time()
        try:
            day_name = time.strftime("%Y-%m-%d")
            os.makedirs("./output/log", exist_ok=True)
            with open("./output/log/{}.txt".format(day_name), "a", encoding="utf-8") as f:
                f.writelines(buf)
        except Exception:
            pass

    def _run_check_115(self):
        path = self.db_115_path.get().strip()
        if not path:
            messagebox.showerror("错误", "请输入115路径")
            return
        self._log("开始扫描115文件：{}".format(path))
        self._run_in_thread(lambda: self._check_115_worker(path))

    def _check_115_worker(self, path):
        try:
            # 批量操作：复用同一连接，减少锁竞争
            con = get_db_conn(timeout=30)
            self._log("构建番号归一化索引...")
            norm_index = _build_norm_fanhao_index(con)
            self._check_115_recursive(path, con, norm_index)
            con.commit()
            con.close()
            self._log("115文件扫描完成")
        except Exception as e:
            self._log("扫描失败：{}".format(e))

    def _check_115_recursive(self, path, con, norm_index=None):
        try:
            file_list = os.listdir(path)
        except PermissionError:
            return
        for file in file_list:
            self._log("[文件] 处理：{}".format(path + file))
            if file in WHITE_LIST:
                continue
            if os.path.isdir(path + "/" + file):
                self._check_115_recursive(path + file + "/", con, norm_index)
                continue
            if "-UC" in file:
                continue
            ret = extract_fanhao_candidates(file)
            if not ret:
                continue
            hit_names = []
            for temp_ret in ret:
                try:
                    cur = con.cursor()
                    cur.execute("SELECT {} FROM av WHERE designation = ?".format(AV_COLUMNS), (temp_ret,))
                    rec = cur.fetchone()
                    while rec is not None:
                        hit_names.append(rec[IDX_NUMBERS_NAME])
                        cur2 = con.cursor()
                        s, v = _append_auto_fields("UPDATE av SET exist_in_115 = ? WHERE numbers_name = ?", (1, rec[IDX_NUMBERS_NAME]), action="检测115")
                        cur2.execute(s, v)
                        s, v = _append_auto_fields("UPDATE av SET local_path = ? WHERE numbers_name = ?", (path + file, rec[IDX_NUMBERS_NAME]), action="检测115")
                        cur2.execute(s, v)
                        cur2.close()
                        rec = cur.fetchone()
                    cur.close()
                    # 每100个文件提交一次，平衡性能和锁持有时间
                    self._check_115_count += 1
                    if self._check_115_count % 100 == 0:
                        con.commit()
                        self._log("[115扫描] 已处理 {} 个文件，已提交".format(self._check_115_count))
                except Exception as e:
                    self._log("数据库错误：{}".format(e))
            # [FIX 2026-11-21] 归一化兜底匹配：精确等值查询未命中时，
            # 用文件名主体/候选番号的归一化形式查内存索引，消除分隔符
            # 差异（连字符vs空格、下划线截断）导致的漏关联。
            if not hit_names and norm_index:
                for nkey in _fanhao_subject_keys(file, ret):
                    names = norm_index.get(nkey)
                    if not names:
                        continue
                    for nn in names:
                        cur2 = con.cursor()
                        s, v = _append_auto_fields("UPDATE av SET exist_in_115 = ? WHERE numbers_name = ?", (1, nn), action="检测115")
                        cur2.execute(s, v)
                        s, v = _append_auto_fields("UPDATE av SET local_path = ? WHERE numbers_name = ?", (path + file, nn), action="检测115")
                        cur2.execute(s, v)
                        cur2.close()
                        hit_names.append(nn)
                    self._log("[115扫描] 归一化匹配：{} -> {}".format(file, ", ".join(names)))
                    break

    def _run_check_designation(self):
        self._log("开始校验番号格式...")
        self._run_in_thread(self._check_designation_worker)

    def _check_designation_worker(self):
        try:
            con = get_db_conn()
            cur = con.cursor()
            cur.execute("SELECT {} FROM av".format(AV_COLUMNS))
            rec = cur.fetchone()
            fixed = 0
            while rec is not None:
                true_fanhao = rec[IDX_DESIGNATION]
                fanhao = rec[IDX_NUMBERS_NAME]
                ret = extract_fanhao_candidates(true_fanhao)
                if ret and ret[0] != true_fanhao:
                    self._log("[修正] {} => {}".format(true_fanhao, ret[0]))
                    link_db_cmd("UPDATE av SET designation = ? WHERE numbers_name = ?", (ret[0], fanhao), action="番号修正")
                    fixed += 1
                rec = cur.fetchone()
            cur.close()
            con.close()
            self._log("番号校验完成，修正 {} 条".format(fixed))
        except Exception as e:
            self._log("校验失败：{}".format(e))

    def _run_clean_db(self):
        # HIG：难以恢复的操作必须二次确认，并说清影响范围
        if not messagebox.askyesno(
                "确认清理无效路径",
                "将扫描所有带本地路径的记录，把磁盘上已不存在的文件路径清空。\n\n"
                "影响：这些记录会失去本地路径，重新下载后才能恢复关联。\n"
                "此操作直接修改数据库，不可撤销。\n\n确定继续？"):
            self._log("已取消：清理无效路径")
            return
        self._log("开始清理无效路径...")
        self._run_in_thread(self._clean_db_worker)

    def _clean_db_worker(self):
        try:
            with db_conn() as con:
                cur = con.cursor()
                cur.execute("SELECT {} FROM av WHERE local_path IS NOT NULL".format(AV_COLUMNS))
                records = cur.fetchall()
                cleaned = 0
                now_str = time.strftime("%Y-%m-%d %H:%M:%S")
                for rec in records:
                    curr_path = rec[IDX_LOCAL_PATH]
                    curr_name = rec[IDX_NUMBERS_NAME]
                    if curr_path and not os.path.isfile(curr_path):
                        cur.execute("UPDATE av SET local_path = NULL, exist_in_115 = NULL, updated_at = ?, last_action = ? WHERE numbers_name = ?",
                                    (now_str, "路径清理", curr_name))
                        self._log("[清理] 路径无效：{}".format(curr_path))
                        cleaned += 1
                con.commit()
                cur.close()
            self._log("清理完成，共清理 {} 条".format(cleaned))
        except Exception as e:
            self._log("清理失败：{}".format(e))

    def _run_only_one(self):
        # HIG：难以恢复的操作必须二次确认，并说清影响范围
        if not messagebox.askyesno(
                "确认去重无码版本",
                "将扫描所有「无码」记录，同一番号只保留一条，其余标记为重复。\n\n"
                "影响：被标记的记录会失去本地路径关联，需要重新下载。\n"
                "此操作直接修改数据库，不可撤销。\n\n确定继续？"):
            self._log("已取消：去重无码版本")
            return
        self._log("开始去重无码版本...")
        self._run_in_thread(self._only_one_worker)

    def _only_one_worker(self):
        try:
            with db_conn() as con:
                cur = con.cursor()
                cur.execute("SELECT {} FROM av WHERE mosaic = ?".format(AV_COLUMNS), ("无码",))
                records = cur.fetchall()
                removed = 0
                now_str = time.strftime("%Y-%m-%d %H:%M:%S")
                for rec in records:
                    fanhao = rec[IDX_DESIGNATION]
                    curr_path = rec[IDX_LOCAL_PATH]
                    curr_name = rec[IDX_NUMBERS_NAME]
                    if curr_path is not None:
                        cur2 = con.cursor()
                        cur2.execute("SELECT count(*) FROM av WHERE designation = ?", (fanhao,))
                        nums = cur2.fetchone()[0]
                        cur2.close()
                        if nums > 1:
                            cur.execute("UPDATE av SET local_path = NULL, updated_at = ?, last_action = ? WHERE numbers_name = ?",
                                        (now_str, "去重清理", curr_name))
                            self._log("[去重] 移除无码版本路径：{}".format(curr_path))
                            removed += 1
                con.commit()
                cur.close()
            self._log("去重完成，移除 {} 条".format(removed))
        except Exception as e:
            self._log("去重失败：{}".format(e))

    def _run_other_video(self):
        path = self.db_115_path.get().strip()
        if not path:
            messagebox.showerror("错误", "请输入路径")
            return
        self._log("开始扫描外部视频：{}".format(path))
        self._run_in_thread(lambda: self._other_video_worker(path))

    def _other_video_worker(self, path):
        try:
            file_list = os.listdir(path)
            added = 0
            for file in file_list:
                cur_file_path = path + file
                con = get_db_conn()
                cur = con.cursor()
                cur.execute("SELECT 1 FROM av WHERE local_path = ?", (cur_file_path,))
                rec = cur.fetchone()
                if rec is not None:
                    cur.close()
                    con.close()
                    continue
                self._log("[外部视频] 添加：{}".format(cur_file_path))
                # 原子获取 max(zzz)+1 避免竞态，INSERT OR IGNORE 防主键冲突
                cur.execute("SELECT COALESCE(MAX(zzz), 0) + 1 FROM av")
                next_zzz = cur.fetchone()[0]
                numbers_name = "zzz-{}".format(next_zzz)
                cur.close()
                con.close()
                try:
                    os.rename(cur_file_path, path + numbers_name + " " + file)
                except Exception:
                    continue
                new_path = path + numbers_name + " " + file
                now_str = time.strftime("%Y-%m-%d %H:%M:%S")
                link_db_cmd(
                    "INSERT OR IGNORE INTO av (numbers_name, name, performer, mosaic, designation, film_name, local_path, zzz, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [numbers_name, file, "zzz", "有码", numbers_name, numbers_name, new_path, next_zzz, now_str, now_str],
                )
                added += 1
            self._log("外部视频入库完成，新增 {} 条".format(added))
        except Exception as e:
            self._log("外部视频入库失败：{}".format(e))

    def _show_db_stats(self):
        """查看统计（功能11：可视化仪表盘）"""
        try:
            con = get_db_conn()
            cur = con.cursor()

            # 基础统计
            stats = {}
            queries = [
                ("total", "SELECT count(*) FROM av"),
                ("local", "SELECT count(*) FROM av WHERE local_path IS NOT NULL"),
                ("ungraded", "SELECT count(*) FROM av WHERE grade IS NULL"),
                ("has_magnet", "SELECT count(*) FROM av WHERE magnet IS NOT NULL"),
                ("blacklist", "SELECT count(*) FROM black_table"),
                ("whitelist", "SELECT count(*) FROM good_performer"),
                ("mosaic_yes", "SELECT count(*) FROM av WHERE mosaic = '有码'"),
                ("mosaic_no", "SELECT count(*) FROM av WHERE mosaic = '无码'"),
            ]
            for key, sql in queries:
                cur.execute(sql)
                stats[key] = cur.fetchone()[0]

            # 评分分布
            cur.execute(
                "SELECT grade, count(*) FROM av WHERE grade IS NOT NULL AND grade >= 0 "
                "GROUP BY grade ORDER BY grade DESC")
            grade_dist = cur.fetchall()

            # TOP 演员
            cur.execute(
                "SELECT performer, count(*) as cnt FROM av "
                "WHERE performer IS NOT NULL AND performer != '' "
                "GROUP BY performer ORDER BY cnt DESC LIMIT 15")
            top_performers = cur.fetchall()

            # 月度入库趋势（按 numbers_name 中的日期部分或按记录顺序近似）
            cur.execute("SELECT count(*) FROM av WHERE local_path IS NOT NULL AND grade IS NOT NULL")
            graded_local = cur.fetchone()[0]

            cur.close()
            con.close()

            # === 生成可视化图表 ===
            self.db_result.delete(1.0, tk.END)
            self.db_result.config(state=tk.NORMAL)

            # 颜色方案
            c = self.theme_colors
            title_fg = c.get("accent", "#3366CC")
            bar_good = "#2ECC71"
            bar_warn = "#F39C12"
            bar_bad = "#E74C3C"
            bar_blue = "#3498DB"
            bar_purple = "#9B59B6"
            bar_teal = "#1ABC9C"

            # 标题
            self.db_result.tag_configure("title", foreground=title_fg, font=(MONO_FONT, 12, "bold"))
            self.db_result.tag_configure("subtitle", foreground=title_fg, font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
            self.db_result.tag_configure("bar_g", foreground=bar_good, font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
            self.db_result.tag_configure("bar_w", foreground=bar_warn, font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
            self.db_result.tag_configure("bar_b", foreground=bar_bad, font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
            self.db_result.tag_configure("bar_bl", foreground=bar_blue, font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
            self.db_result.tag_configure("bar_p", foreground=bar_purple, font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
            self.db_result.tag_configure("bar_t", foreground=bar_teal, font=(MONO_FONT, MONO_FONT_SIZE, "bold"))
            self.db_result.tag_configure("sep", foreground=c["separator"])

            self.db_result.insert(tk.END, "╔══════════════════════════════════════╗\n", "title")
            self.db_result.insert(tk.END, "║       syaA 数据统计仪表盘           ║\n", "title")
            self.db_result.insert(tk.END, "╚══════════════════════════════════════╝\n\n", "title")

            # --- 概览卡片 ---
            self.db_result.insert(tk.END, "▎ 总览\n", "subtitle")
            self.db_result.insert(tk.END, "  全量视频: {}  |  本地视频: {}  |  已评分: {}\n".format(
                stats["total"], stats["local"], graded_local))
            self.db_result.insert(tk.END, "  未评分: {}  |  有磁力: {}  |  黑名单: {}  |  关注: {}\n\n".format(
                stats["ungraded"], stats["has_magnet"], stats["blacklist"], stats["whitelist"]))

            # --- 码制比例 ---
            self.db_result.insert(tk.END, "▎ 码制比例\n", "subtitle")
            total_mosaic = stats["mosaic_yes"] + stats["mosaic_no"]
            if total_mosaic > 0:
                yes_pct = stats["mosaic_yes"] / total_mosaic * 100
                no_pct = stats["mosaic_no"] / total_mosaic * 100
                yes_bar_len = max(1, int(yes_pct / 100 * 30))
                no_bar_len = max(1, int(no_pct / 100 * 30))
                self.db_result.insert(tk.END, "  有码 ", "bar_bl")
                self.db_result.insert(tk.END, "█" * yes_bar_len, "bar_bl")
                self.db_result.insert(tk.END, " {} ({:.1f}%)\n".format(stats["mosaic_yes"], yes_pct))
                self.db_result.insert(tk.END, "  无码 ", "bar_t")
                self.db_result.insert(tk.END, "█" * no_bar_len, "bar_t")
                self.db_result.insert(tk.END, " {} ({:.1f}%)\n\n".format(stats["mosaic_no"], no_pct))

            # --- 评分分布图 ---
            self.db_result.insert(tk.END, "▎ 评分分布\n", "subtitle")
            if grade_dist:
                buckets = {}
                below_60 = 0
                for g, cnt in grade_dist:
                    if g < 60:
                        below_60 += cnt
                    else:
                        band = (g // 10) * 10
                        buckets[band] = buckets.get(band, 0) + cnt
                max_cnt = max(max(buckets.values()), below_60) if buckets else below_60
                if max_cnt == 0:
                    max_cnt = 1

                for band in sorted(buckets.keys(), reverse=True):
                    label = "100分" if band >= 100 else "{}-{}分".format(band, band + 9)
                    cnt = buckets[band]
                    bar_len = max(1, int(cnt / max_cnt * 25))
                    if band >= 90:
                        tag = "bar_g"
                    elif band >= 70:
                        tag = "bar_w"
                    else:
                        tag = "bar_b"
                    self.db_result.insert(tk.END, "  {:>8s} ".format(label))
                    self.db_result.insert(tk.END, "█" * bar_len, tag)
                    self.db_result.insert(tk.END, " {}部\n".format(cnt))
                if below_60 > 0:
                    bar_len = max(1, int(below_60 / max_cnt * 25))
                    self.db_result.insert(tk.END, "  {:>8s} ".format("60分以下"))
                    self.db_result.insert(tk.END, "█" * bar_len, "bar_b")
                    self.db_result.insert(tk.END, " {}部\n".format(below_60))

            self.db_result.insert(tk.END, "\n")

            # --- TOP 演员 ---
            self.db_result.insert(tk.END, "▎ TOP 15 演员（按视频数量）\n", "subtitle")
            if top_performers:
                max_cnt = top_performers[0][1] if top_performers else 1
                for i, (name, cnt) in enumerate(top_performers):
                    bar_len = max(1, int(cnt / max_cnt * 20))
                    clean_name = _clean_performer(name) if name else "?"
                    display_name = clean_name[:12] + (".." if len(clean_name) > 12 else "")
                    self.db_result.insert(tk.END, "  {:>2}. {:<14s}".format(i + 1, display_name))
                    self.db_result.insert(tk.END, "█" * bar_len, "bar_p")
                    self.db_result.insert(tk.END, " {}部\n".format(cnt))

            self.db_result.insert(tk.END, "\n" + "─" * 40 + "\n", "sep")
            self.db_result.insert(tk.END, "生成时间: {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S")))

            self.db_result.config(state=tk.DISABLED)

        except Exception as e:
            self._log("统计查询失败：{}".format(e))

    # ============ JSON 导出/导入 + MySQL 迁移 ============
    def _export_json(self):
        """将数据库导出为 JSON 文件"""
        fpath = filedialog.asksaveasfilename(
            title="导出JSON",
            defaultextension=".json",
            filetypes=[("JSON文件", "*.json"), ("所有文件", "*.*")],
            initialfile="syaA_export_{}.json".format(time.strftime("%Y%m%d_%H%M%S")),
        )
        if not fpath:
            return
        self._log("开始导出JSON：{}".format(fpath))
        self._run_in_thread(lambda: self._export_json_worker(fpath))

    def _export_json_worker(self, fpath):
        try:
            con = get_db_conn()
            cur = con.cursor()

            # 导出 av 表
            cur.execute("SELECT * FROM av")
            av_cols = [desc[0] for desc in cur.description]
            av_rows = cur.fetchall()
            av_list = [dict(zip(av_cols, row)) for row in av_rows]

            # 导出 black_table
            cur.execute("SELECT * FROM black_table")
            bt_cols = [desc[0] for desc in cur.description]
            bt_rows = cur.fetchall()
            bt_list = [dict(zip(bt_cols, row)) for row in bt_rows]

            # 导出 good_performer
            cur.execute("SELECT * FROM good_performer")
            gp_cols = [desc[0] for desc in cur.description]
            gp_rows = cur.fetchall()
            gp_list = [dict(zip(gp_cols, row)) for row in gp_rows]

            cur.close()
            con.close()

            data = {
                "export_time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "version": 1,
                "av": av_list,
                "black_table": bt_list,
                "good_performer": gp_list,
            }

            with open(fpath, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

            self._log("[JSON] 导出完成：av {} 条, black_table {} 条, good_performer {} 条".format(
                len(av_list), len(bt_list), len(gp_list)))
            self._log("[JSON] 文件：{}".format(fpath))
        except Exception as e:
            self._log("[JSON] 导出失败：{}".format(e))

    def _import_json(self):
        """从 JSON 文件导入数据到 SQLite"""
        fpath = filedialog.askopenfilename(
            title="导入JSON",
            filetypes=[("JSON文件", "*.json"), ("所有文件", "*.*")],
        )
        if not fpath:
            return
        self._log("开始导入JSON：{}".format(fpath))
        self._run_in_thread(lambda: self._import_json_worker(fpath))

    def _import_json_worker(self, fpath):
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)

            con = get_db_conn()
            cur = con.cursor()

            # av 表字段
            av_cols = ["numbers_name", "name", "magnet", "hot_num", "performer",
                       "size", "mosaic", "view", "reply", "designation",
                       "film_name", "grade", "exist_in_115", "local_path", "zzz"]
            av_inserted = 0
            av_skipped = 0
            for row in data.get("av", []):
                # 只导入字典中存在的字段
                vals = [row.get(col) for col in av_cols]
                try:
                    cur.execute(
                        "INSERT OR IGNORE INTO av ({}) VALUES ({})".format(
                            ", ".join(av_cols), ", ".join(["?"] * len(av_cols))
                        ), vals
                    )
                    if cur.rowcount > 0:
                        av_inserted += 1
                    else:
                        av_skipped += 1
                except Exception as e:
                    self._log("[JSON] av 跳过(错误)：{} | {}".format(row.get("numbers_name", "?"), e))
                    av_skipped += 1

            # black_table
            bt_inserted = 0
            bt_skipped = 0
            for row in data.get("black_table", []):
                name = row.get("name", "")
                if not name:
                    continue
                try:
                    cur.execute("INSERT OR IGNORE INTO black_table (name) VALUES (?)", (name,))
                    if cur.rowcount > 0:
                        bt_inserted += 1
                    else:
                        bt_skipped += 1
                except Exception:
                    bt_skipped += 1

            # good_performer
            gp_inserted = 0
            gp_skipped = 0
            for row in data.get("good_performer", []):
                name = row.get("name", "")
                if not name:
                    continue
                try:
                    cur.execute("INSERT OR IGNORE INTO good_performer (name) VALUES (?)", (name,))
                    if cur.rowcount > 0:
                        gp_inserted += 1
                    else:
                        gp_skipped += 1
                except Exception:
                    gp_skipped += 1

            con.commit()
            cur.close()
            con.close()

            self._log("[JSON] 导入完成：av 新增{}/跳过{}, black_table 新增{}/跳过{}, good_performer 新增{}/跳过{}".format(
                av_inserted, av_skipped, bt_inserted, bt_skipped, gp_inserted, gp_skipped))
        except Exception as e:
            self._log("[JSON] 导入失败：{}".format(e))

    def _migrate_from_mysql(self):
        """从 MySQL 数据库迁移数据到当前 SQLite"""
        # 先检查 SQLite 是否已有数据
        try:
            con = get_db_conn()
            cur = con.cursor()
            cur.execute("SELECT count(*) FROM av")
            cnt = cur.fetchone()[0]
            cur.close()
            con.close()
            if cnt > 0:
                if not messagebox.askyesno("确认",
                    "当前 SQLite 数据库已有 {} 条 av 记录。\n迁移前会先清空 SQLite 数据，是否继续？".format(cnt)):
                    return
        except Exception:
            pass
        self._log("开始从 MySQL 迁移数据到 SQLite...")
        self._run_in_thread(self._migrate_mysql_worker)

    def _migrate_mysql_worker(self):
        try:
            import pymysql
        except ImportError:
            self._log("[MySQL迁移] 未安装 pymysql，请先：pip install pymysql")
            return
        # 从环境变量读取 MySQL 连接信息，避免密码硬编码到公开仓库
        mysql_user = os.environ.get("SYAA_MYSQL_USER", "root")
        mysql_password = os.environ.get("SYAA_MYSQL_PASSWORD", "")
        mysql_host = os.environ.get("SYAA_MYSQL_HOST", "localhost")
        mysql_port = int(os.environ.get("SYAA_MYSQL_PORT", "3306"))
        mysql_database = os.environ.get("SYAA_MYSQL_DATABASE", "h_db")
        if not mysql_password:
            self._log("[MySQL迁移] 未设置环境变量 SYAA_MYSQL_PASSWORD，请先设置后再迁移")
            self._log("[MySQL迁移] 需要的环境变量：SYAA_MYSQL_USER, SYAA_MYSQL_PASSWORD, SYAA_MYSQL_HOST, SYAA_MYSQL_PORT, SYAA_MYSQL_DATABASE")
            return
        try:
            mysql_con = pymysql.connect(
                user=mysql_user,
                password=mysql_password,
                host=mysql_host,
                port=mysql_port,
                database=mysql_database,
            )
        except Exception as e:
            self._log("[MySQL迁移] 连接 MySQL 失败：{}".format(e))
            return

        try:
            mysql_cur = mysql_con.cursor()

            # ===== 清空 SQLite 数据，确保干净迁移 =====
            sqlite_con = get_db_conn()
            sqlite_cur = sqlite_con.cursor()
            sqlite_cur.execute("DELETE FROM av")
            sqlite_cur.execute("DELETE FROM black_table")
            sqlite_cur.execute("DELETE FROM good_performer")
            sqlite_con.commit()
            self._log("[MySQL迁移] 已清空 SQLite 旧数据")

            # ===== 获取 SQLite 表结构，用于列名映射 =====
            sqlite_cur.execute("PRAGMA table_info(av)")
            sqlite_av_cols = [row[1] for row in sqlite_cur.fetchall()]
            self._log("[MySQL迁移] SQLite av 表列名：{}".format(sqlite_av_cols))

            # ===== 迁移 av 表 =====
            mysql_cur.execute("SELECT * FROM av")
            mysql_av_cols = [desc[0] for desc in mysql_cur.description]
            mysql_av_rows = mysql_cur.fetchall()
            self._log("[MySQL迁移] av 表：读取 {} 条，MySQL列名：{}".format(len(mysql_av_rows), mysql_av_cols))

            # 只取两边都有的列
            common_av_cols = [c for c in mysql_av_cols if c in sqlite_av_cols]
            self._log("[MySQL迁移] av 表：公共列({})= {}".format(len(common_av_cols), common_av_cols))
            if len(common_av_cols) == 0:
                self._log("[MySQL迁移] av 表：无公共列，跳过！")
            else:
                mysql_col_indices = [mysql_av_cols.index(c) for c in common_av_cols]
                av_inserted = 0
                av_skipped = 0
                av_errors = 0
                first_error = ""
                for row in mysql_av_rows:
                    vals = [row[i] for i in mysql_col_indices]
                    try:
                        sqlite_cur.execute(
                            "INSERT OR IGNORE INTO av ({}) VALUES ({})".format(
                                ", ".join(common_av_cols), ", ".join(["?"] * len(common_av_cols))
                            ), vals
                        )
                        if sqlite_cur.rowcount > 0:
                            av_inserted += 1
                        else:
                            av_skipped += 1
                    except Exception as e:
                        av_errors += 1
                        if not first_error:
                            first_error = str(e)
                self._log("[MySQL迁移] av 表：新增 {} 条，跳过(重复) {} 条，错误 {} 条".format(
                    av_inserted, av_skipped, av_errors))
                if first_error:
                    self._log("[MySQL迁移] av 表首条错误：{}".format(first_error))

            # 迁移 black_table
            mysql_cur.execute("SELECT * FROM black_table")
            bt_cols = [desc[0] for desc in mysql_cur.description]
            bt_rows = mysql_cur.fetchall()
            bt_inserted = 0
            for row in bt_rows:
                name = row[0]
                if name:
                    try:
                        sqlite_cur.execute("INSERT OR IGNORE INTO black_table (name) VALUES (?)", (name,))
                        if sqlite_cur.rowcount > 0:
                            bt_inserted += 1
                    except Exception:
                        pass
            self._log("[MySQL迁移] black_table：读取 {} 条，新增 {} 条".format(len(bt_rows), bt_inserted))

            # 迁移 good_performer
            mysql_cur.execute("SELECT * FROM good_performer")
            gp_rows = mysql_cur.fetchall()
            gp_inserted = 0
            for row in gp_rows:
                name = row[0]
                if name:
                    try:
                        sqlite_cur.execute("INSERT OR IGNORE INTO good_performer (name) VALUES (?)", (name,))
                        if sqlite_cur.rowcount > 0:
                            gp_inserted += 1
                    except Exception:
                        pass
            self._log("[MySQL迁移] good_performer：读取 {} 条，新增 {} 条".format(len(gp_rows), gp_inserted))

            sqlite_con.commit()
            sqlite_cur.close()
            sqlite_con.close()
            mysql_cur.close()
            mysql_con.close()

            self._log("[MySQL迁移] 迁移完成！")
        except Exception as e:
            self._log("[MySQL迁移] 迁移失败：{}".format(e))

    # ============ Tab 5: 文件整理 ============
    # [ARCH] 如果将来拆分模块，可将 _build_file_tab 及其相关方法提取到 file_tab.py
    def _build_file_tab(self):
        tab = self._new_page()
        self.nb.add(tab, text="文件整理")

        # ---- 卡片：操作路径（清理 / 搬运共用源目录）----
        pcard = _Card(tab, "操作路径", sub="清理与搬运共用的源目录")
        pcard.pack(fill=tk.X, padx=10, pady=(2, PAD_SECTION))

        pform = pcard.form()
        self.file_path = pform.entry(
            "操作路径", 52, value=self.config.get("file_path", "Z:/115open/云下载/"))
        pform.button("浏览...", self._browse_file_path)

        # ---- 卡片：清理 ----
        ccard = _Card(tab, "清理", sub="按规则删除文件与文件夹（危险操作集中在右侧）")
        ccard.pack(fill=tk.X, padx=10, pady=(0, PAD_SECTION))

        cform = ccard.form()
        self.small_file_mb = cform.entry(
            "小文件阈值(MB)", 6, value=self.config.get("small_file_mb", "50"))
        self.low_grade_val = cform.entry(
            "低分阈值", 6, value=self.config.get("low_grade_val", "50"))
        self.keyword_val = cform.entry("关键词", 14)

        cbar = ccard.btnbar()
        cbar.danger("删除垃圾文件", lambda: self._run_file_task("garbage"))
        cbar.danger("删除空文件夹", lambda: self._run_file_task("empty"))
        cbar.danger("删除小文件", lambda: self._run_file_task("small"))
        cbar.danger("删除低分视频", lambda: self._run_file_task("lowgrade"))
        cbar.danger("删除黑名单演员视频", lambda: self._run_file_task("black"))
        cbar.danger("关键词删除", lambda: self._run_file_task("keyword"))

        # ---- 卡片：搬运到目标目录 ----
        mcard = _Card(tab, "搬运到目标目录", sub="云下载 → Hp 的整备动作")
        mcard.pack(fill=tk.X, padx=10, pady=(0, PAD_SECTION))

        mform = mcard.form()
        self.file_dst_path = mform.entry(
            "目标路径", 46, value=self.config.get("file_dst_path", "Z:/115open/Hp/"))

        mbar = mcard.btnbar()
        mbar.primary("一键整理流水线(云下载=>Hp)",
                     lambda: self._run_file_task("pipeline"))
        mbar.add("搬运视频", lambda: self._run_file_task("move"))
        mbar.add("重命名视频", lambda: self._run_file_task("rename"))

        # ---- 卡片：高分收集 ----
        gcard = _Card(tab, "高分收集", sub="按评分把视频集中到收藏目录（先预览后执行）")
        gcard.pack(fill=tk.X, padx=10)

        gform = gcard.form()
        self.collect_grade = gform.entry(
            "高分阈值", 6, value=self.config.get("collect_grade", "90"))
        self.collect_dst_path = gform.entry(
            "收集到", 40, value=self.config.get("collect_dst_path", ""))
        gform.button("浏览...", self._browse_collect_path)

        gbar = gcard.btnbar()
        gbar.primary("高分收集", lambda: self._run_file_task("collect_preview"))

    def _browse_collect_path(self):
        path = filedialog.askdirectory()
        if path:
            self.collect_dst_path.delete(0, tk.END)
            self.collect_dst_path.insert(0, path.replace("/", "\\") + "\\")

    def _browse_file_path(self):
        path = filedialog.askdirectory()
        if path:
            self.file_path.delete(0, tk.END)
            self.file_path.insert(0, path.replace("/", "\\") + "\\")

    def _run_file_task(self, task_type):
        src_path = self.file_path.get().strip()
        dst_path = self.file_dst_path.get().strip()

        if task_type == "pipeline":
            self._log("开始一键整理流水线...")
            self._run_in_thread(lambda: self._pipeline_worker(src_path, dst_path))
            return

        if task_type == "collect_preview":
            try:
                grade = int(self.collect_grade.get())
            except ValueError:
                messagebox.showerror("错误", "分数阈值必须是整数")
                return
            dst = self.collect_dst_path.get().strip()
            if not dst:
                messagebox.showerror("错误", "请输入收集目标路径")
                return
            self._log("正在预览高分收集（≥{}分）=> {}...".format(grade, dst))
            self._run_in_thread(lambda: self._collect_preview_worker(grade, dst))
            return

        if not src_path and task_type != "black" and task_type != "keyword":
            messagebox.showerror("错误", "请输入路径")
            return

        if task_type == "garbage":
            self._log("开始删除垃圾文件：{}".format(src_path))
            self._run_in_thread(lambda: self._delete_garbage_worker(src_path))
        elif task_type == "empty":
            self._log("开始删除空文件夹：{}".format(src_path))
            self._run_in_thread(lambda: self._delete_empty_worker(src_path))
        elif task_type == "small":
            try:
                mb = int(self.small_file_mb.get())
            except ValueError:
                messagebox.showerror("错误", "阈值必须是整数")
                return
            self._log("开始删除小文件（<{}MB）：{}".format(mb, src_path))
            self._run_in_thread(lambda: self._delete_small_worker(src_path, mb))
        elif task_type == "rename":
            self._log("开始重命名：{}".format(src_path))
            self._run_in_thread(lambda: self._rename_worker(src_path))
        elif task_type == "move":
            if not dst_path:
                messagebox.showerror("错误", "请输入目标路径")
                return
            self._log("开始搬运：{} => {}".format(src_path, dst_path))
            self._run_in_thread(lambda: self._move_worker(src_path, dst_path))
        elif task_type == "black":
            self._log("开始删除黑名单演员视频...")
            self._run_in_thread(self._delete_black_worker)
        elif task_type == "lowgrade":
            try:
                grade = int(self.low_grade_val.get())
            except ValueError:
                messagebox.showerror("错误", "分数必须是整数")
                return
            self._log("开始删除低分视频（<={}分）...".format(grade))
            self._run_in_thread(lambda: self._delete_lowgrade_worker(grade))
        elif task_type == "keyword":
            kw = self.keyword_val.get().strip()
            if not kw:
                messagebox.showerror("错误", "请输入关键词")
                return
            self._log("开始关键词删除：{}".format(kw))
            self._run_in_thread(lambda: self._delete_keyword_worker(kw))

    def _delete_garbage_worker(self, path):
        try:
            self._delete_garbage_recursive(path)
            self._log("垃圾文件清理完成")
        except Exception as e:
            self._log("垃圾文件清理失败：{}".format(e))

    def _delete_garbage_recursive(self, path):
        try:
            file_list = os.listdir(path)
        except PermissionError:
            return
        for file in file_list:
            self._log("[文件] 处理：{}".format(path + file))
            if file in WHITE_LIST:
                continue
            if os.path.isdir(path + file):
                try:
                    if len(os.listdir(path + file)) == 0:
                        os.rmdir(path + file)
                        self._log("[删除] 空文件夹：{}".format(path + file))
                        continue
                except PermissionError:
                    pass
                self._delete_garbage_recursive(path + file + "/")
                continue
            try:
                size = os.path.getsize(path + file)
                if size < 50000000:
                    os.remove(path + file)
                    self._log("[删除] 小于50M：{}".format(path + file))
                    continue
            except FileNotFoundError:
                continue
            if file in DEL_FILE_NAME_LIST:
                try:
                    os.remove(path + file)
                    self._log("[删除] 垃圾文件：{}".format(path + file))
                except FileNotFoundError:
                    pass

    def _delete_empty_worker(self, path):
        try:
            self._delete_empty_recursive(path)
            self._log("空文件夹清理完成")
        except Exception as e:
            self._log("空文件夹清理失败：{}".format(e))

    def _delete_empty_recursive(self, path):
        try:
            file_list = os.listdir(path)
        except PermissionError:
            return
        for file in file_list:
            if file in WHITE_LIST:
                continue
            if os.path.isdir(path + file):
                try:
                    if len(os.listdir(path + file)) == 0:
                        os.rmdir(path + file)
                        self._log("[删除] 空文件夹：{}".format(path + file))
                        continue
                except PermissionError:
                    pass
                self._delete_empty_recursive(path + file + "/")

    def _delete_small_worker(self, path, mb):
        try:
            self._delete_small_recursive(path, mb)
            self._log("小文件清理完成")
        except Exception as e:
            self._log("小文件清理失败：{}".format(e))

    def _delete_small_recursive(self, path, mb):
        try:
            file_list = os.listdir(path)
        except PermissionError:
            return
        for file in file_list:
            if file in WHITE_LIST:
                continue
            if os.path.isdir(path + file):
                try:
                    if len(os.listdir(path + file)) == 0:
                        continue
                except PermissionError:
                    pass
                self._delete_small_recursive(path + file + "/", mb)
                continue
            try:
                size = os.path.getsize(path + file)
                if size < mb * 1000000:
                    os.remove(path + file)
                    self._log("[删除] 小于{}MB：{}".format(mb, path + file))
            except FileNotFoundError:
                pass

    # ==================== 拍平目录 ====================

    def _build_flatten_tab(self):
        tab = self._new_page()
        self.nb.add(tab, text="拍平目录")

        row1 = ttk.Frame(tab)
        row1.pack(fill=tk.X, padx=10, pady=6)

        ttk.Label(row1, text="目标目录:").pack(side=tk.LEFT)
        self.flatten_path = ttk.Entry(row1, width=50)
        self.flatten_path.insert(0, self.config.get("flatten_path", ""))
        self.flatten_path.pack(side=tk.LEFT, padx=4)
        ttk.Button(row1, text="浏览...", command=self._browse_flatten_path).pack(side=tk.LEFT, padx=4)

        row2 = ttk.Frame(tab)
        row2.pack(fill=tk.X, padx=10, pady=2)

        ttk.Button(row2, text="方案预览", command=self._on_flatten_preview).pack(side=tk.LEFT, padx=4)
        ttk.Button(row2, text="方案执行", command=self._on_flatten_execute).pack(side=tk.LEFT, padx=4)

        # 说明单独占一行：和按钮挤在同一行时，窗口稍窄就会被裁掉尾部
        ttk.Label(
            tab,
            text="说明：目标目录下所有子目录的照片/视频移到顶层；重名自动加 _1 后缀；移完删除空目录；跳过白名单目录",
            style="Secondary.TLabel",
        ).pack(fill=tk.X, padx=14, pady=(2, 0))

        # 实时进度：扫描/移动阶段逐个文件反馈，避免大目录长时间无响应
        self.flatten_prog = self._progress_attach("flatten", tab, bar_length=220)
        self.flatten_prog.pack(fill=tk.X, padx=10, pady=(6, 0))

    def _browse_flatten_path(self):
        path = filedialog.askdirectory()
        if path:
            self.flatten_path.delete(0, tk.END)
            self.flatten_path.insert(0, path.replace("/", "\\") + "\\")

    def _get_flatten_path(self):
        path = self.flatten_path.get().strip()
        if not path:
            messagebox.showerror("错误", "请选择目标目录")
            return None
        if not os.path.isdir(path):
            messagebox.showerror("错误", "目录不存在：{}".format(path))
            return None
        self.config["flatten_path"] = path
        save_config(self.config)
        return path

    def _on_flatten_preview(self):
        path = self._get_flatten_path()
        if path is None:
            return
        self._log("拍平方案预览：{}".format(path))
        self._run_in_thread(lambda: self._flatten_preview_worker(path))

    def _on_flatten_execute(self):
        path = self._get_flatten_path()
        if path is None:
            return
        if not messagebox.askyesno(
            "确认执行",
            "将把目标目录下所有子目录的照片/视频移动到顶层目录：\n{}\n\n"
            "重名文件自动加后缀，移完删除空目录。\n确认执行？".format(path)
        ):
            return
        self._log("拍平方案执行：{}".format(path))
        self._run_in_thread(lambda: self._flatten_execute_worker(path))

    def _flatten_scan(self, root_path, progress_cb=None):
        """扫描目录生成拍平方案。

        返回 (moves, empty_dirs, top_cnt)：
        moves = [(src, dst, note)]，note 为 "移动" 或 "重名改名"
        empty_dirs = [dir] 按深度从深到浅排序的可删除空目录列表

        progress_cb(stage, cur, total, note)：stage 为 "walk"（遍历目录，total=0 未知）
        或 "empty"（检测空目录，total=目录总数）。Z 盘上目录多时这一步很慢，
        没有回调的话界面会长时间毫无反应。
        """
        root_path = os.path.normpath(root_path)

        # dirpath -> 将被移走的文件名集合
        media_by_dir = {}
        all_dirs = set()
        dir_cnt = 0
        file_cnt = 0
        last_cb = 0.0

        for dirpath, dirnames, filenames in os.walk(root_path):
            # 跳过白名单目录（整个子树不进入，保证其内容不被移动/删除）
            dirnames[:] = [d for d in dirnames if d not in WHITE_LIST]
            dir_cnt += 1
            file_cnt += len(filenames)
            all_dirs.add(os.path.normpath(dirpath))
            for fn in filenames:
                ext = os.path.splitext(fn)[1].lower()
                if ext in FLATTEN_MEDIA_EXTS:
                    media_by_dir.setdefault(os.path.normpath(dirpath), set()).add(fn)
            if progress_cb:
                now = time.time()
                if now - last_cb >= 0.25:
                    last_cb = now
                    progress_cb("walk", dir_cnt, 0, dirpath)

        # 顶层已有名字（含目录名，防止文件移到顶层时与目录撞名）
        taken = set()
        try:
            taken = {n.lower() for n in os.listdir(root_path)}
        except OSError:
            pass

        moves = []
        for d in sorted(media_by_dir.keys()):
            if d == root_path:
                continue  # 顶层文件不动
            for fn in sorted(media_by_dir[d]):
                src = os.path.join(d, fn)
                stem, ext = os.path.splitext(fn)
                name = fn
                i = 1
                while name.lower() in taken:
                    name = "{}_{}{}".format(stem, i, ext)
                    i += 1
                taken.add(name.lower())
                note = "移动" if name == fn else "重名改名"
                moves.append((src, os.path.join(root_path, name), note))

        # 计算移完后变空的目录（含只剩余空子目录的父目录）
        def is_empty_after(d):
            try:
                entries = os.listdir(d)
            except OSError:
                return False
            for e in entries:
                if e in media_by_dir.get(d, set()):
                    continue  # 该文件将被移走
                full = os.path.normpath(os.path.join(d, e))
                if os.path.isdir(full) and full in all_dirs and is_empty_after(full):
                    continue  # 空子目录，将被删除
                return False
            return True

        empty_dirs = []
        total_dirs = len(all_dirs)
        for checked, d in enumerate(
            sorted(all_dirs, key=lambda x: x.count(os.sep), reverse=True), 1
        ):
            if progress_cb:
                now = time.time()
                if now - last_cb >= 0.25 or checked == total_dirs:
                    last_cb = now
                    progress_cb("empty", checked, total_dirs, d)
            if d != root_path and is_empty_after(d):
                empty_dirs.append(d)

        empty_dirs.sort(key=lambda x: x.count(os.sep), reverse=True)
        top_cnt = len(media_by_dir.get(root_path, set()))
        return moves, empty_dirs, top_cnt

    def _flatten_preview_worker(self, path):
        self._progress_start("flatten", "扫描目录中…")
        self._log("拍平预览：开始扫描 {}".format(path))

        def cb(stage, cur, total, note):
            if stage == "walk":
                self._progress_update("flatten", cur=0, total=0,
                                      text="已遍历 {} 个目录 · {}".format(
                                          cur, os.path.basename(note) or note))
                self._log_throttled(
                    "flat_scan",
                    "[拍平扫描] 已遍历 {} 个目录，当前：{}".format(cur, note), 1.2)
            else:
                self._progress_update("flatten", cur=cur, total=total,
                                      text="检测空目录 · {}".format(
                                          os.path.basename(note) or note))
                self._log_throttled(
                    "flat_empty",
                    "[拍平扫描] 检测空目录 {}/{}".format(cur, total), 1.2)

        try:
            moves, empty_dirs, top_cnt = self._flatten_scan(path, progress_cb=cb)
        except Exception as e:
            self._log("拍平预览失败：{}".format(e))
            self._progress_finish("flatten", "扫描失败")
            return

        if not moves and not empty_dirs:
            self._progress_finish("flatten", "扫描完成，无可处理项")
            if top_cnt > 0:
                self._log(
                    "拍平预览：子目录中没有待移动的照片/视频；"
                    "顶层已有 {} 个照片/视频（保持不动）".format(top_cnt)
                )
            else:
                self._log("拍平预览：没有需要移动的照片/视频")
            return
        self._progress_finish(
            "flatten", "扫描完成：{} 个待移动，{} 个空目录".format(len(moves), len(empty_dirs)))
        if top_cnt > 0:
            self._log("拍平预览：顶层已有 {} 个照片/视频（保持不动）".format(top_cnt))
        self._post(lambda: self._show_flatten_preview(path, moves, empty_dirs, top_cnt))

    def _show_flatten_preview(self, path, moves, empty_dirs, top_cnt=0):
        """显示拍平方案预览窗口"""
        win = tk.Toplevel(self.root)
        win.title("拍平方案预览")
        win.geometry(_geom(980, 620))
        win.transient(self.root)
        win.grab_set()

        rename_cnt = sum(1 for _, _, note in moves if note == "重名改名")
        summary = "目录：{} | 移动文件：{} 个（重名改名 {} 个）| 删除空目录：{} 个".format(
            path, len(moves), rename_cnt, len(empty_dirs)
        )
        if top_cnt > 0:
            summary += " | 顶层已有 {} 个照片/视频保持不动".format(top_cnt)
        ttk.Label(win, text=summary, wraplength=_px(950), font=(UI_FONT, UI_FONT_SIZE)).pack(
            anchor=tk.W, padx=10, pady=8
        )

        text_frame = ttk.Frame(win)
        text_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=4)

        txt = tk.Text(text_frame, wrap=tk.NONE, font=(MONO_FONT, MONO_FONT_SMALL))
        ys = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=txt.yview)
        xs = ttk.Scrollbar(text_frame, orient=tk.HORIZONTAL, command=txt.xview)
        txt.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        txt.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)

        for src, dst, note in moves:
            tag = "[改名]" if note == "重名改名" else "[移动]"
            txt.insert(tk.END, "{} {} => {}\n".format(tag, src, dst))
        for d in empty_dirs:
            txt.insert(tk.END, "[删目录] {}\n".format(d))
        txt.configure(state=tk.DISABLED)

        ttk.Button(win, text="关闭", command=win.destroy).pack(pady=6)

    def _flatten_execute_worker(self, path):
        self._progress_start("flatten", "扫描目录中…")

        def scan_cb(stage, cur, total, note):
            if stage == "walk":
                self._progress_update("flatten", cur=0, total=0,
                                      text="已遍历 {} 个目录".format(cur))
                self._log_throttled(
                    "flat_scan",
                    "[拍平-扫描] 已遍历 {} 个目录，当前：{}".format(cur, note), 1.2)
            else:
                self._progress_update("flatten", cur=cur, total=total,
                                      text="检测空目录 · {}".format(
                                          os.path.basename(note) or note))

        try:
            moves, empty_dirs, top_cnt = self._flatten_scan(path, progress_cb=scan_cb)
        except Exception as e:
            self._log("拍平执行失败（扫描阶段）：{}".format(e))
            self._progress_finish("flatten", "扫描失败")
            return

        if not moves and not empty_dirs:
            self._progress_finish("flatten", "无可处理项")
            if top_cnt > 0:
                self._log(
                    "拍平执行：子目录中没有待移动的照片/视频；"
                    "顶层已有 {} 个照片/视频（保持不动）".format(top_cnt)
                )
            else:
                self._log("拍平执行：没有需要处理的文件")
            return

        total_moves = len(moves)
        total_rmdir = len(empty_dirs)
        # 整个操作算一条进度（移动 + 删目录），避免阶段切换时进度条倒退
        total_all = total_moves + total_rmdir
        self._log("拍平执行：共 {} 个文件待移动，{} 个空目录待删除".format(
            total_moves, total_rmdir))
        ok = fail = rename_cnt = 0
        for idx, (src, dst, note) in enumerate(moves, 1):
            base = os.path.basename(src)
            # 逐个文件刷新进度条（不走日志队列，界面即时变化）
            self._progress_update("flatten", cur=idx, total=total_all, text=base)

            if not os.path.exists(src):
                fail += 1
                self._log("[拍平] 源文件不存在，跳过：{}".format(src))
                continue
            # 执行时如果目标又被占用（预览后目录发生变化），重新找空闲名字
            if os.path.exists(dst):
                stem, ext = os.path.splitext(dst)
                i = 1
                while os.path.exists("{}_{}{}".format(stem, i, ext)):
                    i += 1
                dst = "{}_{}{}".format(stem, i, ext)
                note = "重名改名"
            try:
                os.rename(src, dst)
                ok += 1
                if note == "重名改名":
                    rename_cnt += 1
                    self._log("[拍平-改名] {} => {}".format(src, dst))
                else:
                    # 普通移动也按秒节流打一条，避免"半天没动静"
                    self._log_throttled(
                        "flat_move",
                        "[拍平] {}/{} 移动 {}".format(idx, total_moves, base), 1.0)
            except OSError as e:
                fail += 1
                self._log("[拍平-失败] {}：{}".format(src, e))

        # 删空目录阶段同样给进度（接着移动阶段的进度往后走）
        rmdir_ok = rmdir_fail = 0
        for idx, d in enumerate(empty_dirs, 1):  # 已按深度从深到浅排序
            self._progress_update(
                "flatten", cur=total_moves + idx, total=total_all,
                text="删除空目录 · {}".format(os.path.basename(d) or d))
            try:
                os.rmdir(d)
                rmdir_ok += 1
                self._log_throttled(
                    "flat_rmdir",
                    "[拍平-删目录] {}/{} {}".format(
                        total_moves + idx, total_all, d), 1.0)
            except OSError as e:
                rmdir_fail += 1
                self._log("[拍平] 删空目录失败 {}: {}".format(d, e))

        self._progress_finish(
            "flatten", "完成：移动 {} 个，删目录 {} 个".format(ok, rmdir_ok))
        self._log(
            "拍平执行完成：移动成功 {} 个（其中改名 {} 个），失败 {} 个；"
            "删空目录成功 {} 个，失败 {} 个".format(ok, rename_cnt, fail, rmdir_ok, rmdir_fail)
        )

    # ==================== 外源工具：照片重命名 ====================

    def _build_rename_tab(self):
        tab = self._new_page()
        self.nb.add(tab, text="照片重命名")

        row1 = ttk.Frame(tab)
        row1.pack(fill=tk.X, padx=10, pady=6)

        ttk.Label(row1, text="目标目录:").pack(side=tk.LEFT)
        self.rename_path = ttk.Entry(row1, width=58)
        self.rename_path.insert(0, self.config.get("rename_path", ""))
        self.rename_path.pack(side=tk.LEFT, padx=4)
        ttk.Button(row1, text="浏览...", command=self._browse_rename_path).pack(side=tk.LEFT, padx=4)
        ttk.Label(row1, text="(只扫描该目录第一层文件)").pack(side=tk.LEFT, padx=4)

        row2 = ttk.Frame(tab)
        row2.pack(fill=tk.X, padx=10, pady=2)

        self.rename_only_gps = tk.BooleanVar(value=False)
        ttk.Checkbutton(row2, text="只处理有GPS的文件", variable=self.rename_only_gps).pack(side=tk.LEFT)
        ttk.Button(row2, text="预览方案", command=self._on_rename_preview).pack(side=tk.LEFT, padx=(10, 2))
        ttk.Button(row2, text="执行重命名", command=self._on_rename_execute).pack(side=tk.LEFT, padx=4)
        self.rename_status = ttk.Label(row2, text="就绪")
        self.rename_status.pack(side=tk.LEFT, padx=10)

        # 实时进度：Z 盘上单文件可能要读几十秒，靠这条进度条给出"正在跑"的反馈
        self.rename_prog = self._progress_attach("rename", tab, bar_length=220)
        self.rename_prog.pack(fill=tk.X, padx=10, pady=(6, 0))

        frame = ttk.Frame(tab)
        frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(4, 8))

        cols = ("状态", "原文件名", "新文件名", "拍摄时间", "位置", "时间来源")
        # 列总宽需小于表格可用宽度（1047 宽窗口下约 790），否则末列被挤、冒出横向滚动条
        widths = (56, 172, 212, 112, 128, 96)
        self.rename_tree = ttk.Treeview(frame, columns=cols, show="headings")
        for c, w in zip(cols, widths):
            self.rename_tree.heading(c, text=c)
            self.rename_tree.column(c, width=_px(w), minwidth=_px(60), anchor=tk.W)
        self.rename_tree.tag_configure("wait", foreground=self.theme_colors["muted"])
        self.rename_tree.tag_configure("done", foreground=self.theme_colors["ok"])
        self.rename_tree.tag_configure("fail", foreground=self.theme_colors["bad"])
        self.rename_tree.tag_configure("skip", foreground=self.theme_colors["warn"])

        vsb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.rename_tree.yview)
        hsb = ttk.Scrollbar(frame, orient=tk.HORIZONTAL, command=self.rename_tree.xview)
        self.rename_tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.rename_tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        # 横向滚动条按需显示：列总宽装得下就隐藏，避免底边常驻一条灰条
        def _sync_hsb(_event=None):
            total = sum(self.rename_tree.column(c, "width") for c in cols)
            if self.rename_tree.winfo_width() + 2 < total:
                hsb.grid()
            else:
                hsb.grid_remove()
        self.rename_tree.bind("<Configure>", _sync_hsb, add="+")
        self.root.after(300, _sync_hsb)

        self.rename_tree.tag_configure("empty", foreground=self.theme_colors["muted"])
        self.rename_tree.insert("", tk.END, tags=("empty",),
                                values=("提示", "点「预览方案」生成列表", "", "", "", ""))

        self._rename_plan = []

    def _browse_rename_path(self):
        path = filedialog.askdirectory()
        if path:
            self.rename_path.delete(0, tk.END)
            self.rename_path.insert(0, path.replace("/", "\\") + "\\")

    def _get_rename_path(self):
        if not HAS_RENAME_CORE:
            messagebox.showerror("模块缺失", "照片重命名模块加载失败：{}".format(RENAME_CORE_ERR))
            return None
        path = self.rename_path.get().strip()
        if not path or not os.path.isdir(path):
            messagebox.showerror("错误", "请选择有效目录")
            return None
        self.config["rename_path"] = path
        save_config(self.config)
        return path

    def _on_rename_preview(self):
        path = self._get_rename_path()
        if path is None:
            return
        only_gps = self.rename_only_gps.get()
        self.rename_status.configure(text="扫描中…")
        self._log("照片重命名预览：{}".format(path))
        self._run_in_thread(lambda: self._rename_preview_worker(path, only_gps))

    def _rename_preview_worker(self, path, only_gps):
        self._progress_start("rename", "扫描目录中…")
        try:
            def cb(cur, total, action, fname):
                # 进度条逐个文件刷新
                self._progress_update("rename", cur=cur, total=total,
                                      text="{} {}".format(action, fname))
                # 日志按时间节流：Z 盘一个文件可能读 30 秒，按条数节流会长时间静默
                self._log_throttled(
                    "rn_scan",
                    "[重命名扫描] {}/{} {}".format(cur, total, fname), 1.0)

            plan, skipped = rename_core_mod.build_rename_plan(path, only_gps=only_gps, progress_cb=cb)
            self._progress_finish(
                "rename", "扫描完成：{} 个待重命名".format(len(plan)))
            self._post(lambda: self._show_rename_plan(plan, skipped))
        except Exception as e:
            self._log("照片重命名预览失败：{}".format(e))
            self._progress_finish("rename", "预览失败")
            self._post(lambda: self.rename_status.configure(text="预览失败"))

    def _show_rename_plan(self, plan, skipped):
        self._rename_plan = plan
        with self._prog_lock:
            self._rename_live.clear()
        self._rename_row_by_name = {}
        for row in self.rename_tree.get_children():
            self.rename_tree.delete(row)
        for item in plan:
            iid = self.rename_tree.insert("", tk.END, values=(
                "待重命名",
                item["old_name"],
                "{}\\{}".format(item["year_month"], item["new_name"]),
                item["datetime"],
                item["location"] or "",
                item["source"],
            ), tags=("wait",))
            # 执行阶段按原文件名 O(1) 定位到行，逐行刷状态
            self._rename_row_by_name[item["old_name"]] = iid
        msg = "共 {} 个待重命名".format(len(plan))
        if skipped:
            msg += "，{} 个因无GPS跳过".format(len(skipped))
        self.rename_status.configure(text=msg)
        self._log("照片重命名预览完成：" + msg)

    def _on_rename_execute(self):
        if not self._rename_plan:
            messagebox.showwarning("提示", "请先执行「预览方案」")
            return
        if not messagebox.askyesno(
            "确认执行",
            "将对 {} 个文件执行重命名（按 年-月 建子目录归档）。\n确认执行？".format(len(self._rename_plan))
        ):
            return
        plan = list(self._rename_plan)
        self.rename_status.configure(text="执行中…")
        self._log("开始执行照片重命名，共 {} 个文件".format(len(plan)))
        self._run_in_thread(lambda: self._rename_exec_worker(plan))

    def _rename_exec_worker(self, plan):
        results = {}
        self._progress_start("rename", "执行中…")

        def cb(cur, total, action, fname, ok, detail):
            state = ("完成", "done") if ok is True else (("失败", "fail") if ok is False else ("跳过", "skip"))
            results[fname] = state
            # 写进共享表，主线程 120ms 内把这一行刷成绿/红（逐行可见，不等全部结束）
            with self._prog_lock:
                self._rename_live[fname] = state
            self._progress_update("rename", cur=cur, total=total, text=fname)
            label = "完成" if ok is True else ("失败" if ok is False else "跳过")
            self._log_throttled(
                "rn_exec",
                "[重命名执行] {}/{} {} {}".format(cur, total, label, fname), 1.0)

        try:
            success, skipped, failed = rename_core_mod.execute_rename(plan, progress_cb=cb)
            self._progress_finish(
                "rename", "完成：成功 {}，跳过 {}，失败 {}".format(success, skipped, failed))
            self._post(lambda: self._rename_exec_done(results, success, skipped, failed))
        except Exception as e:
            self._log("照片重命名执行失败：{}".format(e))
            self._progress_finish("rename", "执行失败")
            self._post(lambda: self.rename_status.configure(text="执行失败"))

    def _rename_exec_done(self, results, success, skipped, failed):
        # 按顺序刷新表格状态
        children = self.rename_tree.get_children()
        for iid in children:
            vals = list(self.rename_tree.item(iid, "values"))
            name = vals[1] if len(vals) > 1 else ""
            if name in results:
                vals[0], tag = results[name]
                self.rename_tree.item(iid, values=tuple(vals), tags=(tag,))
        msg = "完成：成功 {}，已是最新 {}，失败 {}".format(success, skipped, failed)
        self.rename_status.configure(text=msg)
        self._log(msg)

    # ==================== 外源工具：B站下载 ====================

    def _build_bili_tab(self):
        tab = self._new_page()
        self.nb.add(tab, text="B站下载")

        row1 = ttk.Frame(tab)
        row1.pack(fill=tk.X, padx=10, pady=6)
        ttk.Label(row1, text="链接:").pack(side=tk.LEFT)
        self.bili_url = ttk.Entry(row1, width=62)
        self.bili_url.pack(side=tk.LEFT, padx=4)
        ttk.Label(row1, text="(支持 视频 / UP主空间 / 合集)").pack(side=tk.LEFT, padx=2)

        row2 = ttk.Frame(tab)
        row2.pack(fill=tk.X, padx=10, pady=2)
        ttk.Label(row2, text="保存目录:").pack(side=tk.LEFT)
        self.bili_save_dir = ttk.Entry(row2, width=52)
        self.bili_save_dir.insert(0, self.config.get("bili_save_dir", os.path.join(os.path.expanduser("~"), "Downloads", "bilibili")))
        self.bili_save_dir.pack(side=tk.LEFT, padx=4)
        ttk.Button(row2, text="浏览...", command=self._browse_bili_dir).pack(side=tk.LEFT, padx=4)

        row3 = ttk.Frame(tab)
        row3.pack(fill=tk.X, padx=10, pady=2)
        ttk.Label(row3, text="画质:").pack(side=tk.LEFT)
        self.bili_quality = ttk.Combobox(row3, width=8, state="readonly",
                                         values=["360p", "480p", "720p", "1080p", "4k"])
        self.bili_quality.set(self.config.get("bili_quality", "1080p"))
        self.bili_quality.pack(side=tk.LEFT, padx=4)

        ttk.Label(row3, text="最多下载:").pack(side=tk.LEFT, padx=(10, 2))
        self.bili_max = ttk.Entry(row3, width=6)
        self.bili_max.insert(0, "0")
        self.bili_max.pack(side=tk.LEFT, padx=2)
        ttk.Label(row3, text="(0=不限)").pack(side=tk.LEFT, padx=(0, 10))

        ttk.Label(row3, text="SESSDATA:").pack(side=tk.LEFT)
        self.bili_cookie = ttk.Entry(row3, width=32)
        self.bili_cookie.insert(0, self.config.get("bili_cookie", ""))
        self.bili_cookie.pack(side=tk.LEFT, padx=4)

        row4 = ttk.Frame(tab)
        row4.pack(fill=tk.X, padx=10, pady=2)
        self.bili_cover = tk.BooleanVar(value=True)
        self.bili_folder = tk.BooleanVar(value=True)
        self.bili_sub = tk.BooleanVar(value=False)
        ttk.Checkbutton(row4, text="下载封面", variable=self.bili_cover).pack(side=tk.LEFT)
        ttk.Checkbutton(row4, text="按视频建子目录", variable=self.bili_folder).pack(side=tk.LEFT, padx=8)
        ttk.Checkbutton(row4, text="下载字幕", variable=self.bili_sub).pack(side=tk.LEFT)

        row5 = ttk.Frame(tab)
        row5.pack(fill=tk.X, padx=10, pady=6)
        ttk.Button(row5, text="开始下载", command=self._on_bili_start).pack(side=tk.LEFT)
        self.bili_status = ttk.Label(row5, text="就绪")
        self.bili_status.pack(side=tk.LEFT, padx=10)

        ttk.Label(
            tab,
            text="说明：Cookie 填 B站 SESSDATA 可下载高清/会员画质；合并音视频需要 ffmpeg（自动从 PATH 查找）。",
        ).pack(anchor=tk.W, padx=12, pady=(4, 0))

    def _browse_bili_dir(self):
        path = filedialog.askdirectory()
        if path:
            self.bili_save_dir.delete(0, tk.END)
            self.bili_save_dir.insert(0, path.replace("/", "\\"))

    def _on_bili_start(self):
        if not HAS_BILI:
            messagebox.showerror("模块缺失", "B站下载模块加载失败：{}".format(BILI_ERR))
            return
        url = self.bili_url.get().strip()
        if not url:
            messagebox.showerror("错误", "请输入链接")
            return
        save_dir = self.bili_save_dir.get().strip()
        if not save_dir:
            messagebox.showerror("错误", "请选择保存目录")
            return
        try:
            max_videos = int(self.bili_max.get().strip() or "0")
        except ValueError:
            messagebox.showerror("错误", "最多下载数量必须是整数")
            return

        self.config["bili_save_dir"] = save_dir
        self.config["bili_cookie"] = self.bili_cookie.get().strip()
        self.config["bili_quality"] = self.bili_quality.get()
        save_config(self.config)

        cfg = DownloadConfig(
            save_dir=save_dir,
            download_video=True,
            download_audio=True,
            download_cover=self.bili_cover.get(),
            download_subtitles=self.bili_sub.get(),
            preferred_quality=self.bili_quality.get(),
            folder_style=self.bili_folder.get(),
            max_videos=max_videos,
            cookie=self.bili_cookie.get().strip(),
        )
        self._log("B站下载开始：{}".format(url))
        self.bili_status.configure(text="下载中…")
        self._run_in_thread(lambda: self._bili_worker(url, cfg))

    @staticmethod
    def _fmt_bili_log(msg):
        """把 [PROGRESS] 协议行转成可读中文，返回 None 表示丢弃"""
        if not isinstance(msg, str):
            return str(msg)
        if "[PROGRESS]" in msg:
            payload = msg.split("[PROGRESS]", 1)[-1].strip()
            parts = payload.split("|")
            tag = parts[0].strip() if parts else ""
            if tag == "ITEM" and len(parts) >= 3:
                return "下载中 {}/{}  {}".format(parts[1].strip(), "", parts[2].strip()).replace("/  ", "/ ")
            if tag == "ITEM_TOTAL" and len(parts) >= 3:
                return "共 {} 个视频（{}）".format(parts[1].strip(), parts[2].strip())
            if tag == "STEP":
                return "步骤：{}".format(parts[1].strip() if len(parts) > 1 else "")
            return payload
        if msg.startswith("[USER_INFO]"):
            return "UP主：{}".format(msg.split("]", 1)[-1].strip())
        return msg

    def _bili_worker(self, url, cfg):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        def log_fn(msg):
            line = self._fmt_bili_log(msg)
            if line:
                self._log(line)

        try:
            mid = parse_space_url(url)
            bvid = parse_video_url(url)
            if mid:
                loop.run_until_complete(bili_download_user(mid, cfg, log_fn=log_fn))
                self.root.after(0, lambda: self.bili_status.configure(text="完成"))
            elif bvid:
                loop.run_until_complete(bili_download_single(bvid, cfg, log_fn=log_fn))
                self.root.after(0, lambda: self.bili_status.configure(text="完成"))
            else:
                self._log("无法识别链接格式（支持 视频 / UP主空间 / 合集）")
                self.root.after(0, lambda: self.bili_status.configure(text="链接无效"))
        except Exception as e:
            self._log("B站下载失败：{}".format(e))
            self.root.after(0, lambda: self.bili_status.configure(text="失败"))
        finally:
            try:
                loop.close()
            except Exception:
                pass

    # ==================== 外源工具：抖音下载 ====================

    def _build_douyin_tab(self):
        tab = self._new_page()
        self.nb.add(tab, text="抖音下载")

        row1 = ttk.Frame(tab)
        row1.pack(fill=tk.X, padx=10, pady=6)
        ttk.Label(row1, text="链接:").pack(side=tk.LEFT)
        self.douyin_url = ttk.Entry(row1, width=62)
        self.douyin_url.pack(side=tk.LEFT, padx=4)
        ttk.Label(row1, text="(单个视频 / 用户主页)").pack(side=tk.LEFT, padx=2)

        row2 = ttk.Frame(tab)
        row2.pack(fill=tk.X, padx=10, pady=2)
        ttk.Label(row2, text="输出目录:").pack(side=tk.LEFT)
        self.douyin_save_dir = ttk.Entry(row2, width=52)
        self.douyin_save_dir.insert(0, self.config.get("douyin_save_dir", os.path.join(os.path.expanduser("~"), "Downloads", "抖音视频")))
        self.douyin_save_dir.pack(side=tk.LEFT, padx=4)
        ttk.Button(row2, text="浏览...", command=self._browse_douyin_dir).pack(side=tk.LEFT, padx=4)

        ttk.Label(row2, text="数量:").pack(side=tk.LEFT, padx=(10, 2))
        self.douyin_count = ttk.Entry(row2, width=6)
        self.douyin_count.insert(0, "0")
        self.douyin_count.pack(side=tk.LEFT, padx=2)
        ttk.Label(row2, text="(0=全部)").pack(side=tk.LEFT, padx=2)

        row3 = ttk.Frame(tab)
        row3.pack(fill=tk.X, padx=10, pady=6)
        self.douyin_btn_start = ttk.Button(row3, text="开始下载", command=self._on_douyin_start)
        self.douyin_btn_start.pack(side=tk.LEFT)
        self.douyin_btn_stop = ttk.Button(row3, text="停止", command=self._on_douyin_stop, state=tk.DISABLED)
        self.douyin_btn_stop.pack(side=tk.LEFT, padx=6)
        self.douyin_status = ttk.Label(row3, text="就绪")
        self.douyin_status.pack(side=tk.LEFT, padx=10)

        ttk.Label(
            tab,
            text="说明：通过 Selenium 驱动本机 Edge 浏览器抓取，无需登录；首次运行会自动下载 msedgedriver。"
                 "日志输出在下方「运行日志」区。",
        ).pack(anchor=tk.W, padx=12, pady=(4, 0))

        self._douyin_proc = None

    def _browse_douyin_dir(self):
        path = filedialog.askdirectory()
        if path:
            self.douyin_save_dir.delete(0, tk.END)
            self.douyin_save_dir.insert(0, path.replace("/", "\\"))

    def _on_douyin_start(self):
        if not os.path.isfile(DOUYIN_SCRIPT):
            messagebox.showerror("文件缺失", "找不到抖音下载脚本：{}".format(DOUYIN_SCRIPT))
            return
        if self._douyin_proc is not None and self._douyin_proc.poll() is None:
            messagebox.showwarning("提示", "已有下载任务在运行")
            return
        url = self.douyin_url.get().strip()
        if not url:
            messagebox.showerror("错误", "请输入链接")
            return
        out_dir = self.douyin_save_dir.get().strip()
        if not out_dir:
            messagebox.showerror("错误", "请选择输出目录")
            return
        try:
            count = int(self.douyin_count.get().strip() or "0")
        except ValueError:
            messagebox.showerror("错误", "数量必须是整数")
            return

        self.config["douyin_save_dir"] = out_dir
        save_config(self.config)

        self.douyin_btn_start.configure(state=tk.DISABLED)
        self.douyin_btn_stop.configure(state=tk.NORMAL)
        self.douyin_status.configure(text="下载中…")
        self._log("抖音下载开始：{}".format(url))
        self._run_in_thread(lambda: self._douyin_worker(url, count, out_dir))

    def _on_douyin_stop(self):
        proc = self._douyin_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                self._log("抖音下载已请求停止")
            except Exception as e:
                self._log("停止失败：{}".format(e))
        self.douyin_status.configure(text="已停止")

    def _douyin_worker(self, url, count, out_dir):
        try:
            os.makedirs(out_dir, exist_ok=True)
        except Exception as e:
            self._log("创建输出目录失败：{}".format(e))
            self.root.after(0, self._douyin_finish)
            return

        cmd = [sys.executable, DOUYIN_SCRIPT, url, str(count), "-o", out_dir]
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=TOOLS_DIR,
                env=env,
                bufsize=1,
                creationflags=creationflags,
            )
            self._douyin_proc = proc

            for line in iter(proc.stdout.readline, ""):
                line = line.rstrip()
                if not line:
                    continue
                # 进度是 \r 刷新的，取最后一段
                if "\r" in line:
                    line = [seg for seg in line.split("\r") if seg.strip()][-1].strip()
                if line:
                    self._log(line)

            proc.wait()
            rc = proc.returncode
            if rc == 0:
                self._log("抖音下载完成")
                self.root.after(0, lambda: self.douyin_status.configure(text="完成"))
            else:
                self._log("抖音下载结束，退出码 {}".format(rc))
                self.root.after(0, lambda: self.douyin_status.configure(text="异常退出 {}".format(rc)))
        except FileNotFoundError as e:
            self._log("启动失败，请先安装 selenium：pip install selenium -i https://mirrors.aliyun.com/pypi/simple/ （{}）".format(e))
            self.root.after(0, lambda: self.douyin_status.configure(text="缺少 selenium"))
        except Exception as e:
            self._log("抖音下载失败：{}".format(e))
            self.root.after(0, lambda: self.douyin_status.configure(text="失败"))
        finally:
            self._douyin_proc = None
            self.root.after(0, self._douyin_finish)

    def _douyin_finish(self):
        self.douyin_btn_start.configure(state=tk.NORMAL)
        self.douyin_btn_stop.configure(state=tk.DISABLED)

    def _rename_worker(self, path):
        try:
            con = get_db_conn(timeout=30)
            self._rename_recursive(path, con)
            con.close()
            self._log("重命名完成")
        except Exception as e:
            self._log("重命名失败：{}".format(e))

    def _rename_recursive(self, path, con):
        try:
            file_list = os.listdir(path)
        except PermissionError:
            return
        for file in file_list:
            if os.path.isdir(path + file):
                self._rename_recursive(path + file + "/", con)
                continue
            ret = extract_fanhao_candidates(file)
            if not ret:
                continue
            for temp_ret in ret:
                try:
                    cur = con.cursor()
                    cur.execute("SELECT {} FROM av WHERE designation = ?".format(AV_COLUMNS), (temp_ret,))
                    rec = cur.fetchone()
                    if rec is not None:
                        new_name = "{}-{}-{}-{}.mp4".format(rec[IDX_DESIGNATION], rec[IDX_PERFORMER], rec[IDX_MOSAIC], rec[IDX_FILM_NAME])
                        old = path + file
                        new = path + new_name
                        self._log("[重命名] {} => {}".format(file, new_name))
                        try:
                            os.rename(old, new)
                        except Exception:
                            pass
                    cur.close()
                except Exception as e:
                    self._log("重命名数据库查询失败：{}".format(e))

    def _move_worker(self, src, dst):
        try:
            self._move_recursive(src, dst)
            self._log("搬运完成")
        except Exception as e:
            self._log("搬运失败：{}".format(e))

    def _move_recursive(self, src, dst):
        try:
            file_list = os.listdir(src)
        except PermissionError:
            return
        for file in file_list:
            self._log("[搬运] 处理：{}".format(src + file))
            if os.path.isdir(src + "/" + file):
                self._move_recursive(src + file + "/", dst)
                continue
            if "mp4" not in file:
                continue
            source_path = src + file
            destination_path = dst + file
            try:
                shutil.move(source_path, destination_path)
                self._log("[搬运] {} => {}".format(source_path, destination_path))
            except Exception as e:
                self._log("[搬运] 失败：{}".format(e))

    def _delete_black_worker(self):
        try:
            con = get_db_conn(timeout=30)
            cur = con.cursor()
            cur.execute("SELECT * FROM black_table")
            rec = cur.fetchone()
            deleted = 0
            skipped = 0
            multi_performer = 0
            high_grade_skipped = 0
            whitelist_skipped = 0
            # 收集跳过信息，最后统一汇报
            skip_reasons = []  # [(演员名, 原因, 详情), ...]
            while rec is not None:
                name = rec[0]
                # 清理黑名单名中的 HTML 残留（&nbsp; / </td> 等）
                clean_name = re.sub(r'&nbsp;|<[^>]+>', '', name).strip()
                self._log("[黑名单] 检查演员：{}".format(clean_name))
                # 先检查该演员是否在白名单中
                cur_w = con.cursor()
                cur_w.execute("SELECT * FROM good_performer WHERE name = ?", (clean_name,))
                in_whitelist = cur_w.fetchone() is not None
                cur_w.close()
                if in_whitelist:
                    # 黑名单名字有 HTML 残留与白名单不一致时，自动清理黑名单脏数据
                    if name != clean_name:
                        cur_del = con.cursor()
                        cur_del.execute("DELETE FROM black_table WHERE name = ?", (name,))
                        cur_del.close()
                        skip_reasons.append((clean_name, "白名单冲突(已自动清理)",
                            "黑名单[{}]与白名单[{}]实际为同一人，已从黑名单移除脏数据".format(name, clean_name)))
                    else:
                        skip_reasons.append((clean_name, "白名单冲突",
                            "同时在白名单中，请确认黑白名单"))
                    whitelist_skipped += 1
                    rec = cur.fetchone()
                    continue
                # 再查该演员是否有 90 分及以上的独演视频
                cur3 = con.cursor()
                cur3.execute(
                    "SELECT numbers_name, grade, film_name FROM av WHERE performer = ? AND grade IS NOT NULL AND grade >= 90",
                    (clean_name,))
                high_grade_recs = cur3.fetchall()
                cur3.close()
                if high_grade_recs:
                    detail = "、".join("{}({}分)".format(hgr[2] or hgr[0], hgr[1]) for hgr in high_grade_recs)
                    skip_reasons.append((clean_name, "高分保护", "共{}部评分>=90：{}".format(len(high_grade_recs), detail)))
                    high_grade_skipped += 1
                    rec = cur.fetchone()
                    continue
                # 无保护触发，正常执行删除
                cur2 = con.cursor()
                # 用 LIKE 粗筛
                cur2.execute("SELECT {} FROM av WHERE performer LIKE ?".format(AV_COLUMNS), ("%" + clean_name + "%",))
                rec2 = cur2.fetchone()
                found = 0
                while rec2 is not None:
                    key = rec2[IDX_NUMBERS_NAME]
                    path = rec2[IDX_LOCAL_PATH]
                    film_name = rec2[IDX_NAME]
                    performer_raw = rec2[IDX_PERFORMER] if rec2[IDX_PERFORMER] else ""
                    # 清理 performer 字段中的 HTML 残留
                    performer_clean = re.sub(r'&nbsp;|<[^>]+>', '', performer_raw).strip()
                    # 只删除独演影片：performer 清理后必须完全等于黑名单演员名
                    # 多演员影片跳过，需要手动用"关键词删除"处理
                    if performer_clean != clean_name:
                        rec2 = cur2.fetchone()
                        multi_performer += 1
                        continue
                    if path is not None:
                        cur_upd = con.cursor()
                        s, v = _append_auto_fields("UPDATE av SET local_path = NULL WHERE numbers_name = ?", (key,), action="黑名单删除")
                        cur_upd.execute(s, v)
                        s, v = _append_auto_fields("UPDATE av SET exist_in_115 = NULL WHERE numbers_name = ?", (key,), action="黑名单删除")
                        cur_upd.execute(s, v)
                        cur_upd.close()
                        if os.path.exists(path):
                            os.remove(path)
                        self._log("[删除] 黑名单演员 {}：{}".format(clean_name, film_name))
                        deleted += 1
                        found += 1
                    rec2 = cur2.fetchone()
                cur2.close()
                if found == 0:
                    skipped += 1
                rec = cur.fetchone()
            con.commit()
            cur.close()
            con.close()
            # 统一汇报
            self._log("黑名单视频删除完成，共删除 {} 条独演，{} 个演员无匹配视频，{} 条多演员影片跳过".format(
                deleted, skipped, multi_performer))
            if skip_reasons:
                self._log("===== 以下演员被跳过，请手动判断 =====")
                for name, reason, detail in skip_reasons:
                    self._log("[跳过] {} - {} - {}".format(name, reason, detail))
                self._log("===== 共 {} 个演员被跳过（白名单冲突 {} 个，高分保护 {} 个）=====".format(
                    len(skip_reasons), whitelist_skipped, high_grade_skipped))
        except Exception as e:
            self._log("黑名单删除失败：{}".format(e))

    def _delete_lowgrade_worker(self, grade):
        try:
            con = get_db_conn(timeout=30)
            cur = con.cursor()
            cur.execute("SELECT {} FROM av WHERE grade <= ? AND local_path IS NOT NULL".format(AV_COLUMNS), (grade,))
            rec = cur.fetchone()
            deleted = 0
            while rec is not None:
                key = rec[IDX_NUMBERS_NAME]
                path = rec[IDX_LOCAL_PATH]
                film_name = rec[IDX_NAME]
                cur_upd = con.cursor()
                s, v = _append_auto_fields("UPDATE av SET local_path = NULL WHERE numbers_name = ?", (key,), action="低分删除")
                cur_upd.execute(s, v)
                s, v = _append_auto_fields("UPDATE av SET exist_in_115 = NULL WHERE numbers_name = ?", (key,), action="低分删除")
                cur_upd.execute(s, v)
                cur_upd.close()
                if path and os.path.exists(path):
                    os.remove(path)
                self._log("[删除] 低分({})：{}".format(rec[IDX_GRADE], film_name))
                deleted += 1
                rec = cur.fetchone()
            con.commit()
            cur.close()
            con.close()
            self._log("低分视频删除完成，共 {} 条".format(deleted))
        except Exception as e:
            self._log("低分删除失败：{}".format(e))

    def _delete_keyword_worker(self, keyword):
        try:
            con = get_db_conn(timeout=30)
            cur = con.cursor()
            kw = "%" + keyword + "%"
            cur.execute("SELECT {} FROM av WHERE name LIKE ?".format(AV_COLUMNS), (kw,))
            rec = cur.fetchone()
            deleted = 0
            while rec is not None:
                path = rec[IDX_LOCAL_PATH]
                numbers_name = rec[IDX_NUMBERS_NAME]
                if path is not None:
                    cur_upd = con.cursor()
                    s, v = _append_auto_fields("UPDATE av SET local_path = NULL WHERE numbers_name = ?", (numbers_name,), action="关键词删除")
                    cur_upd.execute(s, v)
                    s, v = _append_auto_fields("UPDATE av SET exist_in_115 = NULL WHERE numbers_name = ?", (numbers_name,), action="关键词删除")
                    cur_upd.execute(s, v)
                    cur_upd.close()
                    if os.path.exists(path):
                        os.remove(path)
                    self._log("[删除] 关键词匹配：{}".format(path))
                    deleted += 1
                rec = cur.fetchone()
            con.commit()
            cur.close()
            con.close()
            self._log("关键词删除完成，共 {} 条".format(deleted))
        except Exception as e:
            self._log("关键词删除失败：{}".format(e))

    def _pipeline_worker(self, src, dst):
        """一键整理流水线：删垃圾=>重命名=>搬运=>清空=>入库=>删黑名单"""
        try:
            self._log("=== 步骤1：删除垃圾文件 ===")
            self._delete_garbage_recursive(src)
            self._log("=== 步骤2：重命名文件 ===")
            con_rename = get_db_conn(timeout=30)
            self._rename_recursive(src, con_rename)
            con_rename.close()
            self._log("=== 步骤3：搬运视频 ===")
            self._move_recursive(src, dst)
            self._log("=== 步骤4：清理空文件夹 ===")
            self._delete_empty_recursive(src)
            self._log("=== 步骤5：录入115 ===")
            self._check_115_count = 0
            con = get_db_conn(timeout=30)
            norm_index = _build_norm_fanhao_index(con)
            self._check_115_recursive(dst, con, norm_index)
            con.commit()
            con.close()
            self._log("=== 步骤6：删除黑名单视频 ===")
            self._delete_black_worker()
            self._log("=== 流水线全部完成 ===")
        except Exception as e:
            self._log("流水线失败：{}".format(e))

    def _collect_preview_worker(self, grade, dst_path):
        """预览高分收集：扫描所有将执行的动作，然后弹窗让用户确认"""
        try:
            con = get_db_conn(timeout=30)
            cur = con.cursor()
            cur.execute(
                "SELECT {} FROM av WHERE grade >= ? AND local_path IS NOT NULL AND local_path != '' ORDER BY grade DESC, numbers_name".format(AV_COLUMNS),
                (grade,)
            )
            rows = cur.fetchall()
            cur.close()
            con.close()

            total = len(rows)
            if total == 0:
                self._log("未找到评分 >= {} 的视频".format(grade))
                return

            # 扫描旧文件
            old_files = self._scan_highgrade_dir(dst_path)

            # ---- 收集所有预览动作 ----
            actions = []  # list of dict: {type, detail, numbers_name, src, dst, grade}
            dst_drive = os.path.splitdrive(dst_path)[0].upper()

            # 阶段1：检查旧文件变更
            # 关键：只处理子目录与当前评分不匹配的文件，而不是把所有 < 当前阈值的文件都移走
            # 例如：用80分收集的80分文件在80分/目录下是正确的，用90分收集时不应移动
            # 同番号多条记录时（如一条80分一条90分），如果文件在高分子目录且高分记录指向此路径，不应移走
            if old_files:
                con2 = get_db_conn(timeout=30)
                cur2 = con2.cursor()
                for filepath, old_subdir in old_files.items():
                    filename = os.path.basename(filepath)
                    cur2.execute(
                        "SELECT numbers_name, grade, local_path FROM av WHERE local_path = ?",
                        (filepath,)
                    )
                    rec2 = cur2.fetchone()
                    if rec2 is None:
                        fanhao_part = filename.split("-")[0] if "-" in filename else os.path.splitext(filename)[0]
                        cur2.execute(
                            "SELECT numbers_name, grade, local_path FROM av WHERE (numbers_name = ? OR designation = ?)",
                            (fanhao_part, fanhao_part)
                        )
                        rec2 = cur2.fetchone()
                        if rec2 is None:
                            actions.append({"type": "跳过", "detail": "DB未匹配，不处理", "numbers_name": filename[:40], "src": filepath, "dst": "", "grade": "?"})
                            continue
                    new_grade = rec2[1]
                    db_local_path = rec2[2]

                    # 提取文件当前所在子目录的分数
                    old_subdir_grade = None
                    try:
                        old_subdir_grade = int(old_subdir.replace("分", ""))
                    except (ValueError, AttributeError):
                        pass

                    # 情况0：子目录分数与DB当前评分一致 → 文件在正确位置，不动
                    if old_subdir_grade is not None and new_grade is not None and old_subdir_grade == new_grade:
                        continue

                    # 情况0.5：同番号多条记录时，文件虽与当前记录评分不匹配，
                    # 但如果有另一条评分==子目录分数的记录也指向此文件，则文件位置正确，不动
                    # 例：SONE-153有80分和90分两条记录，文件在90分/下，匹配到80分记录时不该移走
                    if old_subdir_grade is not None:
                        cur2.execute(
                            "SELECT COUNT(*) FROM av WHERE local_path = ? AND grade = ?",
                            (filepath, old_subdir_grade)
                        )
                        higher_match = cur2.fetchone()[0]
                        if higher_match > 0:
                            # 有评分==子目录分数的记录指向此文件，位置正确，不动
                            continue

                    # 情况2：DB评分变更，但仍在阈值内 → 移到正确子目录
                    if new_grade is not None and new_grade >= grade:
                        correct_subdir = "{}分".format(new_grade)
                        if old_subdir != correct_subdir:
                            correct_dir = os.path.join(dst_path, correct_subdir)
                            new_path = os.path.join(correct_dir, filename)
                            actions.append({
                                "type": "评分变更",
                                "detail": "{} => {}".format(old_subdir, correct_subdir),
                                "numbers_name": rec2[0],
                                "src": filepath,
                                "dst": new_path,
                                "grade": new_grade
                            })
                        continue

                    # 情况3：DB评分为None或降到了子目录分数以下 → 真正的降级，移回原目录
                    # 只有评分比子目录分数还低才是"降级"（说明之前是高分现在降了）
                    if new_grade is None or (old_subdir_grade is not None and new_grade < old_subdir_grade):
                        if db_local_path and not db_local_path.startswith(dst_path):
                            orig_dir = os.path.dirname(db_local_path)
                        else:
                            orig_dir = os.path.dirname(filepath).rsplit(os.sep, 1)[0] + os.sep + "Hp"
                        new_path = os.path.join(orig_dir, filename)
                        actions.append({
                            "type": "降级移回",
                            "detail": "评分{}从{}移回原始目录".format(new_grade if new_grade is not None else "无", old_subdir),
                            "numbers_name": rec2[0],
                            "src": filepath,
                            "dst": new_path,
                            "grade": new_grade
                        })
                    # 其他情况（如80分文件在90分目录但评分仍是80 → 评分变更移到80分目录）
                    elif new_grade is not None:
                        correct_subdir = "{}分".format(new_grade)
                        if old_subdir != correct_subdir:
                            correct_dir = os.path.join(dst_path, correct_subdir)
                            if not os.path.exists(correct_dir):
                                os.makedirs(correct_dir, exist_ok=True)
                            new_path = os.path.join(correct_dir, filename)
                            actions.append({
                                "type": "评分变更",
                                "detail": "{} => {}".format(old_subdir, correct_subdir),
                                "numbers_name": rec2[0],
                                "src": filepath,
                                "dst": new_path,
                                "grade": new_grade
                            })
                cur2.close()
                con2.close()

            # 阶段2：新文件操作
            for rec in rows:
                numbers_name = rec[IDX_NUMBERS_NAME]
                rec_grade = rec[IDX_GRADE]
                local_path = rec[IDX_LOCAL_PATH]

                if not local_path or not os.path.exists(local_path):
                    actions.append({
                        "type": "跳过",
                        "detail": "文件不存在",
                        "numbers_name": numbers_name,
                        "src": local_path or "(空)",
                        "dst": "",
                        "grade": rec_grade
                    })
                    continue

                filename = os.path.basename(local_path)
                grade_dir = os.path.join(dst_path, "{}分".format(rec_grade))
                dst_file = os.path.join(grade_dir, filename)

                # 已存在且大小相同 → 跳过
                if os.path.exists(dst_file):
                    try:
                        src_size = os.path.getsize(local_path)
                        dst_size = os.path.getsize(dst_file)
                        if src_size == dst_size:
                            actions.append({
                                "type": "跳过",
                                "detail": "已存在且大小相同",
                                "numbers_name": numbers_name,
                                "src": local_path,
                                "dst": dst_file,
                                "grade": rec_grade
                            })
                            continue
                    except Exception:
                        pass

                # 判断操作类型
                src_drive = os.path.splitdrive(local_path)[0].upper()
                if src_drive == dst_drive:
                    op_type = "同盘移动"
                    op_detail = "move（源文件移走，DB路径更新）"
                else:
                    op_type = "跨盘复制"
                    op_detail = "copy2（源文件保留）"

                actions.append({
                    "type": op_type,
                    "detail": op_detail,
                    "numbers_name": numbers_name,
                    "src": local_path,
                    "dst": dst_file,
                    "grade": rec_grade
                })

            # ---- 弹出预览窗口 ----
            self._post(lambda: self._show_collect_preview(grade, dst_path, actions, rows))

        except Exception as e:
            self._log("高分收集预览失败：{}".format(e))

    def _show_collect_preview(self, grade, dst_path, actions, db_rows):
        """显示高分收集预览窗口，只列出真正会执行的动作

        "跳过"类动作数量往往远大于实际动作，全部铺进列表会把有效信息淹没，
        预览也就失去了确认价值。这里把跳过项只做数量/原因汇总，不进列表。
        """
        win = tk.Toplevel(self.root)
        win.title("高分收集预览 (≥{}分)".format(grade))
        win.geometry(_geom(900, 600))
        win.transient(self.root)
        win.grab_set()

        exec_actions = [a for a in actions if a["type"] != "跳过"]
        skip_actions = [a for a in actions if a["type"] == "跳过"]
        skip_reasons = {}
        for a in skip_actions:
            r = a.get("detail") or "跳过"
            skip_reasons[r] = skip_reasons.get(r, 0) + 1
        skip_reason_text = "、".join(
            "{} {}".format(r, n) for r, n in sorted(skip_reasons.items(), key=lambda kv: -kv[1])
        )

        # ---- 顶部摘要 ----
        summary_frame = ttk.Frame(win)
        summary_frame.pack(fill=tk.X, padx=10, pady=8)

        # 按类型统计（跳过不计入"待执行"）
        type_counts = {}
        for a in exec_actions:
            t = a["type"]
            type_counts[t] = type_counts.get(t, 0) + 1

        summary_text = "阈值：≥{}分 | 目标：{} | 待执行 {} 条".format(grade, dst_path, len(exec_actions))
        for t in ["同盘移动", "跨盘复制", "评分变更", "降级移回"]:
            if t in type_counts:
                label = t
                if t == "同盘移动":
                    label = "同盘移动(源文件移走)"
                elif t == "跨盘复制":
                    label = "跨盘复制(源文件保留)"
                summary_text += " | {}：{}".format(label, type_counts[t])
        if skip_actions:
            summary_text += "\n另有 {} 条跳过不处理（{}）".format(len(skip_actions), skip_reason_text)

        ttk.Label(summary_frame, text=summary_text, wraplength=_px(860), font=(UI_FONT, UI_FONT_SIZE), justify=tk.LEFT).pack(anchor=tk.W)

        # 特别警告
        move_count = type_counts.get("同盘移动", 0)
        downgrade_count = type_counts.get("降级移回", 0)
        if move_count > 0 or downgrade_count > 0:
            warn_text = ""
            if move_count > 0:
                warn_text += "⚠ 同盘移动：源目录文件将移走，DB路径将更新到新位置；"
            if downgrade_count > 0:
                warn_text += "⚠ 降级移回：评分低于阈值的文件将移回原始目录；"
            ttk.Label(summary_frame, text=warn_text, foreground="red", wraplength=_px(860), font=(UI_FONT, UI_FONT_SMALL)).pack(anchor=tk.W, pady=(4, 0))

        # ---- 动作列表（Treeview） ----
        tree_frame = ttk.Frame(win)
        tree_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=4)

        columns = ("type", "numbers_name", "grade", "detail", "src_short", "dst_short")
        if not exec_actions:
            ttk.Label(
                tree_frame,
                text="没有需要执行的操作：{} 条全部为跳过，无需确认".format(len(skip_actions)),
                font=(UI_FONT, 11), anchor=tk.CENTER, justify=tk.CENTER
            ).pack(expand=True)
        else:
            tree = ttk.Treeview(tree_frame, columns=columns, show="headings", selectmode="extended")
            tree.heading("type", text="操作")
            tree.heading("numbers_name", text="番号")
            tree.heading("grade", text="评分")
            tree.heading("detail", text="说明")
            tree.heading("src_short", text="来源")
            tree.heading("dst_short", text="目标")

            tree.column("type", width=_px(80), minwidth=_px(60))
            tree.column("numbers_name", width=_px(120), minwidth=_px(80))
            tree.column("grade", width=_px(50), minwidth=_px(40))
            tree.column("detail", width=_px(180), minwidth=_px(100))
            tree.column("src_short", width=_px(200), minwidth=_px(80))
            tree.column("dst_short", width=_px(200), minwidth=_px(80))

            # 颜色标签（跟随主题语义色）
            _c = self.theme_colors
            tree.tag_configure("move", foreground=_c["warn"])
            tree.tag_configure("copy", foreground=_c["info"])
            tree.tag_configure("change", foreground=_c["ok"])
            tree.tag_configure("downgrade", foreground=_c["bad"])

            type_tag_map = {
                "同盘移动": "move",
                "跨盘复制": "copy",
                "评分变更": "change",
                "降级移回": "downgrade",
            }

            for a in exec_actions:
                tag = type_tag_map.get(a["type"], "")
                src_short = a["src"]
                dst_short = a["dst"]
                # 截断过长的路径，只显示关键部分
                if len(src_short) > 60:
                    src_short = "..." + src_short[-57:]
                if len(dst_short) > 60:
                    dst_short = "..." + dst_short[-57:]
                tree.insert("", tk.END, values=(
                    a["type"], a["numbers_name"], a["grade"], a["detail"], src_short, dst_short
                ), tags=(tag,))

            scrollbar = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=tree.yview)
            tree.configure(yscrollcommand=scrollbar.set)
            tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # ---- 底部按钮 ----
        btn_frame = ttk.Frame(win)
        btn_frame.pack(fill=tk.X, padx=10, pady=8)

        result = {"confirmed": False}

        def on_confirm():
            result["confirmed"] = True
            win.destroy()

        def on_cancel():
            win.destroy()

        if exec_actions:
            ttk.Button(btn_frame, text="确认执行", command=on_confirm).pack(side=tk.RIGHT, padx=4)
            ttk.Button(btn_frame, text="取消", command=on_cancel).pack(side=tk.RIGHT, padx=4)
        else:
            ttk.Button(btn_frame, text="关闭", command=on_cancel).pack(side=tk.RIGHT, padx=4)

        # 等待窗口关闭
        win.wait_window()

        if result["confirmed"] and exec_actions:
            self._log("用户确认，开始高分收集（≥{}分）=> {}（同盘将移动文件并更新数据库路径）...".format(grade, dst_path))
            self._run_in_thread(lambda: self._collect_highgrade_worker(grade, dst_path))
        elif not exec_actions:
            self._log("高分收集预览：没有需要执行的操作（{} 条全部跳过）".format(len(skip_actions)))
        else:
            self._log("高分收集已取消")

    def _collect_highgrade_worker(self, grade, dst_path):
        """高分收集：将评分 >= grade 的视频复制到目标目录（按分数分子目录），并生成 HTML 目录清单

        增量更新逻辑：
        - 已存在且大小相同的文件跳过，不重复复制
        - 评分变更的文件自动移动到正确子目录
        - 评分降至阈值以下的文件自动删除
        - 同盘使用 move+move 回（服务端操作，秒完成），跨盘回退 shutil.copy2
        """
        try:
            # 确保目标目录存在
            if not os.path.exists(dst_path):
                os.makedirs(dst_path, exist_ok=True)

            con = get_db_conn(timeout=30)
            cur = con.cursor()
            cur.execute(
                "SELECT {} FROM av WHERE grade >= ? AND local_path IS NOT NULL AND local_path != '' ORDER BY grade DESC, numbers_name".format(AV_COLUMNS),
                (grade,)
            )
            rows = cur.fetchall()
            cur.close()
            con.close()

            total = len(rows)
            if total == 0:
                self._log("未找到评分 >= {} 的视频".format(grade))
                return

            self._log("找到 {} 条评分 >= {} 的视频，开始处理...".format(total, grade))

            # ---- 阶段1：同步旧文件（处理评分变更/降级） ----
            # 安全策略：只处理子目录与DB评分不匹配的文件
            # 关键：80分文件在80分/目录下是正确的，即使当前阈值是90也不应移动
            # 只有真正评分变更（如90→80）或从高分降级才需要处理
            moved = 0
            removed = 0
            old_files = self._scan_highgrade_dir(dst_path)
            if old_files:
                self._log("[收集] 阶段1：同步旧文件（共{}个，检查评分变更/降级）...".format(len(old_files)))
                con2 = get_db_conn(timeout=30)
                cur2 = con2.cursor()
                for filepath, old_subdir in old_files.items():
                    filename = os.path.basename(filepath)
                    # 用 DB 的 local_path 字段反查，而非从文件名猜测番号（更可靠）
                    cur2.execute(
                        "SELECT numbers_name, grade, local_path FROM av WHERE local_path = ?",
                        (filepath,)
                    )
                    rec2 = cur2.fetchone()
                    if rec2 is None:
                        # DB 中没有指向此路径的记录，可能是重命名后路径变了
                        # 尝试用文件名匹配（fallback，但不删除）
                        fanhao_part = filename.split("-")[0] if "-" in filename else os.path.splitext(filename)[0]
                        cur2.execute(
                            "SELECT numbers_name, grade, local_path FROM av WHERE (numbers_name = ? OR designation = ?)",
                            (fanhao_part, fanhao_part)
                        )
                        rec2 = cur2.fetchone()
                        if rec2 is None:
                            self._log("[收集] 跳过(DB未匹配)：{}".format(filename[:60]))
                            continue
                    new_grade = rec2[1]
                    db_local_path = rec2[2]

                    # 提取文件当前所在子目录的分数
                    old_subdir_grade = None
                    try:
                        old_subdir_grade = int(old_subdir.replace("分", ""))
                    except (ValueError, AttributeError):
                        pass

                    # 子目录分数与DB评分一致 → 文件在正确位置，不动
                    if old_subdir_grade is not None and new_grade is not None and old_subdir_grade == new_grade:
                        continue

                    # 同番号多条记录时，文件虽与当前记录评分不匹配，
                    # 但如果有另一条评分==子目录分数的记录也指向此文件，则位置正确，不动
                    # 例：SONE-153有80分和90分两条，文件在90分/下，匹配到80分那条时不该移走
                    if old_subdir_grade is not None:
                        cur2.execute(
                            "SELECT COUNT(*) FROM av WHERE local_path = ? AND grade = ?",
                            (filepath, old_subdir_grade)
                        )
                        higher_match = cur2.fetchone()[0]
                        if higher_match > 0:
                            continue

                    # DB评分变更，仍在阈值内 → 移到正确子目录
                    if new_grade is not None and new_grade >= grade:
                        correct_subdir = "{}分".format(new_grade)
                        if old_subdir != correct_subdir:
                            correct_dir = os.path.join(dst_path, correct_subdir)
                            if not os.path.exists(correct_dir):
                                os.makedirs(correct_dir, exist_ok=True)
                            new_path = os.path.join(correct_dir, filename)
                            try:
                                shutil.move(filepath, new_path)
                                try:
                                    link_db_cmd("UPDATE av SET local_path = ? WHERE numbers_name = ?", (new_path, rec2[0]), action="高分收集-评分变更")
                                except Exception:
                                    pass
                                moved += 1
                                self._log("[收集] 评分变更：{} {} => {} ({}分→{}分)".format(filename[:60], old_subdir, correct_subdir, old_subdir.replace("分", ""), new_grade))
                            except Exception as e:
                                self._log("[收集] 移动失败：{} - {}".format(filename[:60], e))
                        continue

                    # DB评分为None或比子目录分数还低 → 真正的降级，移回原始目录
                    if new_grade is None or (old_subdir_grade is not None and new_grade < old_subdir_grade):
                        try:
                            if db_local_path and not db_local_path.startswith(dst_path):
                                orig_dir = os.path.dirname(db_local_path)
                            else:
                                orig_dir = os.path.dirname(filepath).replace(os.sep + old_subdir, "")
                                if orig_dir == os.path.dirname(filepath):
                                    orig_dir = os.path.dirname(filepath).rsplit(os.sep, 1)[0] + os.sep + "Hp"
                            if not os.path.exists(orig_dir):
                                os.makedirs(orig_dir, exist_ok=True)
                            new_path = os.path.join(orig_dir, filename)
                            if os.path.exists(new_path):
                                self._log("[收集] 降级跳过(目标已存在)：{}".format(filename[:60]))
                                continue
                            shutil.move(filepath, new_path)
                            removed += 1
                            try:
                                link_db_cmd("UPDATE av SET local_path = ? WHERE numbers_name = ?", (new_path, rec2[0]), action="高分收集-降级移回")
                            except Exception:
                                pass
                            self._log("[收集] 降级移回：{} (当前{}分，从{}移回{})".format(filename[:60], new_grade, old_subdir, orig_dir))
                        except Exception as e:
                            self._log("[收集] 降级处理失败：{} - {}".format(filename[:60], e))
                    elif new_grade is not None:
                        # 其他情况：如90分文件在80分目录（不在阈值内但子目录不对）→ 移到正确子目录
                        correct_subdir = "{}分".format(new_grade)
                        if old_subdir != correct_subdir:
                            correct_dir = os.path.join(dst_path, correct_subdir)
                            if not os.path.exists(correct_dir):
                                os.makedirs(correct_dir, exist_ok=True)
                            new_path = os.path.join(correct_dir, filename)
                            try:
                                shutil.move(filepath, new_path)
                                try:
                                    link_db_cmd("UPDATE av SET local_path = ? WHERE numbers_name = ?", (new_path, rec2[0]), action="高分收集-评分变更")
                                except Exception:
                                    pass
                                moved += 1
                                self._log("[收集] 评分变更：{} {} => {}".format(filename[:60], old_subdir, correct_subdir))
                            except Exception as e:
                                self._log("[收集] 移动失败：{} - {}".format(filename[:60], e))
                cur2.close()
                con2.close()
                self._clean_empty_subdirs(dst_path)

            if moved > 0 or removed > 0:
                self._log("[收集] 阶段1完成：评分移动 {} 条，降级移回 {} 条".format(moved, removed))
            else:
                self._log("[收集] 阶段1完成：无旧文件需同步")

            # ---- 阶段2：复制新文件 ----
            self._log("[收集] 阶段2：复制文件（共{}条）...".format(total))
            copied = 0
            move_copy = 0  # 同盘 move+move 回
            skipped_no_file = 0
            skipped_exists = 0
            failed = 0
            records = []  # 用于生成 HTML 报告
            total_bytes = 0
            t_start = time.time()

            # 检测源盘和目标盘是否同盘
            dst_drive = os.path.splitdrive(dst_path)[0].upper()

            for i, rec in enumerate(rows):
                numbers_name = rec[IDX_NUMBERS_NAME]
                film_name = rec[IDX_FILM_NAME] or rec[IDX_NAME] or ""
                performer = rec[IDX_PERFORMER] or ""
                rec_grade = rec[IDX_GRADE]
                local_path = rec[IDX_LOCAL_PATH]
                mosaic = rec[IDX_MOSAIC] or ""
                designation = rec[IDX_DESIGNATION] or ""

                records.append({
                    "numbers_name": numbers_name,
                    "designation": designation,
                    "film_name": film_name,
                    "performer": performer,
                    "grade": rec_grade,
                    "mosaic": mosaic,
                    "local_path": local_path,
                })

                if not local_path or not os.path.exists(local_path):
                    skipped_no_file += 1
                    self._log("[收集] [{}/{}] 跳过(文件不存在)：{}".format(i + 1, total, local_path or numbers_name))
                    continue

                filename = os.path.basename(local_path)
                grade_dir = os.path.join(dst_path, "{}分".format(rec_grade))
                if not os.path.exists(grade_dir):
                    os.makedirs(grade_dir, exist_ok=True)
                dst_file = os.path.join(grade_dir, filename)

                # 已存在且大小相同 → 跳过
                if os.path.exists(dst_file):
                    src_size = os.path.getsize(local_path)
                    dst_size = os.path.getsize(dst_file)
                    if src_size == dst_size:
                        skipped_exists += 1
                        continue

                # 获取文件大小
                src_size = os.path.getsize(local_path)
                size_mb = src_size / 1024 / 1024
                t_copy_start = time.time()
                copy_method = ""

                try:
                    src_drive = os.path.splitdrive(local_path)[0].upper()
                    if src_drive == dst_drive:
                        # 同盘：115网盘等服务端文件系统，shutil.move是服务端操作（秒完成）
                        # shutil.copy2是本地IO（极慢），os.link不支持
                        # 所以同盘只能move，源目录文件会被移走
                        shutil.move(local_path, dst_file)
                        # 同盘move后更新数据库中的local_path
                        try:
                            link_db_cmd("UPDATE av SET local_path = ? WHERE numbers_name = ?", (dst_file, numbers_name), action="高分收集-移动")
                        except Exception as db_err:
                            self._log("[收集] DB路径更新失败：{} - {}".format(numbers_name, db_err))
                        copy_method = "同盘移动"
                        move_copy += 1
                    else:
                        # 跨盘：copy2
                        shutil.copy2(local_path, dst_file)
                        copy_method = "跨盘复制"
                        copied += 1

                    total_bytes += src_size
                    t_copy_end = time.time()
                    elapsed = t_copy_end - t_copy_start

                    if elapsed > 0.1:
                        speed_mbps = size_mb / elapsed
                        self._log("[收集] [{}/{}] {} {} => {}分/{} ({:.0f}MB, {:.1f}s, {:.0f}MB/s)".format(
                            i + 1, total, copy_method, numbers_name, rec_grade, filename, size_mb, elapsed, speed_mbps))
                    else:
                        self._log("[收集] [{}/{}] {} {} => {}分/{} ({:.0f}MB, {:.1f}s)".format(
                            i + 1, total, copy_method, numbers_name, rec_grade, filename, size_mb, elapsed))

                except Exception as e:
                    failed += 1
                    self._log("[收集] [{}/{}] 失败：{} - {}".format(i + 1, total, numbers_name, e))

            # ---- 阶段2汇总 ----
            t_total = time.time() - t_start
            total_mb = total_bytes / 1024 / 1024
            if t_total > 0:
                avg_speed = total_mb / t_total
                self._log("[收集] 阶段2完成：共处理 {:.0f}MB，耗时 {:.1f}s，平均 {:.0f}MB/s".format(total_mb, t_total, avg_speed))
            else:
                self._log("[收集] 阶段2完成：共处理 {:.0f}MB，耗时 {:.1f}s".format(total_mb, t_total))

            # ---- 阶段3：生成报告 ----
            html_path = os.path.join(dst_path, "highgrade_catalog.html")
            try:
                self._generate_catalog_html(records, grade, html_path)
                self._log("[收集] HTML目录清单已生成：{}".format(html_path))
            except Exception as e:
                self._log("[收集] HTML清单生成失败：{}".format(e))

            m3u_path = os.path.join(dst_path, "highgrade_playlist.m3u")
            try:
                self._generate_m3u(records, m3u_path, dst_path)
                self._log("[收集] M3U播放列表已生成：{}".format(m3u_path))
            except Exception as e:
                self._log("[收集] M3U生成失败：{}".format(e))

            self._log("===== 高分收集完成 ===== 总计 {} 条 | 同盘移动 {} | 跨盘复制 {} | 已存在跳过 {} | 文件不存在 {} | 失败 {} | 评分移动 {} | 降级删除 {} | 总大小 {:.0f}MB | 耗时 {:.1f}s".format(
                total, move_copy, copied, skipped_exists, skipped_no_file, failed, moved, removed, total_mb, t_total))

        except Exception as e:
            self._log("高分收集失败：{}".format(e))

    def _scan_highgrade_dir(self, dst_path):
        """扫描高分收集目录，返回 {文件绝对路径: 所在子目录名} 的映射
        子目录名格式为 'XX分'，如 '90分'、'95分'、'100分'
        """
        result = {}
        if not os.path.exists(dst_path):
            return result
        for entry in os.listdir(dst_path):
            sub = os.path.join(dst_path, entry)
            if not os.path.isdir(sub):
                continue
            # 只处理 "XX分" 格式的子目录
            if not entry.endswith("分"):
                continue
            for f in os.listdir(sub):
                fp = os.path.join(sub, f)
                if os.path.isfile(fp) and f.endswith(".mp4"):
                    result[fp] = entry
        return result

    def _clean_empty_subdirs(self, dst_path):
        """清理目标目录下空的 'XX分' 子目录"""
        if not os.path.exists(dst_path):
            return
        for entry in os.listdir(dst_path):
            sub = os.path.join(dst_path, entry)
            if not os.path.isdir(sub):
                continue
            if not entry.endswith("分"):
                continue
            try:
                # 如果目录为空，删除
                if not os.listdir(sub):
                    os.rmdir(sub)
                    self._log("[收集] 清理空目录：{}".format(entry))
            except Exception:
                pass

    def _generate_catalog_html(self, records, grade, html_path):
        """生成高分视频 HTML 目录清单"""
        import datetime
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

        # 按评分分组（每分一组，与子目录对应）
        grade_groups = {}
        for r in records:
            g = r["grade"]
            band = "{}分".format(g)
            if band not in grade_groups:
                grade_groups[band] = []
            grade_groups[band].append(r)

        html = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>高分视频目录 (≥{}分)</title>
<style>
body {{ font-family: "Microsoft YaHei", "Segoe UI", sans-serif; margin: 20px; background: #1a1a2e; color: #e0e0e0; }}
h1 {{ color: #e94560; border-bottom: 2px solid #e94560; padding-bottom: 10px; }}
h2 {{ color: #0f3460; background: #16213e; padding: 8px 16px; border-radius: 6px; margin-top: 24px; }}
.summary {{ background: #16213e; padding: 12px 20px; border-radius: 8px; margin: 16px 0; }}
.summary span {{ color: #e94560; font-weight: bold; }}
table {{ width: 100%; border-collapse: collapse; margin: 12px 0; }}
th {{ background: #0f3460; color: #fff; padding: 10px 12px; text-align: left; }}
td {{ padding: 8px 12px; border-bottom: 1px solid #2a2a4a; }}
tr:hover {{ background: #16213e; }}
.grade {{ font-weight: bold; font-size: 16px; }}
.grade-100 {{ color: #ffd700; }}
.grade-90 {{ color: #e94560; }}
.grade-80 {{ color: #ff8c00; }}
.performer {{ color: #53a8b6; }}
a {{ color: #e94560; text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
</style>
</head>
<body>
<h1>★ 高分视频目录 (≥{}分)</h1>
<div class="summary">
生成时间：{} | 共 <span>{}</span> 部 |
""".format(grade, grade, now, len(records))

        for band in sorted(grade_groups.keys(), reverse=True):
            html += ' {} <span>{}</span> 部'.format(band, len(grade_groups[band]))

        html += """
</div>
"""

        for band in sorted(grade_groups.keys(), reverse=True):
            group = grade_groups[band]
            html += '<h2>{} ({}部)</h2>\n'.format(band, len(group))
            html += '<table>\n<tr><th>评分</th><th>番号</th><th>演员</th><th>片名</th><th>码制</th></tr>\n'
            for r in group:
                grade_class = "grade-100" if r["grade"] == 100 else ("grade-90" if r["grade"] >= 90 else "grade-80")
                html += '<tr><td class="grade {}">{}</td><td>{}</td><td class="performer">{}</td><td>{}</td><td>{}</td></tr>\n'.format(
                    grade_class, r["grade"], r["designation"] or r["numbers_name"],
                    r["performer"], r["film_name"], r["mosaic"]
                )
            html += '</table>\n'

        html += """
</body>
</html>"""

        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html)

    def _generate_m3u(self, records, m3u_path, dst_path):
        """生成 M3U 播放列表（使用相对路径，含子目录）"""
        with open(m3u_path, "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n")
            for r in records:
                if not r["local_path"] or not os.path.exists(r["local_path"]):
                    continue
                filename = os.path.basename(r["local_path"])
                grade_dir = "{}分".format(r["grade"])
                # 检查目标目录中是否有该文件
                dst_file = os.path.join(dst_path, grade_dir, filename)
                if os.path.exists(dst_file):
                    f.write("#EXTINF:{},{} - {}\n".format(r["grade"], r["designation"] or r["numbers_name"], r["performer"]))
                    f.write("{}/{}\n".format(grade_dir, filename))

    # ============ Tab 6: 小说爬取 ============
    # [ARCH] 如果将来拆分模块，可将 _build_book_tab 及其相关方法提取到 book_tab.py
    def _build_book_tab(self):
        tab = self._new_page()
        self.nb.add(tab, text="小说爬取")

        row1 = ttk.Frame(tab)
        row1.pack(fill=tk.X, padx=10, pady=6)

        ttk.Label(row1, text="网站根URL:").pack(side=tk.LEFT)
        self.book_root = ttk.Entry(row1, width=40)
        self.book_root.insert(0, self.config.get("book_root", "https://www.sudugu.org/"))
        self.book_root.pack(side=tk.LEFT, padx=4)

        row2 = ttk.Frame(tab)
        row2.pack(fill=tk.X, padx=10, pady=2)

        ttk.Label(row2, text="起始ID:").pack(side=tk.LEFT)
        self.book_start = ttk.Entry(row2, width=10)
        self.book_start.insert(0, self.config.get("book_start", "45"))
        self.book_start.pack(side=tk.LEFT, padx=4)

        ttk.Label(row2, text="结束ID:").pack(side=tk.LEFT)
        self.book_end = ttk.Entry(row2, width=10)
        self.book_end.insert(0, self.config.get("book_end", "99999"))
        self.book_end.pack(side=tk.LEFT, padx=4)

        self.btn_book_start = ttk.Button(row2, text="开始爬取", command=self._start_book)
        self.btn_book_start.pack(side=tk.LEFT, padx=4)

        self.btn_book_fullsite = ttk.Button(row2, text="全站爬取", command=self._start_book_fullsite)
        self.btn_book_fullsite.pack(side=tk.LEFT, padx=4)

        self.btn_book_update = ttk.Button(row2, text="更新小说", command=self._start_book_update)
        self.btn_book_update.pack(side=tk.LEFT, padx=4)

        self.book_skip_existing = tk.BooleanVar(value=True)
        ttk.Checkbutton(row2, text="跳过已有卷", variable=self.book_skip_existing).pack(side=tk.LEFT, padx=4)

        self.btn_book_stop = ttk.Button(row2, text="停止", command=self._stop_book, state=tk.DISABLED)
        self.btn_book_stop.pack(side=tk.LEFT, padx=4)

        self.book_status = tk.StringVar(value="就绪")
        ttk.Label(row2, textvariable=self.book_status).pack(side=tk.LEFT, padx=10)

        # 进度条
        self.book_progress = ttk.Progressbar(row2, length=_px(200), mode="determinate")
        self.book_progress.pack(side=tk.LEFT, padx=4)
        self.book_progress_label = tk.StringVar(value="")
        ttk.Label(row2, textvariable=self.book_progress_label).pack(side=tk.LEFT, padx=4)

        self.book_result = scrolledtext.ScrolledText(tab, font=(MONO_FONT, MONO_FONT_SIZE))
        self.book_result.pack(fill=tk.BOTH, expand=True, padx=10, pady=6)
        self._set_placeholder(self.book_result, "点「开始爬取」后，小说下载进度会显示在这里")

    def _start_book(self):
        try:
            start = int(self.book_start.get())
            end = int(self.book_end.get())
        except ValueError:
            messagebox.showerror("错误", "ID必须是整数")
            return
        root_url = self.book_root.get().strip()
        if not root_url:
            messagebox.showerror("错误", "请输入网站根URL")
            return

        self.book_running = True
        self.book_stats = {"success": 0, "empty": 0, "fail": 0, "retry_ok": 0, "skip": 0}
        self._book_processed = 0
        self._book_total = end - start

        self.btn_book_start.config(state=tk.DISABLED)
        self.btn_book_fullsite.config(state=tk.DISABLED)
        self.btn_book_update.config(state=tk.DISABLED)  # 同时禁用更新按钮
        self.btn_book_stop.config(state=tk.NORMAL)
        self.book_status.set("爬取中...")
        self.book_progress["value"] = 0
        self.book_progress_label.set("0/{}".format(self._book_total))

        t = threading.Thread(target=self._book_worker, args=(root_url, start, end), daemon=True)
        t.start()

    def _start_book_update(self):
        """基于本地索引更新已下载的小说（无需输入ID范围）"""
        root_url = self.book_root.get().strip()
        if not root_url:
            messagebox.showerror("错误", "请输入网站根URL")
            return

        skip_existing = self.book_skip_existing.get()

        # 加载本地索引，获取所有已记录的小说
        index = self._load_book_index()
        books_to_update = []
        for k, v in index.items():
            if k.isdigit():
                books_to_update.append((int(k), v))

        if not books_to_update:
            messagebox.showinfo('提示', '本地暂无已下载的小说记录\n请先使用「下载小说」功能下载几本')
            return

        # 按 ID 排序，保证顺序一致
        books_to_update.sort(key=lambda x: x[0])

        self.book_running = True
        self.book_stats = {"success": 0, "empty": 0, "fail": 0, "retry_ok": 0, "skip": 0}
        self._book_processed = 0
        self._book_total = len(books_to_update)

        self.btn_book_start.config(state=tk.DISABLED)
        self.btn_book_fullsite.config(state=tk.DISABLED)
        self.btn_book_update.config(state=tk.DISABLED)
        self.btn_book_stop.config(state=tk.NORMAL)
        mode_label = "强制全下" if not skip_existing else "跳过已有卷"
        self.book_status.set("更新中({})...".format(mode_label))
        self.book_progress["value"] = 0
        self.book_progress_label.set("0/{}".format(len(books_to_update)))

        self._log("=" * 50)
        self._log("[更新小说] 基于本地索引 | 共{}本待检查 | 模式: {}".format(
            len(books_to_update),
            "跳过已有卷" if skip_existing else "重新下载所有卷"))
        # 列出要更新的书
        for bid, entry in books_to_update:
            name = entry.get("book_name", "?")
            parts = entry.get("downloaded_parts", [])
            ch_num = entry.get("latest_chapter_num", 0) or 0
            completed = entry.get("is_completed", False)
            status = "✓完结" if completed else "连载"
            self._log("   - [id={}] {} | {} | {}/?卷 | 第{}章".format(
                bid, name, status, len(parts), ch_num))
        self._log("=" * 50)

        t = threading.Thread(
            target=self._book_update_worker,
            args=(root_url, books_to_update, skip_existing),
            daemon=True,
        )
        t.start()

    def _book_update_worker(self, root_url, books_to_update, skip_existing):
        """基于本地索引的增量更新工作线程

        参数:
            root_url: 网站根URL
            books_to_update: [(book_id, entry_dict), ...] 从本地索引加载
            skip_existing: True=跳过已有卷, False=强制重新下载
        """
        total = len(books_to_update)
        self._log("开始小说更新：共{}本书 | 模式: {}".format(
            total, "跳过已有卷" if skip_existing else "强制全下"))
        self._log("策略: 逐本访问详情页 → 对比分卷/章节 → 只下载新增内容 → 追加合并")

        for idx, (book_id, entry) in enumerate(books_to_update):
            if not self.book_running:
                self._log("[更新] 用户中断")
                break

            # 更新进度
            self._book_processed = idx + 1
            pct = self._book_processed * 100 // total if total > 0 else 0
            self.root.after(0, self._update_book_progress, pct,
                            self._book_processed, total)

            id_start_time = time.time()

            # 从 entry 获取已存储信息
            stored_book_name = entry.get("book_name", "未知")
            stored_author = entry.get("author", "")
            already_parts = set(entry.get("downloaded_parts", []))
            existing_fpath = entry.get("file_path")
            stored_detail_url = entry.get("detail_url", "")
            stored_latest_chapter = entry.get("latest_chapter_num", 0) or 0
            stored_is_completed = entry.get("is_completed", False)

            self._log(">> [id={}/第{}/{}] {}".format(
                book_id, idx + 1, total, stored_book_name))

            # ===== 第1步：访问详情页获取最新元数据 =====
            detail_url = stored_detail_url or (root_url.rstrip("/") + "/" + str(book_id) + "/txt.html")
            book_name, author, parts_info, latest_chapter, is_completed = self._fetch_book_meta(
                detail_url, book_id)

            if book_name is None:
                self.book_stats["fail"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 失败 | 无法访问详情页 | 耗时{}s".format(book_id, cost_sec))
                continue

            if not parts_info:
                self.book_stats["empty"] += 1
                self._log("<< [id={}] 无分卷链接，跳过".format(book_id))
                continue

            total_parts = len(parts_info)

            # ===== 判断是否跳过（已完结）=====
            if is_completed or stored_is_completed:
                self._update_book_entry(
                    book_id, book_name, author, total_parts,
                    list(already_parts), existing_fpath, detail_url,
                    latest_chapter or 0, is_completed=True)
                self.book_stats["skip"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 已完结，跳过 | {} | {}s".format(
                    book_id, book_name, cost_sec))
                continue

            # ===== 准备新增内容 =====
            new_part_count = total_parts - len(already_parts)
            need_chapter_update = False
            if latest_chapter and latest_chapter > stored_latest_chapter:
                need_chapter_update = True
                self._log("   [id={}] ⚠ 新章节! 第{}章 > 本地第{}章 (+{})".format(
                    book_id, latest_chapter, stored_latest_chapter,
                    latest_chapter - stored_latest_chapter))

            # 无新内容 → 秒跳
            should_skip = (new_part_count == 0 and not need_chapter_update)
            if should_skip:
                self._update_book_entry(
                    book_id, book_name, author, total_parts,
                    list(already_parts), existing_fpath, detail_url,
                    latest_chapter, is_completed)
                self.book_stats["skip"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 已是最新，跳过 | {}/{}卷 | {}s".format(
                    book_id, book_name, len(already_parts), total_parts, cost_sec))
                continue

            # ===== 第2步：下载新增分卷 =====
            self._log("   [id={}] 增量 | 共{}卷 需下{}卷...".format(
                book_id, total_parts, new_part_count))

            downloaded_parts = []
            newly_downloaded_nums = []

            # 如果 skip_existing=False，重新下载所有卷
            if not skip_existing:
                parts_to_process = parts_info
            else:
                parts_to_process = [
                    (pl, pu) for i, (pl, pu) in enumerate(parts_info, 1)
                    if i not in already_parts
                ]

            for part_idx, (part_label, part_url) in enumerate(parts_to_process, 1):
                if not self.book_running:
                    break

                content = self._download_txt_with_retry(part_url, book_id, part_idx)
                if content is not None:
                    downloaded_parts.append((part_label, content))
                    # 提取卷号用于追踪
                    part_no = 0
                    m = re.search(r'\(?(\d+)\s*[-~]', part_label)
                    if m:
                        part_no = int(m.group(1))
                    else:
                        m2 = re.search(r'第?(\d+)卷', part_label)
                        if m2:
                            part_no = int(m2.group(1))
                    if part_no > 0:
                        newly_downloaded_nums.append(part_no)

                # 分卷间延迟
                if part_idx < len(parts_to_process):
                    time.sleep(random.uniform(1.0, 2.0))

            if not self.book_running and not downloaded_parts:
                continue

            # ===== 第3步：写入文件 + 章节增量 =====
            all_downloaded = sorted(set(list(already_parts) + newly_downloaded_nums))
            final_chapter = latest_chapter or stored_latest_chapter
            total_bytes = 0
            chap_append_count = 0

            if downloaded_parts or (need_chapter_update and existing_fpath):
                try:
                    if (existing_fpath and os.path.exists(existing_fpath)):
                        fpath = existing_fpath
                        write_mode = "a"
                    else:
                        # 需要创建新文件
                        day_name = time.strftime("%Y%m%d")
                        book_dir = os.path.join(".", "output", "book", day_name)
                        os.makedirs(book_dir, exist_ok=True)
                        fname = "{}-{}-{}.txt".format(book_id, book_name, author or "未知")
                        fname = re.sub(r'[\\/:*?"<>|]', '_', fname)
                        fpath = os.path.join(book_dir, fname)
                        write_mode = "w"

                    with open(fpath, write_mode, encoding="utf-8") as f:
                        if write_mode == "w":
                            f.write("=" * 50 + "\n")
                            f.write("书名: {}\n".format(book_name))
                            f.write("作者: {}\n".format(author or "未知"))
                            f.write("来源: {}\n".format(detail_url))
                            f.write("分卷数: {}/{}\n".format(
                                len(all_downloaded), total_parts))
                            f.write("爬取时间: {}\n".format(
                                time.strftime("%Y-%m-%d %H:%M:%S")))
                            f.write("=" * 50 + "\n\n")
                        else:
                            f.write("\n\n")
                            f.write("=" * 50 + "\n")
                            f.write("--- 增量更新: {} ---\n".format(
                                time.strftime("%Y-%m-%d %H:%M:%S")))
                            f.write("=" * 50 + "\n\n")

                        for plabel, pcontent in downloaded_parts:
                            f.write("\n" + "=" * 50 + "\n")
                            f.write("--- 分卷: {} ---\n".format(plabel))
                            f.write("=" * 50 + "\n\n")
                            f.write(pcontent)
                            f.write("\n")
                            total_bytes += len(pcontent)

                    self._update_book_entry(
                        book_id, book_name, author, total_parts,
                        all_downloaded, fpath, detail_url,
                        final_chapter, is_completed)

                    # ===== 章节级增量 =====
                    if need_chapter_update and stored_latest_chapter > 0:
                        self._log("   [id={}] 章节增量 (第{}→{}章)...".format(
                            book_id, stored_latest_chapter, latest_chapter))
                        root_m = re.match(r'(https?://[^/]+)', root_url)
                        base_root = root_m.group(1) if root_m else root_url
                        new_chaps = self._fetch_directory_chapters(
                            base_root, book_id, known_max=stored_latest_chapter)
                        if new_chaps:
                            try:
                                with open(fpath, "a", encoding="utf-8") as f:
                                    f.write("\n\n")
                                    f.write("=" * 50 + "\n")
                                    f.write("--- 增量更新: 新增 {} 章 ---\n".format(
                                        len(new_chaps)))
                                    f.write("更新时间: {}\n".format(
                                        time.strftime("%Y-%m-%d %H:%M:%S")))
                                    f.write("=" * 50 + "\n\n")

                                    for ci, (cn, ct, cu) in enumerate(new_chaps, 1):
                                        if not self.book_running:
                                            break
                                        clabel = "第{}章 {}".format(cn, ct) if cn > 0 else ct
                                        ch_text = self._download_single_chapter(
                                            cu, book_id, clabel)
                                        if ch_text:
                                            f.write("\n## {}\n\n{}\n\n".format(
                                                clabel, ch_text))
                                            total_bytes += len(ch_text.encode('utf-8'))
                                            chap_append_count += 1

                                mx = max([c[0] for c in new_chaps if c[0] > 0],
                                         default=0)
                                final_chapter = max(final_chapter, mx)
                                self._update_book_entry(
                                    book_id, book_name, author, total_parts,
                                    all_downloaded, fpath, detail_url,
                                    final_chapter, is_completed)
                            except Exception as e:
                                self._log("   [id={}] 章节追加失败: {}".format(
                                    book_id, e))

                    cost_sec = round(time.time() - id_start_time, 1)
                    mtag = ""
                    if downloaded_parts:
                        mtag = "[+{}卷]".format(len(downloaded_parts))
                    if chap_append_count > 0:
                        mtag += "[+{}章]".format(chap_append_count)
                    self._log("<< [id={}] 完成{} | {} | {}/{}卷 | {}字节 | {}s".format(
                        book_id, mtag, book_name, len(all_downloaded),
                        total_parts, total_bytes, cost_sec))
                    self.book_stats["success"] += 1

                except Exception as e:
                    self._log("   [id={}] 写入失败: {}".format(book_id, e))
                    self.book_stats["fail"] += 1
            else:
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 所有操作均失败 | {}s".format(book_id, cost_sec))
                self.book_stats["fail"] += 1

        # ===== 汇总统计 =====
        self._log("=" * 50)
        if not self.book_running:
            self._log("[用户中断] 小说更新被手动停止")
        else:
            self._log("小说更新完成！")
        sk = self.book_stats.get("skip", 0)
        sl = ("成功: {} | 无分卷: {} | 失败: {}".format(
                self.book_stats["success"],
                self.book_stats["empty"],
                self.book_stats["fail"]))
        if sk > 0:
            sl += " | 跳过(含完结): {}".format(sk)
        sl += " | 总计: {}/{}".format(self._book_processed, total)
        self._log(sl)
        self._log("=" * 50)

        # 恢复UI
        self.root.after(0, lambda: [
            self.btn_book_start.config(state=tk.NORMAL),
            self.btn_book_fullsite.config(state=tk.NORMAL),
            self.btn_book_update.config(state=tk.NORMAL),
            self.btn_book_stop.config(state=tk.DISABLED),
            self.book_status.set("就绪"),
            self.book_progress.config(value=100),
        ])

    def _start_book_fullsite(self):
        """全站爬取：先从列表页采集全站小说ID，再逐本下载/增量更新"""
        root_url = self.book_root.get().strip()
        if not root_url:
            messagebox.showerror("错误", "请输入网站根URL")
            return

        self.btn_book_start.config(state=tk.DISABLED)
        self.btn_book_fullsite.config(state=tk.DISABLED)
        self.btn_book_update.config(state=tk.DISABLED)
        self.book_running = True
        self.btn_book_stop.config(state=tk.NORMAL)

        self._log("=" * 50)
        self._log("[全站爬取] 开始采集全站小说列表...")
        self._log("[全站爬取] 目标: {}".format(root_url))
        self.book_status.set("正在采集全站列表...")

        t = threading.Thread(target=self._fullsite_phase1_discover, args=(root_url,), daemon=True)
        t.start()

    def _fullsite_phase1_discover(self, root_url):
        """流式全站爬取：边采集列表页边下载小说。
        
        流程：
          1. 加载本地索引（用于判断新书/已完结跳过）
          2. 爬取第N页列表 → 提取书籍ID → 立即逐本下载
          3. 继续第N+1页，直到全部完成或用户中断
        """
        list_base = root_url.rstrip("/") + "/zuixin"
        total_pages = 0
        full_start = time.time()

        # ===== 预加载本地索引 =====
        book_index = self._load_book_index()
        self._log("[全站] 本地索引已加载: {}本".format(len(book_index)))

        # ===== 初始化统计 & 进度 =====
        self.book_stats = {"success": 0, "empty": 0, "fail": 0, "retry_ok": 0, "skip": 0}
        self._book_processed = 0
        self._book_total = 0  # 流式模式下总数未知
        seen_ids = set()      # 本次会话已处理的ID（跨页去重）

        try:
            first_url = list_base + "/1.html"
            self._log("[全站] 第1页: {}".format(first_url))
            html = get_url_txt_without_cookie(first_url)
            if not html or len(html) < 200:
                self._log("[全站] ✗ 列表页请求失败，无法获取书籍列表")
                self.root.after(0, lambda: [
                    self.btn_book_start.config(state=tk.NORMAL),
                    self.btn_book_fullsite.config(state=tk.NORMAL),
                    self.btn_book_update.config(state=tk.NORMAL),
                    self.book_status.set("就绪"),
                ])
                return

            # 提取总页数：从分页区域找 "末页" 链接或 "1/408" 格式
            # 限定分页上下文，避免匹配到日期(2026/06)等无关数字
            page_match = re.search(r'(?:页\s*|page\s*|共\s*)(\d+)/(\d+)', html, re.I)
            if page_match:
                total_pages = int(page_match.group(2))
                # 合理性校验：单站不可能超过10万页，匹配到异常值则忽略
                if total_pages > 100000:
                    self._log("[全站] ⚠ 页数异常({})，跳过正则匹配".format(total_pages))
                    total_pages = 0
            else:
                last_match = re.search(r'href=["\'].*?/zuixin/(\d+)\.html["\'][^>]*>[^<]*末', html, re.I)
                if last_match:
                    total_pages = int(last_match.group(1))

            if total_pages == 0:
                # 尝试从 "末页" 或最后一页链接推断
                page_nums = re.findall(r'/zuixin/(\d+)\.html', html)
                if page_nums:
                    total_pages = max(int(p) for p in page_nums)

            if total_pages == 0:
                total_pages = 1  # 至少有第1页
            self._log("[全站] 检测到共 {} 页（每页约10本） | 模式: 流式(边采边下)".format(total_pages))

            # 处理第1页的书籍
            ids_from_page = self._extract_book_ids_from_list(html)
            self._log("[全站] 第1页 → 发现{}本".format(len(ids_from_page)))
            self._process_page_books(root_url, ids_from_page, book_index, seen_ids)

            # 继续抓取剩余页面（流式模式：每页采集后立即下载）
            # 反爬策略：
            #   1. 基础延迟 2~4s 随机（避免固定间隔被识别）
            #   2. 连续失败自动加长冷却（指数退避，上限 30s）
            #   3. 检测反爬重定向/验证码页面，触发长冷却
            #   4. 每采集 50 页额外暂停 5s（模拟人类休息）
            _consecutive_fails = 0   # 连续失败计数（列表页级别）
            _base_delay = 2.5        # 基础秒数

            for page in range(2, total_pages + 1):
                if not self.book_running:
                    self._log("[全站] 用户中断")
                    break

                page_url = list_base + "/{}.html".format(page)

                # === 自适应延迟（本次请求前）===
                if _consecutive_fails > 0:
                    # 指数退避：失败越多等越久
                    fail_delay = min(_base_delay * (2 ** _consecutive_fails), 30)
                else:
                    fail_delay = 0

                # 基础随机延迟 2~4s + 失败惩罚延迟
                rand_delay = _base_delay + random.uniform(-0.8, 1.5) + fail_delay
                time.sleep(rand_delay)

                try:
                    page_html = get_url_txt_without_cookie(page_url)
                    if page_html and len(page_html) > 200:
                        # === 反爬检测（强信号优先） ===
                        lower_html = page_html.lower()
                        anticrawl_signals = []

                        if 'google.com' in page_html or 'google' in lower_html[:500]:
                            anticrawl_signals.append("重定向到Google")
                        if 'captcha' in lower_html or '验证码' in page_html:
                            anticrawl_signals.append("验证码页面")
                        if 'cloudflare' in lower_html:
                            anticrawl_signals.append("Cloudflare防护")
                        if '人机' in page_html or 'robot' in lower_html:
                            anticrawl_signals.append("人机检测")
                        if ('just a moment' in lower_html
                                or 'attention required' in lower_html):
                            anticrawl_signals.append("CF挑战页")

                        # 强信号命中 → 直接判反爬，无需尝试解析
                        if anticrawl_signals:
                            _consecutive_fails += 1
                            signal_str = " | ".join(anticrawl_signals)
                            cooldown = min(_consecutive_fails * 10, 60)
                            self._log("[全站] ⚠ 第{}页 触发反爬! [{}] | 冷却{}s...".format(
                                page, signal_str, cooldown))
                            _cleanup_stale_connections()
                            time.sleep(cooldown)
                            continue

                        # 无强信号 → 先尝试提取书籍列表（避免 /txt.html 误报）
                        page_ids = self._extract_book_ids_from_list(page_html)
                        if page_ids:
                            # 正常页面：成功提取到书籍
                            _consecutive_fails = 0
                            self._log("[全站] 第{}页 → 发现{}本".format(page, len(page_ids)))
                            # ★ 流式核心：立即处理这页的书籍
                            self._process_page_books(root_url, page_ids, book_index, seen_ids)
                        else:
                            # 提取失败：可能是异常页，记录内容预览便于排查
                            content_preview = page_html[:200].replace('\n', ' ').strip()
                            has_txt_link = '/txt.html' in page_html
                            self._log("[全站] 🔍 第{}页 提取到0本书 | 含/txt.html链接={} | 内容预览: {}... (共{}字节)".format(
                                page, has_txt_link, content_preview, len(page_html)))
                            # 如果既没有 /txt.html 链接也提取不到书，才算异常
                            if not has_txt_link:
                                anticrawl_signals.append("非列表页内容")
                                _consecutive_fails += 1
                                cooldown = min(_consecutive_fails * 10, 60)
                                self._log("[全站] ⚠ 第{}页 可疑页面! [{}] | 冷却{}s...".format(
                                    page, " | ".join(anticrawl_signals), cooldown))
                                _cleanup_stale_connections()
                                time.sleep(cooldown)
                                continue
                            else:
                                # 有 /txt.html 但提取不到书，可能只是空页/末页，不算反爬
                                _consecutive_fails += 1
                                self._log("[全站] 第{}页 列表为空(有链接但无数据) [连续失败#{}]".format(
                                    page, _consecutive_fails))
                    else:
                        # 空内容或过短
                        _consecutive_fails += 1
                        self._log("[全站] 第{}页 内容为空或过短({}字节) [连续失败#{}]".format(
                            page, len(page_html) if page_html else 0,
                            _consecutive_fails))

                except Exception as e:
                    cat, is_conn = _classify_error(e)
                    _consecutive_fails += 1
                    if is_conn:
                        _cleanup_stale_connections()
                    self._log("[全站] 第{}页请求失败: [{}] | {} [连续失败#{}]".format(
                        page, cat, e, _consecutive_fails))

                # 每50页额外暂停（模拟人类浏览节奏）
                if page % 50 == 0 and page < total_pages:
                    self._log("[全站] 已采集{}页，短暂休息5s...".format(page))
                    time.sleep(5)

                # 每10页汇报一次进度
                if page % 10 == 0 or page == total_pages:
                    elapsed = round(time.time() - full_start, 1)
                    self._log("[全站] 进度: {}/{}页 | 已处理{}本书 | 耗时{}s{}".format(
                        page, total_pages, self._book_processed, elapsed,
                        " | ⚠连续失败#{}".format(_consecutive_fails) if _consecutive_fails > 2 else ""))

        except Exception as e:
            self._log("[全站] ✗ 过程异常: {}".format(e))

        # ===== 最终汇总 =====
        elapsed_total = round(time.time() - full_start, 1)
        self._log("=" * 50)
        if not self.book_running:
            self._log("[用户中断] 全站爬取被停止")
        else:
            self._log("全站爬取完成！")
        sk = self.book_stats.get("skip", 0)
        sl = ("成功: {} | 无分卷: {} | 失败: {}"
              .format(self.book_stats["success"],
                      self.book_stats["empty"],
                      self.book_stats["fail"]))
        if sk > 0:
            sl += " | 跳过(含完结): {}".format(sk)
        sl += " | 共处理: {}本 | 总耗时: {}s".format(self._book_processed, elapsed_total)
        self._log(sl)
        self._log("=" * 50)

        self.root.after(0, lambda: [
            self.btn_book_start.config(state=tk.NORMAL),
            self.btn_book_fullsite.config(state=tk.NORMAL),
            self.btn_book_update.config(state=tk.NORMAL),
            self.btn_book_stop.config(state=tk.DISABLED),
            self.book_status.set("就绪"),
        ])

    def _process_page_books(self, root_url, page_book_ids, book_index, seen_ids):
        """处理一页列表中发现的书籍：逐本判断并下载。

        Args:
            root_url: 站点根URL
            page_book_ids: 本页提取到的书籍ID列表 [int, ...]
            book_index: 本地索引字典
            seen_ids: 本次会话已处理过的ID集合（跨页去重），会被就地修改
        """
        for book_id in page_book_ids:
            if not self.book_running:
                return

            # 跨页去重（同一本书可能出现在多页）
            if book_id in seen_ids:
                continue
            seen_ids.add(book_id)

            self._book_processed += 1
            self._book_total = max(self._book_total, self._book_processed)

            id_start_time = time.time()
            is_known = str(book_id) in book_index

            # 日志标签
            if is_known:
                entry = book_index[str(book_id)]
                stored_name = entry.get("book_name", "未知")
                status = "✓完结" if entry.get("is_completed") else "连载"
                tag = "[已知/{}]".format(status)
            else:
                stored_name = "?"
                tag = "[NEW]"

            # 更新进度条
            pct = min(self._book_processed * 100 // max(self._book_total, 1), 100)
            self.root.after(0, self._update_book_progress, pct,
                            self._book_processed, self._book_total or self._book_processed)

            self._log(">> [id={}/第{}本] {} 开始 | {}".format(
                book_id, self._book_processed, tag, stored_name))

            # ===== 第1步：访问详情页 =====
            detail_url = root_url.rstrip("/") + "/" + str(book_id) + "/txt.html"
            if is_known and book_index[str(book_id)].get("detail_url"):
                detail_url = book_index[str(book_id)]["detail_url"]

            book_name, author, parts_info, latest_chapter, is_completed = self._fetch_book_meta(
                detail_url, book_id)

            if book_name is None:
                self.book_stats["fail"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 失败 | 无法访问详情页 | 耗时{}s".format(
                    book_id, cost_sec))
                continue

            if not parts_info:
                self.book_stats["empty"] += 1
                self._log("   [id={}] 无分卷链接，跳过".format(book_id))
                continue

            total_parts = len(parts_info)

            # ===== 判断是否跳过（已完结）=====
            if is_completed or (is_known and book_index[str(book_id)].get("is_completed")):
                already_parts = set()
                existing_fpath = None
                if is_known:
                    e = book_index[str(book_id)]
                    already_parts = set(e.get("downloaded_parts", []))
                    existing_fpath = e.get("file_path")
                self._update_book_entry(
                    book_id, book_name, author, total_parts,
                    list(already_parts), existing_fpath, detail_url,
                    latest_chapter or 0, is_completed=True)
                self.book_stats["skip"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 已完结，跳过 | {} | {}s".format(
                    book_id, book_name, cost_sec))
                continue

            # ===== 准备已下载信息 =====
            already_parts = set()
            already_labels = set()  # 已下载的分卷标签（用于标签去重）
            existing_fpath = None
            stored_latest_chapter = 0
            if is_known:
                entry = book_index[str(book_id)]
                already_parts = set(entry.get("downloaded_parts", []))
                already_labels = set(entry.get("downloaded_labels", []))
                existing_fpath = entry.get("file_path")
                stored_latest_chapter = entry.get("latest_chapter_num", 0) or 0

            new_part_count = total_parts - len(already_parts)
            need_chapter_update = False
            if latest_chapter and latest_chapter > stored_latest_chapter:
                need_chapter_update = True
                self._log("   [id={}] ⚠ 新章节! 第{}章 > 本地第{}章 (+{})".format(
                    book_id, latest_chapter, stored_latest_chapter,
                    latest_chapter - stored_latest_chapter))

            # 已知书 + 无新内容 → 秒跳
            should_skip = (is_known and new_part_count == 0
                           and not need_chapter_update)
            if should_skip:
                self._update_book_entry(
                    book_id, book_name, author, total_parts,
                    list(already_parts), existing_fpath, detail_url,
                    latest_chapter, is_completed)
                self.book_stats["skip"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 已是最新，跳过 | {}/{}卷 | {}s".format(
                    book_id, book_name, len(already_parts), total_parts, cost_sec))
                continue

            # ===== 第2步：下载分卷 =====
            dl_label = "全量" if not is_known else "增量(+{}卷)".format(new_part_count)
            self._log("   [id={}] {} | 共{}卷 需下{}卷...".format(
                book_id, dl_label, total_parts,
                new_part_count if is_known else total_parts))

            downloaded_parts = []
            newly_downloaded_nums = []
            newly_downloaded_labels = []  # 记录新下载的标签，用于保存到索引
            for part_idx, (part_label, part_url) in enumerate(parts_info, 1):
                if not self.book_running:
                    break
                if part_idx in already_parts:
                    continue
                # ★ 标签去重：防止站方调整分卷结构导致重复下载
                clean_label = part_label.lower().replace('.txt', '').strip()
                if any(clean_label == al.lower().replace('.txt', '').strip()
                       for al in already_labels):
                    self._log("   [id={}/卷{}] 标签重复跳过: '{}'".format(
                        book_id, part_idx, part_label))
                    continue
                content = self._download_txt_with_retry(part_url, book_id, part_idx)
                if content is not None:
                    downloaded_parts.append((part_label, content))
                    newly_downloaded_nums.append(part_idx)
                    newly_downloaded_labels.append(part_label)

                if part_idx < len(parts_info):
                    time.sleep(random.uniform(1.0, 2.0))

            if not self.book_running and not downloaded_parts:
                continue

            # ===== 第3步：写入文件 + 第4步：章节增量 =====
            all_downloaded = sorted(already_parts | set(newly_downloaded_nums))
            final_chapter = latest_chapter or stored_latest_chapter
            total_bytes = 0
            chap_append_count = 0

            if downloaded_parts or (need_chapter_update and existing_fpath):
                try:
                    day_name = time.strftime("%Y%m%d")
                    book_dir = os.path.join(".", "output", "book", day_name)
                    os.makedirs(book_dir, exist_ok=True)

                    if (existing_fpath and os.path.exists(existing_fpath)):
                        fpath = existing_fpath
                    else:
                        fname = "{}-{}-{}.txt".format(
                            book_id, book_name, author or "未知")
                        fname = re.sub(r'[\\/:*?"<>|]', '_', fname)
                        fpath = os.path.join(book_dir, fname)

                    write_mode = "a" if (
                        is_known and existing_fpath
                        and os.path.exists(existing_fpath)) else "w"

                    with open(fpath, write_mode, encoding="utf-8") as f:
                        if write_mode == "w":
                            f.write("=" * 50 + "\n")
                            f.write("书名: {}\n".format(book_name))
                            f.write("作者: {}\n".format(author or "未知"))
                            f.write("来源: {}\n".format(detail_url))
                            f.write("分卷数: {}/{}\n".format(
                                len(all_downloaded), total_parts))
                            f.write("爬取时间: {}\n".format(
                                time.strftime("%Y-%m-%d %H:%M:%S")))
                            if is_known and newly_downloaded_nums:
                                f.write("备注: 全站增量追加{}个新卷\n".format(
                                    len(downloaded_parts)))
                            f.write("=" * 50 + "\n\n")

                        for plabel, pcontent in downloaded_parts:
                            f.write("\n" + "=" * 50 + "\n")
                            f.write("--- 分卷: {} ---\n".format(plabel))
                            f.write("=" * 50 + "\n\n")
                            f.write(pcontent)
                            f.write("\n")
                            total_bytes += len(pcontent)

                    # 合并已下载标签（旧 + 新）
                    all_labels = list(set(already_labels) | set(newly_downloaded_labels))
                    self._update_book_entry(
                        book_id, book_name, author, total_parts,
                        all_downloaded, fpath, detail_url,
                        final_chapter, is_completed,
                        downloaded_part_labels=all_labels)

                    # ===== 章节级增量 =====
                    if need_chapter_update and stored_latest_chapter > 0:
                        self._log("   [id={}] 章节增量 (第{}→{}章)...".format(
                            book_id, stored_latest_chapter, latest_chapter))
                        chap_start = time.time()
                        chap_timeout = 300  # 章节增量总超时5分钟（大长篇目录页多）
                        root_m = re.match(r'(https?://[^/]+)', root_url)
                        base_root = root_m.group(1) if root_m else root_url
                        try:
                            new_chaps = self._fetch_directory_chapters(
                                base_root, book_id, known_max=stored_latest_chapter)
                            chap_fetch_cost = round(time.time() - chap_start, 1)

                            if not new_chaps:
                                self._log("   [id={}] 目录未发现新章节 (耗时{}s)".format(
                                    book_id, chap_fetch_cost))
                            else:
                                self._log("   [id={}] 目录找到 {} 个新章 (耗时{}s)，开始下载...".format(
                                    book_id, len(new_chaps), chap_fetch_cost))

                                with open(fpath, "a", encoding="utf-8") as f:
                                    f.write("\n\n")
                                    f.write("=" * 50 + "\n")
                                    f.write("--- 全站增量: 新增 {} 章 ---\n".format(
                                        len(new_chaps)))
                                    f.write("更新时间: {}\n".format(
                                        time.strftime("%Y-%m-%d %H:%M:%S")))
                                    f.write("=" * 50 + "\n\n")

                                    for ci, (cn, ct, cu) in enumerate(new_chaps, 1):
                                        # 超时检查
                                        if time.time() - chap_start > chap_timeout:
                                            self._log("   [id={}] ⚠ 章节增量超时({}s)，已下{}/{}章".format(
                                                book_id, chap_timeout, ci, len(new_chaps)))
                                            break
                                        if not self.book_running:
                                            break
                                        clabel = "第{}章 {}".format(
                                            cn, ct) if cn > 0 else ct
                                        ch_text = self._download_single_chapter(
                                            cu, book_id, clabel)
                                        if ch_text:
                                            f.write("\n## {}\n\n{}\n\n".format(
                                                clabel, ch_text))
                                            total_bytes += len(ch_text.encode('utf-8'))
                                            chap_append_count += 1

                                        if ci < len(new_chaps):
                                            time.sleep(random.uniform(1.5, 3.0))

                                mx = max([c[0] for c in new_chaps if c[0] > 0],
                                         default=0)
                                final_chapter = max(final_chapter, mx)
                                self._update_book_entry(
                                    book_id, book_name, author, total_parts,
                                    all_downloaded, fpath, detail_url,
                                    final_chapter, is_completed,
                                    downloaded_part_labels=all_labels)

                                chap_total_cost = round(time.time() - chap_start, 1)
                                self._log("   [id={}] 章节增量完成: +{}章 | 总耗时{}s".format(
                                    book_id, chap_append_count, chap_total_cost))

                        except Exception as e:
                            self._log("   [id={}] 章节追加失败: {}".format(
                                book_id, e))

                    cost_sec = round(time.time() - id_start_time, 1)
                    mtag = ""
                    if not is_known:
                        mtag = "[NEW]"
                    elif downloaded_parts:
                        mtag = "[+{}卷]".format(len(downloaded_parts))
                    if chap_append_count > 0:
                        mtag += "[+{}章]".format(chap_append_count)
                    self._log("<< [id={}] 完成{} | {} | {}/{}卷 | {}字节 | {}s".format(
                        book_id, mtag, book_name, len(all_downloaded),
                        total_parts, total_bytes, cost_sec))
                    self.book_stats["success"] += 1

                except Exception as e:
                    self._log("   [id={}] 写入失败: {}".format(book_id, e))
                    self.book_stats["fail"] += 1
            else:
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 所有操作均失败 | {}s".format(book_id, cost_sec))
                self.book_stats["fail"] += 1

            # 书籍间延迟
            if self.book_running:
                time.sleep(random.uniform(2.0, 4.0))

    def _extract_book_ids_from_list(self, html):
        """从列表页HTML中提取所有书籍ID。
        匹配模式: href="/{数字}/" 形式的书籍链接
        返回: [int, ...] 有序ID列表
        """
        # 匹配 /{数字}/ 格式的链接（书籍主页链接）
        ids = re.findall(r'href=["\']\/(\d+)\/["\']', html)
        # 过滤掉明显不是书籍ID的（比如太小的数字可能是其他导航链接）
        result = []
        for sid in ids:
            iid = int(sid)
            if iid >= 2:  # 书籍ID一般 >= 2
                result.append(iid)
        return result
        """基于本地索引的增量更新工作线程

        参数:
            root_url: 网站根URL（用于构造章节目录等）
            books_to_update: [(book_id, entry_dict), ...] 从本地索引加载的待更新列表
            skip_existing: True=跳过已有卷号(默认), False=强制重新下载所有卷
        """
        total = len(books_to_update)
        mode_label = "跳过已有卷" if skip_existing else "强制全下"
        self._log("开始小说更新：基于本地索引，共{}本书 | 模式: {}".format(total, mode_label))
        self._log("策略: 逐本访问详情页 → 对比分卷/章节 → 只下载新增内容 → 追加合并")

        for idx, (book_id, entry) in enumerate(books_to_update):
            if not self.book_running:
                self._log("[更新] 用户中断")
                break

            # 更新进度（本粒度）
            self._book_processed = idx + 1
            pct = self._book_processed * 100 // total if total > 0 else 0
            self.root.after(0, self._update_book_progress, pct,
                            self._book_processed, total)

            id_start_time = time.time()
            stored_book_name = entry.get("book_name", "未知")
            stored_author = entry.get("author", "")
            already_parts = set(entry.get("downloaded_parts", []))
            existing_fpath = entry.get("file_path")
            stored_detail_url = entry.get("detail_url", "")
            stored_latest_chapter = entry.get("latest_chapter_num", 0) or 0
            stored_total_parts = entry.get("total_parts", 0)

            self._log(">> [id={}/第{}本] 开始检查 | {}".format(
                book_id, idx + 1, stored_book_name))

            # ===== 第1步：重新访问详情页获取最新元数据 =====
            # 优先使用存储的 detail_url，如果没有则用 root_url 拼接
            detail_url = stored_detail_url
            if not detail_url:
                detail_url = root_url.rstrip("/") + "/" + str(book_id) + "/txt.html"

            self._log("   [id={}] 步骤1/3 访问详情页: {}".format(book_id, detail_url))

            book_name, author, parts_info, latest_chapter, is_completed = self._fetch_book_meta(
                detail_url, book_id)

            if book_name is None:
                # 详情页请求失败 — 跳过这本书
                self.book_stats["fail"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 失败 | 无法访问详情页 | 耗时{}秒 | 可能网站不可达或ID失效".format(
                    book_id, cost_sec))
                continue

            if not parts_info:
                self._log("   [id={}] 详情页无分卷链接，跳过".format(book_id))
                self.book_stats["empty"] += 1
                continue

            total_parts = len(parts_info)
            status_tag = "✓已完结" if is_completed else "连载中"
            self._log("   [id={}] 元数据 | 书名:{} | 作者:{} | {}卷 | 第{}章 | {}".format(
                book_id, book_name, author or "未知", total_parts,
                latest_chapter or "?", status_tag))

            # 已完结的小说跳过更新（不会再有新内容）
            if is_completed:
                # 同步更新索引中的完结状态和元数据
                self._update_book_entry(
                    book_id, book_name, author,
                    total_parts,
                    list(already_parts), existing_fpath, detail_url,
                    latest_chapter or stored_latest_chapter, is_completed=True)
                self.book_stats["skip"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 已完结，跳过 | {} | 耗时{}s".format(
                    book_id, book_name, cost_sec))
                continue

            # ===== 第2步：对比本地记录，计算需要下载的内容 =====
            if not skip_existing:
                # 强制全下模式：清空已有集合
                already_parts = set()

            new_part_count = total_parts - len(already_parts)

            # 检测是否有新章节（即使分卷数没变）
            need_chapter_update = False
            if latest_chapter and latest_chapter > stored_latest_chapter:
                need_chapter_update = True
                self._log("   [id={}] ⚠ 检测到新章节! 站上第{}章 > 本地第{}章 (+{}章)".format(
                    book_id, latest_chapter, stored_latest_chapter,
                    latest_chapter - stored_latest_chapter))

            # 全部已是最新 → 跳过
            should_skip = (skip_existing and new_part_count == 0
                           and not need_chapter_update)
            if should_skip:
                # 同步更新索引中的元数据（保持 total_parts 和 latest_chapter 最新）
                self._update_book_entry(
                    book_id, book_name, author, total_parts,
                    list(already_parts), existing_fpath, detail_url,
                    latest_chapter, is_completed)
                self.book_stats["skip"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 已是最新 | {}/{}卷 | 第{}章 | 耗时{}s".format(
                    book_id, len(already_parts), total_parts,
                    stored_latest_chapter, cost_sec))
                continue

            dl_label = "增{}卷".format(new_part_count) if new_part_count > 0 else ""
            if need_chapter_update:
                dl_label += " +新章节"
            self._log("   [id={}] 步骤2/3 需下载: {} (共{}卷, 缺{}卷)...".format(
                book_id, dl_label or "仅章节更新", total_parts, new_part_count))

            # ===== 第3步：逐卷下载缺失的分卷 =====
            downloaded_parts = []
            newly_downloaded_nums = []

            for part_idx, (part_label, part_url) in enumerate(parts_info, 1):
                if not self.book_running:
                    self._log("   [id={}] 中断，已下{}/{}卷".format(
                        book_id, part_idx - 1, total_parts))
                    break

                if part_idx in already_parts:
                    continue

                self._log("   [id={}/卷{}/{}] {}".format(
                    book_id, part_idx, total_parts, part_url))

                content = self._download_txt_with_retry(part_url, book_id, part_idx)
                if content is not None:
                    downloaded_parts.append((part_label, content))
                    newly_downloaded_nums.append(part_idx)
                    self._log("   [id={}/卷{}/{}] OK | {} | {}字节".format(
                        book_id, part_idx, total_parts, part_label, len(content)))
                else:
                    self._log("   [id={}/卷{}/{}] 失败(已重试3次)，跳过".format(
                        book_id, part_idx, total_parts))

                # 分卷间延迟
                if part_idx < len(parts_to_process):
                    time.sleep(random.uniform(1.0, 2.0))

            if not self.book_running and not downloaded_parts:
                continue

            # ===== 合并写入文件 =====
            all_downloaded = sorted(already_parts | set(newly_downloaded_nums))
            final_chapter = latest_chapter or stored_latest_chapter
            total_bytes = 0
            chap_append_count = 0

            if downloaded_parts or (need_chapter_update and existing_fpath):
                try:
                    day_name = time.strftime("%Y%m%d")
                    book_dir = os.path.join(".", "output", "book", day_name)
                    os.makedirs(book_dir, exist_ok=True)

                    # 文件路径：优先用已有的，否则新建
                    if existing_fpath and os.path.exists(existing_fpath):
                        fpath = existing_fpath
                    else:
                        fname = "{}-{}-{}.txt".format(
                            book_id, book_name, author or "未知")
                        fname = re.sub(r'[\\/:*?"<>|]', '_', fname)
                        fpath = os.path.join(book_dir, fname)

                    is_append = (skip_existing and existing_fpath
                                 and os.path.exists(existing_fpath)
                                 and not newly_downloaded_nums)
                    # 有新卷下载时总是追加（除非文件不存在）
                    write_mode = "a" if (is_append or (
                        existing_fpath and os.path.exists(existing_fpath))) else "w"

                    with open(fpath, write_mode, encoding="utf-8") as f:
                        if write_mode == "w":
                            # 新建文件写头
                            f.write("=" * 50 + "\n")
                            f.write("书名: {}\n".format(book_name))
                            f.write("作者: {}\n".format(author or "未知"))
                            f.write("来源: {}\n".format(detail_url))
                            f.write("分卷数: {}/{}\n".format(
                                len(all_downloaded), total_parts))
                            f.write("爬取时间: {}\n".format(
                                time.strftime("%Y-%m-%d %H:%M:%S")))
                            if newly_downloaded_nums:
                                f.write("备注: 增量追加{}个新卷\n".format(
                                    len(downloaded_parts)))
                            f.write("=" * 50 + "\n\n")

                        for part_label, content in downloaded_parts:
                            f.write("\n" + "=" * 50 + "\n")
                            f.write("--- 分卷: {} ---\n".format(part_label))
                            f.write("=" * 50 + "\n\n")
                            f.write(content)
                            f.write("\n")
                            total_bytes += len(content)

                    # 更新索引
                    self._update_book_entry(
                        book_id, book_name, author, total_parts,
                        all_downloaded, fpath, detail_url, final_chapter,
                        is_completed)

                    # ===== 第4步：章节级增量追加 =====
                    if need_chapter_update and stored_latest_chapter > 0:
                        self._log("   [id={}] 步骤4 章节增量 (第{}→{}章)...".format(
                            book_id, stored_latest_chapter, latest_chapter))
                        root_match = re.match(r'(https?://[^/]+)', root_url)
                        base_root = root_match.group(1) if root_match else root_url
                        new_chapters = self._fetch_directory_chapters(
                            base_root, book_id, known_max=stored_latest_chapter)

                        if new_chapters:
                            self._log("   [id={}] 发现{}个新章，逐章下载...".format(
                                book_id, len(new_chapters)))
                            try:
                                with open(fpath, "a", encoding="utf-8") as f:
                                    f.write("\n\n")
                                    f.write("=" * 50 + "\n")
                                    f.write("--- 增量更新: 新增 {} 章 (第{}~{}章) ---\n".format(
                                        len(new_chapters),
                                        new_chapters[0][0] if new_chapters[0][0] > 0 else "?",
                                        new_chapters[-1][0] if new_chapters[-1][0] > 0 else "?"))
                                    f.write("更新时间: {}\n".format(
                                        time.strftime("%Y-%m-%d %H:%M:%S")))
                                    f.write("=" * 50 + "\n\n")

                                    for ch_idx, (ch_num, ch_title, ch_url) in enumerate(new_chapters, 1):
                                        if not self.book_running:
                                            break
                                        label = "第{}章 {}".format(
                                            ch_num, ch_title) if ch_num > 0 else ch_title
                                        self._log("   [id={}/新章{}/{}] {}".format(
                                            book_id, ch_idx, len(new_chapters), label))
                                        ch_text = self._download_single_chapter(
                                            ch_url, book_id, label)
                                        if ch_text:
                                            f.write("\n## {}\n\n{}\n\n".format(
                                                label, ch_text))
                                            total_bytes += len(ch_text.encode('utf-8'))
                                            chap_append_count += 1
                                        else:
                                            self._log("   [id={}/新章{}/{}] 失败，跳过".format(
                                                book_id, ch_idx, len(new_chapters)))

                                        # 章节间延迟，避免连续请求触发反爬
                                        if ch_idx < len(new_chapters):
                                            time.sleep(random.uniform(1.5, 3.0))

                                max_new_ch = max(
                                    [c[0] for c in new_chapters if c[0] > 0],
                                    default=0)
                                final_chapter = max(final_chapter, max_new_ch)
                                self._update_book_entry(
                                    book_id, book_name, author, total_parts,
                                    all_downloaded, fpath, detail_url,
                                    final_chapter, is_completed)
                                self._log("   [id={}] 章节追加完毕: {}/{}章成功".format(
                                    book_id, chap_append_count, len(new_chapters)))

                            except Exception as e:
                                self._log("   [id={}] 章节追加失败: {}".format(
                                    book_id, e))
                        else:
                            self._log("   [id={}] 目录页未找到新章节".format(book_id))

                    elif need_chapter_update and not downloaded_parts:
                        # 无新卷但需章节更新（全部卷已有）
                        self._log("   [id={}] 仅章节增量 (第{}→{}章)...".format(
                            book_id, stored_latest_chapter, latest_chapter))
                        root_match = re.match(r'(https?://[^/]+)', root_url)
                        base_root = root_match.group(1) if root_match else root_url
                        use_fpath = existing_fpath or fpath

                        new_chapters = self._fetch_directory_chapters(
                            base_root, book_id, known_max=stored_latest_chapter)

                        if new_chapters and os.path.exists(use_fpath):
                            try:
                                with open(use_fpath, "a", encoding="utf-8") as f:
                                    f.write("\n\n")
                                    f.write("=" * 50 + "\n")
                                    f.write("--- 增量更新: 新增 {} 章 ---\n".format(
                                        len(new_chapters)))
                                    f.write("更新时间: {}\n".format(
                                        time.strftime("%Y-%m-%d %H:%M:%S")))
                                    f.write("=" * 50 + "\n\n")

                                    for ch_idx, (ch_num, ch_title, ch_url) in enumerate(new_chapters, 1):
                                        if not self.book_running:
                                            break
                                        label = "第{}章 {}".format(
                                            ch_num, ch_title) if ch_num > 0 else ch_title
                                        self._log("   [id={}/新章{}/{}] {}".format(
                                            book_id, ch_idx, len(new_chapters), label))
                                        ch_text = self._download_single_chapter(
                                            ch_url, book_id, label)
                                        if ch_text:
                                            f.write("\n## {}\n\n{}\n\n".format(
                                                label, ch_text))
                                            total_bytes += len(ch_text.encode('utf-8'))
                                            chap_append_count += 1

                                        # 章节间延迟
                                        if ch_idx < len(new_chapters):
                                            time.sleep(random.uniform(1.5, 3.0))

                                max_new_ch = max(
                                    [c[0] for c in new_chapters if c[0] > 0],
                                    default=0)
                                self._update_book_entry(
                                    book_id, book_name, author, total_parts,
                                    list(already_parts), use_fpath,
                                    detail_url,
                                    max(stored_latest_chapter, max_new_ch),
                                    is_completed)
                            except Exception as e:
                                self._log("   [id={}] 章节追加失败: {}".format(
                                    book_id, e))

                    # 单本完成日志
                    cost_sec = round(time.time() - id_start_time, 1)
                    mode_tag = ""
                    if downloaded_parts:
                        mode_tag += "[+{}卷]".format(len(downloaded_parts))
                    if chap_append_count > 0:
                        mode_tag += "[+{}章]".format(chap_append_count)
                    self._log("<< [id={}] 完成{} | {} | {}/{}卷 | {}字节 | {}s".format(
                        book_id, mode_tag, book_name,
                        len(all_downloaded), total_parts,
                        total_bytes, cost_sec))
                    self.book_stats["success"] += 1

                except Exception as e:
                    self._log("   [id={}] 写入失败 | 错误:{}".format(book_id, e))
                    self.book_stats["fail"] += 1
            else:
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 所有操作均失败 | 耗时{}s".format(
                    book_id, cost_sec))
                self.book_stats["fail"] += 1

        # ===== 输出统计汇总 =====
        self._log("=" * 50)
        if not self.book_running:
            self._log("[用户中断] 小说更新被手动停止")
        else:
            self._log("小说更新完成！")
        skip_count = self.book_stats.get("skip", 0)
        stats_line = ("成功: {} | 无分卷: {} | 失败: {}"
                      .format(self.book_stats["success"],
                              self.book_stats["empty"],
                              self.book_stats["fail"]))
        if skip_count > 0:
            stats_line += " | 已是最新: {}".format(skip_count)
        stats_line += " | 处理总数: {}/{}".format(self._book_processed, total)
        self._log(stats_line)
        self._log("=" * 50)

        # 恢复UI状态
        self.root.after(0, lambda: [
            self.btn_book_start.config(state=tk.NORMAL),
            self.btn_book_update.config(state=tk.NORMAL),
            self.btn_book_stop.config(state=tk.DISABLED),
            self.book_status.set("就绪"),
        ])

    def _book_fullsite_worker(self, root_url, book_ids, book_index):
        """全站爬取第二阶段工作线程：逐本处理采集到的书籍ID列表。

        对每本书自动判断：
        - 新书（索引中无记录）→ 全量下载所有分卷
        - 已记录 + 连载中 → 增量更新（跳过已有卷 + 章节追加）
        - 已记录 + 已完结 → 跳过
        """
        total = len(book_ids)
        self._log("开始全站爬取第二阶段：共{}本书 | 策略: 新书全下 / 已知增量 / 完结跳过".format(total))

        for idx, book_id in enumerate(book_ids):
            if not self.book_running:
                self._log("[全站] 用户中断")
                break

            # 更新进度
            self._book_processed = idx + 1
            pct = self._book_processed * 100 // total if total > 0 else 0
            self.root.after(0, self._update_book_progress, pct,
                            self._book_processed, total)

            id_start_time = time.time()
            is_known = str(book_id) in book_index

            # 日志标签：已知/新书/完结
            if is_known:
                entry = book_index[str(book_id)]
                stored_name = entry.get("book_name", "未知")
                status = "✓完结" if entry.get("is_completed") else "连载"
                tag = "[已知/{}]".format(status)
            else:
                stored_name = "?"
                tag = "[NEW]"

            self._log(">> [id={}/第{}/{}] {} 开始 | {}".format(
                book_id, idx + 1, total, tag, stored_name))

            # ===== 第1步：访问详情页 =====
            detail_url = root_url.rstrip("/") + "/" + str(book_id) + "/txt.html"
            if is_known and book_index[str(book_id)].get("detail_url"):
                detail_url = book_index[str(book_id)]["detail_url"]

            book_name, author, parts_info, latest_chapter, is_completed = self._fetch_book_meta(
                detail_url, book_id)

            if book_name is None:
                self.book_stats["fail"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 失败 | 无法访问详情页 | 耗时{}s".format(
                    book_id, cost_sec))
                continue

            if not parts_info:
                self.book_stats["empty"] += 1
                self._log("   [id={}] 无分卷链接，跳过".format(book_id))
                continue

            total_parts = len(parts_info)

            # ===== 判断是否跳过（已完结）=====
            if is_completed or (is_known and book_index[str(book_id)].get("is_completed")):
                already_parts = set()
                existing_fpath = None
                if is_known:
                    e = book_index[str(book_id)]
                    already_parts = set(e.get("downloaded_parts", []))
                    existing_fpath = e.get("file_path")
                self._update_book_entry(
                    book_id, book_name, author, total_parts,
                    list(already_parts), existing_fpath, detail_url,
                    latest_chapter or 0, is_completed=True)
                self.book_stats["skip"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 已完结，跳过 | {} | {}s".format(
                    book_id, book_name, cost_sec))
                continue

            # ===== 准备已下载信息（已知书才有）=====
            already_parts = set()
            existing_fpath = None
            stored_latest_chapter = 0
            if is_known:
                entry = book_index[str(book_id)]
                already_parts = set(entry.get("downloaded_parts", []))
                existing_fpath = entry.get("file_path")
                stored_latest_chapter = entry.get("latest_chapter_num", 0) or 0

            new_part_count = total_parts - len(already_parts)
            need_chapter_update = False
            if latest_chapter and latest_chapter > stored_latest_chapter:
                need_chapter_update = True
                self._log("   [id={}] ⚠ 新章节! 第{}章 > 本地第{}章 (+{})".format(
                    book_id, latest_chapter, stored_latest_chapter,
                    latest_chapter - stored_latest_chapter))

            # 已知书 + 无新内容 → 秒跳
            should_skip = (is_known and new_part_count == 0
                           and not need_chapter_update)
            if should_skip:
                self._update_book_entry(
                    book_id, book_name, author, total_parts,
                    list(already_parts), existing_fpath, detail_url,
                    latest_chapter, is_completed)
                self.book_stats["skip"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 已是最新，跳过 | {}/{}卷 | {}s".format(
                    book_id, book_name, len(already_parts), total_parts, cost_sec))
                continue

            # ===== 第2步：下载分卷 =====
            dl_label = "全量" if not is_known else "增量(+{}卷)".format(new_part_count)
            self._log("   [id={}] {} | 共{}卷 需下{}卷...".format(
                book_id, dl_label, total_parts,
                new_part_count if is_known else total_parts))

            downloaded_parts = []
            newly_downloaded_nums = []
            for part_idx, (part_label, part_url) in enumerate(parts_info, 1):
                if not self.book_running:
                    break
                if part_idx in already_parts:
                    continue
                content = self._download_txt_with_retry(part_url, book_id, part_idx)
                if content is not None:
                    downloaded_parts.append((part_label, content))
                    newly_downloaded_nums.append(part_idx)

                # 分卷间延迟
                if part_idx < len(parts_info):
                    time.sleep(random.uniform(1.0, 2.0))

            if not self.book_running and not downloaded_parts:
                continue

            # ===== 第3步：写入文件 + 第4步：章节增量 =====
            all_downloaded = sorted(already_parts | set(newly_downloaded_nums))
            final_chapter = latest_chapter or stored_latest_chapter
            total_bytes = 0
            chap_append_count = 0

            if downloaded_parts or (need_chapter_update and existing_fpath):
                try:
                    day_name = time.strftime("%Y%m%d")
                    book_dir = os.path.join(".", "output", "book", day_name)
                    os.makedirs(book_dir, exist_ok=True)

                    if (existing_fpath and os.path.exists(existing_fpath)):
                        fpath = existing_fpath
                    else:
                        fname = "{}-{}-{}.txt".format(
                            book_id, book_name, author or "未知")
                        fname = re.sub(r'[\\/:*?"<>|]', '_', fname)
                        fpath = os.path.join(book_dir, fname)

                    write_mode = "a" if (
                        is_known and existing_fpath
                        and os.path.exists(existing_fpath)) else "w"

                    with open(fpath, write_mode, encoding="utf-8") as f:
                        if write_mode == "w":
                            f.write("=" * 50 + "\n")
                            f.write("书名: {}\n".format(book_name))
                            f.write("作者: {}\n".format(author or "未知"))
                            f.write("来源: {}\n".format(detail_url))
                            f.write("分卷数: {}/{}\n".format(
                                len(all_downloaded), total_parts))
                            f.write("爬取时间: {}\n".format(
                                time.strftime("%Y-%m-%d %H:%M:%S")))
                            if is_known and newly_downloaded_nums:
                                f.write("备注: 全站增量追加{}个新卷\n".format(
                                    len(downloaded_parts)))
                            f.write("=" * 50 + "\n\n")

                        for plabel, pcontent in downloaded_parts:
                            f.write("\n" + "=" * 50 + "\n")
                            f.write("--- 分卷: {} ---\n".format(plabel))
                            f.write("=" * 50 + "\n\n")
                            f.write(pcontent)
                            f.write("\n")
                            total_bytes += len(pcontent)

                    self._update_book_entry(
                        book_id, book_name, author, total_parts,
                        all_downloaded, fpath, detail_url,
                        final_chapter, is_completed)

                    # ===== 章节级增量 =====
                    if need_chapter_update and stored_latest_chapter > 0:
                        self._log("   [id={}] 章节增量 (第{}→{}章)...".format(
                            book_id, stored_latest_chapter, latest_chapter))
                        root_m = re.match(r'(https?://[^/]+)', root_url)
                        base_root = root_m.group(1) if root_m else root_url
                        new_chaps = self._fetch_directory_chapters(
                            base_root, book_id, known_max=stored_latest_chapter)
                        if new_chaps:
                            try:
                                with open(fpath, "a", encoding="utf-8") as f:
                                    f.write("\n\n")
                                    f.write("=" * 50 + "\n")
                                    f.write("--- 全站增量: 新增 {} 章 ---\n".format(
                                        len(new_chaps)))
                                    f.write("更新时间: {}\n".format(
                                        time.strftime("%Y-%m-%d %H:%M:%S")))
                                    f.write("=" * 50 + "\n\n")

                                    for ci, (cn, ct, cu) in enumerate(new_chaps, 1):
                                        if not self.book_running:
                                            break
                                        clabel = "第{}章 {}".format(
                                            cn, ct) if cn > 0 else ct
                                        ch_text = self._download_single_chapter(
                                            cu, book_id, clabel)
                                        if ch_text:
                                            f.write("\n## {}\n\n{}\n\n".format(
                                                clabel, ch_text))
                                            total_bytes += len(ch_text.encode('utf-8'))
                                            chap_append_count += 1

                                        # 章节间延迟
                                        if ci < len(new_chaps):
                                            time.sleep(random.uniform(1.5, 3.0))

                                mx = max([c[0] for c in new_chaps if c[0] > 0],
                                         default=0)
                                final_chapter = max(final_chapter, mx)
                                self._update_book_entry(
                                    book_id, book_name, author, total_parts,
                                    all_downloaded, fpath, detail_url,
                                    final_chapter, is_completed)
                            except Exception as e:
                                self._log("   [id={}] 章节追加失败: {}".format(
                                    book_id, e))

                    cost_sec = round(time.time() - id_start_time, 1)
                    mtag = ""
                    if not is_known:
                        mtag = "[NEW]"
                    elif downloaded_parts:
                        mtag = "[+{}卷]".format(len(downloaded_parts))
                    if chap_append_count > 0:
                        mtag += "[+{}章]".format(chap_append_count)
                    self._log("<< [id={}] 完成{} | {} | {}/{}卷 | {}字节 | {}s".format(
                        book_id, mtag, book_name, len(all_downloaded),
                        total_parts, total_bytes, cost_sec))
                    self.book_stats["success"] += 1

                except Exception as e:
                    self._log("   [id={}] 写入失败: {}".format(book_id, e))
                    self.book_stats["fail"] += 1
            else:
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 所有操作均失败 | {}s".format(book_id, cost_sec))
                self.book_stats["fail"] += 1

            # 书籍间延迟：避免连续请求触发反爬
            if idx + 1 < total and self.book_running:
                time.sleep(random.uniform(2.0, 4.0))

        # ===== 汇总统计 =====
        self._log("=" * 50)
        if not self.book_running:
            self._log("[用户中断] 全站爬取被停止")
        else:
            self._log("全站爬取完成！")
        sk = self.book_stats.get("skip", 0)
        sl = ("成功: {} | 无分卷: {} | 失败: {}"
              .format(self.book_stats["success"],
                      self.book_stats["empty"],
                      self.book_stats["fail"]))
        if sk > 0:
            sl += " | 跳过(含完结): {}".format(sk)
        sl += " | 总计: {}/{}".format(self._book_processed, total)
        self._log(sl)
        self._log("=" * 50)

        self.root.after(0, lambda: [
            self.btn_book_start.config(state=tk.NORMAL),
            self.btn_book_fullsite.config(state=tk.NORMAL),
            self.btn_book_update.config(state=tk.NORMAL),
            self.btn_book_stop.config(state=tk.DISABLED),
            self.book_status.set("就绪"),
        ])

    def _stop_book(self):
        self.book_running = False
        self.book_status.set("正在停止...")

    # --------------------------------------------------------
    #  小说索引管理（增量更新）
    # --------------------------------------------------------

    def _load_book_index(self):
        """加载 book_index.json，返回 dict 或空字典"""
        try:
            if os.path.exists(BOOK_INDEX_FILE):
                with open(BOOK_INDEX_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            self._log("[索引] 加载失败: {}".format(e))
        return {}

    def _save_book_index(self, index):
        """保存索引到文件"""
        try:
            os.makedirs(os.path.dirname(BOOK_INDEX_FILE), exist_ok=True)
            with open(BOOK_INDEX_FILE, "w", encoding="utf-8") as f:
                json.dump(index, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self._log("[索引] 保存失败: {}".format(e))

    def _update_book_entry(self, book_id, book_name, author, total_parts,
                           downloaded_part_nums, file_path, detail_url,
                           latest_chapter_num=None, is_completed=None,
                           downloaded_part_labels=None):
        """更新/新增一本书的索引条目"""
        index = self._load_book_index()
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")
        entry = {
            "id": book_id,
            "name": book_name,
            "author": author or "未知",
            "file_path": file_path,
            "total_parts": total_parts,
            "downloaded_parts": sorted(downloaded_part_nums),
            "last_update": now_str,
            "detail_url": detail_url,
        }
        if downloaded_part_labels is not None:
            entry["downloaded_labels"] = downloaded_part_labels
        if latest_chapter_num is not None:
            entry["latest_chapter_num"] = latest_chapter_num
        if is_completed is not None:
            entry["is_completed"] = is_completed
        # 保留旧值（如果新值为空则不覆盖）
        old_entry = index.get(str(book_id), {})
        for k, v in entry.items():
            if v is not None:
                old_entry[k] = v
        index[str(book_id)] = old_entry
        self._save_book_index(index)

    def _book_worker(self, root_url, start_page, page_num, update_mode=False,
                      skip_existing=True):
        """小说爬取工作线程

        参数:
            root_url: 网站根URL
            start_page: 起始ID
            page_num: 结束ID（不包含）
            update_mode: True=增量更新模式
            skip_existing: True=跳过已有卷号(默认), False=强制重新下载所有卷
                          仅在 update_mode=True 时生效
        """
        total = page_num - start_page
        mode_label = "【增量更新】" if update_mode else "【全量下载】"
        self._log("开始小说爬取：{} id={}-{}，共{}个 {}".format(root_url, start_page, page_num, total, mode_label))
        self._log("目标网站: {} | 起止ID: {}~{} | 总计: {}个ID".format(root_url, start_page, page_num - 1, total))
        if update_mode:
            self._log("策略: 检索本地索引 → 对比站上分卷 → 只下载缺失/新增卷 → 追加合并")
        else:
            self._log("策略: 遍历ID范围 | 本地已有记录的书自动走更新流程(跳过已下卷+章节增量) | 新书正常全量下载")

        # 始终加载本地索引（全量模式下用于检测"这本书是否已爬过"）
        book_index = self._load_book_index()

        i = start_page
        while i < page_num:
            if not self.book_running:
                self._log("[小说] 用户中断爬取")
                break

            # 更新进度（id粒度）
            self._book_processed += 1
            done = self._book_processed
            pct = done * 100 // total if total > 0 else 0
            self.root.after(0, self._update_book_progress, pct, done, total)

            id_start_time = time.time()
            self._log(">> [id={}] 开始处理".format(i))

            # ===== 第1步：访问详情页获取元数据 =====
            detail_url = root_url.rstrip("/") + "/" + str(i) + "/txt.html"
            self._log("   [id={}] 步骤1/3 获取详情页: {}".format(i, detail_url))

            book_name, author, parts_info, latest_chapter, is_completed = self._fetch_book_meta(detail_url, i)

            if book_name is None:
                # 详情页请求失败或页面无效
                self.book_stats["fail"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 失败 | 无法获取详情页 | 耗时{}秒".format(i, cost_sec))
                i += 1
                continue

            if not parts_info:
                self._log("   [id={}] 详情页无下载分卷链接，跳过此ID".format(i))
                self.book_stats["empty"] += 1
                i += 1
                continue

            total_parts = len(parts_info)
            self._log("   [id={}] 元数据获取成功 | 书名:{} | 作者:{} | 共{}个分卷".format(
                i, book_name, author or "未知", total_parts))

            # ===== 检查本地索引：这本书是否已爬取过？ =====
            already_parts = set()  # 已下载的卷号（需要跳过的）
            existing_fpath = None
            is_known_book = str(i) in book_index

            if is_known_book:
                entry = book_index[str(i)]
                # 全量模式下已有记录的书 → 自动走更新流程（等同 skip_existing=True）
                already_parts = set(entry.get("downloaded_parts", []))
                existing_fpath = entry.get("file_path")
                self._log("   [id={}] [本地已记录] {} | 已下{}/{}卷 | 第{}章 | {}".format(
                    i, book_name, len(already_parts), total_parts,
                    entry.get("latest_chapter_num", 0) or "?",
                    "✓完结" if entry.get("is_completed") else "连载"))

            # 已完结的直接跳过（全量/增量统一处理）
            if is_completed or (is_known_book and book_index[str(i)].get("is_completed")):
                self._update_book_entry(i, book_name, author, total_parts,
                                        list(already_parts), existing_fpath,
                                        detail_url, latest_chapter or 0, is_completed=True)
                self.book_stats["skip"] += 1
                cost_sec = round(time.time() - id_start_time, 1)
                mode_tag = "[全量]" if not update_mode else ""
                self._log("<< [id={}] {}已完结，跳过 | {} | 耗时{}s".format(
                    i, mode_tag, book_name, cost_sec))
                i += 1
                continue

            # ===== 第2步：逐卷下载TXT直链（跳过已下载的卷） =====
            new_part_count = total_parts - len(already_parts)

            # 检查章节级更新（即使分卷没变，章节可能变了）— 对所有已记录的书都生效
            need_chapter_update = False
            stored_latest_chapter = 0
            if is_known_book:
                stored_entry = book_index[str(i)]
                stored_latest_chapter = stored_entry.get("latest_chapter_num", 0) or 0
                if latest_chapter and latest_chapter > stored_latest_chapter:
                    need_chapter_update = True
                    self._log("   [id={}] [章节级] ⚠ 检测到新章节! 站上第{}章 > 本地第{}章 (+{}章)".format(
                        i, latest_chapter, stored_latest_chapter,
                        latest_chapter - stored_latest_chapter))

            # 已记录且无新分卷的书 → 不在此处跳过，交由后续章节增量步骤通过目录爬取做真实检测
            # 原因：详情页的 latest_chapter_num（正则取max第X章）未必准确反映TXT实际内容更新情况
            #       若此处跳过，章节增量代码永远不会执行，导致新内容漏下载
            if is_known_book and new_part_count == 0:
                # 无新分卷 → 跳过分卷下载循环（全部已下），直接进入章节增量检测
                self._log("   [id={}] [检测] 全{}卷已下载，跳过分卷下载，进入章节增量校验...".format(
                    i, total_parts))
                downloaded_parts = []
                newly_downloaded_nums = []

            _chapter_only_mode = (is_known_book and new_part_count == 0)

            if _chapter_only_mode:
                dl_label = "目录校验(无新卷)"
            else:
                dl_label = "增量({}新卷)".format(new_part_count) if is_known_book else ("增量下载({}新卷)".format(new_part_count) if update_mode else "全量下载")
            self._log("   [id={}] 步骤2/3 {} (共{}卷, 需下载{}卷)...".format(
                i, dl_label, total_parts, new_part_count if (is_known_book or update_mode) and not _chapter_only_mode else total_parts))

            downloaded_parts = []  # [(part_label, content), ...]
            newly_downloaded_nums = []  # 本次新下成功的卷号（用于更新索引）

            if not _chapter_only_mode:
                for part_idx, (part_label, part_url) in enumerate(parts_info, 1):
                    if not self.book_running:
                        self._log("   [id={}] 中断下载，已下载{}/{}卷".format(i, part_idx - 1, total_parts))
                        break

                    # 增量模式下跳过已下载的卷
                    if update_mode and part_idx in already_parts:
                        continue

                    self._log("   [id={}/卷{}/{}] 下载: {}".format(i, part_idx, total_parts, part_url))

                    content = self._download_txt_with_retry(part_url, i, part_idx)
                    if content is not None:
                        downloaded_parts.append((part_label, content))
                        newly_downloaded_nums.append(part_idx)
                        self._log("   [id={}/卷{}/{}] 下载成功 | 标签:{} | 大小:{}字节".format(
                            i, part_idx, total_parts, part_label, len(content)))
                    else:
                        self._log("   [id={}/卷{}/{}] 下载失败（已重试3次），跳过该卷".format(
                            i, part_idx, total_parts))

                    # 分卷间延迟（TXT直链也是连续请求）
                    if part_idx < len(parts_info):
                        time.sleep(random.uniform(1.0, 2.0))
            # end: if not _chapter_only_mode (跳过分卷下载循环)

            if not self.book_running and not downloaded_parts:
                # 已记录且无新分卷的书需要继续执行章节增量检测（不在此处短路）
                if not (is_known_book and new_part_count == 0):
                    i += 1
                    continue

            # ===== 第3步：合并为整本文件 =====
            if downloaded_parts:
                day_name = time.strftime("%Y%m%d")
                book_dir = os.path.join(".", "output", "book", day_name)
                os.makedirs(book_dir, exist_ok=True)

                fname = "{}-{}-{}.txt".format(i, book_name, author or "未知")
                fname = re.sub(r'[\\/:*?"<>|]', '_', fname)
                fpath = os.path.join(book_dir, fname)

                try:
                    total_bytes = 0
                    # 已记录的书(全量自动增量/增量模式) → 追加；全新书 → 覆盖写入
                    is_append = (is_known_book or update_mode) and existing_fpath and os.path.exists(existing_fpath)
                    write_mode = "a" if is_append else "w"

                    with open(fpath, write_mode, encoding="utf-8") as f:
                        if write_mode == "w":
                            # 全新模式：写入元信息头
                            f.write("=" * 50 + "\n")
                            f.write("书名: {}\n".format(book_name))
                            f.write("作者: {}\n".format(author or "未知"))
                            f.write("来源: {}\n".format(detail_url))
                            f.write("分卷数: {}/{}\n".format(
                                len(downloaded_parts) + len(already_parts), total_parts))
                            f.write("爬取时间: {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S")))
                            if (update_mode or is_known_book) and already_parts:
                                f.write("备注: 增量追加{}个新卷\n".format(len(downloaded_parts)))
                            f.write("=" * 50 + "\n\n")

                        for part_label, content in downloaded_parts:
                            f.write("\n" + "=" * 50 + "\n")
                            f.write("--- 分卷: {} ---\n".format(part_label))
                            f.write("=" * 50 + "\n\n")
                            f.write(content)
                            f.write("\n")
                            total_bytes += len(content)

                    # 更新索引：合并已有的 + 新下的卷号
                    all_downloaded = sorted(already_parts | set(newly_downloaded_nums))
                    final_chapter = latest_chapter or stored_latest_chapter
                    self._update_book_entry(i, book_name, author, total_parts,
                                            all_downloaded, fpath, detail_url,
                                            final_chapter, is_completed)

                    # ===== 第4步：章节级增量追加（如有新章节） =====
                    chap_append_count = 0
                    if need_chapter_update and stored_latest_chapter > 0:
                        self._log("   [id={}] 步骤4 章节级增量 (本地第{}章 → 最新第{}章)...".format(
                            i, stored_latest_chapter, latest_chapter))
                        root_match = re.match(r'(https?://[^/]+)', root_url)
                        base_root = root_match.group(1) if root_match else root_url
                        new_chapters = self._fetch_directory_chapters(
                            base_root, i, known_max=stored_latest_chapter)

                        if new_chapters:
                            self._log("   [id={}] [章节] 发现{}个新章，开始逐章下载...".format(
                                i, len(new_chapters)))
                            try:
                                with open(fpath, "a", encoding="utf-8") as f:
                                    f.write("\n\n")
                                    f.write("=" * 50 + "\n")
                                    f.write("--- 增量更新: 新增 {} 章 (第{}~{}章) ---\n".format(
                                        len(new_chapters),
                                        new_chapters[0][0] if new_chapters[0][0] > 0 else "?",
                                        new_chapters[-1][0] if new_chapters[-1][0] > 0 else "?"))
                                    f.write("更新时间: {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S")))
                                    f.write("=" * 50 + "\n\n")

                                    for ch_idx, (ch_num, ch_title, ch_url) in enumerate(new_chapters, 1):
                                        if not self.book_running:
                                            break
                                        label = "第{}章 {}".format(ch_num, ch_title) if ch_num > 0 else ch_title
                                        self._log("   [id={}/新章{}/{}] {}".format(
                                            i, ch_idx, len(new_chapters), label))
                                        ch_text = self._download_single_chapter(ch_url, i, label)
                                        if ch_text:
                                            f.write("\n## {}\n\n{}\n\n".format(label, ch_text))
                                            total_bytes += len(ch_text.encode('utf-8'))
                                            chap_append_count += 1
                                        else:
                                            self._log("   [id={}/新章{}/{}] 下载失败，跳过".format(
                                                i, ch_idx, len(new_chapters)))

                                        # 章节间延迟
                                        if ch_idx < len(new_chapters):
                                            time.sleep(random.uniform(1.5, 3.0))

                                # 更新最终章节号
                                max_new_ch = max([c[0] for c in new_chapters if c[0] > 0], default=0)
                                final_chapter = max(final_chapter, max_new_ch)
                                self._update_book_entry(i, book_name, author, total_parts,
                                                        all_downloaded, fpath, detail_url,
                                                        final_chapter, is_completed)
                                self._log("   [id={}] [章节] 追加完毕: {}/{}章成功".format(
                                    i, chap_append_count, len(new_chapters)))

                            except Exception as e:
                                self._log("   [id={}] [章节] 追加失败: {}".format(i, e))
                        else:
                            self._log("   [id={}] [章节] 目录页未找到新章节（可能目录页结构变化）".format(i))

                    cost_sec = round(time.time() - id_start_time, 1)
                    mode_tag = "[增量+{}卷]".format(len(downloaded_parts)) if (update_mode or is_known_book) else ""
                    if chap_append_count > 0:
                        mode_tag += "[+{}章]".format(chap_append_count)
                    self._log("<< [id={}] 完成{} | 书名:{} | 成功{}/{}卷 | 整本大小:{}字节 | 文件:{} | 耗时{}秒".format(
                        i, mode_tag, book_name, len(all_downloaded), total_parts,
                        total_bytes, fpath, cost_sec))
                    self.book_stats["success"] += 1

                except Exception as e:
                    self._log("   [id={}] 合并写入失败 | 路径:{} | 错误:{}".format(i, fpath, e))
                    self.book_stats["fail"] += 1
            elif need_chapter_update or (is_known_book and new_part_count == 0):
                # ===== 分卷全部已有，做章节级增量追加 =====
                # 触发条件：
                #   1) need_chapter_update=True：详情页章节数 > 本地记录（常规增量）
                #   2) 已记录书+无新分卷：详情页章节数可能不准（如同源正则），仍需通过目录爬取做真实检测
                chap_mode = "目录校验" if not need_chapter_update else "章节增量"
                self._log("   [id={}] 步骤4 [{}] (本地第{}章→站上第{}章)...".format(
                    i, chap_mode, stored_latest_chapter, latest_chapter or "?"))
                root_match = re.match(r'(https?://[^/]+)', root_url)
                base_root = root_match.group(1) if root_match else root_url
                use_fpath = existing_fpath or fpath  # 优先用已有文件路径

                new_chapters = self._fetch_directory_chapters(
                    base_root, i, known_max=stored_latest_chapter)
                chap_append_count = 0
                total_bytes = 0

                if new_chapters and os.path.exists(use_fpath):
                    try:
                        with open(use_fpath, "a", encoding="utf-8") as f:
                            f.write("\n\n")
                            f.write("=" * 50 + "\n")
                            f.write("--- 增量更新: 新增 {} 章 ---\n".format(len(new_chapters)))
                            f.write("更新时间: {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S")))
                            f.write("=" * 50 + "\n\n")

                            for ch_idx, (ch_num, ch_title, ch_url) in enumerate(new_chapters, 1):
                                if not self.book_running:
                                    break
                                label = "第{}章 {}".format(ch_num, ch_title) if ch_num > 0 else ch_title
                                self._log("   [id={}/新章{}/{}] {}".format(
                                    i, ch_idx, len(new_chapters), label))
                                ch_text = self._download_single_chapter(ch_url, i, label)
                                if ch_text:
                                    f.write("\n## {}\n\n{}\n\n".format(label, ch_text))
                                    total_bytes += len(ch_text.encode('utf-8'))
                                    chap_append_count += 1

                                # 章节间延迟
                                if ch_idx < len(new_chapters):
                                    time.sleep(random.uniform(1.5, 3.0))

                        max_new_ch = max([c[0] for c in new_chapters if c[0] > 0], default=0)
                        self._update_book_entry(i, book_name, author, total_parts,
                                                list(already_parts), use_fpath,
                                                detail_url, max(stored_latest_chapter, max_new_ch),
                                                is_completed)
                    except Exception as e:
                        self._log("   [id={}] [章节] 追加失败: {}".format(i, e))

                cost_sec = round(time.time() - id_start_time, 1)
                tag = "[+{}章]".format(chap_append_count) if chap_append_count > 0 else ""
                self._log("<< [id={}] 完成{} | 书名:{} | 新增{}章 | 文件:{} | 耗时{}秒".format(
                    i, tag, book_name, chap_append_count, use_fpath, cost_sec))
                if chap_append_count > 0:
                    self.book_stats["success"] += 1
                else:
                    self.book_stats["skip"] += 1
            else:
                cost_sec = round(time.time() - id_start_time, 1)
                self._log("<< [id={}] 所有分卷均下载失败 | 耗时{}秒".format(i, cost_sec))
                self.book_stats["fail"] += 1

            i += 1

            # ID间延迟：避免连续请求详情页触发反爬
            if i < page_num and self.book_running:
                time.sleep(random.uniform(2.0, 4.0))

        # 输出统计
        self._log("=" * 50)
        if not self.book_running:
            self._log("[用户中断] 小说爬取被手动停止")
        else:
            self._log("小说{}完成！".format("更新" if update_mode else "爬取"))
        skip_count = self.book_stats.get("skip", 0)
        stats_line = "成功: {} | 空内容(无分卷): {} | 请求失败: {}".format(
            self.book_stats["success"],
            self.book_stats["empty"],
            self.book_stats["fail"])
        if skip_count > 0:
            stats_line += " | 已是最新(跳过): {}".format(skip_count)
        stats_line += " | 处理总数: {}/{}".format(self._book_processed, total)
        self._log(stats_line)
        self._log("=" * 50)

    def _fetch_book_meta(self, detail_url, book_id):
        """
        访问详情页 /{id}/txt.html，提取：
        - 书名、作者
        - 所有 TXT 分卷的下载链接列表
        - 最新章节号（用于增量更新检测）
        - 是否已完结（True=完结 False=连载中 None=未知）
        返回: (book_name, author, [(part_label, download_url), ...], latest_chapter_num, is_completed)
               如果详情页不可用返回 (None, None, [], None, None)
        """
        html = ""
        for retry in range(3):
            try:
                html = get_url_txt_without_cookie(detail_url)
                break
            except AntiCaptchaRedirect as e:
                cooldown = min((retry + 1) * 20, 60)
                _cleanup_stale_connections()
                if retry < 2:
                    self._log("   [id={}] 详情页被反爬拦截(第{}/3次): [{}] | 冷却{}s...".format(
                        book_id, retry + 1, _classify_error(e)[0], cooldown))
                    time.sleep(cooldown)
                else:
                    self._log("   [id={}] 详情页被反爬拦截(3次): URL: {}".format(
                        book_id, detail_url))
                    return None, None, [], None, None
            except Exception as e:
                cat, is_conn = _classify_error(e)
                if is_conn:
                    _cleanup_stale_connections()
                wait = max(3, (_get_cooldown_seconds() if is_conn else 0) + 2)
                if retry < 2:
                    self._log("   [id={}] 详情页请求失败(第{}/3次): {} [{}] | {}s后重试...".format(
                        book_id, retry + 1, e, cat, wait))
                    time.sleep(wait)
                else:
                    self._log("   [id={}] 详情页请求彻底失败(3次重试用尽): [{}] | URL: {}".format(
                        book_id, cat, detail_url))
                    return None, None, [], None, None

        if not html or len(html) < 200:
            self._log("   [id={}] 详情页内容异常({}字节)，可能是无效ID或404".format(book_id, len(html) if html else 0))
            return None, None, [], None, None

        # 提取书名：从 <a href="#dir">书名</a> 或 <h1> 标签中提取
        book_name = ""
        name_match = re.search(r'href=["\']#dir["\'][^>]*>([^<]+)</a>', html)
        if name_match:
            book_name = name_match.group(1).strip()
        if not book_name:
            h1_match = re.search(r'<h1[^>]*>([^<]+)', html)
            if h1_match:
                book_name = h1_match.group(1).strip()

        # 提取作者
        author = ""
        # 模式: 作者：xxx 或 作者: xxx
        author_match = re.search(r'作者[：:]\s*<a[^>]*>([^<]+)</a>', html)
        if author_match:
            author = author_match.group(1).strip()
        if not author:
            author_match2 = re.search(r'作者[：:]\s*([^<\n]+)', html)
            if author_match2:
                author = author_match2.group(1).strip()

        # 提取所有 TXT 分卷下载链接
        # 模式: <a href="/txt/?id=X&p=Y">书名(章节范围).txt</a>
        parts_info = []
        txt_links = re.findall(r'<a\s+href=["\'](/txt/\?id=\d+&p=\d+)["\'][^>]*>([^<]+\.txt)</a>', html, re.I)

        # 从详情页提取根域名（用于拼接绝对路径）
        # 例如 https://www.sudugu.org/2/txt.html → https://www.sudugu.org
        root_match = re.match(r'(https?://[^/]+)', detail_url)
        base_root = root_match.group(1) if root_match else detail_url

        for link_href, link_text in txt_links:
            # 补全URL（相对路径转绝对路径）
            if link_href.startswith("/"):
                # /txt/?id=... 是站内绝对路径，拼上域名根即可
                full_url = base_root + link_href
            else:
                full_url = link_href
            # 清理标签中的HTML实体
            label = re.sub(r'<[^>]+>', '', link_text).strip()
            parts_info.append((label, full_url))

        # 提取当前最新章节号（用于增量更新检测）
        latest_chapter = self._extract_latest_chapter_num(html, book_id)

        # 检测是否完结：精确匹配 <title> 标签和书名区域，避免页面其他位置（推荐/广告/侧栏）的"完结"干扰
        title_match = re.search(r'<title>([^<]+)</title>', html, re.I)
        page_title = title_match.group(1) if title_match else ""
        # 完结小说标题特征："全集已完结"、"已完结xxx"
        is_completed = bool(re.search(r'完结', page_title))
        if is_completed:
            self._log("   [id={}] [状态] 已完结 ✓ | 标题:{}".format(
                book_id, page_title[:60]))
        else:
            self._log("   [id={}] [状态] 连载中 | 标题:{}".format(
                book_id, page_title[:60]))

        return book_name or "未知书名", author, parts_info, latest_chapter, is_completed

    # --------------------------------------------------------
    #  章节级操作（用于增量更新的细粒度控制）
    # --------------------------------------------------------

    def _extract_latest_chapter_num(self, html, book_id):
        """从详情页HTML中提取最新章节号。
        模式匹配: '第XXXX章 ...' 或 '最新章节'区域中的最大章节号
        返回: int（章节号）或 None
        """
        # 方案1: 从"最新更新"区域提取第一个章节号
        # 页面结构中通常有: 第1449章 xxx → 链接
        matches = re.findall(r'第(\d+)章', html)
        if matches:
            # 取最大的那个（排除公告等非正文章节的干扰）
            nums = [int(m) for m in matches if int(m) > 0]
            if nums:
                latest = max(nums)
                self._log("   [id={}] [章节检测] 详情页解析到{}个章节标记，最新: 第{}章".format(
                    book_id, len(matches), latest))
                return latest
        return None

    def _fetch_directory_chapters(self, base_url, book_id, known_max=0):
        """爬取目录页，获取全部或新增的章节信息。

        参数:
            base_url: 域名根 (如 https://www.sudugu.org)
            book_id: 书籍ID
            known_max: 已知最大章节号，只返回 > 此值的章节（用于增量）

        返回:
            [(chapter_num, chapter_title, full_url), ...]
            chapter_num 可能为0（非正文章节如公告）
        """
        dir_url = base_url.rstrip("/") + "/" + str(book_id) + "/"
        root_match = re.match(r'(https?://[^/]+)', base_url)
        base_root = root_match.group(1) if root_match else base_url

        all_chapters = []
        page_idx = 1
        max_pages = 50  # 安全上限（大长篇可能有很多页目录）

        while page_idx <= max_pages:
            if not self.book_running:
                break
            # 目录页进度日志（每5页或第1页汇报一次，大长篇可能要翻很多页）
            if page_idx == 1 or page_idx % 5 == 0:
                mode_tag = "增量(>{0}章)".format(known_max) if known_max > 0 else "全量"
                self._log("   [id={}] 目录页 {}/{} [{}]...".format(
                    book_id, page_idx, max_pages, mode_tag))
            if page_idx == 1:
                page_url = dir_url.rstrip("/") + "/"
            else:
                page_url = dir_url.rstrip("/") + "/p-{}.html".format(page_idx)

            try:
                page_html = get_url_txt_without_cookie(page_url)
            except AntiCaptchaRedirect as e:
                self._log("   [id={}] 目录页第{}页被反爬拦截: [{}] | 冷却30s...".format(
                    book_id, page_idx, _classify_error(e)[0]))
                _cleanup_stale_connections()
                time.sleep(30)
                continue  # 不 break，冷却后重试当前页
            except Exception as e:
                cat, is_conn = _classify_error(e)
                if is_conn:
                    _cleanup_stale_connections()
                self._log("   [id={}] 目录页第{}页获取失败: [{}] | {}".format(
                    book_id, page_idx, cat, e))
                break

            if not page_html or len(page_html) < 100:
                break

            # 提取章节链接: <a href="/2/3114270.html">第1449章 标题</a>
            # 注意：URL中的数字是文章ID，不是章节号
            chap_links = re.findall(
                r'<a\s+href=["\'](/\d+/(\d+)\.html)["\'][^>]*>([^<]*(?:第(\d+)章)[^<]*)</a>',
                page_html, re.I,
            )

            if not chap_links:
                # 尝试更宽泛的模式（不含"第X章"约束）
                chap_links2 = re.findall(
                    r'<a\s+href=["\'](/\d+/(\d+)\.html)["\'][^>]*>(第(\d+)章[^<]*)</a>',
                    page_html, re.I,
                )
                if not chap_links2:
                    break  # 没有更多章节了
                chap_links = chap_links2

            page_found_any = False
            for href, article_id, raw_title, ch_num in chap_links:
                ch_num_int = int(ch_num) if ch_num and ch_num.isdigit() else 0
                title = re.sub(r'<[^>]+>', '', raw_title).strip()

                # 增量模式：跳过已知章节
                if known_max > 0 and 0 < ch_num_int <= known_max:
                    continue

                full_url = base_root + href if href.startswith("/") else href
                all_chapters.append((ch_num_int, title, full_url))
                page_found_any = True

            if not page_found_any and page_idx > 1:
                break  # 这一页没有新章节了，停止翻页

            # 检查是否有下一页
            if not re.search(r'p-{}\.html'.format(page_idx + 1), page_html) and \
               not re.search(r'下一[页页]', page_html) and page_idx >= 2:
                break

            page_idx += 1

            # 目录翻页间延迟（目录页也是连续请求）
            time.sleep(random.uniform(1.0, 2.0))

        # 按章节号排序（确保顺序正确）
        all_chapters.sort(key=lambda x: x[0] if x[0] > 0 else 999999)

        return all_chapters

    def _download_single_chapter(self, chap_url, book_id, chap_label):
        """下载单章内容并提取纯文本正文。

        参数:
            chap_url: 单章页面URL
            book_id: 书籍ID（用于日志）
            chap_label: 章节标签（用于日志显示）

        返回: str（纯文本）或 None
        """
        for retry in range(3):
            try:
                html = get_url_txt_without_cookie(chap_url)
                # 提取正文内容 — 通常在一个特定class/div中
                # 常见模式：<div id="content"> 或 <div class="content">
                text = ""
                # 尝试多种常见正文容器模式
                content_patterns = [
                    r'<div[^>]*id=["\']content["\'][^>]*>(.*?)</div>',
                    r'<div[^>]*class=["\'][^"\']*content[^"\']*["\'][^>]*>(.*?)</div>',
                    r'<div[^>]*class=["\'][^"\']*chapter-content[^"\']*["\'][^>]*>(.*?)</div>',
                    r'<div[^>]*class=["\'][^"\']*read-content[^"\']*["\'][^>]*>(.*?)</div>',
                ]
                for pat in content_patterns:
                    m = re.search(pat, html, re.DOTALL | re.I)
                    if m:
                        text = m.group(1)
                        break

                if not text:
                    # 兜底：取 <body> 内主要内容区（去掉导航、推荐等）
                    body_match = re.search(r'<body[^>]*>(.*?)</body>', html, re.DOTALL | re.I)
                    if body_match:
                        raw = body_match.group(1)
                        # 去掉 script/style/nav/header/footer
                        raw = re.sub(r'<script[^>]*>.*?</script>', '', raw, flags=re.DOTALL | re.I)
                        raw = re.sub(r'<style[^>]*>.*?</style>', '', raw, flags=re.DOTALL | re.I)
                        raw = re.sub(r'<nav[^>]*>.*?</nav>', '', raw, flags=re.DOTALL | re.I)
                        raw = re.sub(r'<header[^>]*>.*?</header>', '', raw, flags=re.DOTALL | re.I)
                        raw = re.sub(r'<footer[^>]*>.*?</footer>', '', raw, flags=re.DOTALL | re.I)
                        text = raw

                # 清理HTML标签
                text = re.sub(r'<br\s*/?\s*>', '\n', text)
                text = re.sub(r'</p>', '\n', text)
                text = re.sub(r'<[^>]+>', '', text)
                # 清理多余空白
                lines = [l.strip() for l in text.split('\n') if l.strip()]
                text = '\n'.join(lines)

                if len(text) < 50:
                    if retry < 2:
                        time.sleep(1)
                        continue
                    return None

                return text

            except AntiCaptchaRedirect as e:
                # 反爬重定向 → 长冷却 + 不频繁重试（重试也没用）
                cooldown = min((retry + 1) * 20, 60)  # 第1次20s, 第2次40s, 上限60s
                _cleanup_stale_connections()
                if retry < 2:
                    self._log("   [id={}/{}] 单章被反爬拦截(第{}/3次): [{}] | 冷却{}s...".format(
                        book_id, chap_label, retry + 1,
                        _classify_error(e)[0], cooldown))
                    time.sleep(cooldown)
                else:
                    self._log("   [id={}/{}] 单章被反爬拦截(3次): URL: {}".format(
                        book_id, chap_label, chap_url))
                return None  # 反爬不继续重试浪费资源

            except Exception as e:
                cat, is_conn = _classify_error(e)
                if is_conn:
                    _cleanup_stale_connections()
                # 连接级错误用较长冷却，普通错误用短冷却
                wait = max(3, (_get_cooldown_seconds() if is_conn else 0) + 2)
                if retry < 2:
                    tag = " | [SSL风暴+{}s]".format(_get_cooldown_seconds()) if is_conn and _ssl_error_streak > 2 else ""
                    self._log("   [id={}/{}] 单章下载失败(第{}/3次): [{}] | {}{} | {}s后重试...".format(
                        book_id, chap_label, retry + 1, cat, e, tag, wait))
                    time.sleep(wait)
                else:
                    self._log("   [id={}/{}] 单章下载失败: [{}] | URL: {}".format(
                        book_id, chap_label, cat, chap_url))
                    return None
        return None

    def _download_txt_with_retry(self, url, book_id, part_idx):
        """
        下载单个TXT分卷，带3次重试机制。
        使用流式下载(stream=True)避免大文件IncompleteRead。
        返回: 文本内容(str) 或 None(全部失败)
        """
        content = None
        req_start = time.time()
        # 进度汇报状态（用list以便在嵌套函数中修改）
        last_progress_report = [req_start]

        def _on_progress(downloaded_bytes, elapsed_sec):
            """流式下载进度回调，每约10秒打印一次"""
            now = time.time()
            if now - last_progress_report[0] >= 10:
                speed = downloaded_bytes / elapsed_sec / 1024 if elapsed_sec > 0 else 0
                self._log("   [id={}/卷{}] 下载中... {}KB | {}KB/s | 已耗时{}s".format(
                    book_id, part_idx,
                    round(downloaded_bytes / 1024),
                    round(speed, 1),
                    round(elapsed_sec)))
                last_progress_report[0] = now

        for retry in range(3):
            try:
                content = get_url_txt_streaming(url, progress_callback=_on_progress)
                req_cost = round((time.time() - req_start) * 1000)
                text_len = len(content) if content else 0
                # 最终完成汇总（含速度）
                speed = text_len / (req_cost / 1000) / 1024 if req_cost > 0 else 0
                self._log("   [id={}/卷{}] 下载{} | {}KB | {}KB/s | 总耗时{}ms".format(
                    book_id, part_idx,
                    "成功" if retry == 0 else "重试{}成功".format(retry + 1),
                    round(text_len / 1024),
                    round(speed, 1),
                    req_cost))
                # 0字节视为无效响应，当失败处理（可能URL错误或被拦截）
                if text_len == 0:
                    self._log("   [id={}/卷{}] 响应为空(0字节)，视为失败 | URL: {}".format(
                        book_id, part_idx, url))
                    content = None
                    if retry < 2:
                        time.sleep(2)
                        req_start = time.time()
                        continue
                return content
            except AntiCaptchaRedirect as e:
                # 反爬重定向 → 长冷却（流式下载被拦截说明问题严重）
                req_cost = round((time.time() - req_start) * 1000)
                cooldown = min((retry + 1) * 25, 60)  # 第1次25s, 第2次50s, 上限60s
                _cleanup_stale_connections()
                if retry < 2:
                    self._log("   [id={}/卷{}] 被反爬拦截(第{}/3次): [{}] | 冷却{}s...".format(
                        book_id, part_idx, retry + 1,
                        _classify_error(e)[0], cooldown))
                    time.sleep(cooldown)
                    req_start = time.time()
                else:
                    self._log("   [id={}/卷{}] 被反爬拦截(3次): URL: {} | [{}]".format(
                        book_id, part_idx, url, _classify_error(e)[0]))
            except Exception as e:
                req_cost = round((time.time() - req_start) * 1000)
                cat, is_conn = _classify_error(e)

                if is_conn:
                    _cleanup_stale_connections()

                cooldown = _get_cooldown_seconds() if is_conn else 0
                wait = max(2, cooldown)

                if retry < 2:
                    tag = ""
                    if cooldown > 0:
                        tag = " | [SSL风暴#{} +{}s冷却]".format(
                            _ssl_error_streak, cooldown)
                    self._log("   [id={}/卷{}] 下载失败(第{}/3次) | 耗时{}ms | {} | {}{} | {}s后重试...".format(
                        book_id, part_idx, retry + 1, req_cost,
                        cat, e, tag, wait))
                    time.sleep(wait)
                    req_start = time.time()  # 重置计时
                else:
                    tag = " | [SSL风暴#{}]".format(_ssl_error_streak) if _ssl_error_streak > 2 else ""
                    self._log("   [id={}/卷{}] 下载彻底失败(3次重试用尽) | 耗时{}ms | URL: {} | {} | {}{}".format(
                        book_id, part_idx, req_cost, url, cat, e, tag))
        return None

        self.root.after(0, self._book_done)

    def _update_book_progress(self, pct, done, total):
        """在主线程更新小说爬取进度条"""
        self.book_progress["value"] = pct
        self.book_progress_label.set("{}/{} ({}%)".format(done, total, pct))

    def _book_done(self):
        self.btn_book_start.config(state=tk.NORMAL)
        self.btn_book_update.config(state=tk.NORMAL)
        self.btn_book_stop.config(state=tk.DISABLED)
        self.book_status.set("就绪")
        self.book_progress["value"] = 100

    # --------------------------------------------------------
    #  配置自动保存（失焦 / 关键动作 / 定时兜底 / 关窗）
    # --------------------------------------------------------
    _CONFIG_FIELDS = (
        "base_url", "crawl_begin", "crawl_end", "crawl_threads", "cookie_path",
        "offline_concurrent", "offline_crawl_begin", "offline_crawl_end",
        "db_115_path", "file_path", "small_file_mb", "file_dst_path",
        "low_grade_val", "keyword_val", "collect_grade", "collect_dst_path",
        "book_root", "book_start", "book_end",
    )

    def _collect_ui_config(self):
        """把当前所有输入框的值收进 self.config。逐字段容错：
        单个控件缺失/异常不会导致整批配置不保存。[FIX 2026-12-04]"""
        for key in self._CONFIG_FIELDS:
            try:
                w = getattr(self, key, None)
                if w is not None:
                    self.config[key] = w.get()
            except Exception:
                pass
        try:
            self.config["crawl_allow_uc"] = str(int(bool(self.crawl_allow_uc.get())))
        except Exception:
            pass
        try:
            self.config["theme"] = self.current_theme
        except Exception:
            pass
        try:
            # 存回配置的是 96DPI 逻辑像素（与历史配置格式一致，换屏不会跑偏）
            self.config["window_geometry"] = _geom_scale(
                self.root.geometry(), 1.0 / UI_SCALE)
        except Exception:
            pass
        return self.config

    def _save_config_now(self, reason=""):
        """立即落盘。自动保存 / 关键动作 / 关窗统一走这里。"""
        try:
            self._collect_ui_config()
            return save_config(self.config)
        except Exception as e:
            print("[配置保存失败] {}: {}".format(reason, e), file=sys.stderr)
            return False

    def _bind_autosave(self):
        """给所有输入框绑定失焦自动保存，并启动 60s 定时兜底。
        改完结束帖号切走焦点即落盘，不再依赖正常关窗。[FIX 2026-12-04]"""
        count = [0]

        def on_focusout(_e):
            self._save_config_now("失焦")

        def walk(w):
            try:
                children = w.winfo_children()
            except Exception:
                return
            for ch in children:
                try:
                    if isinstance(ch, (ttk.Entry, ttk.Combobox, tk.Entry)):
                        ch.bind("<FocusOut>", on_focusout, add="+")
                        count[0] += 1
                except Exception:
                    pass
                walk(ch)

        try:
            walk(self.root)
        except Exception:
            pass
        self._autosave_tick()
        return count[0]

    def _autosave_tick(self):
        """每 60 秒兜底保存一次，防止崩溃 / 强杀 / 断电丢失配置。"""
        try:
            if self.root.winfo_exists():
                self._save_config_now("定时")
                self.root.after(60000, self._autosave_tick)
        except Exception:
            pass

    def _on_close(self):
        """窗口关闭时保存所有输入框的值到配置文件"""
        self._save_config_now("关窗")
        self.root.destroy()

    # --------------------------------------------------------
    #  日志系统
    # --------------------------------------------------------

    def _log(self, msg):
        """线程安全的日志写入（文件写盘攒批，避免每条都 open/write 拖慢 worker）"""
        timestamp = time.strftime("%H:%M:%S")
        self.log_queue.put("[{}] {}".format(timestamp, msg))
        line = "[{}] {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S"), msg)
        with self._logfile_lock:
            self._logfile_buf.append(line)
            need_flush = (len(self._logfile_buf) >= 30
                          or time.time() - self._logfile_last >= 2)
        if need_flush:
            self._log_flush()

    def _poll_log(self):
        """主线程定时从队列取日志刷新到 Text"""
        batch = []
        while True:
            try:
                batch.append(self.log_queue.get_nowait())
            except queue.Empty:
                break
        if batch:
            lines = "\n".join(batch) + "\n"
            self.log_text.config(state=tk.NORMAL)
            self.log_text.insert(tk.END, lines)
            self.log_text.see(tk.END)
            self.log_text.config(state=tk.DISABLED)
            # 爬取期间同步镜像到统计卡：用户盯着统计区也能看到逐帖实时日志，
            # 不必切到底部运行日志区。只保留最近若干行，避免长爬取撑爆内存。
            if self._crawl_live:
                try:
                    cr = self.crawl_result
                    cr.config(state=tk.NORMAL)
                    cr.insert(tk.END, lines)
                    cr.see(tk.END)
                    # 超过 400 行时裁掉前半部分
                    if int(cr.index("end-1c").split(".")[0]) > 400:
                        cr.delete("1.0", "200.0")
                    cr.config(state=tk.DISABLED)
                except Exception:
                    pass
        # 顺便把缓冲的日志落盘（最多积压 2 秒）
        with self._logfile_lock:
            pending = bool(self._logfile_buf) and (time.time() - self._logfile_last >= 2)
        if pending:
            self._log_flush()
        self.root.after(150, self._poll_log)

    def _clear_log(self):
        self.log_text.config(state=tk.NORMAL)
        self.log_text.delete(1.0, tk.END)
        self.log_text.config(state=tk.DISABLED)

    # --------------------------------------------------------
    #  启动
    # --------------------------------------------------------
    def run(self):
        self.root.mainloop()


# ============================================================
#  入口
# ============================================================
if __name__ == "__main__":
    app = SyaApp()
    app.run()
