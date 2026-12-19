# -*- coding: utf-8 -*-
"""界面宿主：后台任务（src/core 里的 worker）唯一能接触到的对象。

worker 通过这里的 ``_log``、``_post``、进度回调和少量状态变量与外界通信，
不认识任何界面框架。Qt 主窗口创建一个 AppBridge，把 ``on_post`` 接到主线程即可。

线程约定：
- ``_log`` / ``_progress_*`` 只写队列和加锁的共享字典，可以在任何线程调用。
- ``_post(fn)`` 把 ``fn`` 投递到主线程执行。
- worker 读取输入框的值时走 ``Var.get()``，读到的是主线程缓存的字符串，不跨线程碰控件。
"""
import queue
import threading
import time

from src.core import db as core_db
from src.core import files as core_files
from src.core import library as core_library
from src.core import media as core_media
from src.core import rename as core_rename
from src.core.config import load_config
from src.core.crawler import book as crawler_book
from src.core.crawler import forum as crawler_forum


class Var:
    """给 worker 用的输入框替身：get() 读主线程缓存的值，set() 投递到主线程。"""

    def __init__(self, bridge, value=""):
        self._bridge = bridge
        self._value = value

    def bind(self, widget):
        """与一个 Qt 输入框绑定：界面上的改动同步到缓存。主线程调用。"""
        self._value = widget.text()
        widget.textChanged.connect(self._store)
        self._widget = widget

    def bind_toggle(self, toggle):
        """与一个拨动开关绑定，get() 返回布尔值。主线程调用。"""
        self._value = toggle.isChecked()
        toggle.toggled.connect(self._store)
        self._toggle = toggle

    def _store(self, value):
        self._value = value

    def get(self):
        return self._value

    def set(self, value):
        self._bridge._post(lambda: self._widget.setText(value))

    def delete(self, _first, _last):      # 兼容 tk.Entry 的写法
        self._bridge._post(self._widget.clear)

    def insert(self, _index, value):
        self._bridge._post(lambda: self._widget.setText(value))


class StatusVar:
    """给 worker 用的状态文字替身：configure(text=...) 投递到主线程。"""

    def __init__(self, bridge):
        self._bridge = bridge
        self._widget = None

    def bind(self, widget):
        """与一个显示状态的标签绑定。主线程调用。"""
        self._widget = widget

    def _text(self):
        return self._widget.text() if self._widget is not None else ""

    def configure(self, text=""):
        self._bridge._post(lambda: self._widget.setText(text))

    def set(self, text):
        self.configure(text)

    def get(self):
        return self._text()


