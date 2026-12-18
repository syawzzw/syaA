"""
syaA GUI 统一界面
基于 getUrl.py 所有功能重写的 Tkinter GUI 应用
所有耗时操作均在子线程中运行，不会阻塞 UI
"""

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
import math
import io
from urllib.parse import urljoin, urlunparse

# ============================================================
#  业务逻辑层（已从本文件拆出到 src/core/，这里只保留界面与薄转发）
#    core/db.py              数据库：连接 / 查询 / 批量维护 / 番号识别
#    core/crawler/http.py    HTTP：Session / Cookie / SSL 恢复
#    core/crawler/parse.py   论坛页面解析（纯函数）
#    core/crawler/forum.py   论坛爬取
#    core/crawler/offline_site.py  离线镜像索引
#    core/crawler/book.py    小说爬取
#  下方具名导入：原本定义在本文件模块级、现已迁走的名字。保留它们是为了让外部脚本
#  既有的 from gui_app import xxx 继续可用；本文件自身不再直接调用爬虫与 HTTP 函数。
# ============================================================
_CORE_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
if _CORE_ROOT not in sys.path:
    sys.path.insert(0, _CORE_ROOT)
from src.core import db as core_db
from src.core.crawler import (book as crawler_book, forum as crawler_forum,
                            offline_site as crawler_offline_site)
from src.core.db import (_append_auto_fields, _build_norm_fanhao_index, _clean_performer,
                         _fanhao_subject_keys, _init_db, _normalize_fanhao, ActionHistory, AV_COLUMNS,
                         DB_PATH, IDX_CREATED_AT, IDX_DESIGNATION, IDX_EXIST_IN_115, IDX_FILM_NAME,
                         IDX_GRADE, IDX_HOT_NUM, IDX_LAST_ACTION, IDX_LOCAL_PATH, IDX_MAGNET,
                         IDX_MOSAIC, IDX_NAME, IDX_NUMBERS_NAME, IDX_PERFORMER, IDX_REPLY, IDX_SIZE,
                         IDX_UPDATED_AT, IDX_VIEW, IDX_ZZZ, WHITE_LIST, db_conn,
                         extract_fanhao_candidates, get_db_conn, is_western_designation,
                         judge_current_film_is_exist, judge_performer, judge_performer_is_good,
                         link_db_cmd)  # noqa: F401
from src.core.crawler.http import (_classify_error, _cleanup_stale_connections, _get_cooldown_seconds,
                                   _http_session, _is_safe_page_html, AntiCaptchaRedirect, HEADERS,
                                   get_url_txt, get_url_txt_streaming, get_url_txt_without_cookie,
                                   parse_cookie_file, txt_to_table)  # noqa: F401
from src.core.crawler.parse import (KNOWN_FIELDS, PAGE_DELETED, PAGE_LOGIN_REQUIRED, PAGE_NORMAL,
                                    PAGE_SAFE_BLOCK, PAGE_UNKNOWN_SHORT, classify_page_type,
                                    clean_performer_overflow, extract_field, extract_post_meta,
                                    extract_title, extract_title_summary, is_login_page, is_safe_page,
                                    sanitize_dirname)  # noqa: F401
