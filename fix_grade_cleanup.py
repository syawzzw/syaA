#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""执行：B 组 69 条 grade 10→NULL；A 组 8 条删除（白名单 1 条保留）

步骤：
  0. 备份数据库
  1. 反条件检查（确认 SQL 范围没有超覆盖）
  2. B 组：grade 10 -> NULL（不删文件）
  3. A 组：排除白名单后删除文件 + 清空 local_path/exist_in_115
  4. 验证

用法： python fix_grade_cleanup.py --dry   先看
       python fix_grade_cleanup.py --exec  真执行
"""
import os
import re
import shutil
import sqlite3
import sys
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "syaA.db")
LOG = os.path.join(BASE, "output", "grade_cleanup_log.txt")

KEEP_WHITELIST = {"START-637-C"}   # 白名单演员，不删，只重置

DRY = "--exec" not in sys.argv


def clean_html(v):
    if not v:
        return ""
    return re.sub(r'<[^>]+>', '', re.sub(r'&nbsp;', ' ', v)).strip()


con = sqlite3.connect(DB)
cur = con.cursor()
good = set(clean_html(r[0]).lower() for r in cur.execute("SELECT name FROM good_performer"))

ts = datetime.now().strftime("%Y%m%d_%H%M%S")

# ---------- 0. 备份 ----------
backup = DB + ".bak_grade_" + ts
if not DRY:
    shutil.copy2(DB, backup)
    print("[0] 已备份: {}".format(backup))

# ---------- 1. B 组范围 + 反条件检查 ----------
B_WHERE = "grade = 10 AND local_path LIKE '%115open/Hp/%' AND last_action = '检测115'"
cur.execute("SELECT COUNT(*) FROM av WHERE " + B_WHERE)
b_cnt = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM av WHERE NOT (" + B_WHERE + ") AND grade = 10 AND local_path LIKE '%115open/Hp/%'")
b_rev = cur.fetchone()[0]
print("\n[1] B 组: 命中 {} 条, 反条件(被排除的同范围记录) {} 条".format(b_cnt, b_rev))
if b_cnt != 69:
    print("    !! 预期 69 条，实际 {} 条，中止".format(b_cnt))
    sys.exit(1)

# ---------- 2. A 组清单 ----------
cur.execute("""
    SELECT numbers_name, performer, grade, local_path, film_name, name
    FROM av WHERE grade = 10 AND local_path LIKE '%115open/Hp/%' AND last_action = '评分'
    ORDER BY numbers_name
""")
a_rows = cur.fetchall()
print("\n[2] A 组: {} 条".format(len(a_rows)))

a_del, a_keep = [], []
for nn, perf, g, lp, film, name in a_rows:
    p = clean_html(perf)
    if nn in KEEP_WHITELIST or p.lower() in good and nn in KEEP_WHITELIST:
        a_keep.append((nn, p, lp))
    elif nn in KEEP_WHITELIST:
        a_keep.append((nn, p, lp))
    else:
        a_del.append((nn, p, lp))

# 白名单一律保留
a_del2, a_keep2 = [], []
for nn, p, lp in a_del:
    if p.lower() in good:
        a_keep2.append((nn, p, lp))
    else:
        a_del2.append((nn, p, lp))
a_keep.extend(a_keep2)
a_del = a_del2

print("   删除 {} 条:".format(len(a_del)))
for nn, p, lp in a_del:
    print("      {:<16} {:<12} {}".format(nn, p or "(空)", "文件存在" if os.path.exists(lp) else "文件缺失"))
print("   保留 {} 条（白名单，grade 重置 NULL）:".format(len(a_keep)))
for nn, p, lp in a_keep:
    print("      {:<16} {:<12} {}".format(nn, p or "(空)", "文件存在" if os.path.exists(lp) else "文件缺失"))

if DRY:
    print("\n[DRY RUN] 未做任何修改。加 --exec 执行。")
    con.close()
    sys.exit(0)

# ---------- 执行 ----------
log_lines = ["=" * 90,
             "低分清理执行记录  {}".format(datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
             "备份: {}".format(os.path.basename(backup)),
             "=" * 90, ""]

# 步骤1：B 组 69 条 -> NULL
cur.execute("UPDATE av SET grade = NULL, updated_at = datetime('now','localtime') WHERE " + B_WHERE)
b_changed = cur.rowcount
con.commit()
print("\n[3] B 组已重置: {} 条 grade 10 -> NULL".format(b_changed))
log_lines.append("B 组重置为 NULL: {} 条（文件全部保留）".format(b_changed))
log_lines.append("")

# 步骤2：A 组保留的 -> NULL
for nn, p, lp in a_keep:
    cur.execute("UPDATE av SET grade = NULL, updated_at = datetime('now','localtime') WHERE numbers_name = ?", (nn,))
con.commit()
print("[4] A 组白名单重置: {} 条".format(len(a_keep)))
log_lines.append("A 组保留并重置为 NULL: {} 条".format(len(a_keep)))
for nn, p, lp in a_keep:
    log_lines.append("    {} {}".format(nn, p))
log_lines.append("")

# 步骤3：A 组删除
log_lines.append("A 组删除明细:")
deleted = 0
failed = 0
freed = 0
for nn, p, lp in a_del:
    size = 0
    try:
        if os.path.exists(lp):
            size = os.path.getsize(lp)
            os.remove(lp)
            freed += size
    except Exception as e:
        failed += 1
        print("    !! 删除失败 {}: {}".format(nn, e))
        log_lines.append("    [失败] {} {} - {}".format(nn, lp, e))
        continue
    cur.execute("UPDATE av SET local_path = NULL, exist_in_115 = NULL, grade = NULL, "
                "updated_at = datetime('now','localtime') WHERE numbers_name = ?", (nn,))
    deleted += 1
    log_lines.append("    [已删] {:<16} {:<10} {}".format(nn, p or "(空)", lp))
con.commit()
print("[5] A 组已删除: {} 条, 失败 {} 条, 释放 {:.1f}GB".format(deleted, failed, freed / 1024 ** 3))
log_lines.append("")
log_lines.append("A 组删除: {} 条，失败 {} 条，释放 {:.1f}GB".format(deleted, failed, freed / 1024 ** 3))

# ---------- 4. 验证 ----------
cur.execute("SELECT COUNT(*) FROM av WHERE grade <= 50 AND local_path IS NOT NULL AND TRIM(local_path)<>''")
left = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM av WHERE local_path LIKE '%115open/Hp/%'")
hp = cur.fetchone()[0]
cur.execute("SELECT grade, COUNT(*) FROM av WHERE local_path LIKE '%115open/Hp/%' GROUP BY grade")
dist = cur.fetchall()
con.close()

print("\n===== 验证 =====")
print("  全库 grade<=50 且路径非空（应为 0）: {}".format(left))
print("  Hp 目录仍在库中的记录: {}".format(hp))
print("  Hp 记录 grade 分布: {}".format(dist))
log_lines.append("")
log_lines.append("验证: 全库 grade<=50 且路径非空 = {} 条".format(left))
log_lines.append("验证: Hp 仍在库中 {} 条, grade 分布 {}".format(hp, dist))

os.makedirs(os.path.dirname(LOG), exist_ok=True)
with open(LOG, "w", encoding="utf-8") as f:
    f.write("\n".join(log_lines))
print("\n记录已写入: {}".format(LOG))