class AppBridge:
    """后台任务的宿主。"""

    def __init__(self):
        self.config = load_config()
        self.on_post = None                      # 由主窗口设置：fn() 通知主线程来排空积压的操作
        import collections
        self._pending = collections.deque()
        self._pending_lock = threading.Lock()

        # ---- 当前视频与操作历史（播放视频页）----
        self.cur_video = {"key": "", "path": "", "fanhao": "", "performer": "",
                          "video_name": "", "mosaic": "", "grade": ""}
        self.action_history = core_db.ActionHistory(max_size=50)
        self._lists = core_library.ListCache(ttl=30)   # 黑名单 / 关注名单缓存

        # ---- 日志：子线程写队列，主线程读取；文件写盘攒批 ----
        self.log_queue = queue.Queue()
        self._logfile_buf = []
        self._logfile_lock = threading.Lock()
        self._logfile_last = 0.0
        self._throttle = {}

        # ---- 实时进度：worker 只写 _progress_state（加锁），主线程读取并渲染 ----
        self._progress_state = {}
        self._prog_lock = threading.Lock()
        self._prog_seq = 0          # 全局递增序号，避免同一任务第二次运行时序号归零
        self._rename_live = {}      # 照片重命名执行时，worker 把已完成的行写在这里
        self._rename_plan = []

        # ---- 论坛爬取状态 ----
        self.crawl_running = False
        self._crawl_live = False        # 爬取期间把实时日志同步镜像到进度卡片
        self.crawl_stats = {}
        self._crawl_processed = 0
        self._crawl_total = 0
        self._crawl_processed_lock = threading.Lock()
        self._crawl_stop_reason = ""
        self._crawl_verify_post_id = None
        self._crawled_lock = threading.Lock()
        self._offline_dl_lock = threading.Lock()
        self._check_115_count = 0

        # Cookie 失效判定（连续遇到登录页才判定，窗口内有成功则不判定）
        self._cookie_invalid_count = 0
        self._cookie_invalid_lock = threading.Lock()
        self._cookie_invalid_threshold = 3
        self._last_success_time = 0
        self._last_success_time_lock = threading.Lock()
        self._cookie_invalid_window = 10
        # 反爬验证页连续计数，与 Cookie 失效分开统计
        self._safe_page_count = 0
        self._safe_page_lock = threading.Lock()
        self._safe_page_threshold = 15
        # 网络熔断：连续多次请求异常说明站点当前不可达，自动停止
        self._net_fail_count = 0
        self._net_fail_lock = threading.Lock()
        self._net_fail_threshold = 20

        # ---- 小说爬取状态 ----
        self.book_running = False
        self.book_stats = {"success": 0, "empty": 0, "fail": 0, "retry_ok": 0, "skip": 0}
        self._book_processed = 0
        self._book_total = 0

        # ---- 下载 / 重命名 ----
        self._douyin_proc = None

        # ---- worker 会读写的输入项（由主窗口绑定到真实控件）----
        self.cookie_path = Var(self, self.config.get("cookie_path", ""))
        self.base_url = Var(self, self.config.get("base_url", ""))
        self.crawl_allow_uc = Var(self, False)
        self.bili_status = StatusVar(self)
        self.douyin_status = StatusVar(self)
        self.rename_status = StatusVar(self)

    # --------------------------------------------------------
    #  线程与主线程回调
    # --------------------------------------------------------
    def _post(self, fn):
        """把一个界面操作投递给主线程执行（可在任何线程调用）。"""
        with self._pending_lock:
            self._pending.append(fn)
        if self.on_post is not None:
            self.on_post()

    def drain(self):
        """主线程调用：按顺序执行积压的界面操作。单个回调出错不影响其余回调。"""
        while True:
            with self._pending_lock:
                if not self._pending:
                    return
                fn = self._pending.popleft()
            try:
                fn()
            except Exception as e:
                self._log("[界面回调] 执行失败：{}".format(e))

    def _run_in_thread(self, func, *args):
        """在子线程里运行，不阻塞界面。"""
        t = threading.Thread(target=func, args=args, daemon=True)
        t.start()
        return t

    # --------------------------------------------------------
    #  日志
    # --------------------------------------------------------
    def _log(self, msg):
        """线程安全的日志：进队列等界面读取；文件写盘攒批，避免每条都开关文件。"""
        line = "[{}] {}".format(time.strftime("%H:%M:%S"), msg)
        self.log_queue.put(line)
        with self._logfile_lock:
            self._logfile_buf.append("[{}] {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S"), msg))
            need_flush = (len(self._logfile_buf) >= 30 or time.time() - self._logfile_last >= 2)
        if need_flush:
            self._log_flush()

    def _log_throttled(self, key, msg, interval=0.8):
        """同一 key 最多每 interval 秒输出一条；返回本次是否真的输出了。"""
        now = time.time()
        if now - self._throttle.get(key, 0) < interval:
            return False
        self._throttle[key] = now
        self._log(msg)
        return True

    def _log_flush(self):
        """把攒着的日志一次写盘。"""
        with self._logfile_lock:
            if not self._logfile_buf:
                return
            buf, self._logfile_buf = self._logfile_buf, []
            self._logfile_last = time.time()
        try:
            import os
            os.makedirs("./output/log", exist_ok=True)
            with open("./output/log/{}.txt".format(time.strftime("%Y-%m-%d")), "a", encoding="utf-8") as f:
                f.writelines(buf)
        except Exception:
            pass

    def log_flush_if_idle(self, max_age=2.0):
        """主线程定时调用：积压超过 max_age 秒的日志落盘。"""
        with self._logfile_lock:
            pending = bool(self._logfile_buf) and (time.time() - self._logfile_last >= max_age)
        if pending:
            self._log_flush()

    # --------------------------------------------------------
    #  实时进度（worker 调用，只改共享字典，不碰界面）
    # --------------------------------------------------------
    def _progress_start(self, key, text="扫描中…"):
        """任务开始：进入运行态，总量未知时界面走不确定动画。"""
        with self._prog_lock:
            self._prog_seq += 1
            self._progress_state[key] = {
                "phase": "run", "cur": 0, "total": 0, "text": text,
                "t0": time.time(), "upd": time.time(), "seq": self._prog_seq,
            }

    def _progress_update(self, key, cur=None, total=None, text=None, phase=None, done=None):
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
        """任务结束：进度条打满，文字显示耗时。"""
        self._progress_update(key, phase="done", done=text)

    def progress_snapshot(self, key):
        """主线程读取某个任务的进度状态。"""
        with self._prog_lock:
            raw = self._progress_state.get(key)
            return dict(raw) if raw else None

    # --------------------------------------------------------
    #  worker 会回调宿主的方法 —— 这里统一转发给业务模块
    #  （worker 里写的是 app.xxx(...)，宿主负责接到真正的实现上）
    # --------------------------------------------------------
    def _crawl_worker(self, begin, end, thread_num):
        return crawler_forum.crawl_worker(self, begin, end, thread_num)

    def _crawl_range(self, *a, **k):
        return crawler_forum.crawl_range(self, *a, **k)

    def _report_cookie_invalid(self, *a, **k):
        return crawler_forum.report_cookie_invalid(self, *a, **k)

    def _load_crawled_json(self):
        return crawler_forum.load_crawled_json(self)

    def _save_crawled_json(self, data):
        return crawler_forum.save_crawled_json(self, data)

    def _offline_crawl_worker(self, begin, end, concurrent_pages):
        return crawler_forum.offline_crawl_worker(self, begin, end, concurrent_pages)

    def _offline_process_post(self, *a, **k):
        return crawler_forum.offline_process_post(self, *a, **k)

    def _offline_crawl_insert(self, *a, **k):
        return crawler_forum.offline_crawl_insert(self, *a, **k)

    def _update_book_entry(self, *a, **k):
        return crawler_book.update_book_entry(self, *a, **k)

    def _fetch_book_meta(self, *a, **k):
        return crawler_book.fetch_book_meta(self, *a, **k)

    def _extract_latest_chapter_num(self, *a, **k):
        return crawler_book.extract_latest_chapter_num(self, *a, **k)

    def _fetch_directory_chapters(self, *a, **k):
        return crawler_book.fetch_directory_chapters(self, *a, **k)

    def _download_single_chapter(self, *a, **k):
        return crawler_book.download_single_chapter(self, *a, **k)

    def _download_txt_with_retry(self, *a, **k):
        return crawler_book.download_txt_with_retry(self, *a, **k)

    def _process_page_books(self, *a, **k):
        return crawler_book.process_page_books(self, *a, **k)

    def _extract_book_ids_from_list(self, html):
        return crawler_book.extract_book_ids_from_list(self, html)

    def _book_update_worker(self, root_url, books, skip_existing):
        return crawler_book.book_update_worker(self, root_url, books, skip_existing)

    def _book_worker(self, root_url, start_page, page_num, update_mode=False, skip_existing=True):
        """「开始爬取」按钮启动的任务（按 ID 范围逐本下载）"""
        return crawler_book.book_worker(self, root_url, start_page, page_num, update_mode, skip_existing)

    def _fullsite_phase1_discover(self, root_url):
        return crawler_book.fullsite_phase1_discover(self, root_url)

    def _book_fullsite_worker(self, root_url, book_ids, book_index):
        return crawler_book.book_fullsite_worker(self, root_url, book_ids, book_index)

    def load_book_index(self):
        return crawler_book.load_book_index(self)

    def _check_115_worker(self, path):
        return core_db.check_115(self, path)

    def _check_115_recursive(self, *a, **k):
        return core_db.check_115_recursive(self, *a, **k)

    def _pipeline_worker(self, src, dst):
        return core_files.pipeline_worker(self, src, dst)

    def _collect_preview_worker(self, grade, dst):
        return core_files.collect_preview_worker(self, grade, dst)

    def _collect_highgrade_worker(self, grade, dst):
        return core_files.collect_highgrade_worker(self, grade, dst)

    def _flatten_preview_worker(self, path):
        return core_files.flatten_preview_worker(self, path)

    def _flatten_execute_worker(self, path):
        return core_files.flatten_execute_worker(self, path)

    def _rename_preview_worker(self, path, only_gps):
        return core_rename.rename_preview_worker(self, path, only_gps)

    def _rename_exec_worker(self, plan):
        return core_rename.rename_exec_worker(self, plan)

    def _bili_worker(self, url, cfg):
        return core_media.bili_worker(self, url, cfg)

    def _douyin_worker(self, url, count, out_dir):
        return core_media.douyin_worker(self, url, count, out_dir)

    # 界面层提供的回调（主线程执行）：主窗口覆盖这些方法
    def _update_progress(self, pct, done, total):
        raise NotImplementedError

    def _crawl_done(self):
        raise NotImplementedError

    def _offline_crawl_done(self):
        raise NotImplementedError

    def _update_book_progress(self, pct, done, total):
        raise NotImplementedError

    def _book_ui_restore(self, spec):
        raise NotImplementedError

    def _book_done(self):
        raise NotImplementedError

    def _show_collect_preview(self, grade, dst_path, actions, db_rows):
        raise NotImplementedError

    def _show_flatten_preview(self, path, moves, empty_dirs, top_cnt=0):
        raise NotImplementedError

    def _show_rename_plan(self, plan, skipped):
        raise NotImplementedError

    def _rename_exec_done(self, results, success, skipped, failed):
        raise NotImplementedError

    def _douyin_finish(self):
        raise NotImplementedError
