# -*- coding: utf-8 -*-
"""「抓取」里的下载页（B站 / 抖音）与「媒体」分组里的播放视频、磁力生成。"""
import html as htmlmod
import os
import sqlite3
import time

from PySide6.QtGui import QDesktopServices, QTextOption
from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import QApplication, QHBoxLayout, QSizePolicy, QTextBrowser

from src.core import library as lib
from src.core import magnet as mag
from src.core.db import judge_performer, judge_performer_is_good
from src.core.tools import BILI_ERR, DOUYIN_SCRIPT, HAS_BILI, DownloadConfig

from .htmlutil import bars
from .pages_crawl import Page
from .theme import F_MONO, F_SMALL, font, theme
from .widgets import (Combo, Field, Hint, HLine, MonoView, PageBase, PillButton, ShadowCard, Toggle, Txt,
                      hrow, pick_dir)


class BiliPage(Page):
    def __init__(self, win):
        super().__init__(win, "B站下载", "视频 / UP 空间 / 合集下载，支持画质、弹幕与字幕")
        c = self.cfg
        home = os.path.expanduser("~")
        self.url = Field("", placeholder="粘贴视频、UP 主空间或合集链接")
        self.save_dir = Field(c("bili_save_dir", os.path.join(home, "Downloads", "bilibili")), 360)
        self.quality = Combo(["360p", "480p", "720p", "1080p", "4k"], c("bili_quality", "1080p"), 96)
        self.max_videos = Field("0", 64)
        self.cookie = Field(c("bili_cookie", ""), 240, placeholder="SESSDATA（可选）")
        self.cover = Toggle("下载封面", True)
        self.folder = Toggle("按视频建子目录", True)
        self.sub = Toggle("下载字幕", False)

        c1 = self.card("下载设置")
        c1.body.addLayout(hrow("链接", self.url, None, Hint("支持 视频 / UP主空间 / 合集")))
        c1.body.addLayout(hrow("保存目录", self.save_dir,
                               PillButton("浏览…", "ghost", size="small", clicked=self.browse)))
        c1.body.addLayout(hrow("画质", self.quality, None, "最多下载", self.max_videos, Hint("0 = 不限"),
                               None, "SESSDATA", self.cookie))
        c1.body.addLayout(hrow(self.cover, self.folder, self.sub))
        self.btn_start = PillButton("开始下载", "primary", clicked=self.start)
        self.status = Txt("就绪", "fg")
        c1.body.addLayout(hrow(self.btn_start, self.status))
        c1.body.addWidget(Hint("Cookie 填 B站 SESSDATA 可下载高清 / 会员画质；合并音视频需要 ffmpeg（自动从 PATH 查找）。"))
        self.b.bili_status.bind(self.status)
        self.add_stretch()

    def browse(self):
        path = pick_dir(self.win, "选择保存目录")
        if path:
            self.save_dir.setText(path.rstrip("\\"))

    def start(self):
        if not HAS_BILI:
            self.win.error("模块缺失", "B站下载模块加载失败：{}".format(BILI_ERR))
            return
        url, save_dir = self.url.text().strip(), self.save_dir.text().strip()
        if not url:
            self.win.error("错误", "请输入链接")
            return
        if not save_dir:
            self.win.error("错误", "请选择保存目录")
            return
        try:
            max_videos = int(self.max_videos.text().strip() or "0")
        except ValueError:
            self.win.error("错误", "最多下载数量必须是整数")
            return
        self.b.config.update({"bili_save_dir": save_dir, "bili_cookie": self.cookie.text().strip(),
                               "bili_quality": self.quality.currentText()})
        self.win.save_config()
        cfg = DownloadConfig(save_dir=save_dir, download_video=True, download_audio=True,
                             download_cover=self.cover.isChecked(), download_subtitles=self.sub.isChecked(),
                             preferred_quality=self.quality.currentText(), folder_style=self.folder.isChecked(),
                             max_videos=max_videos, cookie=self.cookie.text().strip())
        self.b._log("B站下载开始：{}".format(url))
        self.status.setText("下载中…")
        self.win.run(self.b._bili_worker, url, cfg)


