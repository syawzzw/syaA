# -*- coding: utf-8 -*-
"""Hp 目录漏关联修复：9 个归一化 UPDATE + 1 条 FC2 INSERT。
用法：python fix_hp_assoc.py [--dry]
"""
import os
import sys
import shutil
import sqlite3
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
from src.url.gui_app import _build_norm_fanhao_index, _fanhao_subject_keys, extract_fanhao_candidates

DB = os.path.join(BASE, 'syaA.db')
BAK = os.path.join(BASE, 'syaA.db.bak_hpfix_20261121')
HP = 'Z:/115open/Hp'
DRY = '--dry' in sys.argv

now_str = time.strftime("%Y-%m-%d %H:%M:%S")

con = sqlite3.connect(DB)
cur = con.cursor()
idx = _build_norm_fanhao_index(con)
print("归一化索引: {} 个键".format(len(idx)))

files = sorted(f for f in os.listdir(HP) if os.path.isfile(os.path.join(HP, f)))
print("Hp 文件: {} 个".format(len(files)))

ops = []   # (说明, sql, params)
for f in files:
    ret = extract_fanhao_candidates(f)
    if not ret:
        print("[跳过] {} 无法提取番号".format(f))
        continue
    hit = None
    for k in _fanhao_subject_keys(f, ret):
        if k in idx:
            hit = idx[k]
            print("[命中] {} (候选{}) -> {}".format(f, ret, hit))
            break
    if hit:
        for nn in hit:
            ops.append(("UPDATE local_path: {}".format(nn),
                        "UPDATE av SET exist_in_115=1, local_path=?, updated_at=?, last_action='检测115' WHERE numbers_name=?",
                        (HP + '/' + f, now_str, nn)))
    else:
        print("[未命中] {} (候选 {})".format(f, ret))

# FC2PPV-4701981 两段：主路径放 -1 段，-2 段入 magnet_extra
p1 = os.path.join(HP, '489155.com@FC2PPV-4701981-1.mp4')
p2 = os.path.join(HP, '489155.com@FC2PPV-4701981-2.mp4')
if os.path.isfile(p1) and os.path.isfile(p2):
    cur.execute("SELECT COUNT(*) FROM av WHERE numbers_name='FC2PPV-4701981-C'")
    if cur.fetchone()[0] == 0:
        extra = "[local_path] FC2PPV-4701981-2|||" + p2
        ops.append(("INSERT FC2PPV-4701981-C (两段: -1主路径 / -2入magnet_extra)",
                    "INSERT INTO av (numbers_name, name, magnet_extra, mosaic, designation, film_name, exist_in_115, local_path, created_at, updated_at, last_action) "
                    "VALUES (?,?,?,?,?,?,1,?,?,?,'检测115')",
                    ('FC2PPV-4701981-C', 'FC2PPV-4701981', extra, '有码', 'FC2PPV-4701981', 'FC2PPV-4701981', p1, now_str, now_str)))
        print("[新增] FC2PPV-4701981-1/-2 -> 1 条记录")
    else:
        print("[跳过] FC2PPV-4701981-C 已存在")

print("\n待执行操作 {} 项:".format(len(ops)))
for desc, _, _ in ops:
    print("  -", desc)

if DRY:
    print("\n[干跑] 未写库。去掉 --dry 执行。")
else:
    shutil.copy2(DB, BAK)
    print("\n已备份 -> {}".format(BAK))
    for _, sql, params in ops:
        cur.execute(sql, params)
    con.commit()
    print("已提交 {} 项操作".format(len(ops)))

# 验证
cur.execute("SELECT numbers_name, grade, local_path, last_action FROM av WHERE local_path LIKE ?", (HP + '/%',))
rows = cur.fetchall()
print("\n验证: local_path 指向 Hp 的记录 {} 条".format(len(rows)))
for r in rows:
    print("  {} grade={} 路径OK={} [{}]".format(r[0], r[1], os.path.isfile(r[2]) if r[2] else '-', r[3]))
cur.execute("SELECT magnet_extra FROM av WHERE numbers_name='FC2PPV-4701981-C'")
r = cur.fetchone()
if r and r[0]:
    print("FC2 magnet_extra:", r[0])
con.close()
