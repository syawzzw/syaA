# -*- coding: utf-8 -*-
"""文件整理与目录拍平：垃圾文件清理、空目录、小文件、按演员/评分/关键词删除、
高分收集预览与搬运、目录拍平。

不依赖 Tk。带 log 参数的函数只写日志；带 app 参数的在后台线程运行，
通过 app._log / app._post / app._progress_* 回调界面。
"""
import os
import re
import shutil
import time

from .db import (AV_COLUMNS, IDX_DESIGNATION, IDX_FILM_NAME, IDX_GRADE, IDX_LOCAL_PATH, IDX_MOSAIC,
                  IDX_NAME, IDX_NUMBERS_NAME, IDX_PERFORMER, WHITE_LIST, _append_auto_fields,
                  _build_norm_fanhao_index, extract_fanhao_candidates, get_db_conn, link_db_cmd)


# 拍平目录：照片/视频扩展名
# 拍平目录：照片/视频扩展名
FLATTEN_PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".jfif"}
FLATTEN_VIDEO_EXTS = {
    ".mp4", ".mkv", ".avi", ".wmv", ".mov", ".ts", ".m2ts", ".flv", ".webm",
    ".rmvb", ".rm", ".mpg", ".mpeg", ".3gp", ".m4v", ".vob",
}
FLATTEN_MEDIA_EXTS = FLATTEN_PHOTO_EXTS | FLATTEN_VIDEO_EXTS

# 垃圾文件名列表
DEL_FILE_NAME_LIST = [
    "x u u 6 2 . c o m.mp4",
    "台 妹 子 線 上 現 場 直 播 各 式 花 式 表 演.mp4",
    "最 新 位 址 獲 取.txt",
    "社 區 最 新 情 報.mp4",
    "聚 合 全 網 H 直 播.html",
    "uur9 3.com.mp4",
    "鮑_魚_直_播_盒_子_，聚_合_全_网_H_直_播_和_高_清_視_頻.html",
    "新 片 首 發 每 天 更 新 同 步 日 韓.mp4",
    "最 新 位 址 獲 取.txt",
    "楼风最全资源.html",
    "安卓二维码.png",
    "鲍鱼直播盒子，免费探花直播和高清视频.html",
    "社区最新情报.mp4",
    "有趣的台湾妹妹直播.mp4",
    "最新地址获取.txt",
    "有 趣 的 臺 灣 妹 妹 直 播.mp4",
    "社 區 最 新 情 報(1).mp4",
    "鮑 魚 直 播 盒 子，免 費 探 花 直 播 和 高 清 視 頻(1).html",
    "有 趣 的 臺 灣 妹 妹 直 播(1).mp4",
    "最 新 位 址 獲 取(1).txt",
]


def delete_garbage(log, path):
    try:
        delete_garbage_recursive(log, path)
        log("垃圾文件清理完成")
    except Exception as e:
        log("垃圾文件清理失败：{}".format(e))


def delete_garbage_recursive(log, path):
    try:
        file_list = os.listdir(path)
    except PermissionError:
        return
    for file in file_list:
        log("[文件] 处理：{}".format(path + file))
        if file in WHITE_LIST:
            continue
        if os.path.isdir(path + file):
            try:
                if len(os.listdir(path + file)) == 0:
                    os.rmdir(path + file)
                    log("[删除] 空文件夹：{}".format(path + file))
                    continue
            except PermissionError:
                pass
            delete_garbage_recursive(log, path + file + "/")
            continue
        try:
            size = os.path.getsize(path + file)
            if size < 50000000:
                os.remove(path + file)
                log("[删除] 小于50M：{}".format(path + file))
                continue
        except FileNotFoundError:
            continue
        if file in DEL_FILE_NAME_LIST:
            try:
                os.remove(path + file)
                log("[删除] 垃圾文件：{}".format(path + file))
            except FileNotFoundError:
                pass


def delete_empty(log, path):
    try:
        delete_empty_recursive(log, path)
        log("空文件夹清理完成")
    except Exception as e:
        log("空文件夹清理失败：{}".format(e))


def delete_empty_recursive(log, path):
    try:
        file_list = os.listdir(path)
    except PermissionError:
        return
    for file in file_list:
        if file in WHITE_LIST:
            continue
        if os.path.isdir(path + file):
            try:
                if len(os.listdir(path + file)) == 0:
                    os.rmdir(path + file)
                    log("[删除] 空文件夹：{}".format(path + file))
                    continue
            except PermissionError:
                pass
            delete_empty_recursive(log, path + file + "/")


def delete_small(log, path, mb):
    try:
        delete_small_recursive(log, path, mb)
        log("小文件清理完成")
    except Exception as e:
        log("小文件清理失败：{}".format(e))


def delete_small_recursive(log, path, mb):
    try:
        file_list = os.listdir(path)
    except PermissionError:
        return
    for file in file_list:
        if file in WHITE_LIST:
            continue
        if os.path.isdir(path + file):
            try:
                if len(os.listdir(path + file)) == 0:
                    continue
            except PermissionError:
                pass
            delete_small_recursive(log, path + file + "/", mb)
            continue
        try:
            size = os.path.getsize(path + file)
            if size < mb * 1000000:
                os.remove(path + file)
                log("[删除] 小于{}MB：{}".format(mb, path + file))
        except FileNotFoundError:
            pass


def rename_records(log, path):
    try:
        con = get_db_conn(timeout=30)
        rename_records_recursive(log, path, con)
        con.close()
        log("重命名完成")
    except Exception as e:
        log("重命名失败：{}".format(e))


def rename_records_recursive(log, path, con):
    try:
        file_list = os.listdir(path)
    except PermissionError:
        return
    for file in file_list:
        if os.path.isdir(path + file):
            rename_records_recursive(log, path + file + "/", con)
            continue
        ret = extract_fanhao_candidates(file)
        if not ret:
            continue
        for temp_ret in ret:
            try:
                cur = con.cursor()
                cur.execute("SELECT {} FROM av WHERE designation = ?".format(AV_COLUMNS), (temp_ret,))
                rec = cur.fetchone()
                if rec is not None:
                    new_name = "{}-{}-{}-{}.mp4".format(rec[IDX_DESIGNATION], rec[IDX_PERFORMER], rec[IDX_MOSAIC], rec[IDX_FILM_NAME])
                    old = path + file
                    new = path + new_name
                    log("[重命名] {} => {}".format(file, new_name))
                    try:
                        os.rename(old, new)
                    except Exception:
                        pass
                cur.close()
            except Exception as e:
                log("重命名数据库查询失败：{}".format(e))