class DouyinPage(Page):
    def __init__(self, win):
        super().__init__(win, "抖音下载", "借助浏览器会话抓取抖音无水印视频")
        c = self.cfg
        home = os.path.expanduser("~")
        self.url = Field("", placeholder="粘贴单个视频或用户主页链接")
        self.save_dir = Field(c("douyin_save_dir", os.path.join(home, "Downloads", "抖音视频")), 360)
        self.count = Field("0", 64)
        self.btn_start = PillButton("开始下载", "primary", clicked=self.start)
        self.btn_stop = PillButton("停止", "danger", clicked=self.stop)
        self.btn_stop.setEnabled(False)
        self.status = Txt("就绪", "fg")

        c1 = self.card("下载设置")
        c1.body.addLayout(hrow("链接", self.url, None, Hint("单个视频 / 用户主页")))
        c1.body.addLayout(hrow("输出目录", self.save_dir, None, "数量", self.count, Hint("0 = 全部"),
                               PillButton("浏览…", "ghost", size="small", clicked=self.browse)))
        c1.body.addLayout(hrow(self.btn_start, self.btn_stop, self.status))
        c1.body.addWidget(Hint("通过 Selenium 驱动本机 Edge 浏览器抓取，无需登录；首次运行会自动下载 "
                               "msedgedriver。进度输出在下方「运行日志」区。"))
        self.b.douyin_status.bind(self.status)
        self.add_stretch()

    def browse(self):
        path = pick_dir(self.win, "选择输出目录")
        if path:
            self.save_dir.setText(path.rstrip("\\"))

    def start(self):
        if not os.path.isfile(DOUYIN_SCRIPT):
            self.win.error("文件缺失", "找不到抖音下载脚本：{}".format(DOUYIN_SCRIPT))
            return
        proc = self.b._douyin_proc
        if proc is not None and proc.poll() is None:
            self.win.info("提示", "已有下载任务在运行")
            return
        url, out_dir = self.url.text().strip(), self.save_dir.text().strip()
        if not url:
            self.win.error("错误", "请输入链接")
            return
        if not out_dir:
            self.win.error("错误", "请选择输出目录")
            return
        try:
            count = int(self.count.text().strip() or "0")
        except ValueError:
            self.win.error("错误", "数量必须是整数")
            return
        self.b.config["douyin_save_dir"] = out_dir
        self.win.save_config()
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.status.setText("下载中…")
        self.b._log("抖音下载开始：{}".format(url))
        self.win.run(self.b._douyin_worker, url, count, out_dir)

    def stop(self):
        proc = self.b._douyin_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                self.b._log("抖音下载已请求停止")
            except Exception as e:
                self.b._log("停止失败：{}".format(e))
        self.status.setText("已停止")

    def on_finish(self):
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)


