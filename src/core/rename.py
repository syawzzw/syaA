# -*- coding: utf-8 -*-
"""照片重命名（调用外源模块 rename_core）：预览与执行。

不依赖 Tk。两个 worker 在后台线程运行，经 app._post 把结果交回界面线程。
"""
from .tools import rename_core_mod


def rename_preview_worker(app, path, only_gps):
    app._progress_start("rename", "扫描目录中…")
    try:
        def cb(cur, total, action, fname):
            # 进度条逐个文件刷新
            app._progress_update("rename", cur=cur, total=total,
                                  text="{} {}".format(action, fname))
            # 日志按时间节流：Z 盘一个文件可能读 30 秒，按条数节流会长时间静默
            app._log_throttled(
                "rn_scan",
                "[重命名扫描] {}/{} {}".format(cur, total, fname), 1.0)

        plan, skipped = rename_core_mod.build_rename_plan(path, only_gps=only_gps, progress_cb=cb)
        app._progress_finish(
            "rename", "扫描完成：{} 个待重命名".format(len(plan)))
        app._post(lambda: app._show_rename_plan(plan, skipped))
    except Exception as e:
        app._log("照片重命名预览失败：{}".format(e))
        app._progress_finish("rename", "预览失败")
        app._post(lambda: app.rename_status.configure(text="预览失败"))


def rename_exec_worker(app, plan):
    results = {}
    app._progress_start("rename", "执行中…")

    def cb(cur, total, action, fname, ok, detail):
        state = ("完成", "done") if ok is True else (("失败", "fail") if ok is False else ("跳过", "skip"))
        results[fname] = state
        # 写进共享表，主线程 120ms 内把这一行刷成绿/红（逐行可见，不等全部结束）
        with app._prog_lock:
            app._rename_live[fname] = state
        app._progress_update("rename", cur=cur, total=total, text=fname)
        label = "完成" if ok is True else ("失败" if ok is False else "跳过")
        app._log_throttled(
            "rn_exec",
            "[重命名执行] {}/{} {} {}".format(cur, total, label, fname), 1.0)

    try:
        success, skipped, failed = rename_core_mod.execute_rename(plan, progress_cb=cb)
        app._progress_finish(
            "rename", "完成：成功 {}，跳过 {}，失败 {}".format(success, skipped, failed))
        app._post(lambda: app._rename_exec_done(results, success, skipped, failed))
    except Exception as e:
        app._log("照片重命名执行失败：{}".format(e))
        app._progress_finish("rename", "执行失败")
        app._post(lambda: app.rename_status.configure(text="执行失败"))
