"""视频库操作（「播放视频」页的业务逻辑）。

查询、评分、删除、黑名单 / 关注名单维护、撤销。全部是纯函数或简单对象，
不依赖任何界面框架；需要弹窗、读控件的部分留在界面层。

约定：
- ``rec`` 是按 ``AV_COLUMNS`` 顺序取出的查询结果行（tuple）。
- 会修改数据库的函数在数据库被占用时抛出 ``sqlite3.OperationalError``，
  由界面层决定提示方式。
"""

import os
import subprocess
import sys

import sqlite3

from .db import (AV_COLUMNS, IDX_CREATED_AT, IDX_DESIGNATION, IDX_FILM_NAME, IDX_GRADE, IDX_LAST_ACTION,
                 IDX_LOCAL_PATH, IDX_MOSAIC, IDX_NUMBERS_NAME, IDX_PERFORMER, IDX_UPDATED_AT, _clean_performer,
                 get_db_conn, judge_performer, judge_performer_is_good, link_db_cmd)


# ============================================================
#  黑名单 / 关注名单缓存
# ============================================================
class ListCache:
    """把黑名单与关注名单整张读入内存做 O(1) 查找，带 TTL。"""

    def __init__(self, ttl=30):
        self.ttl = ttl
        self._black = None
        self._good = None
        self._time = 0

    def invalidate(self):
        """作废缓存，下一次查询时重新读取。"""
        self._time = 0

    def refresh(self, force=False):
        import time

        now = time.time()
        if not force and self._black is not None and (now - self._time) < self.ttl:
            return
        con = get_db_conn()
        cur = con.cursor()
        cur.execute("SELECT name FROM black_table")
        self._black = {row[0] for row in cur.fetchall()}
        cur.execute("SELECT name FROM good_performer")
        self._good = {row[0] for row in cur.fetchall()}
        cur.close()
        con.close()
        self._time = now

    def _hit(self, performer, names):
        clean = _clean_performer(performer)
        if clean in names:
            return True
        # 名单里可能存着没清洗过的脏数据，原始写法也比对一次
        return bool(performer) and performer.strip() != clean and performer.strip() in names

    def is_black(self, performer):
        self.refresh()
        return self._hit(performer, self._black)

    def is_good(self, performer):
        self.refresh()
        return self._hit(performer, self._good)


# ============================================================
#  查询
# ============================================================
def video_from_record(rec):
    """把查询结果行转成界面使用的字段字典。"""
    def at(idx):
        return rec[idx] if len(rec) > idx and rec[idx] else ""

    return {
        "key": rec[IDX_NUMBERS_NAME],
        "path": rec[IDX_LOCAL_PATH] or "",
        "fanhao": rec[IDX_DESIGNATION],
        "performer": rec[IDX_PERFORMER],
        "mosaic": rec[IDX_MOSAIC],
        "video_name": rec[IDX_FILM_NAME],
        "grade": rec[IDX_GRADE] if rec[IDX_GRADE] is not None else "",
        "created_at": at(IDX_CREATED_AT),
        "updated_at": at(IDX_UPDATED_AT),
        "last_action": at(IDX_LAST_ACTION),
    }


def fetch_video(key):
    """按 numbers_name 取一条记录，没有则返回 None。"""
    con = get_db_conn()
    cur = con.cursor()
    cur.execute("SELECT {} FROM av WHERE numbers_name = ?".format(AV_COLUMNS), (key,))
    rec = cur.fetchone()
    cur.close()
    con.close()
    return rec


def random_ungraded(include_zzz):
    """随机取一部本地有文件、尚未评分的视频；include_zzz 为 False 时排除 NoZZZ。"""
    con = get_db_conn()
    cur = con.cursor()
    if include_zzz:
        sql = "SELECT {} FROM av WHERE local_path IS NOT NULL AND grade IS NULL ORDER BY RANDOM() LIMIT 1"
    else:
        sql = ("SELECT {} FROM av WHERE local_path IS NOT NULL AND grade IS NULL AND zzz IS NULL "
               "ORDER BY RANDOM() LIMIT 1")
    rec = cur.execute(sql.format(AV_COLUMNS)).fetchone()
    cur.close()
    con.close()
    return rec


def random_graded(min_grade):
    """随机取一部评分不低于 min_grade 的本地视频。"""
    con = get_db_conn()
    cur = con.cursor()
    rec = cur.execute(
        "SELECT {} FROM av WHERE local_path IS NOT NULL AND grade >= ? ORDER BY RANDOM() LIMIT 1".format(AV_COLUMNS),
        (min_grade,)).fetchone()
    cur.close()
    con.close()
    return rec


SEARCH_TYPES = ("番号", "演员", "片名", "关键词")