def move_records(log, src, dst):
    try:
        move_records_recursive(log, src, dst)
        log("搬运完成")
    except Exception as e:
        log("搬运失败：{}".format(e))


def move_records_recursive(log, src, dst):
    try:
        file_list = os.listdir(src)
    except PermissionError:
        return
    for file in file_list:
        log("[搬运] 处理：{}".format(src + file))
        if os.path.isdir(src + "/" + file):
            move_records_recursive(log, src + file + "/", dst)
            continue
        if "mp4" not in file:
            continue
        source_path = src + file
        destination_path = dst + file
        try:
            shutil.move(source_path, destination_path)
            log("[搬运] {} => {}".format(source_path, destination_path))
        except Exception as e:
            log("[搬运] 失败：{}".format(e))


def delete_black(log):
    try:
        con = get_db_conn(timeout=30)
        cur = con.cursor()
        cur.execute("SELECT * FROM black_table")
        rec = cur.fetchone()
        deleted = 0
        skipped = 0
        multi_performer = 0
        high_grade_skipped = 0
        whitelist_skipped = 0
        # 收集跳过信息，最后统一汇报
        skip_reasons = []  # [(演员名, 原因, 详情), ...]
        while rec is not None:
            name = rec[0]
            # 清理黑名单名中的 HTML 残留（&nbsp; / </td> 等）
            clean_name = re.sub(r'&nbsp;|<[^>]+>', '', name).strip()
            log("[黑名单] 检查演员：{}".format(clean_name))
            # 先检查该演员是否在白名单中
            cur_w = con.cursor()
            cur_w.execute("SELECT * FROM good_performer WHERE name = ?", (clean_name,))
            in_whitelist = cur_w.fetchone() is not None
            cur_w.close()
            if in_whitelist:
                # 黑名单名字有 HTML 残留与白名单不一致时，自动清理黑名单脏数据
                if name != clean_name:
                    cur_del = con.cursor()
                    cur_del.execute("DELETE FROM black_table WHERE name = ?", (name,))
                    cur_del.close()
                    skip_reasons.append((clean_name, "白名单冲突(已自动清理)",
                        "黑名单[{}]与白名单[{}]实际为同一人，已从黑名单移除脏数据".format(name, clean_name)))
                else:
                    skip_reasons.append((clean_name, "白名单冲突",
                        "同时在白名单中，请确认黑白名单"))
                whitelist_skipped += 1
                rec = cur.fetchone()
                continue
            # 再查该演员是否有 90 分及以上的独演视频
            cur3 = con.cursor()
            cur3.execute(
                "SELECT numbers_name, grade, film_name FROM av WHERE performer = ? AND grade IS NOT NULL AND grade >= 90",
                (clean_name,))
            high_grade_recs = cur3.fetchall()
            cur3.close()
            if high_grade_recs:
                detail = "、".join("{}({}分)".format(hgr[2] or hgr[0], hgr[1]) for hgr in high_grade_recs)
                skip_reasons.append((clean_name, "高分保护", "共{}部评分>=90：{}".format(len(high_grade_recs), detail)))
                high_grade_skipped += 1
                rec = cur.fetchone()
                continue
            # 无保护触发，正常执行删除
            cur2 = con.cursor()
            # 用 LIKE 粗筛
            cur2.execute("SELECT {} FROM av WHERE performer LIKE ?".format(AV_COLUMNS), ("%" + clean_name + "%",))
            rec2 = cur2.fetchone()
            found = 0
            while rec2 is not None:
                key = rec2[IDX_NUMBERS_NAME]
                path = rec2[IDX_LOCAL_PATH]
                film_name = rec2[IDX_NAME]
                performer_raw = rec2[IDX_PERFORMER] if rec2[IDX_PERFORMER] else ""
                # 清理 performer 字段中的 HTML 残留
                performer_clean = re.sub(r'&nbsp;|<[^>]+>', '', performer_raw).strip()
                # 只删除独演影片：performer 清理后必须完全等于黑名单演员名
                # 多演员影片跳过，需要手动用"关键词删除"处理
                if performer_clean != clean_name:
                    rec2 = cur2.fetchone()
                    multi_performer += 1
                    continue
                if path is not None:
                    cur_upd = con.cursor()
                    s, v = _append_auto_fields("UPDATE av SET local_path = NULL WHERE numbers_name = ?", (key,), action="黑名单删除")
                    cur_upd.execute(s, v)
                    s, v = _append_auto_fields("UPDATE av SET exist_in_115 = NULL WHERE numbers_name = ?", (key,), action="黑名单删除")
                    cur_upd.execute(s, v)
                    cur_upd.close()
                    if os.path.exists(path):
                        os.remove(path)
                    log("[删除] 黑名单演员 {}：{}".format(clean_name, film_name))
                    deleted += 1
                    found += 1
                rec2 = cur2.fetchone()
            cur2.close()
            if found == 0:
                skipped += 1
            rec = cur.fetchone()
        con.commit()
        cur.close()
        con.close()
        # 统一汇报
        log("黑名单视频删除完成，共删除 {} 条独演，{} 个演员无匹配视频，{} 条多演员影片跳过".format(
            deleted, skipped, multi_performer))
        if skip_reasons:
            log("===== 以下演员被跳过，请手动判断 =====")
            for name, reason, detail in skip_reasons:
                log("[跳过] {} - {} - {}".format(name, reason, detail))
            log("===== 共 {} 个演员被跳过（白名单冲突 {} 个，高分保护 {} 个）=====".format(
                len(skip_reasons), whitelist_skipped, high_grade_skipped))
    except Exception as e:
        log("黑名单删除失败：{}".format(e))


