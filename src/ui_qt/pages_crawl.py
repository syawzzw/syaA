# -*- coding: utf-8 -*-
"""「抓取」分组：论坛爬取、小说爬取。"""
import time

from PySide6.QtWidgets import QHBoxLayout

from .widgets import Combo, Field, Hint, MonoView, PageBase, PillButton, PillProgress, ShadowCard, Toggle, Txt, hrow


class Page(PageBase):
    """syaA 页面的公共部分：能拿到主窗口与宿主。"""

    def __init__(self, win, title, desc):
        super().__init__(title, desc, win)
        self.win = win
        self.b = win.bridge
        self.cfg = win.cfg

    def card(self, title, sub=""):
        return self.add(ShadowCard(title, sub))


class ForumPage(Page):
    def __init__(self, win):
        super().__init__(win, "论坛爬取", "按帖号范围抓取论坛帖子，自动识别码制与磁力并入库去重")
        c = self.cfg
        b = self.b

        # ---- 普通爬取 ----
        c1 = self.card("普通爬取", "按帖号范围串行抓取，识别码制与磁力后写入 av 表")
        self.begin = Field(c("crawl_begin", "3369770"), 110)
        self.end = Field(c("crawl_end", "3380551"), 110)
        self.threads = Field(c("crawl_threads", "10"), 64)
        self.allow_uc = Toggle("爬取无码", c("crawl_allow_uc", False) in (True, "1", 1))
        b.crawl_allow_uc.bind_toggle(self.allow_uc)
        c1.body.addLayout(hrow("起始帖号", self.begin, "结束帖号", self.end, "线程数", self.threads,
                               None, self.allow_uc))
        self.base_url = Field(c("base_url", "plwt.kpqq4.com"), 260)
        b.base_url.bind(self.base_url)
        c1.body.addLayout(hrow("目标网站", self.base_url, None,
                               Hint("URL 格式：https://域名/thread-{帖号}-1-1.html")))
        self.cookie = Field(c("cookie_path", ""), placeholder="Cookie 文件路径（.txt / .cookies）")
        b.cookie_path.bind(self.cookie)
        c1.body.addLayout(hrow("Cookie 文件", self.cookie,
                               PillButton("选择文件…", "ghost", size="small", clicked=self.pick_cookie)))

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_start = PillButton("开始爬取", "primary", clicked=self.start)
        self.btn_stop = PillButton("停止", "danger", clicked=self.stop)
        self.btn_stop.setEnabled(False)
        self.custom_pages = Field("", 62, placeholder="页数")
        bar.addWidget(self.btn_start)
        bar.addWidget(self.btn_stop)
        bar.addSpacing(10)
        for n in (100, 500, 1000):
            bar.addWidget(PillButton("爬 {} 页".format(n), "ghost", size="small", clicked=lambda _=False, n=n: self.quick(n)))
        bar.addSpacing(6)
        bar.addWidget(Txt("自定义", "secondary"))
        bar.addWidget(self.custom_pages)
        bar.addWidget(PillButton("爬取", "normal", size="small", clicked=self.custom))
        bar.addStretch(1)
        c1.body.addLayout(bar)

        # ---- 离线爬取 ----
        c2 = self.card("离线爬取", "整帖保存 HTML 镜像，可脱机浏览")
        self.off_begin = Field(c("offline_crawl_begin", "3369770"), 110)
        self.off_end = Field(c("offline_crawl_end", "3380551"), 110)
        self.off_conc = Combo(["1", "2", "3", "4"], c("offline_concurrent", "1"), 76)
        c2.body.addLayout(hrow("起始帖号", self.off_begin, "结束帖号", self.off_end, "并发页数", self.off_conc,
                               None, Hint("独立帖号，不影响普通爬取")))
        self.btn_offline = PillButton("离线爬取", "primary", clicked=self.start_offline)
        bar2 = hrow(self.btn_offline)
        c2.body.addLayout(bar2)

        # ---- 爬取进度与统计 ----
        c3 = self.card("爬取进度与统计", "实时进度与本次结果")
        self.status = Txt("就绪", "fg")
        self.progress = PillProgress()
        self.progress.setFixedWidth(260)
        self.prog_label = Txt("", "secondary")
        c3.body.addLayout(hrow(self.status, self.progress, self.prog_label))
        self.result = MonoView("点「开始爬取」后，统计与结果会显示在这里", mono=True)
        # 结果区只留很小的下限，并随窗口拉伸：默认窗口尺寸下整页不用滚动
        self.result.setMinimumHeight(90)
        self.result.setLineWrapMode(MonoView.LineWrapMode.WidgetWidth)
        c3.body.addWidget(self.result, 1)
        self.body.setStretchFactor(c1, 0)
        self.body.setStretchFactor(c2, 0)
        self.body.setStretchFactor(c3, 1)

    # ---- 输入辅助 ----
    def pick_cookie(self):
        path = self.win.pick_open("选择 Cookie 文件", "Cookie 文件 (*.txt *.cookies);;所有文件 (*)")
        if path:
            self.cookie.setText(path)

    def _fail(self, text):
        self.win.error("输入错误", text)

    def _pair(self, begin_w, end_w):
        try:
            begin, end = int(begin_w.text()), int(end_w.text())
        except ValueError:
            self._fail("帖号和线程数必须为整数")
            return None
        if begin >= end:
            self._fail("起始帖号必须小于结束帖号")
            return None
        return begin, end

    # ---- 普通爬取 ----
    def custom(self):
        try:
            pages = int(self.custom_pages.text())
        except ValueError:
            self._fail("请输入有效的整数页数")
            return
        if pages <= 0:
            self._fail("页数必须大于 0")
            return
        self.quick(pages)

    def quick(self, pages):
        """快捷爬取：从当前结束帖号起，往后爬 pages 页"""
        try:
            cur_end = int(self.end.text())
        except ValueError:
            self._fail("当前结束帖号不是有效整数")
            return
        self.begin.setText(str(cur_end))
        self.end.setText(str(cur_end + pages))
        self.start()

    def start(self):
        got = self._pair(self.begin, self.end)
        if got is None:
            return
        begin, end = got
        try:
            threads = int(self.threads.text())
        except ValueError:
            self._fail("帖号和线程数必须为整数")
            return
        self.win.save_config()      # 参数校验通过即落盘，快捷爬取推进的帖号不会丢

        b = self.b
        b.crawl_running = True
        b.crawl_stats = {"new": 0, "exist": 0, "non_cn": 0, "no_magnet": 0, "fail": 0, "other": 0, "uc_skip": 0}
        b._cookie_invalid_count = 0
        b._crawl_processed = 0
        b._crawl_total = end - begin
        b._crawl_live = True
        self._set_running(True, "爬取中…")
        self.result.set_text("爬取中…  逐帖实时日志同步显示于本区\n"
                             "完整历史见下方「运行日志」区；结束后本区显示统计报告\n")
        self.win.run(b._crawl_worker, begin, end, threads)

    def stop(self):
        self.b.crawl_running = False
        self.status.setText("正在停止…")

    def _set_running(self, on, text):
        self.btn_start.setEnabled(not on)
        self.btn_offline.setEnabled(not on)
        self.btn_stop.setEnabled(on)
        self.status.setText(text)
        if on:
            self.progress.set_value(0, 1)
            self.prog_label.setText("0/{}".format(self.b._crawl_total))
        else:
            self.progress.set_value(1, 1)
            self.prog_label.setText("{}/{} (100%)".format(self.b._crawl_processed, self.b._crawl_total))
            self.status.setText("就绪")

    # ---- 离线爬取 ----
    def start_offline(self):
        got = self._pair(self.off_begin, self.off_end)
        if got is None:
            return
        begin, end = got
        try:
            int(self.threads.text())          # 沿用原界面的校验：线程数必须是整数
        except ValueError:
            self._fail("帖号和线程数必须为整数")
            return
        try:
            conc = int(self.off_conc.currentText())
        except ValueError:
            conc = 1
        conc = max(1, min(conc, 4))
        self.win.save_config()

        b = self.b
        b.crawl_running = True
        b._crawl_stop_reason = ""
        b._crawl_verify_post_id = begin
        b.crawl_stats = {"fail": 0, "other": 0, "offline_saved": 0}
        b._cookie_invalid_count = 0
        b._last_success_time = 0
        b._crawl_processed = 0
        b._crawl_total = end - begin
        b._crawl_live = True
        self._set_running(True, "离线爬取中…")
        self.result.set_text("离线爬取中…  逐帖实时日志同步显示于本区\n"
                             "完整历史见下方「运行日志」区；结束后本区显示统计报告\n")
        self.win.run(b._offline_crawl_worker, begin, end, conc)

    # ---- 后台任务经主线程回调到这里 ----
    def on_progress(self, pct, done, total):
        self.progress.set_value(pct, 100)
        self.prog_label.setText("{}/{} ({}%)".format(done, total, pct))

    def on_done(self, offline=False):
        b = self.b
        b._crawl_live = False
        self._set_running(False, "就绪")
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        if not offline:
            s = b.crawl_stats
            total = sum(s.values())
            lines = ["=" * 50, "爬取统计报告", "=" * 50,
                     "处理总数:       {}".format(total),
                     "新增入库:       {}".format(s["new"]),
                     "跳过(已存在):   {}".format(s["exist"]),
                     "跳过(非中文):   {}".format(s["non_cn"]),
                     "跳过(无磁力):   {}".format(s["no_magnet"]),
                     "请求失败:       {}".format(s["fail"]),
                     "其他跳过:       {}".format(s["other"]),
                     "=" * 50, "时间: {}".format(stamp)]
        else:
            s = b.crawl_stats
            lines = ["=" * 50, "离线爬取统计报告", "=" * 50,
                     "处理总数:       {}".format(b._crawl_processed),
                     "已保存网页:     {}".format(s.get("offline_saved", 0)),
                     "请求失败:       {}".format(s.get("fail", 0)),
                     "跳过(无效/非白名单): {}".format(s.get("other", 0)),
                     "入库新增:       {}".format(s.get("new", 0)),
                     "入库已存在:     {}".format(s.get("exist", 0))]
            if b._crawl_stop_reason == "cookie_invalid":
                lines += ["", "⚠ Cookie 失效，爬取被终止！请更新 Cookie 后重新爬取"]
            elif not b.crawl_running:
                lines += ["", "⚠ 爬取被用户手动停止"]
            lines += ["=" * 50, "时间: {}".format(stamp)]
        self.result.set_text("\n".join(lines) + "\n")

    def mirror_log(self, lines):
        """爬取期间把实时日志同步到统计卡（只留最近若干行）。"""
        self.result.append(lines)
        bar = self.result.verticalScrollBar()
        bar.setValue(bar.maximum())
        doc = self.result.document()
        if doc.lineCount() > 400:
            cursor = self.result.textCursor()
            cursor.movePosition(cursor.MoveOperation.Start)
            cursor.movePosition(cursor.MoveOperation.Down, cursor.MoveMode.KeepAnchor, 200)
            cursor.removeSelectedText()
            self.result.append("\n")


