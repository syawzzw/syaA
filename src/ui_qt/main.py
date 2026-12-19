# -*- coding: utf-8 -*-
"""主窗口：侧边栏 + 页面栈 + 底部运行日志 + 状态栏。

用法：``py -3.12 -m src.ui_qt.main``
"""
import ctypes
import sys
import time

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QMainWindow, QSizePolicy, QSplitter,
                               QStackedWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from src.core import library as lib
from src.core.config import save_config
from src.core.db import _init_db, judge_performer, judge_performer_is_good

from . import pages_crawl, pages_data, pages_files, pages_media
from .bridge import AppBridge
from .theme import F_BODY, F_MONO, F_SMALL, build_qss, font, resolve_font, theme
from .widgets import Combo, MonoView, PillButton, Segmented, SideNav, Toast, Txt, fmt_dur, hrow, pick_dir, pick_open, pick_save

PAGE_META = {
    "论坛爬取":   ("抓取", "按帖号范围抓取论坛帖子，自动识别码制与磁力并入库去重"),
    "小说爬取":   ("抓取", "流式抓取小说分卷章节，支持分卷级与章节级双层增量"),
    "B站下载":    ("抓取", "视频 / UP 空间 / 合集下载，支持画质、弹幕与字幕"),
    "抖音下载":   ("抓取", "借助浏览器会话抓取抖音无水印视频"),
    "播放视频":   ("媒体", "播放本地视频，评分、加黑名单 / 关注，查看番号详情"),
    "磁力生成":   ("媒体", "把番号批量转换成磁力链接"),
    "照片重命名": ("媒体", "按拍摄时间归档到「年-月」目录，重名自动加后缀"),
    "拍平目录":   ("媒体", "把子目录里的照片 / 视频移到顶层，并删除空目录"),
    "数据库管理": ("数据", "查询、统计、去重与批量维护 syaA.db"),
    "文件整理":   ("数据", "按关键词或评分清理文件，高分收集与搬运"),
}
# 页面类按导航顺序排列； descriptions 取自 PAGE_META
PAGE_CLASSES = [pages_crawl.ForumPage, pages_crawl.BookPage, pages_media.BiliPage, pages_media.DouyinPage,
                pages_media.VideoPage, pages_media.MagnetPage, pages_files.RenamePage, pages_files.FlattenPage,
                pages_data.DbPage, pages_files.FilePage]

# 底部日志面板高度（逻辑像素，含标题按钮行）。分隔条可拖拽，实际值记在 gui_config.json 的 log_height。
LOG_H_DEFAULT = 224      # 默认：日志可见区约 9 行
LOG_H_MIN = 128          # 最小：与改动前一致，日志可见区约 3 行
LOG_H_MAX = 560
PAGE_H_MIN = 160         # 页面区至少保留的高度，防止日志区拖太大把页面压没