def delete_lowgrade(log, grade):
    try:
        con = get_db_conn(timeout=30)
        cur = con.cursor()
        cur.execute("SELECT {} FROM av WHERE grade <= ? AND local_path IS NOT NULL".format(AV_COLUMNS), (grade,))
        rec = cur.fetchone()
        deleted = 0
        while rec is not None:
            key = rec[IDX_NUMBERS_NAME]
            path = rec[IDX_LOCAL_PATH]
            film_name = rec[IDX_NAME]
            cur_upd = con.cursor()
            s, v = _append_auto_fields("UPDATE av SET local_path = NULL WHERE numbers_name = ?", (key,), action="低分删除")
            cur_upd.execute(s, v)
            s, v = _append_auto_fields("UPDATE av SET exist_in_115 = NULL WHERE numbers_name = ?", (key,), action="低分删除")
            cur_upd.execute(s, v)
            cur_upd.close()
            if path and os.path.exists(path):
                os.remove(path)
            log("[删除] 低分({})：{}".format(rec[IDX_GRADE], film_name))
            deleted += 1
            rec = cur.fetchone()
        con.commit()
        cur.close()
        con.close()
        log("低分视频删除完成，共 {} 条".format(deleted))
    except Exception as e:
        log("低分删除失败：{}".format(e))


def delete_keyword(log, keyword):
    try:
        con = get_db_conn(timeout=30)
        cur = con.cursor()
        kw = "%" + keyword + "%"
        cur.execute("SELECT {} FROM av WHERE name LIKE ?".format(AV_COLUMNS), (kw,))
        rec = cur.fetchone()
        deleted = 0
        while rec is not None:
            path = rec[IDX_LOCAL_PATH]
            numbers_name = rec[IDX_NUMBERS_NAME]
            if path is not None:
                cur_upd = con.cursor()
                s, v = _append_auto_fields("UPDATE av SET local_path = NULL WHERE numbers_name = ?", (numbers_name,), action="关键词删除")
                cur_upd.execute(s, v)
                s, v = _append_auto_fields("UPDATE av SET exist_in_115 = NULL WHERE numbers_name = ?", (numbers_name,), action="关键词删除")
                cur_upd.execute(s, v)
                cur_upd.close()
                if os.path.exists(path):
                    os.remove(path)
                log("[删除] 关键词匹配：{}".format(path))
                deleted += 1
            rec = cur.fetchone()
        con.commit()
        cur.close()
        con.close()
        log("关键词删除完成，共 {} 条".format(deleted))
    except Exception as e:
        log("关键词删除失败：{}".format(e))


def clean_empty_subdirs(log, dst_path):
    """清理目标目录下空的 'XX分' 子目录"""
    if not os.path.exists(dst_path):
        return
    for entry in os.listdir(dst_path):
        sub = os.path.join(dst_path, entry)
        if not os.path.isdir(sub):
            continue
        if not entry.endswith("分"):
            continue
        try:
            # 如果目录为空，删除
            if not os.listdir(sub):
                os.rmdir(sub)
                log("[收集] 清理空目录：{}".format(entry))
        except Exception:
            pass


def flatten_scan(root_path, progress_cb=None):
    """扫描目录生成拍平方案。

    返回 (moves, empty_dirs, top_cnt)：
    moves = [(src, dst, note)]，note 为 "移动" 或 "重名改名"
    empty_dirs = [dir] 按深度从深到浅排序的可删除空目录列表

    progress_cb(stage, cur, total, note)：stage 为 "walk"（遍历目录，total=0 未知）
    或 "empty"（检测空目录，total=目录总数）。Z 盘上目录多时这一步很慢，
    没有回调的话界面会长时间毫无反应。
    """
    root_path = os.path.normpath(root_path)

    # dirpath -> 将被移走的文件名集合
    media_by_dir = {}
    all_dirs = set()
    dir_cnt = 0
    file_cnt = 0
    last_cb = 0.0

    for dirpath, dirnames, filenames in os.walk(root_path):
        # 跳过白名单目录（整个子树不进入，保证其内容不被移动/删除）
        dirnames[:] = [d for d in dirnames if d not in WHITE_LIST]
        dir_cnt += 1
        file_cnt += len(filenames)
        all_dirs.add(os.path.normpath(dirpath))
        for fn in filenames:
            ext = os.path.splitext(fn)[1].lower()
            if ext in FLATTEN_MEDIA_EXTS:
                media_by_dir.setdefault(os.path.normpath(dirpath), set()).add(fn)
        if progress_cb:
            now = time.time()
            if now - last_cb >= 0.25:
                last_cb = now
                progress_cb("walk", dir_cnt, 0, dirpath)

    # 顶层已有名字（含目录名，防止文件移到顶层时与目录撞名）
    taken = set()
    try:
        taken = {n.lower() for n in os.listdir(root_path)}
    except OSError:
        pass

    moves = []
    for d in sorted(media_by_dir.keys()):
        if d == root_path:
            continue  # 顶层文件不动
        for fn in sorted(media_by_dir[d]):
            src = os.path.join(d, fn)
            stem, ext = os.path.splitext(fn)
            name = fn
            i = 1
            while name.lower() in taken:
                name = "{}_{}{}".format(stem, i, ext)
                i += 1
            taken.add(name.lower())
            note = "移动" if name == fn else "重名改名"
            moves.append((src, os.path.join(root_path, name), note))

    # 计算移完后变空的目录（含只剩余空子目录的父目录）
    def is_empty_after(d):
        try:
            entries = os.listdir(d)
        except OSError:
            return False
        for e in entries:
            if e in media_by_dir.get(d, set()):
                continue  # 该文件将被移走
            full = os.path.normpath(os.path.join(d, e))
            if os.path.isdir(full) and full in all_dirs and is_empty_after(full):
                continue  # 空子目录，将被删除
            return False
        return True

    empty_dirs = []
    total_dirs = len(all_dirs)
    for checked, d in enumerate(
        sorted(all_dirs, key=lambda x: x.count(os.sep), reverse=True), 1
    ):
        if progress_cb:
            now = time.time()
            if now - last_cb >= 0.25 or checked == total_dirs:
                last_cb = now
                progress_cb("empty", checked, total_dirs, d)
        if d != root_path and is_empty_after(d):
            empty_dirs.append(d)

    empty_dirs.sort(key=lambda x: x.count(os.sep), reverse=True)
    top_cnt = len(media_by_dir.get(root_path, set()))
    return moves, empty_dirs, top_cnt


