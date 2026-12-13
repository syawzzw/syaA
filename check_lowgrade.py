#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""只读核对：待删除的低分视频清单（grade<=50 且 local_path 非空）

用途：在执行「删除低分视频」前，先把将被删除的文件全部列出来人工确认。
      本脚本不做任何写操作。
输出：控制台摘要 + output/lowgrade_check.txt 完整清单
"""
import os
import re
import sqlite3
import sys
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "syaA.db")
OUT = os.path.join(BASE, "output", "lowgrade_check.txt")

THRESHOLD = 50   # 与 gui_config.json 的 low_grade_val 保持一致


def clean_html(v):
    if not v:
        return ""
    v = re.sub(r'&nbsp;', ' ', v)
    v = re.sub(r'<[^>]+>', '', v)
    return v.strip()


def fmt_size(n):
    if not n:
        return "-"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return "{:.1f}{}".format(n, unit)
        n /= 1024.0
    return "{:.1f}TB".format(n)


con = sqlite3.connect(DB)
cur = con.cursor()

black = set(clean_html(r[0]).lower() for r in cur.execute("SELECT name FROM black_table"))
good = set(clean_html(r[0]).lower() for r in cur.execute("SELECT name FROM good_performer"))

cur.execute("""
    SELECT numbers_name, designation, grade, performer, local_path,
           film_name, name, last_action, created_at, updated_at, mosaic
    FROM av
    WHERE grade <= ? AND local_path IS NOT NULL AND TRIM(local_path) <> ''
    ORDER BY last_action, updated_at
""", (THRESHOLD,))
rows = cur.fetchall()
con.close()

groups = {"A": [], "B": [], "C": []}
for r in rows:
    la = r[7]
    if la == "评分":
        groups["A"].append(r)
    elif la == "检测115":
        groups["B"].append(r)
    else:
        groups["C"].append(r)

lines = []
w = lines.append
w("=" * 118)
w("待删除低分视频核对清单   阈值: grade <= {}   生成时间: {}".format(
    THRESHOLD, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
w("=" * 118)
w("")

total_size = 0
exist_cnt = 0
stat_rows = []
for g in ("A", "B", "C"):
    for r in groups[g]:
        p = r[4]
        size = 0
        mtime = ""
        try:
            st = os.stat(p)
            size = st.st_size
            mtime = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
            exist_cnt += 1
        except OSError:
            pass
        total_size += size
        stat_rows.append((g, r, size, mtime))

TITLES = {
    "A": "A 组：你在「播放视频」页手动评的分（last_action=评分）—— 可信，删不删你定",
    "B": "B 组：历史遗留 10 分（last_action=检测115，今天才写入路径）—— 高概率脏数据，建议核对",
    "C": "C 组：其他来源",
}

for g in ("A", "B", "C"):
    items = [x for x in stat_rows if x[0] == g]
    if not items:
        continue
    w("")
    w("=" * 118)
    w("{}   共 {} 条".format(TITLES[g], len(items)))
    w("=" * 118)
    w("{:<26} {:<4} {:<9} {:<8} {:<14} {:<20} {:<10} {}".format(
        "番号", "分", "大小", "更新", "演员", "动作/创建", "名单", "标题"))
    w("-" * 118)
    for _, r, size, mtime in items:
        nn, des, grade, performer, path, film, name, la, ca, ua, mosaic = r
        perf = clean_html(performer)[:18]
        title = (film or name or "")
        title = clean_html(title)
        title = re.sub(r'\s*-\s*高清中文字幕.*$', '', title)
        title = re.sub(r'\s*-\s*98堂.*$', '', title)
        title = title[:40]

        tags = []
        pl = perf.lower()
        if pl and pl in good:
            tags.append("白名单")
        if pl and pl in black:
            tags.append("黑名单")
        if not perf:
            tags.append("无演员")
        if "98堂" in (name or "") or "Powered by" in (name or ""):
            tags.append("原始标题")

        w("{:<26} {:<4} {:<9} {:<8} {:<14} {:<20} {:<10} {}".format(
            (nn or "")[:24], grade, fmt_size(size), mtime or "-",
            perf or "(空)", "{} / {}".format(la or "-", (ca or "")[:10]), ",".join(tags), title))

w("")
w("=" * 118)
w("汇总")
w("=" * 118)
w("  命中记录总数        : {}".format(len(rows)))
w("  文件真实存在        : {} / {}".format(exist_cnt, len(rows)))
w("  A 组（手动评分）    : {} 条".format(len(groups["A"])))
w("  B 组（历史遗留10分）: {} 条".format(len(groups["B"])))
w("  C 组（其他）        : {} 条".format(len(groups["C"])))
w("  合计占用空间        : {}".format(fmt_size(total_size)))
w("")
w("  注意：执行「删除低分视频」会调用 os.remove 真删文件，115 网盘为服务端删除，无回收站。")
w("        删除后 local_path 与 exist_in_115 会被置空，记录本身保留。")
w("=" * 118)

text = "\n".join(lines)
os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "w", encoding="utf-8") as f:
    f.write(text)

# 控制台只打印摘要，避免刷屏
print("\n".join(lines[:6]))
print("  ... 明细已写入: {}  共 {} 行".format(OUT, len(lines)))
print("\n" + "\n".join(lines[-14:]))
