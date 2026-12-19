# -*- coding: utf-8 -*-
"""「媒体」里的照片重命名、拍平目录，与「数据」里的文件整理。"""
import os

from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QTreeWidgetItem

from src.core import files as core_files
from src.core.tools import HAS_RENAME_CORE, RENAME_CORE_ERR

from .pages_crawl import Page
from .widgets import Field, Hint, MonoView, PillButton, ProgressRow, Tree, Toggle, Txt, hrow, pick_dir


class RenamePage(Page):
    COLS = ("状态", "原文件名", "新文件名", "拍摄时间", "位置", "时间来源")
    WIDTHS = (72, 230, 270, 150, 190, 110)

    def __init__(self, win):
        super().__init__(win, "照片重命名", "按拍摄时间归档到「年-月」目录，重名自动加后缀")
        c = self.cfg
        self.path = Field(c("rename_path", ""), 420, placeholder="选择要整理的目录")
        self.only_gps = Toggle("只处理有 GPS 的文件", False)
        self.status = Txt("就绪", "secondary")
        self.b.rename_status.bind(self.status)

        c1 = self.card("目标目录", "只扫描该目录第一层的文件")
        c1.body.addLayout(hrow("目标目录", self.path,
                               PillButton("浏览…", "ghost", size="small", clicked=self.browse)))
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_preview = PillButton("预览方案", "primary", clicked=self.preview)
        self.btn_exec = PillButton("执行重命名", "normal", clicked=self.execute)
        self.btn_exec.setEnabled(False)
        bar.addWidget(self.btn_preview)
        bar.addWidget(self.btn_exec)
        bar.addSpacing(10)
        bar.addWidget(self.only_gps)
        bar.addStretch(1)
        bar.addWidget(self.status)
        c1.body.addLayout(bar)
        self.row = ProgressRow("rename")
        win.progress_rows["rename"] = self.row
        c1.body.addWidget(self.row)
        c1.body.addWidget(Hint("Z 盘等网盘上单个文件可能要读几十秒，进度条会持续显示「正在跑」。"))

        c2 = self.card("重命名方案", "预览后逐行列出；执行时状态逐行更新")
        self.tree = Tree(self.COLS, self.WIDTHS)
        self.tree.setMinimumHeight(280)
        self.tree.setWordWrap(False)
        # 两个文件名列随窗口等比拉伸，其余列按内容自适应，避免出现横向滚动条
        hdr = self.tree.header()
        for col in (1, 2):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        for col in (0, 3, 4, 5):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        c2.body.addWidget(self.tree)
        self.add_stretch()
        self._row_by_name = {}

    def browse(self):
        path = pick_dir(self.win, "选择目标目录")
        if path:
            self.path.setText(path)

    def _get_path(self):
        if not HAS_RENAME_CORE:
            self.win.error("模块缺失", "照片重命名模块加载失败：{}".format(RENAME_CORE_ERR))
            return None
        path = self.path.text().strip()
        if not path or not os.path.isdir(path):
            self.win.error("错误", "请选择有效目录")
            return None
        self.b.config["rename_path"] = path
        self.win.save_config()
        return path

    def preview(self):
        path = self._get_path()
        if path is None:
            return
        self.b._log("照片重命名预览：{}".format(path))
        self.win.run(self.b._rename_preview_worker, path, self.only_gps.isChecked())

    def execute(self):
        if not self.b._rename_plan:
            self.win.info("提示", "请先执行「预览方案」")
            return
        n = len(self.b._rename_plan)
        if not self.win.confirm("确认执行", "将对 {} 个文件执行重命名（按 年-月 建子目录归档）。\n确认执行？".format(n)):
            return
        plan = list(self.b._rename_plan)
        self.status.setText("执行中…")
        self.b._log("开始执行照片重命名，共 {} 个文件".format(len(plan)))
        self.btn_exec.setEnabled(False)
        self.win.run(self.b._rename_exec_worker, plan)

    # ---- 后台任务回调（主线程）----
    def on_plan(self, plan, skipped):
        self.b._rename_plan = plan
        with self.b._prog_lock:
            self.b._rename_live.clear()
        self._row_by_name = {}
        self.tree.clear()
        for item in plan:
            it = QTreeWidgetItem(["待重命名", item["old_name"],
                                  "{}\\{}".format(item["year_month"], item["new_name"]),
                                  item["datetime"], item["location"] or "", item["source"]])
            self.tree.addTopLevelItem(it)
            self._row_by_name[item["old_name"]] = it
            self.tree.set_row_color(it, "tertiary")
        msg = "共 {} 个待重命名".format(len(plan))
        if skipped:
            msg += "，{} 个因无 GPS 跳过".format(len(skipped))
        self.status.setText(msg)
        self.btn_exec.setEnabled(bool(plan))
        self.b._log("照片重命名预览完成：" + msg)

    def _paint(self, item, state, tag):
        item.setText(0, state)
        self.tree.set_row_color(item, {"done": "ok", "fail": "bad", "skip": "warn"}.get(tag, "fg"))

    def apply_live(self, mapping):
        """执行过程中逐行刷新状态：mapping = {原文件名: (状态文字, 标签)}"""
        for name, (state, tag) in mapping.items():
            it = self._row_by_name.get(name)
            if it is not None:
                self._paint(it, state, tag)
                self.tree.scrollToItem(it)

    def on_done(self, results, success, skipped, failed):
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            name = it.text(1)
            if name in results:
                self._paint(it, *results[name])
        msg = "完成：成功 {}，已是最新 {}，失败 {}".format(success, skipped, failed)
        self.status.setText(msg)
        self.btn_exec.setEnabled(bool(self.b._rename_plan))
        self.b._log(msg)