class MainWindow(QMainWindow):
    _posted = Signal()          # worker 投递了界面操作，请主线程处理

    def __init__(self):
        super().__init__()
        _init_db()
        self.setWindowTitle("syaA 工具箱")
        self.setMinimumSize(1080, 720)
        self.resize(1200, 880)
        self.bridge = b = AppBridge()
        self.progress_rows = {}
        self.mirrors = {}           # 进度键 -> 结果区：任务运行期间把日志同步到该区
        self.cfg = self._cfg

        # ---- 主题（先定好再建控件，控件创建时就能取到正确的颜色）----
        theme.apply(b.config.get("theme", "dark") if b.config.get("theme") in ("light", "dark") else "dark")

        # ---- 左侧导航 + 右侧内容 ----
        root = QWidget()
        self.setCentralWidget(root)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.nav = SideNav(PAGE_META)
        self.nav.selected.connect(self.go)
        top = QHBoxLayout()
        top.setSpacing(0)
        top.addWidget(self.nav)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        self.pages = {}
        self.stack = QStackedWidget()
        cls_by_name = dict(zip(PAGE_META, PAGE_CLASSES))
        for name_, cls in cls_by_name.items():
            page = cls(self)
            self.pages[name_] = page
            self.stack.addWidget(page)
        # 页面区与日志区之间用分隔条：日志高度可拖拽，实际高度记在配置里
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(6)
        self.split.addWidget(self.stack)
        self.stack.setMinimumHeight(PAGE_H_MIN)      # 日志区拖到最大时页面区仍留一块
        self._build_log_panel()
        self.split.addWidget(self._log_panel)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        rl.addWidget(self.split, 1)
        self._build_statusbar(rl)
        top.addWidget(right, 1)
        lay.addLayout(top)

        # ---- 主题切换（右上角，放在状态栏上方）----
        self.theme_seg = Segmented(["浅色", "深色"], 1 if theme.name == "dark" else 0)
        self.theme_seg.changed.connect(lambda i: self.set_theme("dark" if i == 1 else "light"))
        self.status_right.insertWidget(0, self.theme_seg)
        self.status_right.insertSpacing(1, 14)

        self._toast = Toast(self)
        self._posted.connect(self._on_posted)
        b.on_post = self._posted.emit
        self._bind_host_callbacks()

        # ---- 恢复窗口大小和位置（配置里存的是与 Tk 版一致的逻辑像素）----
        self._apply_geometry(b.config.get("window_geometry", ""))
        self._bind_config_fields()
        self.set_theme(theme.name)
        self.refresh_statusbar()
        QTimer.singleShot(0, self._restore_log_height)        # 布局生效后把日志区调到上次的高度

        # ---- 定时器：日志 / 进度 / 回调 ----
        self._t_log = QTimer(self)
        self._t_log.setInterval(150)
        self._t_log.timeout.connect(self.poll_log)
        self._t_log.start()
        self._t_prog = QTimer(self)
        self._t_prog.setInterval(120)
        self._t_prog.timeout.connect(self.poll_progress)
        self._t_prog.start()
        self._t_save = QTimer(self)
        self._t_save.setInterval(60000)
        self._t_save.timeout.connect(self.save_config)
        self._t_save.start()

        # ---- 键盘：Ctrl+1…9、Ctrl+0 切换页面 ----
        for i, name_ in enumerate(PAGE_META):
            seq = QKeySequence("Ctrl+{}".format(i + 1 if i < 9 else 0))
            QShortcut(seq, self, activated=lambda n=name_: self.go(n))
        QShortcut(QKeySequence("Ctrl+L"), self, activated=self.toggle_log)
        QShortcut(QKeySequence("Ctrl+D"), self, activated=lambda: self.set_theme(
            "light" if theme.name == "dark" else "dark"))

        self.go(next(iter(PAGE_META)))

    # --------------------------------------------------------
    #  构建界面
    # --------------------------------------------------------
    def _cfg(self, key, default=""):
        return self.bridge.config.get(key, default)

    def _build_log_panel(self):
        """底部运行日志：可折叠、可拖拽调高度，是全站实时日志的唯一出口。"""
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(24, 0, 24, 10)
        lay.setSpacing(6)
        self.log_view = MonoView("运行日志会显示在这里", mono=True)
        # 高度交给分隔条控制；这里只兜底最小值，避免被拖到看不见日志
        self.log_view.setMinimumHeight(LOG_H_MIN - 44)
        # 垂直方向忽略 sizeHint：QPlainTextEdit 的高度建议会随日志行数增长，
        # 不忽略的话日志一多面板就自己变高，把拖拽出来的尺寸冲掉
        self.log_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.log_view.setFont(font(F_MONO, mono=True))
        lay.addWidget(self.log_view)
        # 直接持有按钮引用：hrow 末尾会补一个 stretch，用 itemAt(count-1) 取到的是 spacer（None）
        self._btn_log_toggle = PillButton("收起", "ghost", size="small", clicked=self.toggle_log)
        bar = hrow(Txt("运行日志", "secondary", F_SMALL),
                   Txt("拖拽上边缘可调整高度", "tertiary", F_SMALL), None,
                   PillButton("清空", "ghost", size="small", clicked=self.log_view.clear),
                   self._btn_log_toggle)
        lay.addLayout(bar)
        panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        panel.setMinimumHeight(LOG_H_MIN)        # 分隔条拖到底也留出最小高度，标题按钮行不被挤掉
        self._log_panel = panel
        self._log_collapsed = False
        try:
            self._log_height = int(self._cfg("log_height", LOG_H_DEFAULT) or LOG_H_DEFAULT)
        except (TypeError, ValueError):
            self._log_height = LOG_H_DEFAULT

    def _build_statusbar(self, parent_layout):
        bar = QWidget()
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(24, 4, 24, 10)
        lay.setSpacing(10)
        self._sb_video = Txt("当前：无", "secondary")
        self._sb_tag = Txt("", "fg", F_BODY, QFont.Weight.DemiBold)
        self._sb_stats = Txt("", "tertiary", F_SMALL)
        self.status_right = QHBoxLayout()
        self.status_right.setSpacing(8)
        self.status_right.addWidget(self._sb_stats)
        self.status_right.addStretch(1)
        lay.addWidget(self._sb_video)
        lay.addWidget(self._sb_tag)
        lay.addStretch(1)
        lay.addLayout(self.status_right)
        parent_layout.addWidget(bar)

    # --------------------------------------------------------
    #  把后台任务会用到的宿主回调接到对应页面
    # --------------------------------------------------------
    def _bind_host_callbacks(self):
        b, p = self.bridge, self.pages
        forum, book = p["论坛爬取"], p["小说爬取"]
        b._update_progress = forum.on_progress
        b._crawl_done = lambda: forum.on_done(offline=False)
        b._offline_crawl_done = lambda: forum.on_done(offline=True)
        b._update_book_progress = book.on_progress
        b._book_ui_restore = book.on_restore
        b._book_done = book.on_done
        b._show_flatten_preview = p["拍平目录"].on_plan
        b._show_rename_plan = p["照片重命名"].on_plan
        b._rename_exec_done = p["照片重命名"].on_done
        b._show_collect_preview = p["文件整理"].on_collect_preview
        b._douyin_finish = p["抖音下载"].on_finish

    def _bind_config_fields(self):
        """登记需要随配置保存的输入项。"""
        p = self.pages
        self._fields = [
            ("crawl_begin", p["论坛爬取"].begin), ("crawl_end", p["论坛爬取"].end),
            ("crawl_threads", p["论坛爬取"].threads), ("base_url", p["论坛爬取"].base_url),
            ("cookie_path", p["论坛爬取"].cookie),
            ("offline_crawl_begin", p["论坛爬取"].off_begin), ("offline_crawl_end", p["论坛爬取"].off_end),
            ("offline_concurrent", p["论坛爬取"].off_conc),
            ("db_115_path", p["数据库管理"].path_115), ("file_path", p["文件整理"].file_path),
            ("small_file_mb", p["文件整理"].small_mb), ("file_dst_path", p["文件整理"].dst_path),
            ("low_grade_val", p["文件整理"].low_grade), ("keyword_val", p["文件整理"].keyword),
            ("collect_grade", p["文件整理"].collect_grade), ("collect_dst_path", p["文件整理"].collect_dst),
            ("book_root", p["小说爬取"].root_url), ("book_start", p["小说爬取"].start_id),
            ("book_end", p["小说爬取"].end_id), ("flatten_path", p["拍平目录"].path),
        ]

    # --------------------------------------------------------
    #  配置与窗口
    # --------------------------------------------------------
    def save_config(self):
        """把所有输入项的值写回配置并落盘。"""
        c = self.bridge.config
        for key, w in getattr(self, "_fields", []):
            try:
                c[key] = w.currentText() if isinstance(w, Combo) else w.text()
            except Exception:
                pass
        try:
            c["crawl_allow_uc"] = "1" if self.pages["论坛爬取"].allow_uc.isChecked() else "0"
        except Exception:
            pass
        c["theme"] = theme.name
        g = self.geometry()
        c["window_geometry"] = "{}x{}+{}+{}".format(g.width(), g.height(), g.x(), g.y())
        # 日志面板高度：只在展开时取当前值，收起时保留收起前记住的高度
        if not getattr(self, "_log_collapsed", False):
            self._remember_log_height()
        c["log_height"] = int(self._log_height)
        try:
            return save_config(c)
        except Exception as e:
            print("[配置保存失败] {}".format(e), file=sys.stderr)

    def _apply_geometry(self, geom):
        try:
            w, h = geom.split("+")[0].split("x")
            x, y = geom.split("+")[1:]
            w, h, x, y = int(w), int(h), int(x), int(y)
        except Exception:
            return
        screen = QApplication.primaryScreen().availableGeometry()
        # 窗口至少完整落在屏幕内：位置超出时回到默认位置
        if w < 1080 or h < 720:
            w, h = max(w, 1080), max(h, 720)
        if screen.contains(QPoint(x + 60, y + 40)):
            self.setGeometry(x, y, w, h)
        else:
            self.move(screen.center() - self.rect().center())

    def closeEvent(self, e):
        self.save_config()
        super().closeEvent(e)

    # --------------------------------------------------------
    #  主题 / 导航
    # --------------------------------------------------------
    def go(self, name):
        if name not in self.pages:
            return
        self.nav.select(name)
        self.stack.setCurrentWidget(self.pages[name])
        page = self.pages[name]
        if name == "数据库管理" and page._html is None:
            page.show_stats()

    def set_theme(self, name):
        theme.apply(name)
        QApplication.instance().setStyleSheet(build_qss())
        theme.restyle_all()
        if hasattr(self, "theme_seg") and (1 if name == "dark" else 0) != self.theme_seg.current():
            self.theme_seg.select(1 if name == "dark" else 0, emit=False)
        self._apply_dark_titlebar()
        self.refresh_statusbar()

    def _apply_dark_titlebar(self):
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), 20, ctypes.byref(ctypes.c_int(1 if theme.name == "dark" else 0)), 4)
        except Exception:
            pass

    def toggle_log(self):
        if self._log_collapsed:
            self.log_view.setVisible(True)
            self._log_collapsed = False
            QTimer.singleShot(0, self._restore_log_height)    # 展开后恢复收起前的高度
        else:
            self._remember_log_height()                       # 收起前记住当前高度
            self.log_view.setVisible(False)
            self._log_collapsed = True
        self._btn_log_toggle.setText("展开" if self._log_collapsed else "收起")

    def _remember_log_height(self):
        """记下当前日志面板高度（夹在允许范围内），供保存配置和展开时使用。"""
        try:
            self._log_height = max(LOG_H_MIN, min(LOG_H_MAX, int(self._log_panel.height())))
        except Exception:
            pass

    def _restore_log_height(self):
        """把日志面板高度恢复到配置里的值（拖拽分隔条后由 save_config 记录）。"""
        if getattr(self, "_log_collapsed", False):
            return
        total = self.split.height()
        if total <= 0:
            return
        h = max(LOG_H_MIN, min(LOG_H_MAX, int(self._log_height)))
        h = min(h, max(LOG_H_MIN, total - PAGE_H_MIN))        # 给页面区留够空间
        self.split.setSizes([total - h, h])

    def clear_log(self):
        self.log_view.clear()

    # --------------------------------------------------------
    #  日志 / 进度轮询（主线程）
    # --------------------------------------------------------
    def poll_log(self):
        b = self.bridge
        batch = []
        while True:
            try:
                batch.append(b.log_queue.get_nowait())
            except Exception:
                break
        if batch:
            text = "".join(line + "\n" for line in batch)
            self.log_view.append(text)
            sb = self.log_view.verticalScrollBar()
            sb.setValue(sb.maximum())
            # 爬取期间把日志同步到进度卡片：盯着统计区也能看到逐帖进度
            forum = self.pages.get("论坛爬取")
            if forum is not None and b._crawl_live:
                forum.mirror_log(text)
            book = self.pages.get("小说爬取")
            if book is not None and b.book_running:
                book.mirror_log(text)
            # 文件类任务：进度处于运行中时，把日志同步到对应页面的结果区
            for key, view in list(self.mirrors.items()):
                st = b.progress_snapshot(key)
                if st and st.get("phase") == "run":
                    view.append(text)
            self.bridge.log_flush_if_idle()
        self.bridge.log_flush_if_idle()

    def poll_progress(self):
        b = self.bridge
        now = time.time()
        for key, row in self.progress_rows.items():
            st = b.progress_snapshot(key)
            if st:
                row.render(st)
                # 心跳：单个文件在网盘上卡住时 worker 不会回调，这里替它报一声
                if st.get("phase") == "run" and now - st.get("upd", now) >= 6:
                    b._log_throttled("hb_" + key, "[仍在处理] {} · 已用 {}（单个文件在网盘上较慢时属正常）".format(
                        st.get("text") or "…", fmt_dur(now - st.get("t0", now))), 6.0)
        # 照片重命名：把刚完成的行实时刷到表格（逐行变色）
        with b._prog_lock:
            pending, b._rename_live = b._rename_live, {}
        if pending:
            self.pages["照片重命名"].apply_live(pending)

    def _on_posted(self):
        self.bridge.drain()

    # --------------------------------------------------------
    #  给页面用的通用接口
    # --------------------------------------------------------
    def run(self, fn, *args):
        return self.bridge._run_in_thread(fn, *args)

    def pick_open(self, title, filters="所有文件 (*)"):
        return pick_open(self, title, filters)

    def pick_dir(self, title="选择目录"):
        return pick_dir(self, title)

    def pick_save(self, title, default_name, filters="所有文件 (*)"):
        return pick_save(self, title, default_name, filters)

    def confirm(self, title, text, danger=False):
        from .widgets import ask_yesno
        return ask_yesno(self, title, text, danger)

    def error(self, title, text):
        from .widgets import show_error
        show_error(self, title, text)

    def info(self, title, text):
        from .widgets import show_info
        show_info(self, title, text)

    def toast(self, text, ms=2600):
        self._toast.show_text(text, ms)

    def show_list_dialog(self, title, summary, rows, columns=None, widths=None, warnings=None,
                         confirm_text=None, width=900, height=560):
        """带列表的确认对话框。

        rows 是二维列表；给 columns 时显示成表格，否则是一行一条的文本。
        confirm_text 为 None 时只有「关闭」，返回 False；否则「确认 / 取消」，返回是否确认。
        """
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(width, height)
        dlg.setModal(True)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        lay.addWidget(Txt(summary, "fg"))
        for w in warnings or []:
            lay.addWidget(Txt(w, "danger"))
        if columns:
            from .widgets import Tree
            tree = Tree(columns, widths, stretch_last=False)
            for r in rows:
                tree.addTopLevelItem(QTreeWidgetItem([str(x) for x in r]))
            lay.addWidget(tree, 1)
        else:
            view = MonoView("", mono=True)
            view.set_text("\n".join(str(x) for x in rows))
            lay.addWidget(view, 1)
        bar = hrow(None)
        if confirm_text:
            bar.addWidget(PillButton("取消", "normal", clicked=dlg.reject))
            bar.addWidget(PillButton(confirm_text, "primary", clicked=dlg.accept))
        else:
            bar.addWidget(PillButton("关闭", "normal", clicked=dlg.reject))
        lay.addLayout(bar)
        return dlg.exec() == QDialog.DialogCode.Accepted

    def refresh_statusbar(self):
        v = self.bridge.cur_video
        if v.get("fanhao"):
            info = "当前：{}".format(v["fanhao"])
            if v.get("performer"):
                info += "  |  {}".format(v["performer"])
            if v.get("grade") != "" and v.get("grade") is not None:
                info += "  |  {} 分".format(v["grade"])
        else:
            info = "当前：无"
        self._sb_video.setText(info)
        if v.get("performer"):
            if judge_performer(v["performer"]):
                self._sb_tag.setText("⚠ 黑名单")
                self._sb_tag.set_role("bad")
            elif judge_performer_is_good(v["performer"]):
                self._sb_tag.setText("★ 关注")
                self._sb_tag.set_role("ok")
            else:
                self._sb_tag.setText("○ 无标签")
                self._sb_tag.set_role("tertiary")
        else:
            self._sb_tag.setText("")
        try:
            s = lib.global_stats()
            self._sb_stats.setText("本地 {}   未评 {}   NoZZZ 未评 {}".format(
                s["total"], s["ungraded"], s["nozzz"]))
        except Exception:
            self._sb_stats.setText("")


def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    resolve_font()
    app.setFont(font(F_BODY))
    win = MainWindow()
    app.setStyleSheet(build_qss())
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