def scan_highgrade_dir(dst_path):
    """扫描高分收集目录，返回 {文件绝对路径: 所在子目录名} 的映射
    子目录名格式为 'XX分'，如 '90分'、'95分'、'100分'
    """
    result = {}
    if not os.path.exists(dst_path):
        return result
    for entry in os.listdir(dst_path):
        sub = os.path.join(dst_path, entry)
        if not os.path.isdir(sub):
            continue
        # 只处理 "XX分" 格式的子目录
        if not entry.endswith("分"):
            continue
        for f in os.listdir(sub):
            fp = os.path.join(sub, f)
            if os.path.isfile(fp) and f.endswith(".mp4"):
                result[fp] = entry
    return result


def generate_catalog_html(records, grade, html_path):
    """生成高分视频 HTML 目录清单"""
    import datetime
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    # 按评分分组（每分一组，与子目录对应）
    grade_groups = {}
    for r in records:
        g = r["grade"]
        band = "{}分".format(g)
        if band not in grade_groups:
            grade_groups[band] = []
        grade_groups[band].append(r)

    html = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>高分视频目录 (≥{}分)</title>
<style>
body {{ font-family: "Microsoft YaHei", "Segoe UI", sans-serif; margin: 20px; background: #1a1a2e; color: #e0e0e0; }}
h1 {{ color: #e94560; border-bottom: 2px solid #e94560; padding-bottom: 10px; }}
h2 {{ color: #0f3460; background: #16213e; padding: 8px 16px; border-radius: 6px; margin-top: 24px; }}
.summary {{ background: #16213e; padding: 12px 20px; border-radius: 8px; margin: 16px 0; }}
.summary span {{ color: #e94560; font-weight: bold; }}
table {{ width: 100%; border-collapse: collapse; margin: 12px 0; }}
th {{ background: #0f3460; color: #fff; padding: 10px 12px; text-align: left; }}
td {{ padding: 8px 12px; border-bottom: 1px solid #2a2a4a; }}
tr:hover {{ background: #16213e; }}
.grade {{ font-weight: bold; font-size: 16px; }}
.grade-100 {{ color: #ffd700; }}
.grade-90 {{ color: #e94560; }}
.grade-80 {{ color: #ff8c00; }}
.performer {{ color: #53a8b6; }}
a {{ color: #e94560; text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
</style>
</head>
<body>
<h1>★ 高分视频目录 (≥{}分)</h1>
<div class="summary">
生成时间：{} | 共 <span>{}</span> 部 |
""".format(grade, grade, now, len(records))

    for band in sorted(grade_groups.keys(), reverse=True):
        html += ' {} <span>{}</span> 部'.format(band, len(grade_groups[band]))

    html += """
</div>
"""

    for band in sorted(grade_groups.keys(), reverse=True):
        group = grade_groups[band]
        html += '<h2>{} ({}部)</h2>\n'.format(band, len(group))
        html += '<table>\n<tr><th>评分</th><th>番号</th><th>演员</th><th>片名</th><th>码制</th></tr>\n'
        for r in group:
            grade_class = "grade-100" if r["grade"] == 100 else ("grade-90" if r["grade"] >= 90 else "grade-80")
            html += '<tr><td class="grade {}">{}</td><td>{}</td><td class="performer">{}</td><td>{}</td><td>{}</td></tr>\n'.format(
                grade_class, r["grade"], r["designation"] or r["numbers_name"],
                r["performer"], r["film_name"], r["mosaic"]
            )
        html += '</table>\n'

    html += """
</body>
</html>"""

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)


def generate_m3u(records, m3u_path, dst_path):
    """生成 M3U 播放列表（使用相对路径，含子目录）"""
    with open(m3u_path, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for r in records:
            if not r["local_path"] or not os.path.exists(r["local_path"]):
                continue
            filename = os.path.basename(r["local_path"])
            grade_dir = "{}分".format(r["grade"])
            # 检查目标目录中是否有该文件
            dst_file = os.path.join(dst_path, grade_dir, filename)
            if os.path.exists(dst_file):
                f.write("#EXTINF:{},{} - {}\n".format(r["grade"], r["designation"] or r["numbers_name"], r["performer"]))
                f.write("{}/{}\n".format(grade_dir, filename))


def pipeline_worker(app, src, dst):
    """一键整理流水线：删垃圾=>重命名=>搬运=>清空=>入库=>删黑名单"""
    try:
        app._log("=== 步骤1：删除垃圾文件 ===")
        delete_garbage_recursive(app._log, src)
        app._log("=== 步骤2：重命名文件 ===")
        con_rename = get_db_conn(timeout=30)
        rename_records_recursive(app._log, src, con_rename)
        con_rename.close()
        app._log("=== 步骤3：搬运视频 ===")
        move_records_recursive(app._log, src, dst)
        app._log("=== 步骤4：清理空文件夹 ===")
        delete_empty_recursive(app._log, src)
        app._log("=== 步骤5：录入115 ===")
        app._check_115_count = 0
        con = get_db_conn(timeout=30)
        norm_index = _build_norm_fanhao_index(con)
        app._check_115_recursive(dst, con, norm_index)
        con.commit()
        con.close()
        app._log("=== 步骤6：删除黑名单视频 ===")
        delete_black(app._log)
        app._log("=== 流水线全部完成 ===")
    except Exception as e:
        app._log("流水线失败：{}".format(e))


def collect_preview_worker(app, grade, dst_path):
    """预览高分收集：扫描所有将执行的动作，然后弹窗让用户确认"""
    try:
        con = get_db_conn(timeout=30)
        cur = con.cursor()
        cur.execute(
            "SELECT {} FROM av WHERE grade >= ? AND local_path IS NOT NULL AND local_path != '' ORDER BY grade DESC, numbers_name".format(AV_COLUMNS),
            (grade,)
        )
        rows = cur.fetchall()
        cur.close()
        con.close()

        total = len(rows)
        if total == 0:
            app._log("未找到评分 >= {} 的视频".format(grade))
            return

        # 扫描旧文件
        old_files = scan_highgrade_dir(dst_path)

        # ---- 收集所有预览动作 ----
        actions = []  # list of dict: {type, detail, numbers_name, src, dst, grade}
        dst_drive = os.path.splitdrive(dst_path)[0].upper()

        # 阶段1：检查旧文件变更
        # 关键：只处理子目录与当前评分不匹配的文件，而不是把所有 < 当前阈值的文件都移走
        # 例如：用80分收集的80分文件在80分/目录下是正确的，用90分收集时不应移动
        # 同番号多条记录时（如一条80分一条90分），如果文件在高分子目录且高分记录指向此路径，不应移走
        if old_files:
            con2 = get_db_conn(timeout=30)
            cur2 = con2.cursor()
            for filepath, old_subdir in old_files.items():
                filename = os.path.basename(filepath)
                cur2.execute(
                    "SELECT numbers_name, grade, local_path FROM av WHERE local_path = ?",
                    (filepath,)
                )
                rec2 = cur2.fetchone()
                if rec2 is None:
                    fanhao_part = filename.split("-")[0] if "-" in filename else os.path.splitext(filename)[0]
                    cur2.execute(
                        "SELECT numbers_name, grade, local_path FROM av WHERE (numbers_name = ? OR designation = ?)",
                        (fanhao_part, fanhao_part)
                    )
                    rec2 = cur2.fetchone()
                    if rec2 is None:
                        actions.append({"type": "跳过", "detail": "DB未匹配，不处理", "numbers_name": filename[:40], "src": filepath, "dst": "", "grade": "?"})
                        continue
                new_grade = rec2[1]
                db_local_path = rec2[2]

                # 提取文件当前所在子目录的分数
                old_subdir_grade = None
                try:
                    old_subdir_grade = int(old_subdir.replace("分", ""))
                except (ValueError, AttributeError):
                    pass

                # 情况0：子目录分数与DB当前评分一致 → 文件在正确位置，不动
                if old_subdir_grade is not None and new_grade is not None and old_subdir_grade == new_grade:
                    continue

                # 情况0.5：同番号多条记录时，文件虽与当前记录评分不匹配，
                # 但如果有另一条评分==子目录分数的记录也指向此文件，则文件位置正确，不动
                # 例：SONE-153有80分和90分两条记录，文件在90分/下，匹配到80分记录时不该移走
                if old_subdir_grade is not None:
                    cur2.execute(
                        "SELECT COUNT(*) FROM av WHERE local_path = ? AND grade = ?",
                        (filepath, old_subdir_grade)
                    )
                    higher_match = cur2.fetchone()[0]
                    if higher_match > 0:
                        # 有评分==子目录分数的记录指向此文件，位置正确，不动
                        continue

                # 情况2：DB评分变更，但仍在阈值内 → 移到正确子目录
                if new_grade is not None and new_grade >= grade:
                    correct_subdir = "{}分".format(new_grade)
                    if old_subdir != correct_subdir:
                        correct_dir = os.path.join(dst_path, correct_subdir)
                        new_path = os.path.join(correct_dir, filename)
                        actions.append({
                            "type": "评分变更",
                            "detail": "{} => {}".format(old_subdir, correct_subdir),
                            "numbers_name": rec2[0],
                            "src": filepath,
                            "dst": new_path,
                            "grade": new_grade
                        })
                    continue

                # 情况3：DB评分为None或降到了子目录分数以下 → 真正的降级，移回原目录
                # 只有评分比子目录分数还低才是"降级"（说明之前是高分现在降了）
                if new_grade is None or (old_subdir_grade is not None and new_grade < old_subdir_grade):
                    if db_local_path and not db_local_path.startswith(dst_path):
                        orig_dir = os.path.dirname(db_local_path)
                    else:
                        orig_dir = os.path.dirname(filepath).rsplit(os.sep, 1)[0] + os.sep + "Hp"
                    new_path = os.path.join(orig_dir, filename)
                    actions.append({
                        "type": "降级移回",
                        "detail": "评分{}从{}移回原始目录".format(new_grade if new_grade is not None else "无", old_subdir),
                        "numbers_name": rec2[0],
                        "src": filepath,
                        "dst": new_path,
                        "grade": new_grade
                    })
                # 其他情况（如80分文件在90分目录但评分仍是80 → 评分变更移到80分目录）
                elif new_grade is not None:
                    correct_subdir = "{}分".format(new_grade)
                    if old_subdir != correct_subdir:
                        correct_dir = os.path.join(dst_path, correct_subdir)
                        if not os.path.exists(correct_dir):
                            os.makedirs(correct_dir, exist_ok=True)
                        new_path = os.path.join(correct_dir, filename)
                        actions.append({
                            "type": "评分变更",
                            "detail": "{} => {}".format(old_subdir, correct_subdir),
                            "numbers_name": rec2[0],
                            "src": filepath,
                            "dst": new_path,
                            "grade": new_grade
                        })
            cur2.close()
            con2.close()

        # 阶段2：新文件操作
        for rec in rows:
            numbers_name = rec[IDX_NUMBERS_NAME]
            rec_grade = rec[IDX_GRADE]
            local_path = rec[IDX_LOCAL_PATH]

            if not local_path or not os.path.exists(local_path):
                actions.append({
                    "type": "跳过",
                    "detail": "文件不存在",
                    "numbers_name": numbers_name,
                    "src": local_path or "(空)",
                    "dst": "",
                    "grade": rec_grade
                })
                continue

            filename = os.path.basename(local_path)
            grade_dir = os.path.join(dst_path, "{}分".format(rec_grade))
            dst_file = os.path.join(grade_dir, filename)

            # 已存在且大小相同 → 跳过
            if os.path.exists(dst_file):
                try:
                    src_size = os.path.getsize(local_path)
                    dst_size = os.path.getsize(dst_file)
                    if src_size == dst_size:
                        actions.append({
                            "type": "跳过",
                            "detail": "已存在且大小相同",
                            "numbers_name": numbers_name,
                            "src": local_path,
                            "dst": dst_file,
                            "grade": rec_grade
                        })
                        continue
                except Exception:
                    pass

            # 判断操作类型
            src_drive = os.path.splitdrive(local_path)[0].upper()
            if src_drive == dst_drive:
                op_type = "同盘移动"
                op_detail = "move（源文件移走，DB路径更新）"
            else:
                op_type = "跨盘复制"
                op_detail = "copy2（源文件保留）"

            actions.append({
                "type": op_type,
                "detail": op_detail,
                "numbers_name": numbers_name,
                "src": local_path,
                "dst": dst_file,
                "grade": rec_grade
            })

        # ---- 弹出预览窗口 ----
        app._post(lambda: app._show_collect_preview(grade, dst_path, actions, rows))

    except Exception as e:
        app._log("高分收集预览失败：{}".format(e))


def collect_highgrade_worker(app, grade, dst_path):
    """高分收集：将评分 >= grade 的视频复制到目标目录（按分数分子目录），并生成 HTML 目录清单

    增量更新逻辑：
    - 已存在且大小相同的文件跳过，不重复复制
    - 评分变更的文件自动移动到正确子目录
    - 评分降至阈值以下的文件自动删除
    - 同盘使用 move+move 回（服务端操作，秒完成），跨盘回退 shutil.copy2
    """
    try:
        # 确保目标目录存在
        if not os.path.exists(dst_path):
            os.makedirs(dst_path, exist_ok=True)

        con = get_db_conn(timeout=30)
        cur = con.cursor()
        cur.execute(
            "SELECT {} FROM av WHERE grade >= ? AND local_path IS NOT NULL AND local_path != '' ORDER BY grade DESC, numbers_name".format(AV_COLUMNS),
            (grade,)
        )
        rows = cur.fetchall()
        cur.close()
        con.close()

        total = len(rows)
        if total == 0:
            app._log("未找到评分 >= {} 的视频".format(grade))
            return

        app._log("找到 {} 条评分 >= {} 的视频，开始处理...".format(total, grade))

        # ---- 阶段1：同步旧文件（处理评分变更/降级） ----
        # 安全策略：只处理子目录与DB评分不匹配的文件
        # 关键：80分文件在80分/目录下是正确的，即使当前阈值是90也不应移动
        # 只有真正评分变更（如90→80）或从高分降级才需要处理
        moved = 0
        removed = 0
        old_files = scan_highgrade_dir(dst_path)
        if old_files:
            app._log("[收集] 阶段1：同步旧文件（共{}个，检查评分变更/降级）...".format(len(old_files)))
            con2 = get_db_conn(timeout=30)
            cur2 = con2.cursor()
            for filepath, old_subdir in old_files.items():
                filename = os.path.basename(filepath)
                # 用 DB 的 local_path 字段反查，而非从文件名猜测番号（更可靠）
                cur2.execute(
                    "SELECT numbers_name, grade, local_path FROM av WHERE local_path = ?",
                    (filepath,)
                )
                rec2 = cur2.fetchone()
                if rec2 is None:
                    # DB 中没有指向此路径的记录，可能是重命名后路径变了
                    # 尝试用文件名匹配（fallback，但不删除）
                    fanhao_part = filename.split("-")[0] if "-" in filename else os.path.splitext(filename)[0]
                    cur2.execute(
                        "SELECT numbers_name, grade, local_path FROM av WHERE (numbers_name = ? OR designation = ?)",
                        (fanhao_part, fanhao_part)
                    )
                    rec2 = cur2.fetchone()
                    if rec2 is None:
                        app._log("[收集] 跳过(DB未匹配)：{}".format(filename[:60]))
                        continue
                new_grade = rec2[1]
                db_local_path = rec2[2]

                # 提取文件当前所在子目录的分数
                old_subdir_grade = None
                try:
                    old_subdir_grade = int(old_subdir.replace("分", ""))
                except (ValueError, AttributeError):
                    pass

                # 子目录分数与DB评分一致 → 文件在正确位置，不动
                if old_subdir_grade is not None and new_grade is not None and old_subdir_grade == new_grade:
                    continue

                # 同番号多条记录时，文件虽与当前记录评分不匹配，
                # 但如果有另一条评分==子目录分数的记录也指向此文件，则位置正确，不动
                # 例：SONE-153有80分和90分两条，文件在90分/下，匹配到80分那条时不该移走
                if old_subdir_grade is not None:
                    cur2.execute(
                        "SELECT COUNT(*) FROM av WHERE local_path = ? AND grade = ?",
                        (filepath, old_subdir_grade)
                    )
                    higher_match = cur2.fetchone()[0]
                    if higher_match > 0:
                        continue

                # DB评分变更，仍在阈值内 → 移到正确子目录
                if new_grade is not None and new_grade >= grade:
                    correct_subdir = "{}分".format(new_grade)
                    if old_subdir != correct_subdir:
                        correct_dir = os.path.join(dst_path, correct_subdir)
                        if not os.path.exists(correct_dir):
                            os.makedirs(correct_dir, exist_ok=True)
                        new_path = os.path.join(correct_dir, filename)
                        try:
                            shutil.move(filepath, new_path)
                            try:
                                link_db_cmd("UPDATE av SET local_path = ? WHERE numbers_name = ?", (new_path, rec2[0]), action="高分收集-评分变更")
                            except Exception:
                                pass
                            moved += 1
                            app._log("[收集] 评分变更：{} {} => {} ({}分→{}分)".format(filename[:60], old_subdir, correct_subdir, old_subdir.replace("分", ""), new_grade))
                        except Exception as e:
                            app._log("[收集] 移动失败：{} - {}".format(filename[:60], e))
                    continue

                # DB评分为None或比子目录分数还低 → 真正的降级，移回原始目录
                if new_grade is None or (old_subdir_grade is not None and new_grade < old_subdir_grade):
                    try:
                        if db_local_path and not db_local_path.startswith(dst_path):
                            orig_dir = os.path.dirname(db_local_path)
                        else:
                            orig_dir = os.path.dirname(filepath).replace(os.sep + old_subdir, "")
                            if orig_dir == os.path.dirname(filepath):
                                orig_dir = os.path.dirname(filepath).rsplit(os.sep, 1)[0] + os.sep + "Hp"
                        if not os.path.exists(orig_dir):
                            os.makedirs(orig_dir, exist_ok=True)
                        new_path = os.path.join(orig_dir, filename)
                        if os.path.exists(new_path):
                            app._log("[收集] 降级跳过(目标已存在)：{}".format(filename[:60]))
                            continue
                        shutil.move(filepath, new_path)
                        removed += 1
                        try:
                            link_db_cmd("UPDATE av SET local_path = ? WHERE numbers_name = ?", (new_path, rec2[0]), action="高分收集-降级移回")
                        except Exception:
                            pass
                        app._log("[收集] 降级移回：{} (当前{}分，从{}移回{})".format(filename[:60], new_grade, old_subdir, orig_dir))
                    except Exception as e:
                        app._log("[收集] 降级处理失败：{} - {}".format(filename[:60], e))
                elif new_grade is not None:
                    # 其他情况：如90分文件在80分目录（不在阈值内但子目录不对）→ 移到正确子目录
                    correct_subdir = "{}分".format(new_grade)
                    if old_subdir != correct_subdir:
                        correct_dir = os.path.join(dst_path, correct_subdir)
                        if not os.path.exists(correct_dir):
                            os.makedirs(correct_dir, exist_ok=True)
                        new_path = os.path.join(correct_dir, filename)
                        try:
                            shutil.move(filepath, new_path)
                            try:
                                link_db_cmd("UPDATE av SET local_path = ? WHERE numbers_name = ?", (new_path, rec2[0]), action="高分收集-评分变更")
                            except Exception:
                                pass
                            moved += 1
                            app._log("[收集] 评分变更：{} {} => {}".format(filename[:60], old_subdir, correct_subdir))
                        except Exception as e:
                            app._log("[收集] 移动失败：{} - {}".format(filename[:60], e))
            cur2.close()
            con2.close()
            clean_empty_subdirs(app._log, dst_path)

        if moved > 0 or removed > 0:
            app._log("[收集] 阶段1完成：评分移动 {} 条，降级移回 {} 条".format(moved, removed))
        else:
            app._log("[收集] 阶段1完成：无旧文件需同步")

        # ---- 阶段2：复制新文件 ----
        app._log("[收集] 阶段2：复制文件（共{}条）...".format(total))
        copied = 0
        move_copy = 0  # 同盘 move+move 回
        skipped_no_file = 0
        skipped_exists = 0
        failed = 0
        records = []  # 用于生成 HTML 报告
        total_bytes = 0
        t_start = time.time()

        # 检测源盘和目标盘是否同盘
        dst_drive = os.path.splitdrive(dst_path)[0].upper()

        for i, rec in enumerate(rows):
            numbers_name = rec[IDX_NUMBERS_NAME]
            film_name = rec[IDX_FILM_NAME] or rec[IDX_NAME] or ""
            performer = rec[IDX_PERFORMER] or ""
            rec_grade = rec[IDX_GRADE]
            local_path = rec[IDX_LOCAL_PATH]
            mosaic = rec[IDX_MOSAIC] or ""
            designation = rec[IDX_DESIGNATION] or ""

            records.append({
                "numbers_name": numbers_name,
                "designation": designation,
                "film_name": film_name,
                "performer": performer,
                "grade": rec_grade,
                "mosaic": mosaic,
                "local_path": local_path,
            })

            if not local_path or not os.path.exists(local_path):
                skipped_no_file += 1
                app._log("[收集] [{}/{}] 跳过(文件不存在)：{}".format(i + 1, total, local_path or numbers_name))
                continue

            filename = os.path.basename(local_path)
            grade_dir = os.path.join(dst_path, "{}分".format(rec_grade))
            if not os.path.exists(grade_dir):
                os.makedirs(grade_dir, exist_ok=True)
            dst_file = os.path.join(grade_dir, filename)

            # 已存在且大小相同 → 跳过
            if os.path.exists(dst_file):
                src_size = os.path.getsize(local_path)
                dst_size = os.path.getsize(dst_file)
                if src_size == dst_size:
                    skipped_exists += 1
                    continue

            # 获取文件大小
            src_size = os.path.getsize(local_path)
            size_mb = src_size / 1024 / 1024
            t_copy_start = time.time()
            copy_method = ""

            try:
                src_drive = os.path.splitdrive(local_path)[0].upper()
                if src_drive == dst_drive:
                    # 同盘：115网盘等服务端文件系统，shutil.move是服务端操作（秒完成）
                    # shutil.copy2是本地IO（极慢），os.link不支持
                    # 所以同盘只能move，源目录文件会被移走
                    shutil.move(local_path, dst_file)
                    # 同盘move后更新数据库中的local_path
                    try:
                        link_db_cmd("UPDATE av SET local_path = ? WHERE numbers_name = ?", (dst_file, numbers_name), action="高分收集-移动")
                    except Exception as db_err:
                        app._log("[收集] DB路径更新失败：{} - {}".format(numbers_name, db_err))
                    copy_method = "同盘移动"
                    move_copy += 1
                else:
                    # 跨盘：copy2
                    shutil.copy2(local_path, dst_file)
                    copy_method = "跨盘复制"
                    copied += 1

                total_bytes += src_size
                t_copy_end = time.time()
                elapsed = t_copy_end - t_copy_start

                if elapsed > 0.1:
                    speed_mbps = size_mb / elapsed
                    app._log("[收集] [{}/{}] {} {} => {}分/{} ({:.0f}MB, {:.1f}s, {:.0f}MB/s)".format(
                        i + 1, total, copy_method, numbers_name, rec_grade, filename, size_mb, elapsed, speed_mbps))
                else:
                    app._log("[收集] [{}/{}] {} {} => {}分/{} ({:.0f}MB, {:.1f}s)".format(
                        i + 1, total, copy_method, numbers_name, rec_grade, filename, size_mb, elapsed))

            except Exception as e:
                failed += 1
                app._log("[收集] [{}/{}] 失败：{} - {}".format(i + 1, total, numbers_name, e))

        # ---- 阶段2汇总 ----
        t_total = time.time() - t_start
        total_mb = total_bytes / 1024 / 1024
        if t_total > 0:
            avg_speed = total_mb / t_total
            app._log("[收集] 阶段2完成：共处理 {:.0f}MB，耗时 {:.1f}s，平均 {:.0f}MB/s".format(total_mb, t_total, avg_speed))
        else:
            app._log("[收集] 阶段2完成：共处理 {:.0f}MB，耗时 {:.1f}s".format(total_mb, t_total))

        # ---- 阶段3：生成报告 ----
        html_path = os.path.join(dst_path, "highgrade_catalog.html")
        try:
            generate_catalog_html(records, grade, html_path)
            app._log("[收集] HTML目录清单已生成：{}".format(html_path))
        except Exception as e:
            app._log("[收集] HTML清单生成失败：{}".format(e))

        m3u_path = os.path.join(dst_path, "highgrade_playlist.m3u")
        try:
            generate_m3u(records, m3u_path, dst_path)
            app._log("[收集] M3U播放列表已生成：{}".format(m3u_path))
        except Exception as e:
            app._log("[收集] M3U生成失败：{}".format(e))

        app._log("===== 高分收集完成 ===== 总计 {} 条 | 同盘移动 {} | 跨盘复制 {} | 已存在跳过 {} | 文件不存在 {} | 失败 {} | 评分移动 {} | 降级删除 {} | 总大小 {:.0f}MB | 耗时 {:.1f}s".format(
            total, move_copy, copied, skipped_exists, skipped_no_file, failed, moved, removed, total_mb, t_total))

    except Exception as e:
        app._log("高分收集失败：{}".format(e))


def flatten_preview_worker(app, path):
    app._progress_start("flatten", "扫描目录中…")
    app._log("拍平预览：开始扫描 {}".format(path))

    def cb(stage, cur, total, note):
        if stage == "walk":
            app._progress_update("flatten", cur=0, total=0,
                                  text="已遍历 {} 个目录 · {}".format(
                                      cur, os.path.basename(note) or note))
            app._log_throttled(
                "flat_scan",
                "[拍平扫描] 已遍历 {} 个目录，当前：{}".format(cur, note), 1.2)
        else:
            app._progress_update("flatten", cur=cur, total=total,
                                  text="检测空目录 · {}".format(
                                      os.path.basename(note) or note))
            app._log_throttled(
                "flat_empty",
                "[拍平扫描] 检测空目录 {}/{}".format(cur, total), 1.2)

    try:
        moves, empty_dirs, top_cnt = flatten_scan(path, progress_cb=cb)
    except Exception as e:
        app._log("拍平预览失败：{}".format(e))
        app._progress_finish("flatten", "扫描失败")
        return

    if not moves and not empty_dirs:
        app._progress_finish("flatten", "扫描完成，无可处理项")
        if top_cnt > 0:
            app._log(
                "拍平预览：子目录中没有待移动的照片/视频；"
                "顶层已有 {} 个照片/视频（保持不动）".format(top_cnt)
            )
        else:
            app._log("拍平预览：没有需要移动的照片/视频")
        return
    app._progress_finish(
        "flatten", "扫描完成：{} 个待移动，{} 个空目录".format(len(moves), len(empty_dirs)))
    if top_cnt > 0:
        app._log("拍平预览：顶层已有 {} 个照片/视频（保持不动）".format(top_cnt))
    app._post(lambda: app._show_flatten_preview(path, moves, empty_dirs, top_cnt))


def flatten_execute_worker(app, path):
    app._progress_start("flatten", "扫描目录中…")

    def scan_cb(stage, cur, total, note):
        if stage == "walk":
            app._progress_update("flatten", cur=0, total=0,
                                  text="已遍历 {} 个目录".format(cur))
            app._log_throttled(
                "flat_scan",
                "[拍平-扫描] 已遍历 {} 个目录，当前：{}".format(cur, note), 1.2)
        else:
            app._progress_update("flatten", cur=cur, total=total,
                                  text="检测空目录 · {}".format(
                                      os.path.basename(note) or note))

    try:
        moves, empty_dirs, top_cnt = flatten_scan(path, progress_cb=scan_cb)
    except Exception as e:
        app._log("拍平执行失败（扫描阶段）：{}".format(e))
        app._progress_finish("flatten", "扫描失败")
        return

    if not moves and not empty_dirs:
        app._progress_finish("flatten", "无可处理项")
        if top_cnt > 0:
            app._log(
                "拍平执行：子目录中没有待移动的照片/视频；"
                "顶层已有 {} 个照片/视频（保持不动）".format(top_cnt)
            )
        else:
            app._log("拍平执行：没有需要处理的文件")
        return

    total_moves = len(moves)
    total_rmdir = len(empty_dirs)
    # 整个操作算一条进度（移动 + 删目录），避免阶段切换时进度条倒退
    total_all = total_moves + total_rmdir
    app._log("拍平执行：共 {} 个文件待移动，{} 个空目录待删除".format(
        total_moves, total_rmdir))
    ok = fail = rename_cnt = 0
    for idx, (src, dst, note) in enumerate(moves, 1):
        base = os.path.basename(src)
        # 逐个文件刷新进度条（不走日志队列，界面即时变化）
        app._progress_update("flatten", cur=idx, total=total_all, text=base)

        if not os.path.exists(src):
            fail += 1
            app._log("[拍平] 源文件不存在，跳过：{}".format(src))
            continue
        # 执行时如果目标又被占用（预览后目录发生变化），重新找空闲名字
        if os.path.exists(dst):
            stem, ext = os.path.splitext(dst)
            i = 1
            while os.path.exists("{}_{}{}".format(stem, i, ext)):
                i += 1
            dst = "{}_{}{}".format(stem, i, ext)
            note = "重名改名"
        try:
            os.rename(src, dst)
            ok += 1
            if note == "重名改名":
                rename_cnt += 1
                app._log("[拍平-改名] {} => {}".format(src, dst))
            else:
                # 普通移动也按秒节流打一条，避免"半天没动静"
                app._log_throttled(
                    "flat_move",
                    "[拍平] {}/{} 移动 {}".format(idx, total_moves, base), 1.0)
        except OSError as e:
            fail += 1
            app._log("[拍平-失败] {}：{}".format(src, e))

    # 删空目录阶段同样给进度（接着移动阶段的进度往后走）
    rmdir_ok = rmdir_fail = 0
    for idx, d in enumerate(empty_dirs, 1):  # 已按深度从深到浅排序
        app._progress_update(
            "flatten", cur=total_moves + idx, total=total_all,
            text="删除空目录 · {}".format(os.path.basename(d) or d))
        try:
            os.rmdir(d)
            rmdir_ok += 1
            app._log_throttled(
                "flat_rmdir",
                "[拍平-删目录] {}/{} {}".format(
                    total_moves + idx, total_all, d), 1.0)
        except OSError as e:
            rmdir_fail += 1
            app._log("[拍平] 删空目录失败 {}: {}".format(d, e))

    app._progress_finish(
        "flatten", "完成：移动 {} 个，删目录 {} 个".format(ok, rmdir_ok))
    app._log(
        "拍平执行完成：移动成功 {} 个（其中改名 {} 个），失败 {} 个；"
        "删空目录成功 {} 个，失败 {} 个".format(ok, rename_cnt, fail, rmdir_ok, rmdir_fail)
    )