class BookPage(Page):
    def __init__(self, win):
        super().__init__(win, "小说爬取", "流式抓取小说分卷章节，支持分卷级与章节级双层增量")
        c = self.cfg

        c1 = self.card("下载与更新")
        self.root_url = Field(c("book_root", "https://www.sudugu.org/"), 320)
        c1.body.addLayout(hrow("网站根 URL", self.root_url))
        self.start_id = Field(c("book_start", "45"), 90)
        self.end_id = Field(c("book_end", "99999"), 90)
        self.skip_existing = Toggle("跳过已有卷", True)
        c1.body.addLayout(hrow("起始 ID", self.start_id, "结束 ID", self.end_id, None, self.skip_existing))

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_start = PillButton("开始爬取", "primary", clicked=self.start)
        self.btn_update = PillButton("更新小说", "normal", clicked=self.start_update,
                                     tip="按本地索引检查已下载的小说，只补新章节")
        self.btn_fullsite = PillButton("全站爬取", "normal", clicked=self.start_fullsite,
                                       tip="先采集全站小说列表，再逐本下载或增量更新")
        self.btn_stop = PillButton("停止", "danger", clicked=self.stop)
        self.btn_stop.setEnabled(False)
        for wdg in (self.btn_start, self.btn_update, self.btn_fullsite, self.btn_stop):
            bar.addWidget(wdg)
        bar.addStretch(1)
        c1.body.addLayout(bar)

        c2 = self.card("进度")
        self.status = Txt("就绪", "fg")
        self.progress = PillProgress()
        self.prog_label = Txt("", "secondary")
        c2.body.addLayout(hrow(self.status, self.progress, self.prog_label))

        c3 = self.card("下载日志")
        self.result = MonoView("点「开始爬取」后，小说下载进度会显示在这里", mono=True)
        self.result.setMinimumHeight(120)
        self.result.setLineWrapMode(MonoView.LineWrapMode.WidgetWidth)
        c3.body.addWidget(self.result, 1)
        # 日志卡片占满剩余高度，内容多时在卡片内部滚动
        self.body.setStretchFactor(c3, 1)
        self._last_line = 0

    # ---- 三个入口 ----
    def _root(self):
        url = self.root_url.text().strip()
        if not url:
            self.win.error("错误", "请输入网站根 URL")
            return None
        return url

    def _begin(self, label):
        b = self.b
        b.book_running = True
        b.book_stats = {"success": 0, "empty": 0, "fail": 0, "retry_ok": 0, "skip": 0}
        b._book_processed = 0
        for wdg in (self.btn_start, self.btn_update, self.btn_fullsite):
            wdg.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.status.setText(label)
        self.progress.set_value(0, 1)
        self.prog_label.setText("0/{}".format(b._book_total))

    def start(self):
        url = self._root()
        if url is None:
            return
        try:
            start, end = int(self.start_id.text()), int(self.end_id.text())
        except ValueError:
            self.win.error("错误", "ID 必须是整数")
            return
        self.b._book_total = end - start
        self._begin("爬取中…")
        self.win.run(self.b._book_worker, url, start, end)

    def start_update(self):
        url = self._root()
        if url is None:
            return
        skip = self.skip_existing.isChecked()
        books = [(int(k), v) for k, v in self.b.load_book_index().items() if k.isdigit()]
        if not books:
            self.win.info("提示", "本地暂无已下载的小说记录\n请先使用「开始爬取」下载几本")
            return
        books.sort(key=lambda x: x[0])
        self.b._book_total = len(books)
        self._begin("更新中（{}）…".format("跳过已有卷" if skip else "强制全下"))
        self.b._log("=" * 50)
        self.b._log("[更新小说] 基于本地索引 | 共{}本待检查 | 模式: {}".format(
            len(books), "跳过已有卷" if skip else "重新下载所有卷"))
        for bid, entry in books:
            self.b._log("   - [id={}] {} | {} | {}/?卷 | 第{}章".format(
                bid, entry.get("book_name", "?"), "✓完结" if entry.get("is_completed") else "连载",
                len(entry.get("downloaded_parts", [])), entry.get("latest_chapter_num", 0) or 0))
        self.b._log("=" * 50)
        self.win.run(self.b._book_update_worker, url, books, skip)

    def start_fullsite(self):
        url = self._root()
        if url is None:
            return
        self.b._book_total = 0
        self._begin("正在采集全站列表…")
        self.b._log("=" * 50)
        self.b._log("[全站爬取] 开始采集全站小说列表...")
        self.b._log("[全站爬取] 目标: {}".format(url))
        self.win.run(self.b._fullsite_phase1_discover, url)

    def stop(self):
        self.b.book_running = False
        self.status.setText("正在停止…")

    # ---- 后台任务回调 ----
    def on_progress(self, pct, done, total):
        self.progress.set_value(pct, 100)
        self.prog_label.setText("{}/{} ({}%)".format(done, total, pct))

    def on_restore(self, spec):
        """spec: {"book_start": "normal"/"disabled", ..., "status": "...", "progress": 100}"""
        buttons = {"book_start": self.btn_start, "book_fullsite": self.btn_fullsite,
                   "book_update": self.btn_update, "book_stop": self.btn_stop}
        for key, val in spec.items():
            if key in buttons:
                buttons[key].setEnabled(val == "normal")
            elif key == "status":
                self.status.setText(val)
            elif key == "progress":
                self.progress.set_value(val, 100)

    def on_done(self):
        self.on_restore({"book_start": "normal", "book_update": "normal", "book_stop": "disabled",
                         "status": "就绪", "progress": 100})

    def mirror_log(self, lines):
        """小说页的结果区同步显示运行日志（与运行日志区内容一致）。"""
        self.result.append(lines)
        bar = self.result.verticalScrollBar()
        bar.setValue(bar.maximum())
        doc = self.result.document()
        if doc.lineCount() > 1500:
            cursor = self.result.textCursor()
            cursor.movePosition(cursor.MoveOperation.Start)
            cursor.movePosition(cursor.MoveOperation.Down, cursor.MoveMode.KeepAnchor, 800)
            cursor.removeSelectedText()