def search_videos(keyword, search_type):
    """按番号 / 演员 / 片名 / 关键词搜索，最多返回 50 条。

    search_type 不是「番号 / 演员 / 片名」之一时按关键词（四个字段任一匹配）处理。
    """
    like = "%{}%".format(keyword)
    if search_type == "番号":
        sql, params = "SELECT {} FROM av WHERE designation LIKE ? LIMIT 50".format(AV_COLUMNS), (like,)
    elif search_type == "演员":
        sql, params = "SELECT {} FROM av WHERE performer LIKE ? LIMIT 50".format(AV_COLUMNS), (like,)
    elif search_type == "片名":
        sql, params = "SELECT {} FROM av WHERE film_name LIKE ? LIMIT 50".format(AV_COLUMNS), (like,)
    else:
        sql = ("SELECT {} FROM av WHERE designation LIKE ? OR performer LIKE ? OR film_name LIKE ? "
               "OR name LIKE ? LIMIT 50").format(AV_COLUMNS)
        params = (like,) * 4
    con = get_db_conn()
    cur = con.cursor()
    rows = cur.execute(sql, params).fetchall()
    cur.close()
    con.close()
    return rows


def _bucket(grade_dist):
    """把「(分数, 部数)」按十位分段，返回按分数从高到低排列的 [(档位, 部数)]。"""
    buckets = {}
    for g, cnt in grade_dist:
        band = (g // 10) * 10
        buckets[band] = buckets.get(band, 0) + cnt
    return sorted(buckets.items(), reverse=True)


def band_label(band):
    return "100分" if band >= 100 else "{}-{}分".format(band, band + 9)


def bar_for(count, max_count):
    """文本柱状图的填充长度（至少 1）。"""
    return max(1, int(count / max(max_count, 1) * 20))


def performer_stats(performer, timeout=3):
    """当前演员的评分分布与数量。

    返回 {"buckets": [(档位, 部数)], "below_60": 部数, "local": 部数, "total": 部数}。
    数据库繁忙时抛出 sqlite3.OperationalError，由界面层决定如何显示。
    """
    clean = _clean_performer(performer)
    con = get_db_conn(timeout=timeout)  # 短超时：避免与爬取线程争锁时卡住界面
    cur = con.cursor()
    grades = cur.execute(
        "SELECT grade, count(*) FROM av WHERE performer = ? AND grade IS NOT NULL "
        "GROUP BY grade ORDER BY grade DESC", (clean,)).fetchall()
    local = cur.execute(
        "SELECT count(*) FROM av WHERE performer = ? AND local_path IS NOT NULL", (clean,)).fetchone()[0]
    total = cur.execute("SELECT count(*) FROM av WHERE performer = ?", (clean,)).fetchone()[0]
    cur.close()
    con.close()

    below_60 = sum(cnt for g, cnt in grades if g < 60)
    buckets = [(band, cnt) for band, cnt in _bucket(grades) if band >= 60]
    return {"buckets": buckets, "below_60": below_60, "local": local, "total": total}


def global_stats(timeout=3):
    """全部本地视频的数量与评分分布，字段同 performer_stats（没有 below_60）。"""
    con = get_db_conn(timeout=timeout)
    cur = con.cursor()
    total = cur.execute("SELECT count(*) FROM av WHERE local_path IS NOT NULL").fetchone()[0]
    ungraded = cur.execute(
        "SELECT count(*) FROM av WHERE local_path IS NOT NULL AND grade IS NULL").fetchone()[0]
    nozzz = cur.execute(
        "SELECT count(*) FROM av WHERE local_path IS NOT NULL AND grade IS NULL AND zzz IS NULL").fetchone()[0]
    grades = cur.execute(
        "SELECT grade, count(*) FROM av WHERE local_path IS NOT NULL AND grade IS NOT NULL AND grade >= 60 "
        "GROUP BY grade ORDER BY grade DESC").fetchall()
    cur.close()
    con.close()
    return {"total": total, "ungraded": ungraded, "nozzz": nozzz, "buckets": _bucket(grades)}


# ============================================================
#  单个视频的操作
# ============================================================
def set_grade(key, grade):
    """给视频评分。"""
    link_db_cmd("UPDATE av SET grade = ? WHERE numbers_name = ?", (grade, key), action="评分")


def mark_path_unreachable(key):
    """文件路径不可达时：清掉本地路径与 115 标记，评分记为 10。"""
    link_db_cmd("UPDATE av SET local_path = NULL WHERE numbers_name = ?", (key,), action="路径不可达")
    link_db_cmd("UPDATE av SET exist_in_115 = NULL WHERE numbers_name = ?", (key,), action="路径不可达")
    link_db_cmd("UPDATE av SET grade = 10 WHERE numbers_name = ?", (key,), action="路径不可达")


def file_playable(path):
    return bool(path) and os.path.isfile(path)


def open_file(path):
    """用系统默认程序打开文件（Windows / macOS / Linux）。"""
    if sys.platform == "win32":
        subprocess.Popen(["cmd", "/c", "start", "", path], shell=False)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path], shell=False)
    else:
        subprocess.Popen(["xdg-open", path], shell=False)


