"""磁力链接生成（「磁力生成」页的业务逻辑）。

从数据库里挑出「本地没有、未评分、有磁力」的记录，按条件过滤后输出磁力链接。
纯函数，不依赖界面；结果由界面层负责显示、复制与保存。
"""

import re

from .db import db_conn

# 查询的列与结果行的下标（行是 tuple，按位置取值；不能套用 db.AV_COLUMNS 的下标）
COLS = "numbers_name, performer, magnet, size, hot_num, film_name, mosaic"
I_NUMBERS_NAME, I_PERFORMER, I_MAGNET, I_SIZE, I_HOT_NUM, I_FILM_NAME = range(6)

SORT_ORDERS = {
    "热度降序": "hot_num DESC",
    "查看降序": "view DESC",
    "最新入库": "zzz DESC",
    "随机": "RANDOM()",
}
MOSAIC_FILTERS = ("全部", "有码", "无码")


def parse_size_gb(size):
    """把「4.37GB」「820MB」这类字符串换算成 GB；无法解析时返回 None。"""
    try:
        val = float(re.sub(r"[^0-9.]", "", size or "0"))
    except ValueError:
        return None
    if size and "M" in size.upper():
        val = val / 1024  # MB -> GB
    return val


def info_line(rec):
    """磁力链接后面那一行影片信息。"""
    return "{} | {} | {} | {} | 热度:{}".format(
        rec[I_NUMBERS_NAME], rec[I_PERFORMER], rec[I_SIZE],
        rec[I_FILM_NAME][:25] if rec[I_FILM_NAME] else "", rec[I_HOT_NUM])


def generate(num, sort_by="随机", mosaic="全部", performer_kw="", min_size_gb=0.0, white_only=False, cache=None):
    """按条件随机或排序取出磁力链接。

    cache 是 library.ListCache；黑名单过滤始终生效，white_only 时再只保留关注名单里的演员。
    min_size_gb 在 Python 层过滤（大小字段是带单位的文本，SQL 里没法比较）。
    返回 ([(磁力链接, 影片信息)], 统计)。
    """
    # 把能下推的条件尽量放进 SQL
    conditions = ["local_path IS NULL", "grade IS NULL", "magnet IS NOT NULL",
                  "numbers_name NOT LIKE '%-UC'"]  # 排除无码破解（-UC 后缀）
    params = []
    if mosaic in ("有码", "无码"):
        conditions.append("mosaic = ?")
        params.append(mosaic)
    if performer_kw:
        conditions.append("performer LIKE ?")
        params.append("%{}%".format(performer_kw))
    params.append(num)

    sql = "SELECT {} FROM av WHERE {} ORDER BY {} LIMIT ?".format(
        COLS, " AND ".join(conditions), SORT_ORDERS.get(sort_by, "RANDOM()"))
    with db_conn() as con:
        rows = con.cursor().execute(sql, params).fetchall()

    result, stats = [], {"fetched": len(rows), "skipped_blacklist": 0, "skipped_size": 0, "skipped_white": 0}
    for rec in rows:
        if min_size_gb > 0:
            size_gb = parse_size_gb(rec[I_SIZE])
            if size_gb is not None and size_gb < min_size_gb:
                stats["skipped_size"] += 1
                continue
        if cache is not None and cache.is_black(rec[I_PERFORMER]):
            stats["skipped_blacklist"] += 1
            continue
        if white_only and (cache is None or not cache.is_good(rec[I_PERFORMER])):
            stats["skipped_white"] += 1
            continue
        result.append((rec[I_MAGNET], info_line(rec)))
    stats["final"] = len(result)
    return result, stats


def generate_whitelist(cache):
    """取出关注名单里演员的全部磁力链接。

    先在 SQL 层排除精确命中黑名单的记录，再在 Python 层按整名单过滤（演员字段可能含多人）。
    返回 ([(磁力链接, 影片信息)], 统计)。
    """
    sql = ("SELECT {} FROM av WHERE local_path IS NULL AND grade IS NULL AND magnet IS NOT NULL "
           "AND numbers_name NOT LIKE '%-UC' "
           "AND performer NOT IN (SELECT name FROM black_table)").format(COLS)
    with db_conn() as con:
        rows = con.cursor().execute(sql).fetchall()

    result, stats = [], {"fetched": len(rows), "skipped_blacklist": 0, "skipped_not_white": 0}
    for rec in rows:
        if cache is not None and cache.is_black(rec[I_PERFORMER]):
            stats["skipped_blacklist"] += 1
            continue
        if cache is None or not cache.is_good(rec[I_PERFORMER]):
            stats["skipped_not_white"] += 1
            continue
        result.append((rec[I_MAGNET], info_line(rec)))
    stats["final"] = len(result)
    return result, stats


def render(rows, show_info=True):
    """把结果排成文本：show_info 时每条磁力下面带一行影片信息。"""
    if not show_info:
        return "".join(magnet + "\n" for magnet, _ in rows)
    return "".join(magnet + "\n  >> " + info + "\n\n" for magnet, info in rows)


def magnets_only(rows):
    return [magnet for magnet, _ in rows]


def extract_magnets(text):
    """从一段文本里挑出以 magnet: 开头的行。"""
    return [line.strip() for line in (text or "").splitlines() if line.strip().startswith("magnet:")]