from src.core.textutil import clean_html_value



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
#  主 GUI 类
# ============================================================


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
        """→ crawler.forum.crawl_worker（已拆分到独立模块）"""
        return crawler_forum.crawl_worker(self, begin, end, thread_num)


    @staticmethod
    def _clean_html_value(val):
        """→ core.textutil.clean_html_value（已拆分到独立模块）"""
        return clean_html_value(val)

    @staticmethod
    def _clean_performer_overflow(performer: str) -> str:
        """→ crawler.parse.clean_performer_overflow（已拆分到独立模块）"""
        return clean_performer_overflow(performer)

    @staticmethod
    def _extract_field(html, field_name, default="unknown"):
        """→ crawler.parse.extract_field（已拆分到独立模块）"""
        return extract_field(html, field_name, default)

    def _crawl_range(self, begin, end, cookie, crawled=None):
        """→ crawler.forum.crawl_range（已拆分到独立模块）"""
        return crawler_forum.crawl_range(self, begin, end, cookie, crawled)

    def _classify_page_type(self, html):
        """→ crawler.parse.classify_page_type（已拆分到独立模块）"""
        return classify_page_type(html)

    def _extract_title(self, html):
        """→ crawler.parse.extract_title（已拆分到独立模块）"""
        return extract_title(html)

    def _is_login_page(self, html):
        """→ crawler.parse.is_login_page（已拆分到独立模块）"""
        return is_login_page(html)

    @staticmethod
    def _is_safe_page(html):
        """→ crawler.parse.is_safe_page（已拆分到独立模块）"""
        return is_safe_page(html)

    def _report_cookie_invalid(self, thread_id, next_url, reason="login_page"):
        """→ crawler.forum.report_cookie_invalid（已拆分到独立模块）"""
        return crawler_forum.report_cookie_invalid(self, thread_id, next_url, reason)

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
    def _load_crawled_json(self):
        """→ crawler.forum.load_crawled_json（已拆分到独立模块）"""
        return crawler_forum.load_crawled_json(self, )

    def _save_crawled_json(self, crawled_data):
        """→ crawler.forum.save_crawled_json（已拆分到独立模块）"""
        return crawler_forum.save_crawled_json(self, crawled_data)

    @staticmethod
    def _sanitize_dirname(name):
        """→ crawler.parse.sanitize_dirname（已拆分到独立模块）"""
        return sanitize_dirname(name)

    @staticmethod
    def _extract_title_summary(title, max_len=30):
        """→ crawler.parse.extract_title_summary（已拆分到独立模块）"""
        return extract_title_summary(title, max_len)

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
        """→ crawler.forum.offline_crawl_worker（已拆分到独立模块）"""
        return crawler_forum.offline_crawl_worker(self, begin, end, concurrent_pages)

    def _offline_process_post(self, post_id, base, cookie, downloaded):
        """→ crawler.forum.offline_process_post（已拆分到独立模块）"""
        return crawler_forum.offline_process_post(self, post_id, base, cookie, downloaded)

    def _offline_crawl_insert(self, html, page_name, post_id, url):
        """→ crawler.forum.offline_crawl_insert（已拆分到独立模块）"""
        return crawler_forum.offline_crawl_insert(self, html, page_name, post_id, url)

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
        """→ crawler.parse.extract_post_meta（已拆分到独立模块）"""
        return extract_post_meta(index_html_path)

    def _collect_offline_posts(self):
        """→ crawler.forum.collect_offline_posts（已拆分到独立模块）"""
        return crawler_forum.collect_offline_posts(self, )

    def _update_offline_index(self, section_name, pub_date, page_name, post_dir, post_id):
        """→ crawler.offline_site.update_offline_index（已拆分到独立模块）"""
        return crawler_offline_site.update_offline_index(section_name, pub_date, page_name, post_dir, post_id)

    def _generate_section_page(self, section_dir, section_name):
        """→ crawler.offline_site.generate_section_page（已拆分到独立模块）"""
        return crawler_offline_site.generate_section_page(section_dir, section_name)

    def _generate_offline_homepage(self):
        """→ crawler.offline_site.generate_offline_homepage（已拆分到独立模块）"""
        return crawler_offline_site.generate_offline_homepage()

    def _generate_offline_index(self):
        """→ crawler.offline_site.generate_offline_index（已拆分到独立模块）"""
        return crawler_offline_site.generate_offline_index()

    def _load_search_data(self):
        """→ crawler.offline_site.load_search_data（已拆分到独立模块）"""
        return crawler_offline_site.load_search_data()

    def _update_search_data(self, section_name, pub_date, page_name, post_rel_path, post_id, meta):
        """→ crawler.offline_site.update_search_data（已拆分到独立模块）"""
        return crawler_offline_site.update_search_data(section_name, pub_date, page_name, post_rel_path, post_id, meta)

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
        """→ core.db.check_115（已拆分到独立模块）"""
        return core_db.check_115(self, path)

    def _check_115_recursive(self, path, con, norm_index=None):
        """→ core.db.check_115_recursive（已拆分到独立模块）"""
        return core_db.check_115_recursive(self, path, con, norm_index)

    def _run_check_designation(self):
        self._log("开始校验番号格式...")
        self._run_in_thread(self._check_designation_worker)

    def _check_designation_worker(self):
        """→ core.db.check_designation（已拆分到独立模块）"""
        return core_db.check_designation(self._log)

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
        """→ core.db.clean_invalid_paths（已拆分到独立模块）"""
        return core_db.clean_invalid_paths(self._log)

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
        """→ core.db.dedupe_uncensored（已拆分到独立模块）"""
        return core_db.dedupe_uncensored(self._log)

    def _run_other_video(self):
        path = self.db_115_path.get().strip()
        if not path:
            messagebox.showerror("错误", "请输入路径")
            return
        self._log("开始扫描外部视频：{}".format(path))
        self._run_in_thread(lambda: self._other_video_worker(path))

    def _other_video_worker(self, path):
        """→ core.db.other_video_scan（已拆分到独立模块）"""
        return core_db.other_video_scan(self._log, path)

    def _show_db_stats(self):
        """查看统计（功能11：可视化仪表盘）"""
        try:
            stats, grade_dist, top_performers, graded_local = core_db.collect_db_stats()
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
        """→ core.db.export_json（已拆分到独立模块）"""
        return core_db.export_json(self._log, fpath)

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
        """→ core.db.import_json（已拆分到独立模块）"""
        return core_db.import_json(self._log, fpath)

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
        """→ core.db.migrate_mysql（已拆分到独立模块）"""
        return core_db.migrate_mysql(self._log)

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
        """→ crawler.book.book_update_worker（已拆分到独立模块）"""
        return crawler_book.book_update_worker(self, root_url, books_to_update, skip_existing)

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
        """→ crawler.book.fullsite_phase1_discover（已拆分到独立模块）"""
        return crawler_book.fullsite_phase1_discover(self, root_url)

    def _process_page_books(self, root_url, page_book_ids, book_index, seen_ids):
        """→ crawler.book.process_page_books（已拆分到独立模块）"""
        return crawler_book.process_page_books(self, root_url, page_book_ids, book_index, seen_ids)

    def _extract_book_ids_from_list(self, html):
        """→ crawler.book.extract_book_ids_from_list（已拆分到独立模块）"""
        return crawler_book.extract_book_ids_from_list(self, html)

    def _book_fullsite_worker(self, root_url, book_ids, book_index):
        """→ crawler.book.book_fullsite_worker（已拆分到独立模块）"""
        return crawler_book.book_fullsite_worker(self, root_url, book_ids, book_index)

    def _stop_book(self):
        self.book_running = False
        self.book_status.set("正在停止...")

    # --------------------------------------------------------
    #  小说索引管理（增量更新）
    # --------------------------------------------------------

    def _load_book_index(self):
        """→ crawler.book.load_book_index（已拆分到独立模块）"""
        return crawler_book.load_book_index(self, )

    def _save_book_index(self, index):
        """→ crawler.book.save_book_index（已拆分到独立模块）"""
        return crawler_book.save_book_index(self, index)

    def _update_book_entry(self, book_id, book_name, author, total_parts,
                           downloaded_part_nums, file_path, detail_url,
                           latest_chapter_num=None, is_completed=None,
                           downloaded_part_labels=None):
        """→ crawler.book.update_book_entry（已拆分到独立模块）"""
        return crawler_book.update_book_entry(self, book_id, book_name, author, total_parts, downloaded_part_nums, file_path, detail_url, latest_chapter_num, is_completed, downloaded_part_labels)

    def _book_worker(self, root_url, start_page, page_num, update_mode=False,
                      skip_existing=True):
        """→ crawler.book.book_worker（已拆分到独立模块）"""
        return crawler_book.book_worker(self, root_url, start_page, page_num, update_mode, skip_existing)

    def _fetch_book_meta(self, detail_url, book_id):
        """→ crawler.book.fetch_book_meta（已拆分到独立模块）"""
        return crawler_book.fetch_book_meta(self, detail_url, book_id)

    # --------------------------------------------------------
    #  章节级操作（用于增量更新的细粒度控制）
    # --------------------------------------------------------

    def _extract_latest_chapter_num(self, html, book_id):
        """→ crawler.book.extract_latest_chapter_num（已拆分到独立模块）"""
        return crawler_book.extract_latest_chapter_num(self, html, book_id)

    def _fetch_directory_chapters(self, base_url, book_id, known_max=0):
        """→ crawler.book.fetch_directory_chapters（已拆分到独立模块）"""
        return crawler_book.fetch_directory_chapters(self, base_url, book_id, known_max)

    def _download_single_chapter(self, chap_url, book_id, chap_label):
        """→ crawler.book.download_single_chapter（已拆分到独立模块）"""
        return crawler_book.download_single_chapter(self, chap_url, book_id, chap_label)

    def _download_txt_with_retry(self, url, book_id, part_idx):
        """→ crawler.book.download_txt_with_retry（已拆分到独立模块）"""
        return crawler_book.download_txt_with_retry(self, url, book_id, part_idx)

    def _update_book_progress(self, pct, done, total):
        """在主线程更新小说爬取进度条"""
        self.book_progress["value"] = pct
        self.book_progress_label.set("{}/{} ({}%)".format(done, total, pct))

    def _book_ui_restore(self, spec):
        """小说爬取结束后恢复按钮 / 状态栏 / 进度条。

        原先写在 worker 线程里（root.after(lambda: [btn.config(...), ...])），
        现在 crawler.book 只通过 _post 回调这里，Tk 控件只在界面线程被触碰。
        spec 形如 {"book_start": "normal", "book_stop": "disabled",
                  "status": "就绪", "progress": 100}，其中 book_* 对应控件 btn_book_*。
        """
        state_map = {"normal": tk.NORMAL, "disabled": tk.DISABLED}
        for key, state in spec.items():
            if key.startswith("book_"):
                getattr(self, "btn_" + key).config(state=state_map[state])
            elif key == "status":
                self.book_status.set(state)
            elif key == "progress":
                self.book_progress.config(value=state)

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