class VideoPage(Page):
    """播放视频：左侧操作，右侧番号详情与统计。"""

    def __init__(self, win):
        super().__init__(win, "播放视频", "播放本地视频，评分、加黑名单 / 关注，查看番号详情与统计")
        split = QHBoxLayout()
        split.setSpacing(16)
        left = ShadowCard("操作")
        left.setFixedWidth(268)
        split.addWidget(left)
        left.body.setSpacing(6)

        def pair(a, b_):
            row = hrow(a, b_, stretch=False)
            for wdg in (a, b_):
                wdg.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            return row

        self.btn_rand_nozzz = PillButton("随机 NoZZZ", "normal", clicked=lambda: self.rand(False))
        self.btn_rand_all = PillButton("随机 All", "normal", clicked=lambda: self.rand(True))
        left.body.addLayout(pair(self.btn_rand_nozzz, self.btn_rand_all))
        self.btn_play = PillButton("播放视频", "primary", clicked=self.play)
        self.btn_play_good = PillButton("播放 ≥ 分数", "normal", clicked=self.play_good)
        left.body.addLayout(pair(self.btn_play, self.btn_play_good))
        self.grade = Combo([str(i) for i in range(10, 110, 10)], "60", 84)
        self.btn_grade = PillButton("评分", "normal", clicked=self.do_grade)
        left.body.addLayout(pair(self.grade, self.btn_grade))
        left.body.addWidget(HLine())
        self.btn_delete = PillButton("删除视频", "danger", clicked=self.delete,
                                     tip="删除本地文件并清除数据库里的路径记录")
        self.btn_undo = PillButton("↩ 撤销", "normal", clicked=self.undo)
        left.body.addLayout(pair(self.btn_delete, self.btn_undo))
        self.undo_status = Txt("", "tertiary", F_SMALL)
        left.body.addWidget(self.undo_status)
        left.body.addWidget(HLine())
        self.btn_black_add = PillButton("⚠ 加黑名单", "danger", clicked=lambda: self.toggle("black", True))
        self.btn_black_del = PillButton("移出黑名单", "ghost", clicked=lambda: self.toggle("black", False))
        left.body.addLayout(pair(self.btn_black_add, self.btn_black_del))
        self.btn_good_add = PillButton("★ 加关注", "ghost", clicked=lambda: self.toggle("good", True))
        self.btn_good_del = PillButton("移出关注", "ghost", clicked=lambda: self.toggle("good", False))
        left.body.addLayout(pair(self.btn_good_add, self.btn_good_del))
        left.body.addWidget(HLine())
        self.search = Field("", placeholder="番号 / 演员 / 片名")
        self.search.returnPressed.connect(self.do_search)
        self.search_type = Combo(["番号", "演员", "片名", "关键词"], "番号", 84)
        left.body.addLayout(hrow(self.search, self.search_type, PillButton("搜索", "normal", size="small",
                                                                           clicked=self.do_search)))
        self.search_label = Txt("", "tertiary", F_SMALL)
        left.body.addWidget(self.search_label)

        self.info = QTextBrowser()        # 需要响应链接点击（搜索结果里点番号选中）
        self.info.setReadOnly(True)
        self.info.setOpenLinks(False)
        self.info.setFrameShape(QTextBrowser.Shape.NoFrame)
        self.info.setFont(font(F_MONO, mono=True))
        # 不要横向滚动：内容一律按控件宽度折行（长路径无空格，用 Anywhere 才能断开）
        self.info.setLineWrapMode(QTextBrowser.LineWrapMode.WidgetWidth)
        self.info.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.info.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.info.setMinimumWidth(520)
        self.info.anchorClicked.connect(self._anchor)
        split.addWidget(self.info, 1)
        self.body.addLayout(split)
        self.add_stretch()
        self._search_results = []
        self._last = None          # (extra) 最近一次渲染用的附加提示
        theme.register(self)
        self.show_video(extra="")

    # ---- 渲染 ----
    def restyle(self):
        PageBase.restyle(self)
        self.show_video(self._last)

    def _esc(self, s):
        return htmlmod.escape(str(s if s is not None else ""))

    def _tag(self, text, role):
        return ("<span style='color:{fg};background:{bg};font-weight:600;'>&nbsp;{t}&nbsp;</span>"
                .format(fg=theme.s(role), bg=theme.s("accent_soft" if role != "bad" else "control_hov"), t=text))

    def _bars(self, rows, max_cnt):
        """分数段条形图，与其他页面共用同一套画法。"""
        return bars(rows, max_cnt, width=220, unit="部")

    def show_video(self, extra="", results=None):
        v = self.b.cur_video
        t = theme.s
        self._last = extra
        parts = []
        head = ("<p style='margin:0 0 6px 0;'><span style='color:{a};font-weight:700;font-size:14pt;'>{f}</span>"
                "&nbsp;&nbsp;<span style='color:{s};font-size:11pt;'>{p}</span></p>"
                .format(a=t("accent"), f=htmlmod.escape(v["fanhao"] or "未选择视频"),
                        s=t("secondary"), p=htmlmod.escape(v["performer"] or "")))
        parts.append(head)
        rows = [("演员", v["performer"]), ("码制", v["mosaic"]), ("影片名称", v["video_name"]),
                ("路径", v["path"])]
        if v["grade"] != "":
            rows.append(("评分", v["grade"]))
        if v.get("created_at"):
            rows.append(("存入", v["created_at"]))
        if v.get("updated_at"):
            suffix = " ({})".format(v["last_action"]) if v.get("last_action") else ""
            rows.append(("更新", v["updated_at"] + suffix))
        # 表格不设 white-space:pre，长路径按宽度折行，避免出现横向滚动
        table = "".join(
            "<tr><td width='1%' valign='top' style='color:{s};padding-right:14px;white-space:nowrap;'>{k}</td>"
            "<td valign='top' style='word-break:break-all;'>{val}</td></tr>".format(
                s=t("secondary"), k=k, val=self._esc(val)) for k, val in rows)
        parts.append("<table width='100%' cellspacing='0' cellpadding='2'>{}</table>".format(table))
        if v["performer"]:
            if judge_performer(v["performer"]):
                tag = self._tag("黑名单", "bad")
            elif judge_performer_is_good(v["performer"]):
                tag = self._tag("关注", "ok")
            else:
                tag = self._tag("无标签", "tertiary")
            parts.append("<p style='margin-top:6px;'>{}</p>".format(tag))

        if results is not None:
            lines = ["<p style='margin-top:10px;color:{};font-weight:700;'>[ 搜索结果：{} ] 共 {} 条</p>"
                     .format(t("accent"), htmlmod.escape(self._kw), len(results))]
            for i, rec in enumerate(results[:30]):
                fanhao = rec[9] or rec[0]
                grade = rec[11] if rec[11] is not None else "未评"
                lines.append("<p style='margin:0;'>{:>2}. [{}] <a href='pick:{}' style='color:{};text-decoration:none;'>{}</a>"
                             "&nbsp;| {} | 分:{}</p>".format(
                                 i + 1, "✓" if rec[13] else "✗", i, t("link"), htmlmod.escape(fanhao),
                                 htmlmod.escape((rec[4] or "")[:15]), grade))
            if len(results) > 30:
                lines.append("<p>… 还有 {} 条结果</p>".format(len(results) - 30))
            lines.append("<p style='color:{};'>点击番号可选中该视频</p>".format(t("tertiary")))
            parts.append("".join(lines))
        else:
            parts.append(self._stats_html(v))

        if extra:
            parts.append("<p style='margin-top:10px;color:{};font-weight:700;'>{}</p>".format(
                t("warn"), htmlmod.escape(extra)))
        self.info.setHtml("<div style='line-height:150%;color:{fg};'>{body}</div>".format(
            fg=t("fg"), body="".join(parts)))

    def _stats_html(self, v):
        t = theme.s
        out = []
        if v["performer"]:
            try:
                s = lib.performer_stats(v["performer"])
                counts = [c for _, c in s["buckets"]] + [s["below_60"]]
                mx = max(counts) if s["buckets"] else s["below_60"]
                rows = [(lib.band_label(band), cnt, self._band_role(band)) for band, cnt in s["buckets"]]
                if s["below_60"] > 0:
                    rows.append(("60分以下", s["below_60"], "bad"))
                out.append("<hr style='color:{};'/><p style='color:{};font-weight:700;'>[ {} · 演员统计 ]</p>"
                           .format(t("card_border"), t("accent"), htmlmod.escape(v["performer"])))
                out.append(self._bars(rows, mx))
                out.append("<p style='margin:0;'>本地视频 {}部 | 全量视频 {}部</p>".format(s["local"], s["total"]))
            except sqlite3.OperationalError:
                out.append("<hr/><p style='color:{};font-weight:700;'>[ 演员统计 · 数据库繁忙 ]</p>".format(t("accent")))
        try:
            s = lib.global_stats()
            mx = max([c for _, c in s["buckets"]] or [1])
            rows = [(lib.band_label(band), cnt, self._band_role(band)) for band, cnt in s["buckets"]]
            out.append("<hr style='color:{};'/><p style='color:{};font-weight:700;'>[ 全局统计 ]</p>".format(
                t("card_border"), t("accent")))
            out.append("<p style='margin:0;'>本地视频 {} | 未评分 {} | NoZZZ未评分 {}</p>".format(
                s["total"], s["ungraded"], s["nozzz"]))
            out.append(self._bars(rows, mx))
        except Exception:
            pass
        return "".join(out)

    @staticmethod
    def _band_role(band):
        return "ok" if band >= 90 else "ok2" if band >= 80 else "warn" if band >= 70 else "bad"

    def _anchor(self, url):
        if url.scheme() == "pick":
            i = int(url.path())
            if 0 <= i < len(self._search_results):
                self.load(self._search_results[i], "已选中搜索结果")
                self._search_results = []

    def load(self, rec, extra=""):
        self.b.cur_video.update(lib.video_from_record(rec))
        self._search_results = []
        self.show_video(extra)
        self.win.refresh_statusbar()

    # ---- 操作 ----
    def rand(self, include_zzz):
        try:
            rec = lib.random_ungraded(include_zzz)
            if rec is None:
                self.show_video("没有符合条件的视频")
                return
            self.load(rec)
        except Exception as e:
            self.show_video("数据库错误：{}".format(e))

    def play(self):
        v = self.b.cur_video
        if not lib.file_playable(v["path"]):
            lib.mark_path_unreachable(v["key"])
            v["grade"] = 10
            self.show_video("路径不可达，已更新数据库，评分设为 10")
            self.win.refresh_statusbar()
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(v["path"]))

    def _grade_value(self):
        try:
            return int(self.grade.currentText())
        except ValueError:
            self.win.error("错误", "分数必须是整数")
            return None

    def do_grade(self):
        grade = self._grade_value()
        if grade is None:
            return
        v = self.b.cur_video
        if not v["key"]:
            self.show_video("当前没有选中视频")
            return
        hist = self.b.action_history
        hist.push("grade", v["key"], {"grade": v.get("grade", "")})
        self.undo_status.setText("可撤销：评分")
        try:
            lib.set_grade(v["key"], grade)
        except sqlite3.OperationalError as e:
            if "locked" in str(e):
                self.win.error("数据库繁忙", "数据库正被爬取任务占用，请稍后再试")
                self.undo_status.setText("")
                return
            raise
        v["grade"] = grade
        self.show_video("评分完成：{}".format(grade))
        self.win.refresh_statusbar()

    def play_good(self):
        grade = self._grade_value()
        if grade is None:
            return
        try:
            rec = lib.random_graded(grade)
            if rec is None:
                self.show_video("没有 ≥ {} 分的视频".format(grade))
                return
            self.load(rec)
        except Exception as e:
            self.show_video("数据库错误：{}".format(e))

    def delete(self):
        v = self.b.cur_video
        if not v["key"]:
            self.show_video("当前没有选中视频")
            return
        if not self.win.confirm("确认删除", "确定要删除当前视频吗？\n番号：{}\n\n本地文件会被删除，无法恢复。".format(
                v.get("fanhao") or v["key"]), danger=True):
            return
        removed, old = lib.delete_video(v["key"], v["path"])
        self.b.action_history.push("delete", v["key"], old)
        self.undo_status.setText("可撤销：删除（文件不可恢复）")
        self.show_video("已删除文件并更新数据库" if removed else "文件不存在，已更新数据库")
        self.win.refresh_statusbar()

    def undo(self):
        record, err = lib.undo_last(self.b.action_history)
        if not record:
            self.undo_status.setText("无可撤销")
            return
        action, key, old = record["action"], record["key"], record["old_data"]
        if err is not None:
            if "locked" in str(err):
                self.win.error("数据库繁忙", "数据库正被爬取任务占用，请稍后再试")
                self.b._log("[撤销] 失败：数据库锁定")
            else:
                self.b._log("[撤销] 失败：{}".format(err))
            self.undo_status.setText("撤销失败")
            return
        msgs = {
            "grade": "[撤销] 评分已恢复：{} => {}".format(key, old.get("grade", "NULL")),
            "delete": "[撤销] 删除已恢复：{}（路径恢复，但文件已被物理删除）".format(key),
            "black_add": "[撤销] 黑名单已移除：{}".format(old.get("name", "")),
            "black_remove": "[撤销] 黑名单已恢复：{}".format(old.get("name", "")),
            "good_add": "[撤销] 关注已移除：{}".format(old.get("name", "")),
            "good_remove": "[撤销] 关注已恢复：{}".format(old.get("name", "")),
        }
        if action in msgs:
            self.b._log(msgs[action])
        if key == self.b.cur_video.get("key"):
            rec = lib.fetch_video(key)
            if rec:
                self.load(rec, "已撤销：{}".format(action))
        self.undo_status.setText("")
        self.win.refresh_statusbar()

    def toggle(self, list_type, add):
        v = self.b.cur_video
        ok, msg, name = lib.toggle_performer(v["performer"], list_type, add)
        if ok:
            kind = "黑名单" if list_type == "black" else "关注"
            self.b.action_history.push(list_type + "_" + ("add" if add else "remove"), v["key"], {"name": name})
            self.undo_status.setText("可撤销：{}{}".format("+" if add else "-", kind))
        self.b._lists.invalidate()
        self.show_video(msg)
        self.win.refresh_statusbar()

    def do_search(self):
        kw = self.search.text().strip()
        if not kw:
            return
        try:
            results = lib.search_videos(kw, self.search_type.currentText())
        except Exception as e:
            self.b._log("[搜索] 失败：{}".format(e))
            return
        self.search_label.setText("{} 条".format(len(results)) if results else "无结果")
        if not results:
            self.show_video("搜索「{}」无结果".format(kw))
            return
        if len(results) == 1:
            self.load(results[0])
            return
        self._search_results, self._kw = results, kw
        self.show_video(results=results)