class FlattenPage(Page):
    def __init__(self, win):
        super().__init__(win, "拍平目录", "把子目录里的照片 / 视频移到顶层，并删除空目录")
        c = self.cfg
        self.path = Field(c("flatten_path", ""), 420, placeholder="选择要拍平的目录")
        self.btn_exec = PillButton("执行", "normal", clicked=self.execute)
        self.btn_exec.setEnabled(False)

        c1 = self.card("目标目录")
        c1.body.addLayout(hrow("目标目录", self.path,
                               PillButton("浏览…", "ghost", size="small", clicked=self.browse)))
        c1.body.addLayout(hrow(PillButton("预览方案", "primary", clicked=self.preview), self.btn_exec))
        c1.body.addWidget(Hint("目标目录下所有子目录的照片 / 视频移到顶层；重名自动加 _1 后缀；移完删除空目录；"
                                "跳过白名单目录。"))
        self.row = ProgressRow("flatten")
        win.progress_rows["flatten"] = self.row
        c1.body.addWidget(self.row)

        c2 = self.card("执行记录", "预览与执行过程中的输出")
        self.result = MonoView("点「预览方案」查看将要移动的文件", mono=True)
        self.result.setMinimumHeight(220)
        self.result.setLineWrapMode(MonoView.LineWrapMode.WidgetWidth)
        c2.body.addWidget(self.result)
        win.mirrors["flatten"] = self.result
        self.add_stretch()
        self._plan = None

    def browse(self):
        path = pick_dir(self.win, "选择目标目录")
        if path:
            self.path.setText(path)

    def _get_path(self):
        path = self.path.text().strip()
        if not path:
            self.win.error("错误", "请选择目标目录")
            return None
        if not os.path.isdir(path):
            self.win.error("错误", "目录不存在：{}".format(path))
            return None
        self.b.config["flatten_path"] = path
        self.win.save_config()
        return path

    def preview(self):
        path = self._get_path()
        if path is None:
            return
        self.result.clear()
        self.b._log("拍平方案预览：{}".format(path))
        self.win.run(self.b._flatten_preview_worker, path)

    def execute(self):
        path = self._get_path()
        if path is None:
            return
        n = len(self._plan[0]) if self._plan else 0
        if not self.win.confirm(
                "确认执行",
                "将把目标目录下 {} 个文件移动到顶层目录：\n{}\n\n移完会删除 {} 个空目录。\n确认执行？".format(
                    n, path, len(self._plan[1]) if self._plan else 0), danger=True):
            return
        self.result.clear()
        self.b._log("拍平方案执行：{}".format(path))
        self.btn_exec.setEnabled(False)
        self.win.run(self.b._flatten_execute_worker, path)

    def on_plan(self, path, moves, empty_dirs, top_cnt=0):
        """预览结果：既弹窗列出明细，也写进「执行记录」区。"""
        self._plan = (moves, empty_dirs)
        renamed = sum(1 for _, _, note in moves if note == "重名改名")
        lines = ["目录：{}".format(path),
                "移动文件 {} 个（重名改名 {} 个）| 删除空目录 {} 个".format(len(moves), renamed, len(empty_dirs))]
        if top_cnt > 0:
            lines.append("顶层已有 {} 个照片 / 视频保持不动".format(top_cnt))
        for src, dst, note in moves:
            lines.append("{} {} => {}".format("[改名]" if note == "重名改名" else "[移动]", src, dst))
        for d in empty_dirs:
            lines.append("[删目录] {}".format(d))
        text = "\n".join(lines)
        self.result.set_text(text + "\n")
        self.btn_exec.setEnabled(bool(moves) or bool(empty_dirs))
        self.win.show_list_dialog("拍平方案预览", lines[0], lines[1:], width=900, height=560)


