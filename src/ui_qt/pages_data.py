# -*- coding: utf-8 -*-
"""「数据」分组里的数据库管理。"""
import time

from PySide6.QtWidgets import QTextEdit

from src.core import db as core_db
from src.core import library as lib

from .htmlutil import bars, metrics, section
from .pages_crawl import Page
from .theme import font, theme
from .widgets import Field, PillButton, hrow


class DbPage(Page):
    def __init__(self, win):
        super().__init__(win, "数据库管理", "查询、统计、去重与批量维护 syaA.db")
        c = self.cfg
        self.path_115 = Field(c("db_115_path", "Z:/115open/Hp/"), 380)
        self.view = QTextEdit()
        self.view.setReadOnly(True)
        self.view.setFont(font(12, mono=True))
        self.view.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.view.setMinimumHeight(240)
        self._html = None
        theme.register(self)
        self.view.setPlainText("点「查看统计」生成数据库概览")

        c1 = self.card("概览")
        c1.body.addLayout(hrow(PillButton("查看统计", "primary", clicked=self.show_stats)))
        c1.body.addWidget(self.view)

        c2 = self.card("同步与校验", "扫描 115 网盘目录，把本地文件与数据库记录对上")
        c2.body.addLayout(hrow("115 路径", self.path_115,
                               PillButton("刷新 115 文件到数据库", "normal", clicked=self.check_115),
                               PillButton("校验番号格式", "normal", clicked=self.check_designation),
                               PillButton("外部视频入库", "normal", clicked=self.other_video)))

        c3 = self.card("批量维护", "以下操作会直接修改数据库，执行前需要确认")
        c3.body.addLayout(hrow(PillButton("清理无效路径", "danger", clicked=self.clean_paths,
                                          tip="把磁盘上已不存在的文件路径清空"),
                               PillButton("去重无码版本", "danger", clicked=self.dedupe,
                                          tip="同一番号的无码记录只保留一条"),
                               PillButton("导出 JSON", "normal", clicked=self.export_json),
                               PillButton("导入 JSON", "normal", clicked=self.import_json),
                               PillButton("从 MySQL 迁移", "danger", clicked=self.migrate,
                                          tip="会先清空当前 SQLite 里的全部记录")))
        # 概览卡片占满剩余高度，内容多时在卡片内部滚动，整页不用滚动
        self.body.setStretchFactor(c1, 1)
        self.body.setStretchFactor(c2, 0)
        self.body.setStretchFactor(c3, 0)

    # ---- 渲染 ----
    def restyle(self):
        # HTML 里的颜色是生成时写死的，切换主题后必须用新配色重新生成
        if self._html is not None:
            self._render()

    def _render(self):
        try:
            stats, grade_dist, top, graded_local = core_db.collect_db_stats()
        except Exception as e:
            self.b._log("统计查询失败：{}".format(e))
            return
        total_mosaic = stats["mosaic_yes"] + stats["mosaic_no"]
        parts = [metrics([
            (stats["total"], "全量视频", None), (stats["local"], "本地视频", None),
            (graded_local, "已评分", "ok"), (stats["ungraded"], "未评分", "warn"),
            (stats["has_magnet"], "有磁力", "info"), (stats["blacklist"], "黑名单", "bad"),
            (stats["whitelist"], "关注", "ok")])]
        if total_mosaic > 0:
            parts.append(section("码制比例"))
            parts.append(bars([("有码", stats["mosaic_yes"], "info"), ("无码", stats["mosaic_no"], "ok")],
                              max(total_mosaic, 1), width=240))
        buckets, below = {}, 0
        for g, cnt in grade_dist:
            if g < 60:
                below += cnt
            else:
                band = (g // 10) * 10
                buckets[band] = buckets.get(band, 0) + cnt
        if buckets or below:
            parts.append(section("评分分布（本地已评分）"))
            rows = [(lib.band_label(b), n, "ok" if b >= 90 else "ok2" if b >= 80 else "warn" if b >= 70 else "bad")
                    for b, n in sorted(buckets.items(), reverse=True)]
            if below:
                rows.append(("60分以下", below, "bad"))
            mx = max(n for _, n, _ in rows)
            parts.append(bars(rows, mx, width=240))
        if top:
            parts.append(section("TOP 15 演员（按视频数量）"))
            mx = top[0][1] or 1
            parts.append(bars([("{:>2}. {}".format(i + 1, (core_db._clean_performer(name) or "?")[:12]), n, "info")
                               for i, (name, n) in enumerate(top)], mx, width=220))
        parts.append("<p style='color:{};margin-top:16px;'>生成时间：{}</p>".format(
            theme.s("tertiary"), time.strftime("%Y-%m-%d %H:%M:%S")))
        self._html = "<div style='line-height:150%;color:{};'>{}</div>".format(theme.s("fg"), "".join(parts))
        self.view.setHtml(self._html)

    def show_stats(self):
        self._render()

    # ---- 操作 ----
    def check_115(self):
        path = self.path_115.text().strip()
        if not path:
            self.win.error("错误", "请输入 115 路径")
            return
        self.b._log("开始扫描 115 文件：{}".format(path))
        self.win.run(self.b._check_115_worker, path)

    def check_designation(self):
        self.b._log("开始校验番号格式...")
        self.win.run(core_db.check_designation, self.b._log)

    def other_video(self):
        path = self.path_115.text().strip()
        if not path:
            self.win.error("错误", "请输入路径")
            return
        self.b._log("开始扫描外部视频：{}".format(path))
        self.win.run(core_db.other_video_scan, self.b._log, path)

    def clean_paths(self):
        # 难以恢复的操作必须二次确认，并说清影响范围
        if not self.win.confirm(
                "确认清理无效路径",
                "将扫描所有带本地路径的记录，把磁盘上已不存在的文件路径清空。\n\n"
                "影响：这些记录会失去本地路径，重新下载后才能恢复关联。\n"
                "此操作直接修改数据库，不可撤销。\n\n确定继续？", danger=True):
            self.b._log("已取消：清理无效路径")
            return
        self.b._log("开始清理无效路径...")
        self.win.run(core_db.clean_invalid_paths, self.b._log)

    def dedupe(self):
        if not self.win.confirm(
                "确认去重无码版本",
                "将扫描所有「无码」记录，同一番号只保留一条，其余标记为重复。\n\n"
                "影响：被标记的记录会失去本地路径关联，需要重新下载。\n"
                "此操作直接修改数据库，不可撤销。\n\n确定继续？", danger=True):
            self.b._log("已取消：去重无码版本")
            return
        self.b._log("开始去重无码版本...")
        self.win.run(core_db.dedupe_uncensored, self.b._log)

    def export_json(self):
        path = self.win.pick_save("导出 JSON", "syaA_export_{}.json".format(time.strftime("%Y%m%d_%H%M%S")),
                                  "JSON 文件 (*.json)")
        if path:
            self.b._log("开始导出 JSON：{}".format(path))
            self.win.run(core_db.export_json, self.b._log, path)

    def import_json(self):
        path = self.win.pick_open("导入 JSON", "JSON 文件 (*.json);;所有文件 (*)")
        if path:
            self.b._log("开始导入 JSON：{}".format(path))
            self.win.run(core_db.import_json, self.b._log, path)

    def migrate(self):
        try:
            con = core_db.get_db_conn()
            cnt = con.execute("SELECT count(*) FROM av").fetchone()[0]
            con.close()
        except Exception:
            cnt = 0
        if cnt > 0 and not self.win.confirm(
                "确认迁移",
                "当前 SQLite 数据库已有 {} 条 av 记录。\n迁移前会先清空这些数据，且无法恢复。\n\n确定继续吗？".format(cnt),
                danger=True):
            return
        self.b._log("开始从 MySQL 迁移数据到 SQLite...")
        self.win.run(core_db.migrate_mysql, self.b._log)