def delete_video(key, path):
    """删除一部本地视频：先更新数据库，再删除文件。

    返回 (文件是否已删除, 撤销所需的旧数据)。
    """
    old = {"local_path": path, "exist_in_115": 1}
    link_db_cmd("UPDATE av SET local_path = NULL WHERE numbers_name = ?", (key,), action="删除")
    link_db_cmd("UPDATE av SET exist_in_115 = NULL WHERE numbers_name = ?", (key,), action="删除")
    removed = False
    if path and os.path.exists(path):
        os.remove(path)
        removed = True
    return removed, old


def toggle_performer(performer, list_type, add):
    """把当前演员加入 / 移出黑名单或关注名单。

    返回 (是否成功, 提示文字, 名单里实际写入的名字)。失败时提示原因，成功时提示结果。
    """
    if not performer:
        return False, "当前演员为空", ""
    # 清理 HTML 残留，避免脏数据入库
    clean_name = _clean_performer(performer)
    if list_type == "black":
        if add:
            if judge_performer(performer):
                return False, "演员已在黑名单中", clean_name
            if judge_performer_is_good(performer):
                return False, "请先删除白名单：{}".format(clean_name), clean_name
            link_db_cmd("INSERT INTO black_table (name) VALUES (?)", (clean_name,))
            return True, "已加入黑名单：{}".format(clean_name), clean_name
        if not judge_performer(performer):
            return False, "演员不在黑名单中", clean_name
        # 同时删除清理后和原始的名字，确保脏数据也能清理
        link_db_cmd("DELETE FROM black_table WHERE name = ?", (clean_name,))
        if performer.strip() != clean_name:
            link_db_cmd("DELETE FROM black_table WHERE name = ?", (performer.strip(),))
        return True, "已从黑名单移除：{}".format(clean_name), clean_name
    if list_type == "good":
        if add:
            if judge_performer_is_good(performer):
                return False, "演员已在关注名单中", clean_name
            link_db_cmd("INSERT INTO good_performer (name) VALUES (?)", (clean_name,))
            return True, "已加入关注名单：{}".format(clean_name), clean_name
        if not judge_performer_is_good(performer):
            return False, "演员不在关注名单中", clean_name
        link_db_cmd("DELETE FROM good_performer WHERE name = ?", (clean_name,))
        if performer.strip() != clean_name:
            link_db_cmd("DELETE FROM good_performer WHERE name = ?", (performer.strip(),))
        return True, "已从关注名单移除：{}".format(clean_name), clean_name
    return False, "未知的名单类型：{}".format(list_type), clean_name


# ============================================================
#  撤销
# ============================================================
UNDO_LABELS = {
    "grade": "评分", "delete": "删除", "black_add": "黑名单", "black_remove": "黑名单",
    "good_add": "关注", "good_remove": "关注",
}


def undo_last(history):
    """撤销最近一次操作。

    返回 (record, error)。没有可撤销的操作时 record 为 None；
    数据库出错时 error 是异常对象（record 仍返回，便于界面提示是哪一步失败）。
    """
    record = history.pop()
    if not record:
        return None, None
    action, key, old = record["action"], record["key"], record["old_data"]
    try:
        if action == "grade":
            if old.get("grade") is not None and old["grade"] != "":
                link_db_cmd("UPDATE av SET grade = ? WHERE numbers_name = ?",
                            (old["grade"], key), action="撤销评分")
            else:
                link_db_cmd("UPDATE av SET grade = NULL WHERE numbers_name = ?", (key,), action="撤销评分")
        elif action == "delete":
            if old.get("local_path"):
                link_db_cmd("UPDATE av SET local_path = ? WHERE numbers_name = ?",
                            (old["local_path"], key), action="撤销删除")
            if old.get("exist_in_115") is not None:
                link_db_cmd("UPDATE av SET exist_in_115 = ? WHERE numbers_name = ?",
                            (old["exist_in_115"], key), action="撤销删除")
        elif action == "black_add" or action == "good_add":
            table = "black_table" if action == "black_add" else "good_performer"
            link_db_cmd("DELETE FROM {} WHERE name = ?".format(table), (old.get("name", ""),))
        elif action == "black_remove" or action == "good_remove":
            table = "black_table" if action == "black_remove" else "good_performer"
            link_db_cmd("INSERT OR IGNORE INTO {} (name) VALUES (?)".format(table), (old.get("name", ""),))
    except sqlite3.OperationalError as e:
        return record, e
    return record, None