class FilePage(Page):
    """文件整理：清理、搬运、高分收集。"""

    def __init__(self, win):
        super().__init__(win, "文件整理", "按关键词或评分清理文件，高分收集与搬运")
        c = self.cfg

        c0 = self.card("操作路径", "清理与搬运共用的源目录")
        self.file_path = Field(c("file_path", ""), 440)
        c0.body.addLayout(hrow("操作路径", self.file_path,
                               PillButton("浏览…", "ghost", size="small", clicked=lambda: self._browse(self.file_path))))

        c1 = self.card("清理", "按规则删除文件与文件夹。这些都是不可恢复的操作，请先确认路径。")
        self.small_mb = Field(c("small_file_mb", "50"), 80)
        self.low_grade = Field(c("low_grade_val", "50"), 80)
        self.keyword = Field(c("keyword_val", ""), 200)
        c1.body.addLayout(hrow("小文件阈值 (MB)", self.small_mb, "低分阈值", self.low_grade,
                               None, "关键词", self.keyword))
        row1 = hrow(PillButton("删除垃圾文件", "danger", clicked=lambda: self.run("garbage")),
                    PillButton("删除空文件夹", "danger", clicked=lambda: self.run("empty")),
                    PillButton("删除小文件", "danger", clicked=lambda: self.run("small")))
        row2 = hrow(PillButton("删除低分视频", "danger", clicked=lambda: self.run("lowgrade")),
                    PillButton("删除黑名单演员视频", "danger", clicked=lambda: self.run("black")),
                    PillButton("关键词删除", "danger", clicked=lambda: self.run("keyword")))
        c1.body.addLayout(row1)
        c1.body.addLayout(row2)

        c2 = self.card("搬运到目标目录", "云下载 → Hp 的整备动作")
        self.dst_path = Field(c("file_dst_path", ""), 440)
        c2.body.addLayout(hrow("目标路径", self.dst_path,
                               PillButton("浏览…", "ghost", size="small", clicked=lambda: self._browse(self.dst_path))))
        c2.body.addLayout(hrow(PillButton("一键整理流水线（云下载 ⇒ Hp）", "primary",
                                          clicked=lambda: self.run("pipeline")),
                               PillButton("搬运视频", "normal", clicked=lambda: self.run("move")),
                               PillButton("重命名视频", "normal", clicked=lambda: self.run("rename"))))

        c3 = self.card("高分收集", "按评分把视频集中到收藏目录（先预览，确认后再执行）")
        self.collect_grade = Field(c("collect_grade", "90"), 80)
        self.collect_dst = Field(c("collect_dst_path", ""), 400)
        c3.body.addLayout(hrow("高分阈值", self.collect_grade, "收集到", self.collect_dst,
                               PillButton("浏览…", "ghost", size="small",
                                          clicked=lambda: self._browse(self.collect_dst)),
                               None,
                               PillButton("预览高分收集", "primary", clicked=lambda: self.run("collect_preview"))))

    def _browse(self, field):
        path = pick_dir(self.win, "选择目录")
        if path:
            field.setText(path)

    def run(self, task):
        src = self.file_path.text().strip()
        dst = self.dst_path.text().strip()
        b = self.b
        if task == "pipeline":
            b._log("开始一键整理流水线...")
            self.win.run(b._pipeline_worker, src, dst)
            return
        if task == "collect_preview":
            try:
                grade = int(self.collect_grade.text())
            except ValueError:
                self.win.error("错误", "分数阈值必须是整数")
                return
            dst = self.collect_dst.text().strip()
            if not dst:
                self.win.error("错误", "请输入收集目标路径")
                return
            b._log("正在预览高分收集（≥{} 分）=> {}...".format(grade, dst))
            self.win.run(b._collect_preview_worker, grade, dst)
            return
        if not src and task not in ("black", "keyword"):
            self.win.error("错误", "请输入路径")
            return
        if task == "garbage":
            b._log("开始删除垃圾文件：{}".format(src))
            self.win.run(core_files.delete_garbage, b._log, src)
        elif task == "empty":
            b._log("开始删除空文件夹：{}".format(src))
            self.win.run(core_files.delete_empty, b._log, src)
        elif task == "small":
            try:
                mb = int(self.small_mb.text())
            except ValueError:
                self.win.error("错误", "阈值必须是整数")
                return
            b._log("开始删除小文件（<{}MB）：{}".format(mb, src))
            self.win.run(core_files.delete_small, b._log, src, mb)
        elif task == "rename":
            b._log("开始重命名：{}".format(src))
            self.win.run(core_files.rename_records, b._log, src)
        elif task == "move":
            if not dst:
                self.win.error("错误", "请输入目标路径")
                return
            b._log("开始搬运：{} => {}".format(src, dst))
            self.win.run(core_files.move_records, b._log, src, dst)
        elif task == "black":
            b._log("开始删除黑名单演员视频...")
            self.win.run(core_files.delete_black, b._log)
        elif task == "lowgrade":
            try:
                grade = int(self.low_grade.text())
            except ValueError:
                self.win.error("错误", "分数必须是整数")
                return
            b._log("开始删除低分视频（<={} 分）...".format(grade))
            self.win.run(core_files.delete_lowgrade, b._log, grade)
        elif task == "keyword":
            kw = self.keyword.text().strip()
            if not kw:
                self.win.error("错误", "请输入关键词")
                return
            b._log("开始关键词删除：{}".format(kw))
            self.win.run(core_files.delete_keyword, b._log, kw)

    def on_collect_preview(self, grade, dst_path, actions, db_rows):
        """高分收集预览：只列出真正会执行的动作，跳过项汇总成一行。"""
        exec_actions = [a for a in actions if a["type"] != "跳过"]
        skips = [a for a in actions if a["type"] == "跳过"]
        reasons = {}
        for a in skips:
            r = a.get("detail") or "跳过"
            reasons[r] = reasons.get(r, 0) + 1
        counts = {}
        for a in exec_actions:
            counts[a["type"]] = counts.get(a["type"], 0) + 1
        label = {"同盘移动": "同盘移动（源文件移走）", "跨盘复制": "跨盘复制（源文件保留）",
                 "评分变更": "评分变更", "降级移回": "降级移回"}
        summary = "阈值：≥{} 分 | 目标：{} | 待执行 {} 条".format(grade, dst_path, len(exec_actions))
        for t in ("同盘移动", "跨盘复制", "评分变更", "降级移回"):
            if t in counts:
                summary += " | {}：{}".format(label[t], counts[t])
        if skips:
            summary += "\n另有 {} 条跳过不处理（{}）".format(
                len(skips), "、".join("{} {}".format(r, n) for r, n in sorted(reasons.items(), key=lambda kv: -kv[1])))
        warnings = []
        if counts.get("同盘移动", 0):
            warnings.append("⚠ 同盘移动：源目录文件将移走，数据库路径将更新到新位置")
        if counts.get("降级移回", 0):
            warnings.append("⚠ 降级移回：评分低于阈值的文件将移回原始目录")
        rows = []
        for a in exec_actions:
            rows.append([a["type"], a["numbers_name"], str(a["grade"]), a["detail"],
                         "..." + a["src"][-57:] if len(a["src"]) > 60 else a["src"],
                         "..." + a["dst"][-57:] if len(a["dst"]) > 60 else a["dst"]])
        if not exec_actions:
            self.b._log("高分收集预览：没有需要执行的操作（{} 条全部跳过）".format(len(skips)))
            self.win.show_list_dialog("高分收集预览（≥{} 分）".format(grade), summary,
                                       ["没有需要执行的操作：{} 条全部为跳过，无需确认".format(len(skips))],
                                       columns=None)
            return
        ok = self.win.show_list_dialog(
            "高分收集预览（≥{} 分）".format(grade), summary, rows,
            columns=("操作", "番号", "评分", "说明", "来源", "目标"),
            widths=(90, 130, 60, 220, 240, 240), warnings=warnings, confirm_text="确认执行")
        if ok:
            self.b._log("用户确认，开始高分收集（≥{} 分）=> {}（同盘将移动文件并更新数据库路径）...".format(grade, dst_path))
            self.win.run(self.b._collect_highgrade_worker, grade, dst_path)
        else:
            self.b._log("高分收集已取消")