class MagnetPage(Page):
    def __init__(self, win):
        super().__init__(win, "磁力生成", "把番号批量转换成磁力链接")
        self.num = Combo([str(i) for i in range(10, 210, 10)], "60", 80)
        self.sort = Combo(["随机", "热度降序", "查看降序", "最新入库"], "随机", 104)
        self.white_only = Toggle("仅关注名单演员", False)
        self.show_info = Toggle("显示影片信息", True)
        self.performer = Field("", 180, placeholder="演员名，留空不限")
        self.mosaic = Combo(["全部", "有码", "无码"], "全部", 80)
        self.min_size = Field("0", 64)

        c1 = self.card("生成条件")
        c1.body.addLayout(hrow("生成数量", self.num, "排序", self.sort, None, self.white_only, self.show_info))
        c1.body.addLayout(hrow("演员搜索", self.performer, "类型", self.mosaic, "最小大小", self.min_size, "GB"))
        self._magnets = []
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(PillButton("生成磁力", "primary", clicked=self.generate))
        bar.addWidget(PillButton("全部关注名单磁力", "normal", clicked=self.generate_whitelist))
        bar.addSpacing(8)
        bar.addWidget(PillButton("复制磁力链接", "ghost", clicked=self.copy))
        bar.addWidget(PillButton("保存到文件", "ghost", clicked=self.save))
        bar.addWidget(PillButton("清空", "ghost", clicked=self.clear))
        bar.addStretch(1)
        c1.body.addLayout(bar)

        c2 = self.card("结果")
        self.result = MonoView("点「生成磁力」后，磁力链接会显示在这里")
        self.result.setMinimumHeight(260)
        self.result.setLineWrapMode(MonoView.LineWrapMode.WidgetWidth)
        c2.body.addWidget(self.result)
        self.add_stretch()

    def generate(self):
        try:
            num = int(self.num.currentText())
        except ValueError:
            self.win.error("错误", "数量必须是整数")
            return
        try:
            min_size = float(self.min_size.text())
        except ValueError:
            min_size = 0
        try:
            rows, s = mag.generate(num, self.sort.currentText(), self.mosaic.currentText(),
                                   self.performer.text().strip(), min_size, self.white_only.isChecked(),
                                   self.b._lists)
            self._show(rows)
            self.b._log("[磁力] 查询到 {} 条，黑名单过滤 {} 条，非关注名单过滤 {} 条，最终 {} 条".format(
                s["fetched"], s["skipped_blacklist"], s["skipped_white"], s["final"]))
        except Exception as e:
            self.b._log("[磁力] 生成失败：{}".format(e))

    def generate_whitelist(self):
        self.b._lists.invalidate()      # 强制重读名单，刚加的关注立即生效
        try:
            rows, s = mag.generate_whitelist(self.b._lists)
            self._show(rows)
            self.b._log("[关注名单磁力] 共 {} 条记录，黑名单过滤 {} 条，非关注名单过滤 {} 条，最终 {} 条".format(
                s["fetched"], s["skipped_blacklist"], s["skipped_not_white"], s["final"]))
        except Exception as e:
            self.b._log("[关注名单磁力] 生成失败：{}".format(e))

    def _show(self, rows):
        self._magnets = mag.magnets_only(rows)
        self.result.set_text(mag.render(rows, self.show_info.isChecked()))

    def copy(self):
        magnets = self._magnets or mag.extract_magnets(self.result.toPlainText())
        if magnets:
            QApplication.clipboard().setText("\n".join(magnets))
            self.win.toast("已复制 {} 条磁力链接".format(len(magnets)))

    def save(self):
        text = self.result.toPlainText().strip()
        if not text:
            self.win.toast("没有内容可保存")
            return
        path = self.win.pick_save("保存磁力链接", "magnet-{}.txt".format(time.strftime("%Y-%m-%d")),
                                  "文本文件 (*.txt)")
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                self.b._log("[磁力] 已保存到：{}".format(path))
                self.win.toast("已保存")
            except Exception as e:
                self.win.error("保存失败", str(e))

    def clear(self):
        self.result.clear()
        self._magnets = []
