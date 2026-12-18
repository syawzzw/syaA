# -*- coding: utf-8 -*-
"""小说爬取：详情页 / 目录 / 章节下载、增量更新、全站发现。

这些函数在后台线程运行，不 import tkinter。通过 app（界面宿主）回调界面：
  app._log(msg) / app._post(fn)            日志与投递到界面线程
  app._update_book_progress(pct, a, b) / app._book_done() / app._book_ui_restore(spec)
  app.book_running                        停止标志（用户点「停止」后置 False）
  app.book_stats / app._book_processed / app._book_total   进度统计
"""
import json
import os
import random
import re
import time

from .http import (AntiCaptchaRedirect, _classify_error, _cleanup_stale_connections,
                   _get_cooldown_seconds, _ssl_error_streak, get_url_txt_streaming,
                   get_url_txt_without_cookie)

# 小说索引文件（相对当前工作目录，与原 gui_app 模块级常量一致）
BOOK_INDEX_FILE = os.path.join(".", "output", "book", "book_index.json")


def book_update_worker(app, root_url, books_to_update, skip_existing):
    """基于本地索引的增量更新工作线程

    参数:
        root_url: 网站根URL
        books_to_update: [(book_id, entry_dict), ...] 从本地索引加载
        skip_existing: True=跳过已有卷, False=强制重新下载
    """
    total = len(books_to_update)
    app._log("开始小说更新：共{}本书 | 模式: {}".format(
        total, "跳过已有卷" if skip_existing else "强制全下"))
    app._log("策略: 逐本访问详情页 → 对比分卷/章节 → 只下载新增内容 → 追加合并")

    for idx, (book_id, entry) in enumerate(books_to_update):
        if not app.book_running:
            app._log("[更新] 用户中断")
            break

        # 更新进度
        app._book_processed = idx + 1
        pct = app._book_processed * 100 // total if total > 0 else 0
        app._post(lambda _a0=pct, _a1=app._book_processed, _a2=total: app._update_book_progress(_a0, _a1, _a2))

        id_start_time = time.time()

        # 从 entry 获取已存储信息
        stored_book_name = entry.get("book_name", "未知")
        stored_author = entry.get("author", "")
        already_parts = set(entry.get("downloaded_parts", []))
        existing_fpath = entry.get("file_path")
        stored_detail_url = entry.get("detail_url", "")
        stored_latest_chapter = entry.get("latest_chapter_num", 0) or 0
        stored_is_completed = entry.get("is_completed", False)

        app._log(">> [id={}/第{}/{}] {}".format(
            book_id, idx + 1, total, stored_book_name))

        # ===== 第1步：访问详情页获取最新元数据 =====
        detail_url = stored_detail_url or (root_url.rstrip("/") + "/" + str(book_id) + "/txt.html")
        book_name, author, parts_info, latest_chapter, is_completed = app._fetch_book_meta(
            detail_url, book_id)

        if book_name is None:
            app.book_stats["fail"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 失败 | 无法访问详情页 | 耗时{}s".format(book_id, cost_sec))
            continue

        if not parts_info:
            app.book_stats["empty"] += 1
            app._log("<< [id={}] 无分卷链接，跳过".format(book_id))
            continue

        total_parts = len(parts_info)

        # ===== 判断是否跳过（已完结）=====
        if is_completed or stored_is_completed:
            app._update_book_entry(
                book_id, book_name, author, total_parts,
                list(already_parts), existing_fpath, detail_url,
                latest_chapter or 0, is_completed=True)
            app.book_stats["skip"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 已完结，跳过 | {} | {}s".format(
                book_id, book_name, cost_sec))
            continue

        # ===== 准备新增内容 =====
        new_part_count = total_parts - len(already_parts)
        need_chapter_update = False
        if latest_chapter and latest_chapter > stored_latest_chapter:
            need_chapter_update = True
            app._log("   [id={}] ⚠ 新章节! 第{}章 > 本地第{}章 (+{})".format(
                book_id, latest_chapter, stored_latest_chapter,
                latest_chapter - stored_latest_chapter))

        # 无新内容 → 秒跳
        should_skip = (new_part_count == 0 and not need_chapter_update)
        if should_skip:
            app._update_book_entry(
                book_id, book_name, author, total_parts,
                list(already_parts), existing_fpath, detail_url,
                latest_chapter, is_completed)
            app.book_stats["skip"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 已是最新，跳过 | {}/{}卷 | {}s".format(
                book_id, book_name, len(already_parts), total_parts, cost_sec))
            continue

        # ===== 第2步：下载新增分卷 =====
        app._log("   [id={}] 增量 | 共{}卷 需下{}卷...".format(
            book_id, total_parts, new_part_count))

        downloaded_parts = []
        newly_downloaded_nums = []

        # 如果 skip_existing=False，重新下载所有卷
        if not skip_existing:
            parts_to_process = parts_info
        else:
            parts_to_process = [
                (pl, pu) for i, (pl, pu) in enumerate(parts_info, 1)
                if i not in already_parts
            ]

        for part_idx, (part_label, part_url) in enumerate(parts_to_process, 1):
            if not app.book_running:
                break

            content = app._download_txt_with_retry(part_url, book_id, part_idx)
            if content is not None:
                downloaded_parts.append((part_label, content))
                # 提取卷号用于追踪
                part_no = 0
                m = re.search(r'\(?(\d+)\s*[-~]', part_label)
                if m:
                    part_no = int(m.group(1))
                else:
                    m2 = re.search(r'第?(\d+)卷', part_label)
                    if m2:
                        part_no = int(m2.group(1))
                if part_no > 0:
                    newly_downloaded_nums.append(part_no)

            # 分卷间延迟
            if part_idx < len(parts_to_process):
                time.sleep(random.uniform(1.0, 2.0))

        if not app.book_running and not downloaded_parts:
            continue

        # ===== 第3步：写入文件 + 章节增量 =====
        all_downloaded = sorted(set(list(already_parts) + newly_downloaded_nums))
        final_chapter = latest_chapter or stored_latest_chapter
        total_bytes = 0
        chap_append_count = 0

        if downloaded_parts or (need_chapter_update and existing_fpath):
            try:
                if (existing_fpath and os.path.exists(existing_fpath)):
                    fpath = existing_fpath
                    write_mode = "a"
                else:
                    # 需要创建新文件
                    day_name = time.strftime("%Y%m%d")
                    book_dir = os.path.join(".", "output", "book", day_name)
                    os.makedirs(book_dir, exist_ok=True)
                    fname = "{}-{}-{}.txt".format(book_id, book_name, author or "未知")
                    fname = re.sub(r'[\\/:*?"<>|]', '_', fname)
                    fpath = os.path.join(book_dir, fname)
                    write_mode = "w"

                with open(fpath, write_mode, encoding="utf-8") as f:
                    if write_mode == "w":
                        f.write("=" * 50 + "\n")
                        f.write("书名: {}\n".format(book_name))
                        f.write("作者: {}\n".format(author or "未知"))
                        f.write("来源: {}\n".format(detail_url))
                        f.write("分卷数: {}/{}\n".format(
                            len(all_downloaded), total_parts))
                        f.write("爬取时间: {}\n".format(
                            time.strftime("%Y-%m-%d %H:%M:%S")))
                        f.write("=" * 50 + "\n\n")
                    else:
                        f.write("\n\n")
                        f.write("=" * 50 + "\n")
                        f.write("--- 增量更新: {} ---\n".format(
                            time.strftime("%Y-%m-%d %H:%M:%S")))
                        f.write("=" * 50 + "\n\n")

                    for plabel, pcontent in downloaded_parts:
                        f.write("\n" + "=" * 50 + "\n")
                        f.write("--- 分卷: {} ---\n".format(plabel))
                        f.write("=" * 50 + "\n\n")
                        f.write(pcontent)
                        f.write("\n")
                        total_bytes += len(pcontent)

                app._update_book_entry(
                    book_id, book_name, author, total_parts,
                    all_downloaded, fpath, detail_url,
                    final_chapter, is_completed)

                # ===== 章节级增量 =====
                if need_chapter_update and stored_latest_chapter > 0:
                    app._log("   [id={}] 章节增量 (第{}→{}章)...".format(
                        book_id, stored_latest_chapter, latest_chapter))
                    root_m = re.match(r'(https?://[^/]+)', root_url)
                    base_root = root_m.group(1) if root_m else root_url
                    new_chaps = app._fetch_directory_chapters(
                        base_root, book_id, known_max=stored_latest_chapter)
                    if new_chaps:
                        try:
                            with open(fpath, "a", encoding="utf-8") as f:
                                f.write("\n\n")
                                f.write("=" * 50 + "\n")
                                f.write("--- 增量更新: 新增 {} 章 ---\n".format(
                                    len(new_chaps)))
                                f.write("更新时间: {}\n".format(
                                    time.strftime("%Y-%m-%d %H:%M:%S")))
                                f.write("=" * 50 + "\n\n")

                                for ci, (cn, ct, cu) in enumerate(new_chaps, 1):
                                    if not app.book_running:
                                        break
                                    clabel = "第{}章 {}".format(cn, ct) if cn > 0 else ct
                                    ch_text = app._download_single_chapter(
                                        cu, book_id, clabel)
                                    if ch_text:
                                        f.write("\n## {}\n\n{}\n\n".format(
                                            clabel, ch_text))
                                        total_bytes += len(ch_text.encode('utf-8'))
                                        chap_append_count += 1

                            mx = max([c[0] for c in new_chaps if c[0] > 0],
                                     default=0)
                            final_chapter = max(final_chapter, mx)
                            app._update_book_entry(
                                book_id, book_name, author, total_parts,
                                all_downloaded, fpath, detail_url,
                                final_chapter, is_completed)
                        except Exception as e:
                            app._log("   [id={}] 章节追加失败: {}".format(
                                book_id, e))

                cost_sec = round(time.time() - id_start_time, 1)
                mtag = ""
                if downloaded_parts:
                    mtag = "[+{}卷]".format(len(downloaded_parts))
                if chap_append_count > 0:
                    mtag += "[+{}章]".format(chap_append_count)
                app._log("<< [id={}] 完成{} | {} | {}/{}卷 | {}字节 | {}s".format(
                    book_id, mtag, book_name, len(all_downloaded),
                    total_parts, total_bytes, cost_sec))
                app.book_stats["success"] += 1

            except Exception as e:
                app._log("   [id={}] 写入失败: {}".format(book_id, e))
                app.book_stats["fail"] += 1
        else:
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 所有操作均失败 | {}s".format(book_id, cost_sec))
            app.book_stats["fail"] += 1

    # ===== 汇总统计 =====
    app._log("=" * 50)
    if not app.book_running:
        app._log("[用户中断] 小说更新被手动停止")
    else:
        app._log("小说更新完成！")
    sk = app.book_stats.get("skip", 0)
    sl = ("成功: {} | 无分卷: {} | 失败: {}".format(
            app.book_stats["success"],
            app.book_stats["empty"],
            app.book_stats["fail"]))
    if sk > 0:
        sl += " | 跳过(含完结): {}".format(sk)
    sl += " | 总计: {}/{}".format(app._book_processed, total)
    app._log(sl)
    app._log("=" * 50)

    # 恢复UI
    app._post(lambda: app._book_ui_restore({'book_start': 'normal', 'book_fullsite': 'normal', 'book_update': 'normal', 'book_stop': 'disabled', 'status': '就绪', 'progress': 100}))


def fullsite_phase1_discover(app, root_url):
    """流式全站爬取：边采集列表页边下载小说。
    
    流程：
      1. 加载本地索引（用于判断新书/已完结跳过）
      2. 爬取第N页列表 → 提取书籍ID → 立即逐本下载
      3. 继续第N+1页，直到全部完成或用户中断
    """
    list_base = root_url.rstrip("/") + "/zuixin"
    total_pages = 0
    full_start = time.time()

    # ===== 预加载本地索引 =====
    book_index = app._load_book_index()
    app._log("[全站] 本地索引已加载: {}本".format(len(book_index)))

    # ===== 初始化统计 & 进度 =====
    app.book_stats = {"success": 0, "empty": 0, "fail": 0, "retry_ok": 0, "skip": 0}
    app._book_processed = 0
    app._book_total = 0  # 流式模式下总数未知
    seen_ids = set()      # 本次会话已处理的ID（跨页去重）

    try:
        first_url = list_base + "/1.html"
        app._log("[全站] 第1页: {}".format(first_url))
        html = get_url_txt_without_cookie(first_url)
        if not html or len(html) < 200:
            app._log("[全站] ✗ 列表页请求失败，无法获取书籍列表")
            app._post(lambda: app._book_ui_restore({'book_start': 'normal', 'book_fullsite': 'normal', 'book_update': 'normal', 'status': '就绪'}))
            return

        # 提取总页数：从分页区域找 "末页" 链接或 "1/408" 格式
        # 限定分页上下文，避免匹配到日期(2026/06)等无关数字
        page_match = re.search(r'(?:页\s*|page\s*|共\s*)(\d+)/(\d+)', html, re.I)
        if page_match:
            total_pages = int(page_match.group(2))
            # 合理性校验：单站不可能超过10万页，匹配到异常值则忽略
            if total_pages > 100000:
                app._log("[全站] ⚠ 页数异常({})，跳过正则匹配".format(total_pages))
                total_pages = 0
        else:
            last_match = re.search(r'href=["\'].*?/zuixin/(\d+)\.html["\'][^>]*>[^<]*末', html, re.I)
            if last_match:
                total_pages = int(last_match.group(1))

        if total_pages == 0:
            # 尝试从 "末页" 或最后一页链接推断
            page_nums = re.findall(r'/zuixin/(\d+)\.html', html)
            if page_nums:
                total_pages = max(int(p) for p in page_nums)

        if total_pages == 0:
            total_pages = 1  # 至少有第1页
        app._log("[全站] 检测到共 {} 页（每页约10本） | 模式: 流式(边采边下)".format(total_pages))

        # 处理第1页的书籍
        ids_from_page = app._extract_book_ids_from_list(html)
        app._log("[全站] 第1页 → 发现{}本".format(len(ids_from_page)))
        app._process_page_books(root_url, ids_from_page, book_index, seen_ids)

        # 继续抓取剩余页面（流式模式：每页采集后立即下载）
        # 反爬策略：
        #   1. 基础延迟 2~4s 随机（避免固定间隔被识别）
        #   2. 连续失败自动加长冷却（指数退避，上限 30s）
        #   3. 检测反爬重定向/验证码页面，触发长冷却
        #   4. 每采集 50 页额外暂停 5s（模拟人类休息）
        _consecutive_fails = 0   # 连续失败计数（列表页级别）
        _base_delay = 2.5        # 基础秒数

        for page in range(2, total_pages + 1):
            if not app.book_running:
                app._log("[全站] 用户中断")
                break

            page_url = list_base + "/{}.html".format(page)

            # === 自适应延迟（本次请求前）===
            if _consecutive_fails > 0:
                # 指数退避：失败越多等越久
                fail_delay = min(_base_delay * (2 ** _consecutive_fails), 30)
            else:
                fail_delay = 0

            # 基础随机延迟 2~4s + 失败惩罚延迟
            rand_delay = _base_delay + random.uniform(-0.8, 1.5) + fail_delay
            time.sleep(rand_delay)

            try:
                page_html = get_url_txt_without_cookie(page_url)
                if page_html and len(page_html) > 200:
                    # === 反爬检测（强信号优先） ===
                    lower_html = page_html.lower()
                    anticrawl_signals = []

                    if 'google.com' in page_html or 'google' in lower_html[:500]:
                        anticrawl_signals.append("重定向到Google")
                    if 'captcha' in lower_html or '验证码' in page_html:
                        anticrawl_signals.append("验证码页面")
                    if 'cloudflare' in lower_html:
                        anticrawl_signals.append("Cloudflare防护")
                    if '人机' in page_html or 'robot' in lower_html:
                        anticrawl_signals.append("人机检测")
                    if ('just a moment' in lower_html
                            or 'attention required' in lower_html):
                        anticrawl_signals.append("CF挑战页")

                    # 强信号命中 → 直接判反爬，无需尝试解析
                    if anticrawl_signals:
                        _consecutive_fails += 1
                        signal_str = " | ".join(anticrawl_signals)
                        cooldown = min(_consecutive_fails * 10, 60)
                        app._log("[全站] ⚠ 第{}页 触发反爬! [{}] | 冷却{}s...".format(
                            page, signal_str, cooldown))
                        _cleanup_stale_connections()
                        time.sleep(cooldown)
                        continue

                    # 无强信号 → 先尝试提取书籍列表（避免 /txt.html 误报）
                    page_ids = app._extract_book_ids_from_list(page_html)
                    if page_ids:
                        # 正常页面：成功提取到书籍
                        _consecutive_fails = 0
                        app._log("[全站] 第{}页 → 发现{}本".format(page, len(page_ids)))
                        # ★ 流式核心：立即处理这页的书籍
                        app._process_page_books(root_url, page_ids, book_index, seen_ids)
                    else:
                        # 提取失败：可能是异常页，记录内容预览便于排查
                        content_preview = page_html[:200].replace('\n', ' ').strip()
                        has_txt_link = '/txt.html' in page_html
                        app._log("[全站] 🔍 第{}页 提取到0本书 | 含/txt.html链接={} | 内容预览: {}... (共{}字节)".format(
                            page, has_txt_link, content_preview, len(page_html)))
                        # 如果既没有 /txt.html 链接也提取不到书，才算异常
                        if not has_txt_link:
                            anticrawl_signals.append("非列表页内容")
                            _consecutive_fails += 1
                            cooldown = min(_consecutive_fails * 10, 60)
                            app._log("[全站] ⚠ 第{}页 可疑页面! [{}] | 冷却{}s...".format(
                                page, " | ".join(anticrawl_signals), cooldown))
                            _cleanup_stale_connections()
                            time.sleep(cooldown)
                            continue
                        else:
                            # 有 /txt.html 但提取不到书，可能只是空页/末页，不算反爬
                            _consecutive_fails += 1
                            app._log("[全站] 第{}页 列表为空(有链接但无数据) [连续失败#{}]".format(
                                page, _consecutive_fails))
                else:
                    # 空内容或过短
                    _consecutive_fails += 1
                    app._log("[全站] 第{}页 内容为空或过短({}字节) [连续失败#{}]".format(
                        page, len(page_html) if page_html else 0,
                        _consecutive_fails))

            except Exception as e:
                cat, is_conn = _classify_error(e)
                _consecutive_fails += 1
                if is_conn:
                    _cleanup_stale_connections()
                app._log("[全站] 第{}页请求失败: [{}] | {} [连续失败#{}]".format(
                    page, cat, e, _consecutive_fails))

            # 每50页额外暂停（模拟人类浏览节奏）
            if page % 50 == 0 and page < total_pages:
                app._log("[全站] 已采集{}页，短暂休息5s...".format(page))
                time.sleep(5)

            # 每10页汇报一次进度
            if page % 10 == 0 or page == total_pages:
                elapsed = round(time.time() - full_start, 1)
                app._log("[全站] 进度: {}/{}页 | 已处理{}本书 | 耗时{}s{}".format(
                    page, total_pages, app._book_processed, elapsed,
                    " | ⚠连续失败#{}".format(_consecutive_fails) if _consecutive_fails > 2 else ""))

    except Exception as e:
        app._log("[全站] ✗ 过程异常: {}".format(e))

    # ===== 最终汇总 =====
    elapsed_total = round(time.time() - full_start, 1)
    app._log("=" * 50)
    if not app.book_running:
        app._log("[用户中断] 全站爬取被停止")
    else:
        app._log("全站爬取完成！")
    sk = app.book_stats.get("skip", 0)
    sl = ("成功: {} | 无分卷: {} | 失败: {}"
          .format(app.book_stats["success"],
                  app.book_stats["empty"],
                  app.book_stats["fail"]))
    if sk > 0:
        sl += " | 跳过(含完结): {}".format(sk)
    sl += " | 共处理: {}本 | 总耗时: {}s".format(app._book_processed, elapsed_total)
    app._log(sl)
    app._log("=" * 50)

    app._post(lambda: app._book_ui_restore({'book_start': 'normal', 'book_fullsite': 'normal', 'book_update': 'normal', 'book_stop': 'disabled', 'status': '就绪'}))


def process_page_books(app, root_url, page_book_ids, book_index, seen_ids):
    """处理一页列表中发现的书籍：逐本判断并下载。

    Args:
        root_url: 站点根URL
        page_book_ids: 本页提取到的书籍ID列表 [int, ...]
        book_index: 本地索引字典
        seen_ids: 本次会话已处理过的ID集合（跨页去重），会被就地修改
    """
    for book_id in page_book_ids:
        if not app.book_running:
            return

        # 跨页去重（同一本书可能出现在多页）
        if book_id in seen_ids:
            continue
        seen_ids.add(book_id)

        app._book_processed += 1
        app._book_total = max(app._book_total, app._book_processed)

        id_start_time = time.time()
        is_known = str(book_id) in book_index

        # 日志标签
        if is_known:
            entry = book_index[str(book_id)]
            stored_name = entry.get("book_name", "未知")
            status = "✓完结" if entry.get("is_completed") else "连载"
            tag = "[已知/{}]".format(status)
        else:
            stored_name = "?"
            tag = "[NEW]"

        # 更新进度条
        pct = min(app._book_processed * 100 // max(app._book_total, 1), 100)
        app._post(lambda _a0=pct, _a1=app._book_processed, _a2=app._book_total or app._book_processed: app._update_book_progress(_a0, _a1, _a2))

        app._log(">> [id={}/第{}本] {} 开始 | {}".format(
            book_id, app._book_processed, tag, stored_name))

        # ===== 第1步：访问详情页 =====
        detail_url = root_url.rstrip("/") + "/" + str(book_id) + "/txt.html"
        if is_known and book_index[str(book_id)].get("detail_url"):
            detail_url = book_index[str(book_id)]["detail_url"]

        book_name, author, parts_info, latest_chapter, is_completed = app._fetch_book_meta(
            detail_url, book_id)

        if book_name is None:
            app.book_stats["fail"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 失败 | 无法访问详情页 | 耗时{}s".format(
                book_id, cost_sec))
            continue

        if not parts_info:
            app.book_stats["empty"] += 1
            app._log("   [id={}] 无分卷链接，跳过".format(book_id))
            continue

        total_parts = len(parts_info)

        # ===== 判断是否跳过（已完结）=====
        if is_completed or (is_known and book_index[str(book_id)].get("is_completed")):
            already_parts = set()
            existing_fpath = None
            if is_known:
                e = book_index[str(book_id)]
                already_parts = set(e.get("downloaded_parts", []))
                existing_fpath = e.get("file_path")
            app._update_book_entry(
                book_id, book_name, author, total_parts,
                list(already_parts), existing_fpath, detail_url,
                latest_chapter or 0, is_completed=True)
            app.book_stats["skip"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 已完结，跳过 | {} | {}s".format(
                book_id, book_name, cost_sec))
            continue

        # ===== 准备已下载信息 =====
        already_parts = set()
        already_labels = set()  # 已下载的分卷标签（用于标签去重）
        existing_fpath = None
        stored_latest_chapter = 0
        if is_known:
            entry = book_index[str(book_id)]
            already_parts = set(entry.get("downloaded_parts", []))
            already_labels = set(entry.get("downloaded_labels", []))
            existing_fpath = entry.get("file_path")
            stored_latest_chapter = entry.get("latest_chapter_num", 0) or 0

        new_part_count = total_parts - len(already_parts)
        need_chapter_update = False
        if latest_chapter and latest_chapter > stored_latest_chapter:
            need_chapter_update = True
            app._log("   [id={}] ⚠ 新章节! 第{}章 > 本地第{}章 (+{})".format(
                book_id, latest_chapter, stored_latest_chapter,
                latest_chapter - stored_latest_chapter))

        # 已知书 + 无新内容 → 秒跳
        should_skip = (is_known and new_part_count == 0
                       and not need_chapter_update)
        if should_skip:
            app._update_book_entry(
                book_id, book_name, author, total_parts,
                list(already_parts), existing_fpath, detail_url,
                latest_chapter, is_completed)
            app.book_stats["skip"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 已是最新，跳过 | {}/{}卷 | {}s".format(
                book_id, book_name, len(already_parts), total_parts, cost_sec))
            continue

        # ===== 第2步：下载分卷 =====
        dl_label = "全量" if not is_known else "增量(+{}卷)".format(new_part_count)
        app._log("   [id={}] {} | 共{}卷 需下{}卷...".format(
            book_id, dl_label, total_parts,
            new_part_count if is_known else total_parts))

        downloaded_parts = []
        newly_downloaded_nums = []
        newly_downloaded_labels = []  # 记录新下载的标签，用于保存到索引
        for part_idx, (part_label, part_url) in enumerate(parts_info, 1):
            if not app.book_running:
                break
            if part_idx in already_parts:
                continue
            # ★ 标签去重：防止站方调整分卷结构导致重复下载
            clean_label = part_label.lower().replace('.txt', '').strip()
            if any(clean_label == al.lower().replace('.txt', '').strip()
                   for al in already_labels):
                app._log("   [id={}/卷{}] 标签重复跳过: '{}'".format(
                    book_id, part_idx, part_label))
                continue
            content = app._download_txt_with_retry(part_url, book_id, part_idx)
            if content is not None:
                downloaded_parts.append((part_label, content))
                newly_downloaded_nums.append(part_idx)
                newly_downloaded_labels.append(part_label)

            if part_idx < len(parts_info):
                time.sleep(random.uniform(1.0, 2.0))

        if not app.book_running and not downloaded_parts:
            continue

        # ===== 第3步：写入文件 + 第4步：章节增量 =====
        all_downloaded = sorted(already_parts | set(newly_downloaded_nums))
        final_chapter = latest_chapter or stored_latest_chapter
        total_bytes = 0
        chap_append_count = 0

        if downloaded_parts or (need_chapter_update and existing_fpath):
            try:
                day_name = time.strftime("%Y%m%d")
                book_dir = os.path.join(".", "output", "book", day_name)
                os.makedirs(book_dir, exist_ok=True)

                if (existing_fpath and os.path.exists(existing_fpath)):
                    fpath = existing_fpath
                else:
                    fname = "{}-{}-{}.txt".format(
                        book_id, book_name, author or "未知")
                    fname = re.sub(r'[\\/:*?"<>|]', '_', fname)
                    fpath = os.path.join(book_dir, fname)

                write_mode = "a" if (
                    is_known and existing_fpath
                    and os.path.exists(existing_fpath)) else "w"

                with open(fpath, write_mode, encoding="utf-8") as f:
                    if write_mode == "w":
                        f.write("=" * 50 + "\n")
                        f.write("书名: {}\n".format(book_name))
                        f.write("作者: {}\n".format(author or "未知"))
                        f.write("来源: {}\n".format(detail_url))
                        f.write("分卷数: {}/{}\n".format(
                            len(all_downloaded), total_parts))
                        f.write("爬取时间: {}\n".format(
                            time.strftime("%Y-%m-%d %H:%M:%S")))
                        if is_known and newly_downloaded_nums:
                            f.write("备注: 全站增量追加{}个新卷\n".format(
                                len(downloaded_parts)))
                        f.write("=" * 50 + "\n\n")

                    for plabel, pcontent in downloaded_parts:
                        f.write("\n" + "=" * 50 + "\n")
                        f.write("--- 分卷: {} ---\n".format(plabel))
                        f.write("=" * 50 + "\n\n")
                        f.write(pcontent)
                        f.write("\n")
                        total_bytes += len(pcontent)

                # 合并已下载标签（旧 + 新）
                all_labels = list(set(already_labels) | set(newly_downloaded_labels))
                app._update_book_entry(
                    book_id, book_name, author, total_parts,
                    all_downloaded, fpath, detail_url,
                    final_chapter, is_completed,
                    downloaded_part_labels=all_labels)

                # ===== 章节级增量 =====
                if need_chapter_update and stored_latest_chapter > 0:
                    app._log("   [id={}] 章节增量 (第{}→{}章)...".format(
                        book_id, stored_latest_chapter, latest_chapter))
                    chap_start = time.time()
                    chap_timeout = 300  # 章节增量总超时5分钟（大长篇目录页多）
                    root_m = re.match(r'(https?://[^/]+)', root_url)
                    base_root = root_m.group(1) if root_m else root_url
                    try:
                        new_chaps = app._fetch_directory_chapters(
                            base_root, book_id, known_max=stored_latest_chapter)
                        chap_fetch_cost = round(time.time() - chap_start, 1)

                        if not new_chaps:
                            app._log("   [id={}] 目录未发现新章节 (耗时{}s)".format(
                                book_id, chap_fetch_cost))
                        else:
                            app._log("   [id={}] 目录找到 {} 个新章 (耗时{}s)，开始下载...".format(
                                book_id, len(new_chaps), chap_fetch_cost))

                            with open(fpath, "a", encoding="utf-8") as f:
                                f.write("\n\n")
                                f.write("=" * 50 + "\n")
                                f.write("--- 全站增量: 新增 {} 章 ---\n".format(
                                    len(new_chaps)))
                                f.write("更新时间: {}\n".format(
                                    time.strftime("%Y-%m-%d %H:%M:%S")))
                                f.write("=" * 50 + "\n\n")

                                for ci, (cn, ct, cu) in enumerate(new_chaps, 1):
                                    # 超时检查
                                    if time.time() - chap_start > chap_timeout:
                                        app._log("   [id={}] ⚠ 章节增量超时({}s)，已下{}/{}章".format(
                                            book_id, chap_timeout, ci, len(new_chaps)))
                                        break
                                    if not app.book_running:
                                        break
                                    clabel = "第{}章 {}".format(
                                        cn, ct) if cn > 0 else ct
                                    ch_text = app._download_single_chapter(
                                        cu, book_id, clabel)
                                    if ch_text:
                                        f.write("\n## {}\n\n{}\n\n".format(
                                            clabel, ch_text))
                                        total_bytes += len(ch_text.encode('utf-8'))
                                        chap_append_count += 1

                                    if ci < len(new_chaps):
                                        time.sleep(random.uniform(1.5, 3.0))

                            mx = max([c[0] for c in new_chaps if c[0] > 0],
                                     default=0)
                            final_chapter = max(final_chapter, mx)
                            app._update_book_entry(
                                book_id, book_name, author, total_parts,
                                all_downloaded, fpath, detail_url,
                                final_chapter, is_completed,
                                downloaded_part_labels=all_labels)

                            chap_total_cost = round(time.time() - chap_start, 1)
                            app._log("   [id={}] 章节增量完成: +{}章 | 总耗时{}s".format(
                                book_id, chap_append_count, chap_total_cost))

                    except Exception as e:
                        app._log("   [id={}] 章节追加失败: {}".format(
                            book_id, e))

                cost_sec = round(time.time() - id_start_time, 1)
                mtag = ""
                if not is_known:
                    mtag = "[NEW]"
                elif downloaded_parts:
                    mtag = "[+{}卷]".format(len(downloaded_parts))
                if chap_append_count > 0:
                    mtag += "[+{}章]".format(chap_append_count)
                app._log("<< [id={}] 完成{} | {} | {}/{}卷 | {}字节 | {}s".format(
                    book_id, mtag, book_name, len(all_downloaded),
                    total_parts, total_bytes, cost_sec))
                app.book_stats["success"] += 1

            except Exception as e:
                app._log("   [id={}] 写入失败: {}".format(book_id, e))
                app.book_stats["fail"] += 1
        else:
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 所有操作均失败 | {}s".format(book_id, cost_sec))
            app.book_stats["fail"] += 1

        # 书籍间延迟
        if app.book_running:
            time.sleep(random.uniform(2.0, 4.0))


def extract_book_ids_from_list(app, html):
    """从列表页HTML中提取所有书籍ID。
    匹配模式: href="/{数字}/" 形式的书籍链接
    返回: [int, ...] 有序ID列表
    """
    # 匹配 /{数字}/ 格式的链接（书籍主页链接）
    ids = re.findall(r'href=["\']\/(\d+)\/["\']', html)
    # 过滤掉明显不是书籍ID的（比如太小的数字可能是其他导航链接）
    result = []
    for sid in ids:
        iid = int(sid)
        if iid >= 2:  # 书籍ID一般 >= 2
            result.append(iid)
    return result
    """基于本地索引的增量更新工作线程

    参数:
        root_url: 网站根URL（用于构造章节目录等）
        books_to_update: [(book_id, entry_dict), ...] 从本地索引加载的待更新列表
        skip_existing: True=跳过已有卷号(默认), False=强制重新下载所有卷
    """
    total = len(books_to_update)
    mode_label = "跳过已有卷" if skip_existing else "强制全下"
    app._log("开始小说更新：基于本地索引，共{}本书 | 模式: {}".format(total, mode_label))
    app._log("策略: 逐本访问详情页 → 对比分卷/章节 → 只下载新增内容 → 追加合并")

    for idx, (book_id, entry) in enumerate(books_to_update):
        if not app.book_running:
            app._log("[更新] 用户中断")
            break

        # 更新进度（本粒度）
        app._book_processed = idx + 1
        pct = app._book_processed * 100 // total if total > 0 else 0
        app._post(lambda _a0=pct, _a1=app._book_processed, _a2=total: app._update_book_progress(_a0, _a1, _a2))

        id_start_time = time.time()
        stored_book_name = entry.get("book_name", "未知")
        stored_author = entry.get("author", "")
        already_parts = set(entry.get("downloaded_parts", []))
        existing_fpath = entry.get("file_path")
        stored_detail_url = entry.get("detail_url", "")
        stored_latest_chapter = entry.get("latest_chapter_num", 0) or 0
        stored_total_parts = entry.get("total_parts", 0)

        app._log(">> [id={}/第{}本] 开始检查 | {}".format(
            book_id, idx + 1, stored_book_name))

        # ===== 第1步：重新访问详情页获取最新元数据 =====
        # 优先使用存储的 detail_url，如果没有则用 root_url 拼接
        detail_url = stored_detail_url
        if not detail_url:
            detail_url = root_url.rstrip("/") + "/" + str(book_id) + "/txt.html"

        app._log("   [id={}] 步骤1/3 访问详情页: {}".format(book_id, detail_url))

        book_name, author, parts_info, latest_chapter, is_completed = app._fetch_book_meta(
            detail_url, book_id)

        if book_name is None:
            # 详情页请求失败 — 跳过这本书
            app.book_stats["fail"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 失败 | 无法访问详情页 | 耗时{}秒 | 可能网站不可达或ID失效".format(
                book_id, cost_sec))
            continue

        if not parts_info:
            app._log("   [id={}] 详情页无分卷链接，跳过".format(book_id))
            app.book_stats["empty"] += 1
            continue

        total_parts = len(parts_info)
        status_tag = "✓已完结" if is_completed else "连载中"
        app._log("   [id={}] 元数据 | 书名:{} | 作者:{} | {}卷 | 第{}章 | {}".format(
            book_id, book_name, author or "未知", total_parts,
            latest_chapter or "?", status_tag))

        # 已完结的小说跳过更新（不会再有新内容）
        if is_completed:
            # 同步更新索引中的完结状态和元数据
            app._update_book_entry(
                book_id, book_name, author,
                total_parts,
                list(already_parts), existing_fpath, detail_url,
                latest_chapter or stored_latest_chapter, is_completed=True)
            app.book_stats["skip"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 已完结，跳过 | {} | 耗时{}s".format(
                book_id, book_name, cost_sec))
            continue

        # ===== 第2步：对比本地记录，计算需要下载的内容 =====
        if not skip_existing:
            # 强制全下模式：清空已有集合
            already_parts = set()

        new_part_count = total_parts - len(already_parts)

        # 检测是否有新章节（即使分卷数没变）
        need_chapter_update = False
        if latest_chapter and latest_chapter > stored_latest_chapter:
            need_chapter_update = True
            app._log("   [id={}] ⚠ 检测到新章节! 站上第{}章 > 本地第{}章 (+{}章)".format(
                book_id, latest_chapter, stored_latest_chapter,
                latest_chapter - stored_latest_chapter))

        # 全部已是最新 → 跳过
        should_skip = (skip_existing and new_part_count == 0
                       and not need_chapter_update)
        if should_skip:
            # 同步更新索引中的元数据（保持 total_parts 和 latest_chapter 最新）
            app._update_book_entry(
                book_id, book_name, author, total_parts,
                list(already_parts), existing_fpath, detail_url,
                latest_chapter, is_completed)
            app.book_stats["skip"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 已是最新 | {}/{}卷 | 第{}章 | 耗时{}s".format(
                book_id, len(already_parts), total_parts,
                stored_latest_chapter, cost_sec))
            continue

        dl_label = "增{}卷".format(new_part_count) if new_part_count > 0 else ""
        if need_chapter_update:
            dl_label += " +新章节"
        app._log("   [id={}] 步骤2/3 需下载: {} (共{}卷, 缺{}卷)...".format(
            book_id, dl_label or "仅章节更新", total_parts, new_part_count))

        # ===== 第3步：逐卷下载缺失的分卷 =====
        downloaded_parts = []
        newly_downloaded_nums = []

        for part_idx, (part_label, part_url) in enumerate(parts_info, 1):
            if not app.book_running:
                app._log("   [id={}] 中断，已下{}/{}卷".format(
                    book_id, part_idx - 1, total_parts))
                break

            if part_idx in already_parts:
                continue

            app._log("   [id={}/卷{}/{}] {}".format(
                book_id, part_idx, total_parts, part_url))

            content = app._download_txt_with_retry(part_url, book_id, part_idx)
            if content is not None:
                downloaded_parts.append((part_label, content))
                newly_downloaded_nums.append(part_idx)
                app._log("   [id={}/卷{}/{}] OK | {} | {}字节".format(
                    book_id, part_idx, total_parts, part_label, len(content)))
            else:
                app._log("   [id={}/卷{}/{}] 失败(已重试3次)，跳过".format(
                    book_id, part_idx, total_parts))

            # 分卷间延迟
            if part_idx < len(parts_to_process):
                time.sleep(random.uniform(1.0, 2.0))

        if not app.book_running and not downloaded_parts:
            continue

        # ===== 合并写入文件 =====
        all_downloaded = sorted(already_parts | set(newly_downloaded_nums))
        final_chapter = latest_chapter or stored_latest_chapter
        total_bytes = 0
        chap_append_count = 0

        if downloaded_parts or (need_chapter_update and existing_fpath):
            try:
                day_name = time.strftime("%Y%m%d")
                book_dir = os.path.join(".", "output", "book", day_name)
                os.makedirs(book_dir, exist_ok=True)

                # 文件路径：优先用已有的，否则新建
                if existing_fpath and os.path.exists(existing_fpath):
                    fpath = existing_fpath
                else:
                    fname = "{}-{}-{}.txt".format(
                        book_id, book_name, author or "未知")
                    fname = re.sub(r'[\\/:*?"<>|]', '_', fname)
                    fpath = os.path.join(book_dir, fname)

                is_append = (skip_existing and existing_fpath
                             and os.path.exists(existing_fpath)
                             and not newly_downloaded_nums)
                # 有新卷下载时总是追加（除非文件不存在）
                write_mode = "a" if (is_append or (
                    existing_fpath and os.path.exists(existing_fpath))) else "w"

                with open(fpath, write_mode, encoding="utf-8") as f:
                    if write_mode == "w":
                        # 新建文件写头
                        f.write("=" * 50 + "\n")
                        f.write("书名: {}\n".format(book_name))
                        f.write("作者: {}\n".format(author or "未知"))
                        f.write("来源: {}\n".format(detail_url))
                        f.write("分卷数: {}/{}\n".format(
                            len(all_downloaded), total_parts))
                        f.write("爬取时间: {}\n".format(
                            time.strftime("%Y-%m-%d %H:%M:%S")))
                        if newly_downloaded_nums:
                            f.write("备注: 增量追加{}个新卷\n".format(
                                len(downloaded_parts)))
                        f.write("=" * 50 + "\n\n")

                    for part_label, content in downloaded_parts:
                        f.write("\n" + "=" * 50 + "\n")
                        f.write("--- 分卷: {} ---\n".format(part_label))
                        f.write("=" * 50 + "\n\n")
                        f.write(content)
                        f.write("\n")
                        total_bytes += len(content)

                # 更新索引
                app._update_book_entry(
                    book_id, book_name, author, total_parts,
                    all_downloaded, fpath, detail_url, final_chapter,
                    is_completed)

                # ===== 第4步：章节级增量追加 =====
                if need_chapter_update and stored_latest_chapter > 0:
                    app._log("   [id={}] 步骤4 章节增量 (第{}→{}章)...".format(
                        book_id, stored_latest_chapter, latest_chapter))
                    root_match = re.match(r'(https?://[^/]+)', root_url)
                    base_root = root_match.group(1) if root_match else root_url
                    new_chapters = app._fetch_directory_chapters(
                        base_root, book_id, known_max=stored_latest_chapter)

                    if new_chapters:
                        app._log("   [id={}] 发现{}个新章，逐章下载...".format(
                            book_id, len(new_chapters)))
                        try:
                            with open(fpath, "a", encoding="utf-8") as f:
                                f.write("\n\n")
                                f.write("=" * 50 + "\n")
                                f.write("--- 增量更新: 新增 {} 章 (第{}~{}章) ---\n".format(
                                    len(new_chapters),
                                    new_chapters[0][0] if new_chapters[0][0] > 0 else "?",
                                    new_chapters[-1][0] if new_chapters[-1][0] > 0 else "?"))
                                f.write("更新时间: {}\n".format(
                                    time.strftime("%Y-%m-%d %H:%M:%S")))
                                f.write("=" * 50 + "\n\n")

                                for ch_idx, (ch_num, ch_title, ch_url) in enumerate(new_chapters, 1):
                                    if not app.book_running:
                                        break
                                    label = "第{}章 {}".format(
                                        ch_num, ch_title) if ch_num > 0 else ch_title
                                    app._log("   [id={}/新章{}/{}] {}".format(
                                        book_id, ch_idx, len(new_chapters), label))
                                    ch_text = app._download_single_chapter(
                                        ch_url, book_id, label)
                                    if ch_text:
                                        f.write("\n## {}\n\n{}\n\n".format(
                                            label, ch_text))
                                        total_bytes += len(ch_text.encode('utf-8'))
                                        chap_append_count += 1
                                    else:
                                        app._log("   [id={}/新章{}/{}] 失败，跳过".format(
                                            book_id, ch_idx, len(new_chapters)))

                                    # 章节间延迟，避免连续请求触发反爬
                                    if ch_idx < len(new_chapters):
                                        time.sleep(random.uniform(1.5, 3.0))

                            max_new_ch = max(
                                [c[0] for c in new_chapters if c[0] > 0],
                                default=0)
                            final_chapter = max(final_chapter, max_new_ch)
                            app._update_book_entry(
                                book_id, book_name, author, total_parts,
                                all_downloaded, fpath, detail_url,
                                final_chapter, is_completed)
                            app._log("   [id={}] 章节追加完毕: {}/{}章成功".format(
                                book_id, chap_append_count, len(new_chapters)))

                        except Exception as e:
                            app._log("   [id={}] 章节追加失败: {}".format(
                                book_id, e))
                    else:
                        app._log("   [id={}] 目录页未找到新章节".format(book_id))

                elif need_chapter_update and not downloaded_parts:
                    # 无新卷但需章节更新（全部卷已有）
                    app._log("   [id={}] 仅章节增量 (第{}→{}章)...".format(
                        book_id, stored_latest_chapter, latest_chapter))
                    root_match = re.match(r'(https?://[^/]+)', root_url)
                    base_root = root_match.group(1) if root_match else root_url
                    use_fpath = existing_fpath or fpath

                    new_chapters = app._fetch_directory_chapters(
                        base_root, book_id, known_max=stored_latest_chapter)

                    if new_chapters and os.path.exists(use_fpath):
                        try:
                            with open(use_fpath, "a", encoding="utf-8") as f:
                                f.write("\n\n")
                                f.write("=" * 50 + "\n")
                                f.write("--- 增量更新: 新增 {} 章 ---\n".format(
                                    len(new_chapters)))
                                f.write("更新时间: {}\n".format(
                                    time.strftime("%Y-%m-%d %H:%M:%S")))
                                f.write("=" * 50 + "\n\n")

                                for ch_idx, (ch_num, ch_title, ch_url) in enumerate(new_chapters, 1):
                                    if not app.book_running:
                                        break
                                    label = "第{}章 {}".format(
                                        ch_num, ch_title) if ch_num > 0 else ch_title
                                    app._log("   [id={}/新章{}/{}] {}".format(
                                        book_id, ch_idx, len(new_chapters), label))
                                    ch_text = app._download_single_chapter(
                                        ch_url, book_id, label)
                                    if ch_text:
                                        f.write("\n## {}\n\n{}\n\n".format(
                                            label, ch_text))
                                        total_bytes += len(ch_text.encode('utf-8'))
                                        chap_append_count += 1

                                    # 章节间延迟
                                    if ch_idx < len(new_chapters):
                                        time.sleep(random.uniform(1.5, 3.0))

                            max_new_ch = max(
                                [c[0] for c in new_chapters if c[0] > 0],
                                default=0)
                            app._update_book_entry(
                                book_id, book_name, author, total_parts,
                                list(already_parts), use_fpath,
                                detail_url,
                                max(stored_latest_chapter, max_new_ch),
                                is_completed)
                        except Exception as e:
                            app._log("   [id={}] 章节追加失败: {}".format(
                                book_id, e))

                # 单本完成日志
                cost_sec = round(time.time() - id_start_time, 1)
                mode_tag = ""
                if downloaded_parts:
                    mode_tag += "[+{}卷]".format(len(downloaded_parts))
                if chap_append_count > 0:
                    mode_tag += "[+{}章]".format(chap_append_count)
                app._log("<< [id={}] 完成{} | {} | {}/{}卷 | {}字节 | {}s".format(
                    book_id, mode_tag, book_name,
                    len(all_downloaded), total_parts,
                    total_bytes, cost_sec))
                app.book_stats["success"] += 1

            except Exception as e:
                app._log("   [id={}] 写入失败 | 错误:{}".format(book_id, e))
                app.book_stats["fail"] += 1
        else:
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 所有操作均失败 | 耗时{}s".format(
                book_id, cost_sec))
            app.book_stats["fail"] += 1

    # ===== 输出统计汇总 =====
    app._log("=" * 50)
    if not app.book_running:
        app._log("[用户中断] 小说更新被手动停止")
    else:
        app._log("小说更新完成！")
    skip_count = app.book_stats.get("skip", 0)
    stats_line = ("成功: {} | 无分卷: {} | 失败: {}"
                  .format(app.book_stats["success"],
                          app.book_stats["empty"],
                          app.book_stats["fail"]))
    if skip_count > 0:
        stats_line += " | 已是最新: {}".format(skip_count)
    stats_line += " | 处理总数: {}/{}".format(app._book_processed, total)
    app._log(stats_line)
    app._log("=" * 50)

    # 恢复UI状态
    app._post(lambda: app._book_ui_restore({'book_start': 'normal', 'book_update': 'normal', 'book_stop': 'disabled', 'status': '就绪'}))


def book_fullsite_worker(app, root_url, book_ids, book_index):
    """全站爬取第二阶段工作线程：逐本处理采集到的书籍ID列表。

    对每本书自动判断：
    - 新书（索引中无记录）→ 全量下载所有分卷
    - 已记录 + 连载中 → 增量更新（跳过已有卷 + 章节追加）
    - 已记录 + 已完结 → 跳过
    """
    total = len(book_ids)
    app._log("开始全站爬取第二阶段：共{}本书 | 策略: 新书全下 / 已知增量 / 完结跳过".format(total))

    for idx, book_id in enumerate(book_ids):
        if not app.book_running:
            app._log("[全站] 用户中断")
            break

        # 更新进度
        app._book_processed = idx + 1
        pct = app._book_processed * 100 // total if total > 0 else 0
        app._post(lambda _a0=pct, _a1=app._book_processed, _a2=total: app._update_book_progress(_a0, _a1, _a2))

        id_start_time = time.time()
        is_known = str(book_id) in book_index

        # 日志标签：已知/新书/完结
        if is_known:
            entry = book_index[str(book_id)]
            stored_name = entry.get("book_name", "未知")
            status = "✓完结" if entry.get("is_completed") else "连载"
            tag = "[已知/{}]".format(status)
        else:
            stored_name = "?"
            tag = "[NEW]"

        app._log(">> [id={}/第{}/{}] {} 开始 | {}".format(
            book_id, idx + 1, total, tag, stored_name))

        # ===== 第1步：访问详情页 =====
        detail_url = root_url.rstrip("/") + "/" + str(book_id) + "/txt.html"
        if is_known and book_index[str(book_id)].get("detail_url"):
            detail_url = book_index[str(book_id)]["detail_url"]

        book_name, author, parts_info, latest_chapter, is_completed = app._fetch_book_meta(
            detail_url, book_id)

        if book_name is None:
            app.book_stats["fail"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 失败 | 无法访问详情页 | 耗时{}s".format(
                book_id, cost_sec))
            continue

        if not parts_info:
            app.book_stats["empty"] += 1
            app._log("   [id={}] 无分卷链接，跳过".format(book_id))
            continue

        total_parts = len(parts_info)

        # ===== 判断是否跳过（已完结）=====
        if is_completed or (is_known and book_index[str(book_id)].get("is_completed")):
            already_parts = set()
            existing_fpath = None
            if is_known:
                e = book_index[str(book_id)]
                already_parts = set(e.get("downloaded_parts", []))
                existing_fpath = e.get("file_path")
            app._update_book_entry(
                book_id, book_name, author, total_parts,
                list(already_parts), existing_fpath, detail_url,
                latest_chapter or 0, is_completed=True)
            app.book_stats["skip"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 已完结，跳过 | {} | {}s".format(
                book_id, book_name, cost_sec))
            continue

        # ===== 准备已下载信息（已知书才有）=====
        already_parts = set()
        existing_fpath = None
        stored_latest_chapter = 0
        if is_known:
            entry = book_index[str(book_id)]
            already_parts = set(entry.get("downloaded_parts", []))
            existing_fpath = entry.get("file_path")
            stored_latest_chapter = entry.get("latest_chapter_num", 0) or 0

        new_part_count = total_parts - len(already_parts)
        need_chapter_update = False
        if latest_chapter and latest_chapter > stored_latest_chapter:
            need_chapter_update = True
            app._log("   [id={}] ⚠ 新章节! 第{}章 > 本地第{}章 (+{})".format(
                book_id, latest_chapter, stored_latest_chapter,
                latest_chapter - stored_latest_chapter))

        # 已知书 + 无新内容 → 秒跳
        should_skip = (is_known and new_part_count == 0
                       and not need_chapter_update)
        if should_skip:
            app._update_book_entry(
                book_id, book_name, author, total_parts,
                list(already_parts), existing_fpath, detail_url,
                latest_chapter, is_completed)
            app.book_stats["skip"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 已是最新，跳过 | {}/{}卷 | {}s".format(
                book_id, book_name, len(already_parts), total_parts, cost_sec))
            continue

        # ===== 第2步：下载分卷 =====
        dl_label = "全量" if not is_known else "增量(+{}卷)".format(new_part_count)
        app._log("   [id={}] {} | 共{}卷 需下{}卷...".format(
            book_id, dl_label, total_parts,
            new_part_count if is_known else total_parts))

        downloaded_parts = []
        newly_downloaded_nums = []
        for part_idx, (part_label, part_url) in enumerate(parts_info, 1):
            if not app.book_running:
                break
            if part_idx in already_parts:
                continue
            content = app._download_txt_with_retry(part_url, book_id, part_idx)
            if content is not None:
                downloaded_parts.append((part_label, content))
                newly_downloaded_nums.append(part_idx)

            # 分卷间延迟
            if part_idx < len(parts_info):
                time.sleep(random.uniform(1.0, 2.0))

        if not app.book_running and not downloaded_parts:
            continue

        # ===== 第3步：写入文件 + 第4步：章节增量 =====
        all_downloaded = sorted(already_parts | set(newly_downloaded_nums))
        final_chapter = latest_chapter or stored_latest_chapter
        total_bytes = 0
        chap_append_count = 0

        if downloaded_parts or (need_chapter_update and existing_fpath):
            try:
                day_name = time.strftime("%Y%m%d")
                book_dir = os.path.join(".", "output", "book", day_name)
                os.makedirs(book_dir, exist_ok=True)

                if (existing_fpath and os.path.exists(existing_fpath)):
                    fpath = existing_fpath
                else:
                    fname = "{}-{}-{}.txt".format(
                        book_id, book_name, author or "未知")
                    fname = re.sub(r'[\\/:*?"<>|]', '_', fname)
                    fpath = os.path.join(book_dir, fname)

                write_mode = "a" if (
                    is_known and existing_fpath
                    and os.path.exists(existing_fpath)) else "w"

                with open(fpath, write_mode, encoding="utf-8") as f:
                    if write_mode == "w":
                        f.write("=" * 50 + "\n")
                        f.write("书名: {}\n".format(book_name))
                        f.write("作者: {}\n".format(author or "未知"))
                        f.write("来源: {}\n".format(detail_url))
                        f.write("分卷数: {}/{}\n".format(
                            len(all_downloaded), total_parts))
                        f.write("爬取时间: {}\n".format(
                            time.strftime("%Y-%m-%d %H:%M:%S")))
                        if is_known and newly_downloaded_nums:
                            f.write("备注: 全站增量追加{}个新卷\n".format(
                                len(downloaded_parts)))
                        f.write("=" * 50 + "\n\n")

                    for plabel, pcontent in downloaded_parts:
                        f.write("\n" + "=" * 50 + "\n")
                        f.write("--- 分卷: {} ---\n".format(plabel))
                        f.write("=" * 50 + "\n\n")
                        f.write(pcontent)
                        f.write("\n")
                        total_bytes += len(pcontent)

                app._update_book_entry(
                    book_id, book_name, author, total_parts,
                    all_downloaded, fpath, detail_url,
                    final_chapter, is_completed)

                # ===== 章节级增量 =====
                if need_chapter_update and stored_latest_chapter > 0:
                    app._log("   [id={}] 章节增量 (第{}→{}章)...".format(
                        book_id, stored_latest_chapter, latest_chapter))
                    root_m = re.match(r'(https?://[^/]+)', root_url)
                    base_root = root_m.group(1) if root_m else root_url
                    new_chaps = app._fetch_directory_chapters(
                        base_root, book_id, known_max=stored_latest_chapter)
                    if new_chaps:
                        try:
                            with open(fpath, "a", encoding="utf-8") as f:
                                f.write("\n\n")
                                f.write("=" * 50 + "\n")
                                f.write("--- 全站增量: 新增 {} 章 ---\n".format(
                                    len(new_chaps)))
                                f.write("更新时间: {}\n".format(
                                    time.strftime("%Y-%m-%d %H:%M:%S")))
                                f.write("=" * 50 + "\n\n")

                                for ci, (cn, ct, cu) in enumerate(new_chaps, 1):
                                    if not app.book_running:
                                        break
                                    clabel = "第{}章 {}".format(
                                        cn, ct) if cn > 0 else ct
                                    ch_text = app._download_single_chapter(
                                        cu, book_id, clabel)
                                    if ch_text:
                                        f.write("\n## {}\n\n{}\n\n".format(
                                            clabel, ch_text))
                                        total_bytes += len(ch_text.encode('utf-8'))
                                        chap_append_count += 1

                                    # 章节间延迟
                                    if ci < len(new_chaps):
                                        time.sleep(random.uniform(1.5, 3.0))

                            mx = max([c[0] for c in new_chaps if c[0] > 0],
                                     default=0)
                            final_chapter = max(final_chapter, mx)
                            app._update_book_entry(
                                book_id, book_name, author, total_parts,
                                all_downloaded, fpath, detail_url,
                                final_chapter, is_completed)
                        except Exception as e:
                            app._log("   [id={}] 章节追加失败: {}".format(
                                book_id, e))

                cost_sec = round(time.time() - id_start_time, 1)
                mtag = ""
                if not is_known:
                    mtag = "[NEW]"
                elif downloaded_parts:
                    mtag = "[+{}卷]".format(len(downloaded_parts))
                if chap_append_count > 0:
                    mtag += "[+{}章]".format(chap_append_count)
                app._log("<< [id={}] 完成{} | {} | {}/{}卷 | {}字节 | {}s".format(
                    book_id, mtag, book_name, len(all_downloaded),
                    total_parts, total_bytes, cost_sec))
                app.book_stats["success"] += 1

            except Exception as e:
                app._log("   [id={}] 写入失败: {}".format(book_id, e))
                app.book_stats["fail"] += 1
        else:
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 所有操作均失败 | {}s".format(book_id, cost_sec))
            app.book_stats["fail"] += 1

        # 书籍间延迟：避免连续请求触发反爬
        if idx + 1 < total and app.book_running:
            time.sleep(random.uniform(2.0, 4.0))

    # ===== 汇总统计 =====
    app._log("=" * 50)
    if not app.book_running:
        app._log("[用户中断] 全站爬取被停止")
    else:
        app._log("全站爬取完成！")
    sk = app.book_stats.get("skip", 0)
    sl = ("成功: {} | 无分卷: {} | 失败: {}"
          .format(app.book_stats["success"],
                  app.book_stats["empty"],
                  app.book_stats["fail"]))
    if sk > 0:
        sl += " | 跳过(含完结): {}".format(sk)
    sl += " | 总计: {}/{}".format(app._book_processed, total)
    app._log(sl)
    app._log("=" * 50)

    app._post(lambda: app._book_ui_restore({'book_start': 'normal', 'book_fullsite': 'normal', 'book_update': 'normal', 'book_stop': 'disabled', 'status': '就绪'}))


def book_worker(app, root_url, start_page, page_num, update_mode=False, skip_existing=True):
    """小说爬取工作线程

    参数:
        root_url: 网站根URL
        start_page: 起始ID
        page_num: 结束ID（不包含）
        update_mode: True=增量更新模式
        skip_existing: True=跳过已有卷号(默认), False=强制重新下载所有卷
                      仅在 update_mode=True 时生效
    """
    total = page_num - start_page
    mode_label = "【增量更新】" if update_mode else "【全量下载】"
    app._log("开始小说爬取：{} id={}-{}，共{}个 {}".format(root_url, start_page, page_num, total, mode_label))
    app._log("目标网站: {} | 起止ID: {}~{} | 总计: {}个ID".format(root_url, start_page, page_num - 1, total))
    if update_mode:
        app._log("策略: 检索本地索引 → 对比站上分卷 → 只下载缺失/新增卷 → 追加合并")
    else:
        app._log("策略: 遍历ID范围 | 本地已有记录的书自动走更新流程(跳过已下卷+章节增量) | 新书正常全量下载")

    # 始终加载本地索引（全量模式下用于检测"这本书是否已爬过"）
    book_index = app._load_book_index()

    i = start_page
    while i < page_num:
        if not app.book_running:
            app._log("[小说] 用户中断爬取")
            break

        # 更新进度（id粒度）
        app._book_processed += 1
        done = app._book_processed
        pct = done * 100 // total if total > 0 else 0
        app._post(lambda _a0=pct, _a1=done, _a2=total: app._update_book_progress(_a0, _a1, _a2))

        id_start_time = time.time()
        app._log(">> [id={}] 开始处理".format(i))

        # ===== 第1步：访问详情页获取元数据 =====
        detail_url = root_url.rstrip("/") + "/" + str(i) + "/txt.html"
        app._log("   [id={}] 步骤1/3 获取详情页: {}".format(i, detail_url))

        book_name, author, parts_info, latest_chapter, is_completed = app._fetch_book_meta(detail_url, i)

        if book_name is None:
            # 详情页请求失败或页面无效
            app.book_stats["fail"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 失败 | 无法获取详情页 | 耗时{}秒".format(i, cost_sec))
            i += 1
            continue

        if not parts_info:
            app._log("   [id={}] 详情页无下载分卷链接，跳过此ID".format(i))
            app.book_stats["empty"] += 1
            i += 1
            continue

        total_parts = len(parts_info)
        app._log("   [id={}] 元数据获取成功 | 书名:{} | 作者:{} | 共{}个分卷".format(
            i, book_name, author or "未知", total_parts))

        # ===== 检查本地索引：这本书是否已爬取过？ =====
        already_parts = set()  # 已下载的卷号（需要跳过的）
        existing_fpath = None
        is_known_book = str(i) in book_index

        if is_known_book:
            entry = book_index[str(i)]
            # 全量模式下已有记录的书 → 自动走更新流程（等同 skip_existing=True）
            already_parts = set(entry.get("downloaded_parts", []))
            existing_fpath = entry.get("file_path")
            app._log("   [id={}] [本地已记录] {} | 已下{}/{}卷 | 第{}章 | {}".format(
                i, book_name, len(already_parts), total_parts,
                entry.get("latest_chapter_num", 0) or "?",
                "✓完结" if entry.get("is_completed") else "连载"))

        # 已完结的直接跳过（全量/增量统一处理）
        if is_completed or (is_known_book and book_index[str(i)].get("is_completed")):
            app._update_book_entry(i, book_name, author, total_parts,
                                    list(already_parts), existing_fpath,
                                    detail_url, latest_chapter or 0, is_completed=True)
            app.book_stats["skip"] += 1
            cost_sec = round(time.time() - id_start_time, 1)
            mode_tag = "[全量]" if not update_mode else ""
            app._log("<< [id={}] {}已完结，跳过 | {} | 耗时{}s".format(
                i, mode_tag, book_name, cost_sec))
            i += 1
            continue

        # ===== 第2步：逐卷下载TXT直链（跳过已下载的卷） =====
        new_part_count = total_parts - len(already_parts)

        # 检查章节级更新（即使分卷没变，章节可能变了）— 对所有已记录的书都生效
        need_chapter_update = False
        stored_latest_chapter = 0
        if is_known_book:
            stored_entry = book_index[str(i)]
            stored_latest_chapter = stored_entry.get("latest_chapter_num", 0) or 0
            if latest_chapter and latest_chapter > stored_latest_chapter:
                need_chapter_update = True
                app._log("   [id={}] [章节级] ⚠ 检测到新章节! 站上第{}章 > 本地第{}章 (+{}章)".format(
                    i, latest_chapter, stored_latest_chapter,
                    latest_chapter - stored_latest_chapter))

        # 已记录且无新分卷的书 → 不在此处跳过，交由后续章节增量步骤通过目录爬取做真实检测
        # 原因：详情页的 latest_chapter_num（正则取max第X章）未必准确反映TXT实际内容更新情况
        #       若此处跳过，章节增量代码永远不会执行，导致新内容漏下载
        if is_known_book and new_part_count == 0:
            # 无新分卷 → 跳过分卷下载循环（全部已下），直接进入章节增量检测
            app._log("   [id={}] [检测] 全{}卷已下载，跳过分卷下载，进入章节增量校验...".format(
                i, total_parts))
            downloaded_parts = []
            newly_downloaded_nums = []

        _chapter_only_mode = (is_known_book and new_part_count == 0)

        if _chapter_only_mode:
            dl_label = "目录校验(无新卷)"
        else:
            dl_label = "增量({}新卷)".format(new_part_count) if is_known_book else ("增量下载({}新卷)".format(new_part_count) if update_mode else "全量下载")
        app._log("   [id={}] 步骤2/3 {} (共{}卷, 需下载{}卷)...".format(
            i, dl_label, total_parts, new_part_count if (is_known_book or update_mode) and not _chapter_only_mode else total_parts))

        downloaded_parts = []  # [(part_label, content), ...]
        newly_downloaded_nums = []  # 本次新下成功的卷号（用于更新索引）

        if not _chapter_only_mode:
            for part_idx, (part_label, part_url) in enumerate(parts_info, 1):
                if not app.book_running:
                    app._log("   [id={}] 中断下载，已下载{}/{}卷".format(i, part_idx - 1, total_parts))
                    break

                # 增量模式下跳过已下载的卷
                if update_mode and part_idx in already_parts:
                    continue

                app._log("   [id={}/卷{}/{}] 下载: {}".format(i, part_idx, total_parts, part_url))

                content = app._download_txt_with_retry(part_url, i, part_idx)
                if content is not None:
                    downloaded_parts.append((part_label, content))
                    newly_downloaded_nums.append(part_idx)
                    app._log("   [id={}/卷{}/{}] 下载成功 | 标签:{} | 大小:{}字节".format(
                        i, part_idx, total_parts, part_label, len(content)))
                else:
                    app._log("   [id={}/卷{}/{}] 下载失败（已重试3次），跳过该卷".format(
                        i, part_idx, total_parts))

                # 分卷间延迟（TXT直链也是连续请求）
                if part_idx < len(parts_info):
                    time.sleep(random.uniform(1.0, 2.0))
        # end: if not _chapter_only_mode (跳过分卷下载循环)

        if not app.book_running and not downloaded_parts:
            # 已记录且无新分卷的书需要继续执行章节增量检测（不在此处短路）
            if not (is_known_book and new_part_count == 0):
                i += 1
                continue

        # ===== 第3步：合并为整本文件 =====
        if downloaded_parts:
            day_name = time.strftime("%Y%m%d")
            book_dir = os.path.join(".", "output", "book", day_name)
            os.makedirs(book_dir, exist_ok=True)

            fname = "{}-{}-{}.txt".format(i, book_name, author or "未知")
            fname = re.sub(r'[\\/:*?"<>|]', '_', fname)
            fpath = os.path.join(book_dir, fname)

            try:
                total_bytes = 0
                # 已记录的书(全量自动增量/增量模式) → 追加；全新书 → 覆盖写入
                is_append = (is_known_book or update_mode) and existing_fpath and os.path.exists(existing_fpath)
                write_mode = "a" if is_append else "w"

                with open(fpath, write_mode, encoding="utf-8") as f:
                    if write_mode == "w":
                        # 全新模式：写入元信息头
                        f.write("=" * 50 + "\n")
                        f.write("书名: {}\n".format(book_name))
                        f.write("作者: {}\n".format(author or "未知"))
                        f.write("来源: {}\n".format(detail_url))
                        f.write("分卷数: {}/{}\n".format(
                            len(downloaded_parts) + len(already_parts), total_parts))
                        f.write("爬取时间: {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S")))
                        if (update_mode or is_known_book) and already_parts:
                            f.write("备注: 增量追加{}个新卷\n".format(len(downloaded_parts)))
                        f.write("=" * 50 + "\n\n")

                    for part_label, content in downloaded_parts:
                        f.write("\n" + "=" * 50 + "\n")
                        f.write("--- 分卷: {} ---\n".format(part_label))
                        f.write("=" * 50 + "\n\n")
                        f.write(content)
                        f.write("\n")
                        total_bytes += len(content)

                # 更新索引：合并已有的 + 新下的卷号
                all_downloaded = sorted(already_parts | set(newly_downloaded_nums))
                final_chapter = latest_chapter or stored_latest_chapter
                app._update_book_entry(i, book_name, author, total_parts,
                                        all_downloaded, fpath, detail_url,
                                        final_chapter, is_completed)

                # ===== 第4步：章节级增量追加（如有新章节） =====
                chap_append_count = 0
                if need_chapter_update and stored_latest_chapter > 0:
                    app._log("   [id={}] 步骤4 章节级增量 (本地第{}章 → 最新第{}章)...".format(
                        i, stored_latest_chapter, latest_chapter))
                    root_match = re.match(r'(https?://[^/]+)', root_url)
                    base_root = root_match.group(1) if root_match else root_url
                    new_chapters = app._fetch_directory_chapters(
                        base_root, i, known_max=stored_latest_chapter)

                    if new_chapters:
                        app._log("   [id={}] [章节] 发现{}个新章，开始逐章下载...".format(
                            i, len(new_chapters)))
                        try:
                            with open(fpath, "a", encoding="utf-8") as f:
                                f.write("\n\n")
                                f.write("=" * 50 + "\n")
                                f.write("--- 增量更新: 新增 {} 章 (第{}~{}章) ---\n".format(
                                    len(new_chapters),
                                    new_chapters[0][0] if new_chapters[0][0] > 0 else "?",
                                    new_chapters[-1][0] if new_chapters[-1][0] > 0 else "?"))
                                f.write("更新时间: {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S")))
                                f.write("=" * 50 + "\n\n")

                                for ch_idx, (ch_num, ch_title, ch_url) in enumerate(new_chapters, 1):
                                    if not app.book_running:
                                        break
                                    label = "第{}章 {}".format(ch_num, ch_title) if ch_num > 0 else ch_title
                                    app._log("   [id={}/新章{}/{}] {}".format(
                                        i, ch_idx, len(new_chapters), label))
                                    ch_text = app._download_single_chapter(ch_url, i, label)
                                    if ch_text:
                                        f.write("\n## {}\n\n{}\n\n".format(label, ch_text))
                                        total_bytes += len(ch_text.encode('utf-8'))
                                        chap_append_count += 1
                                    else:
                                        app._log("   [id={}/新章{}/{}] 下载失败，跳过".format(
                                            i, ch_idx, len(new_chapters)))

                                    # 章节间延迟
                                    if ch_idx < len(new_chapters):
                                        time.sleep(random.uniform(1.5, 3.0))

                            # 更新最终章节号
                            max_new_ch = max([c[0] for c in new_chapters if c[0] > 0], default=0)
                            final_chapter = max(final_chapter, max_new_ch)
                            app._update_book_entry(i, book_name, author, total_parts,
                                                    all_downloaded, fpath, detail_url,
                                                    final_chapter, is_completed)
                            app._log("   [id={}] [章节] 追加完毕: {}/{}章成功".format(
                                i, chap_append_count, len(new_chapters)))

                        except Exception as e:
                            app._log("   [id={}] [章节] 追加失败: {}".format(i, e))
                    else:
                        app._log("   [id={}] [章节] 目录页未找到新章节（可能目录页结构变化）".format(i))

                cost_sec = round(time.time() - id_start_time, 1)
                mode_tag = "[增量+{}卷]".format(len(downloaded_parts)) if (update_mode or is_known_book) else ""
                if chap_append_count > 0:
                    mode_tag += "[+{}章]".format(chap_append_count)
                app._log("<< [id={}] 完成{} | 书名:{} | 成功{}/{}卷 | 整本大小:{}字节 | 文件:{} | 耗时{}秒".format(
                    i, mode_tag, book_name, len(all_downloaded), total_parts,
                    total_bytes, fpath, cost_sec))
                app.book_stats["success"] += 1

            except Exception as e:
                app._log("   [id={}] 合并写入失败 | 路径:{} | 错误:{}".format(i, fpath, e))
                app.book_stats["fail"] += 1
        elif need_chapter_update or (is_known_book and new_part_count == 0):
            # ===== 分卷全部已有，做章节级增量追加 =====
            # 触发条件：
            #   1) need_chapter_update=True：详情页章节数 > 本地记录（常规增量）
            #   2) 已记录书+无新分卷：详情页章节数可能不准（如同源正则），仍需通过目录爬取做真实检测
            chap_mode = "目录校验" if not need_chapter_update else "章节增量"
            app._log("   [id={}] 步骤4 [{}] (本地第{}章→站上第{}章)...".format(
                i, chap_mode, stored_latest_chapter, latest_chapter or "?"))
            root_match = re.match(r'(https?://[^/]+)', root_url)
            base_root = root_match.group(1) if root_match else root_url
            use_fpath = existing_fpath or fpath  # 优先用已有文件路径

            new_chapters = app._fetch_directory_chapters(
                base_root, i, known_max=stored_latest_chapter)
            chap_append_count = 0
            total_bytes = 0

            if new_chapters and os.path.exists(use_fpath):
                try:
                    with open(use_fpath, "a", encoding="utf-8") as f:
                        f.write("\n\n")
                        f.write("=" * 50 + "\n")
                        f.write("--- 增量更新: 新增 {} 章 ---\n".format(len(new_chapters)))
                        f.write("更新时间: {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S")))
                        f.write("=" * 50 + "\n\n")

                        for ch_idx, (ch_num, ch_title, ch_url) in enumerate(new_chapters, 1):
                            if not app.book_running:
                                break
                            label = "第{}章 {}".format(ch_num, ch_title) if ch_num > 0 else ch_title
                            app._log("   [id={}/新章{}/{}] {}".format(
                                i, ch_idx, len(new_chapters), label))
                            ch_text = app._download_single_chapter(ch_url, i, label)
                            if ch_text:
                                f.write("\n## {}\n\n{}\n\n".format(label, ch_text))
                                total_bytes += len(ch_text.encode('utf-8'))
                                chap_append_count += 1

                            # 章节间延迟
                            if ch_idx < len(new_chapters):
                                time.sleep(random.uniform(1.5, 3.0))

                    max_new_ch = max([c[0] for c in new_chapters if c[0] > 0], default=0)
                    app._update_book_entry(i, book_name, author, total_parts,
                                            list(already_parts), use_fpath,
                                            detail_url, max(stored_latest_chapter, max_new_ch),
                                            is_completed)
                except Exception as e:
                    app._log("   [id={}] [章节] 追加失败: {}".format(i, e))

            cost_sec = round(time.time() - id_start_time, 1)
            tag = "[+{}章]".format(chap_append_count) if chap_append_count > 0 else ""
            app._log("<< [id={}] 完成{} | 书名:{} | 新增{}章 | 文件:{} | 耗时{}秒".format(
                i, tag, book_name, chap_append_count, use_fpath, cost_sec))
            if chap_append_count > 0:
                app.book_stats["success"] += 1
            else:
                app.book_stats["skip"] += 1
        else:
            cost_sec = round(time.time() - id_start_time, 1)
            app._log("<< [id={}] 所有分卷均下载失败 | 耗时{}秒".format(i, cost_sec))
            app.book_stats["fail"] += 1

        i += 1

        # ID间延迟：避免连续请求详情页触发反爬
        if i < page_num and app.book_running:
            time.sleep(random.uniform(2.0, 4.0))

    # 输出统计
    app._log("=" * 50)
    if not app.book_running:
        app._log("[用户中断] 小说爬取被手动停止")
    else:
        app._log("小说{}完成！".format("更新" if update_mode else "爬取"))
    skip_count = app.book_stats.get("skip", 0)
    stats_line = "成功: {} | 空内容(无分卷): {} | 请求失败: {}".format(
        app.book_stats["success"],
        app.book_stats["empty"],
        app.book_stats["fail"])
    if skip_count > 0:
        stats_line += " | 已是最新(跳过): {}".format(skip_count)
    stats_line += " | 处理总数: {}/{}".format(app._book_processed, total)
    app._log(stats_line)
    app._log("=" * 50)


def fetch_book_meta(app, detail_url, book_id):
    """
    访问详情页 /{id}/txt.html，提取：
    - 书名、作者
    - 所有 TXT 分卷的下载链接列表
    - 最新章节号（用于增量更新检测）
    - 是否已完结（True=完结 False=连载中 None=未知）
    返回: (book_name, author, [(part_label, download_url), ...], latest_chapter_num, is_completed)
           如果详情页不可用返回 (None, None, [], None, None)
    """
    html = ""
    for retry in range(3):
        try:
            html = get_url_txt_without_cookie(detail_url)
            break
        except AntiCaptchaRedirect as e:
            cooldown = min((retry + 1) * 20, 60)
            _cleanup_stale_connections()
            if retry < 2:
                app._log("   [id={}] 详情页被反爬拦截(第{}/3次): [{}] | 冷却{}s...".format(
                    book_id, retry + 1, _classify_error(e)[0], cooldown))
                time.sleep(cooldown)
            else:
                app._log("   [id={}] 详情页被反爬拦截(3次): URL: {}".format(
                    book_id, detail_url))
                return None, None, [], None, None
        except Exception as e:
            cat, is_conn = _classify_error(e)
            if is_conn:
                _cleanup_stale_connections()
            wait = max(3, (_get_cooldown_seconds() if is_conn else 0) + 2)
            if retry < 2:
                app._log("   [id={}] 详情页请求失败(第{}/3次): {} [{}] | {}s后重试...".format(
                    book_id, retry + 1, e, cat, wait))
                time.sleep(wait)
            else:
                app._log("   [id={}] 详情页请求彻底失败(3次重试用尽): [{}] | URL: {}".format(
                    book_id, cat, detail_url))
                return None, None, [], None, None

    if not html or len(html) < 200:
        app._log("   [id={}] 详情页内容异常({}字节)，可能是无效ID或404".format(book_id, len(html) if html else 0))
        return None, None, [], None, None

    # 提取书名：从 <a href="#dir">书名</a> 或 <h1> 标签中提取
    book_name = ""
    name_match = re.search(r'href=["\']#dir["\'][^>]*>([^<]+)</a>', html)
    if name_match:
        book_name = name_match.group(1).strip()
    if not book_name:
        h1_match = re.search(r'<h1[^>]*>([^<]+)', html)
        if h1_match:
            book_name = h1_match.group(1).strip()

    # 提取作者
    author = ""
    # 模式: 作者：xxx 或 作者: xxx
    author_match = re.search(r'作者[：:]\s*<a[^>]*>([^<]+)</a>', html)
    if author_match:
        author = author_match.group(1).strip()
    if not author:
        author_match2 = re.search(r'作者[：:]\s*([^<\n]+)', html)
        if author_match2:
            author = author_match2.group(1).strip()

    # 提取所有 TXT 分卷下载链接
    # 模式: <a href="/txt/?id=X&p=Y">书名(章节范围).txt</a>
    parts_info = []
    txt_links = re.findall(r'<a\s+href=["\'](/txt/\?id=\d+&p=\d+)["\'][^>]*>([^<]+\.txt)</a>', html, re.I)

    # 从详情页提取根域名（用于拼接绝对路径）
    # 例如 https://www.sudugu.org/2/txt.html → https://www.sudugu.org
    root_match = re.match(r'(https?://[^/]+)', detail_url)
    base_root = root_match.group(1) if root_match else detail_url

    for link_href, link_text in txt_links:
        # 补全URL（相对路径转绝对路径）
        if link_href.startswith("/"):
            # /txt/?id=... 是站内绝对路径，拼上域名根即可
            full_url = base_root + link_href
        else:
            full_url = link_href
        # 清理标签中的HTML实体
        label = re.sub(r'<[^>]+>', '', link_text).strip()
        parts_info.append((label, full_url))

    # 提取当前最新章节号（用于增量更新检测）
    latest_chapter = app._extract_latest_chapter_num(html, book_id)

    # 检测是否完结：精确匹配 <title> 标签和书名区域，避免页面其他位置（推荐/广告/侧栏）的"完结"干扰
    title_match = re.search(r'<title>([^<]+)</title>', html, re.I)
    page_title = title_match.group(1) if title_match else ""
    # 完结小说标题特征："全集已完结"、"已完结xxx"
    is_completed = bool(re.search(r'完结', page_title))
    if is_completed:
        app._log("   [id={}] [状态] 已完结 ✓ | 标题:{}".format(
            book_id, page_title[:60]))
    else:
        app._log("   [id={}] [状态] 连载中 | 标题:{}".format(
            book_id, page_title[:60]))

    return book_name or "未知书名", author, parts_info, latest_chapter, is_completed


def extract_latest_chapter_num(app, html, book_id):
    """从详情页HTML中提取最新章节号。
    模式匹配: '第XXXX章 ...' 或 '最新章节'区域中的最大章节号
    返回: int（章节号）或 None
    """
    # 方案1: 从"最新更新"区域提取第一个章节号
    # 页面结构中通常有: 第1449章 xxx → 链接
    matches = re.findall(r'第(\d+)章', html)
    if matches:
        # 取最大的那个（排除公告等非正文章节的干扰）
        nums = [int(m) for m in matches if int(m) > 0]
        if nums:
            latest = max(nums)
            app._log("   [id={}] [章节检测] 详情页解析到{}个章节标记，最新: 第{}章".format(
                book_id, len(matches), latest))
            return latest
    return None


def fetch_directory_chapters(app, base_url, book_id, known_max=0):
    """爬取目录页，获取全部或新增的章节信息。

    参数:
        base_url: 域名根 (如 https://www.sudugu.org)
        book_id: 书籍ID
        known_max: 已知最大章节号，只返回 > 此值的章节（用于增量）

    返回:
        [(chapter_num, chapter_title, full_url), ...]
        chapter_num 可能为0（非正文章节如公告）
    """
    dir_url = base_url.rstrip("/") + "/" + str(book_id) + "/"
    root_match = re.match(r'(https?://[^/]+)', base_url)
    base_root = root_match.group(1) if root_match else base_url

    all_chapters = []
    page_idx = 1
    max_pages = 50  # 安全上限（大长篇可能有很多页目录）

    while page_idx <= max_pages:
        if not app.book_running:
            break
        # 目录页进度日志（每5页或第1页汇报一次，大长篇可能要翻很多页）
        if page_idx == 1 or page_idx % 5 == 0:
            mode_tag = "增量(>{0}章)".format(known_max) if known_max > 0 else "全量"
            app._log("   [id={}] 目录页 {}/{} [{}]...".format(
                book_id, page_idx, max_pages, mode_tag))
        if page_idx == 1:
            page_url = dir_url.rstrip("/") + "/"
        else:
            page_url = dir_url.rstrip("/") + "/p-{}.html".format(page_idx)

        try:
            page_html = get_url_txt_without_cookie(page_url)
        except AntiCaptchaRedirect as e:
            app._log("   [id={}] 目录页第{}页被反爬拦截: [{}] | 冷却30s...".format(
                book_id, page_idx, _classify_error(e)[0]))
            _cleanup_stale_connections()
            time.sleep(30)
            continue  # 不 break，冷却后重试当前页
        except Exception as e:
            cat, is_conn = _classify_error(e)
            if is_conn:
                _cleanup_stale_connections()
            app._log("   [id={}] 目录页第{}页获取失败: [{}] | {}".format(
                book_id, page_idx, cat, e))
            break

        if not page_html or len(page_html) < 100:
            break

        # 提取章节链接: <a href="/2/3114270.html">第1449章 标题</a>
        # 注意：URL中的数字是文章ID，不是章节号
        chap_links = re.findall(
            r'<a\s+href=["\'](/\d+/(\d+)\.html)["\'][^>]*>([^<]*(?:第(\d+)章)[^<]*)</a>',
            page_html, re.I,
        )

        if not chap_links:
            # 尝试更宽泛的模式（不含"第X章"约束）
            chap_links2 = re.findall(
                r'<a\s+href=["\'](/\d+/(\d+)\.html)["\'][^>]*>(第(\d+)章[^<]*)</a>',
                page_html, re.I,
            )
            if not chap_links2:
                break  # 没有更多章节了
            chap_links = chap_links2

        page_found_any = False
        for href, article_id, raw_title, ch_num in chap_links:
            ch_num_int = int(ch_num) if ch_num and ch_num.isdigit() else 0
            title = re.sub(r'<[^>]+>', '', raw_title).strip()

            # 增量模式：跳过已知章节
            if known_max > 0 and 0 < ch_num_int <= known_max:
                continue

            full_url = base_root + href if href.startswith("/") else href
            all_chapters.append((ch_num_int, title, full_url))
            page_found_any = True

        if not page_found_any and page_idx > 1:
            break  # 这一页没有新章节了，停止翻页

        # 检查是否有下一页
        if not re.search(r'p-{}\.html'.format(page_idx + 1), page_html) and \
           not re.search(r'下一[页页]', page_html) and page_idx >= 2:
            break

        page_idx += 1

        # 目录翻页间延迟（目录页也是连续请求）
        time.sleep(random.uniform(1.0, 2.0))

    # 按章节号排序（确保顺序正确）
    all_chapters.sort(key=lambda x: x[0] if x[0] > 0 else 999999)

    return all_chapters


def download_single_chapter(app, chap_url, book_id, chap_label):
    """下载单章内容并提取纯文本正文。

    参数:
        chap_url: 单章页面URL
        book_id: 书籍ID（用于日志）
        chap_label: 章节标签（用于日志显示）

    返回: str（纯文本）或 None
    """
    for retry in range(3):
        try:
            html = get_url_txt_without_cookie(chap_url)
            # 提取正文内容 — 通常在一个特定class/div中
            # 常见模式：<div id="content"> 或 <div class="content">
            text = ""
            # 尝试多种常见正文容器模式
            content_patterns = [
                r'<div[^>]*id=["\']content["\'][^>]*>(.*?)</div>',
                r'<div[^>]*class=["\'][^"\']*content[^"\']*["\'][^>]*>(.*?)</div>',
                r'<div[^>]*class=["\'][^"\']*chapter-content[^"\']*["\'][^>]*>(.*?)</div>',
                r'<div[^>]*class=["\'][^"\']*read-content[^"\']*["\'][^>]*>(.*?)</div>',
            ]
            for pat in content_patterns:
                m = re.search(pat, html, re.DOTALL | re.I)
                if m:
                    text = m.group(1)
                    break

            if not text:
                # 兜底：取 <body> 内主要内容区（去掉导航、推荐等）
                body_match = re.search(r'<body[^>]*>(.*?)</body>', html, re.DOTALL | re.I)
                if body_match:
                    raw = body_match.group(1)
                    # 去掉 script/style/nav/header/footer
                    raw = re.sub(r'<script[^>]*>.*?</script>', '', raw, flags=re.DOTALL | re.I)
                    raw = re.sub(r'<style[^>]*>.*?</style>', '', raw, flags=re.DOTALL | re.I)
                    raw = re.sub(r'<nav[^>]*>.*?</nav>', '', raw, flags=re.DOTALL | re.I)
                    raw = re.sub(r'<header[^>]*>.*?</header>', '', raw, flags=re.DOTALL | re.I)
                    raw = re.sub(r'<footer[^>]*>.*?</footer>', '', raw, flags=re.DOTALL | re.I)
                    text = raw

            # 清理HTML标签
            text = re.sub(r'<br\s*/?\s*>', '\n', text)
            text = re.sub(r'</p>', '\n', text)
            text = re.sub(r'<[^>]+>', '', text)
            # 清理多余空白
            lines = [l.strip() for l in text.split('\n') if l.strip()]
            text = '\n'.join(lines)

            if len(text) < 50:
                if retry < 2:
                    time.sleep(1)
                    continue
                return None

            return text

        except AntiCaptchaRedirect as e:
            # 反爬重定向 → 长冷却 + 不频繁重试（重试也没用）
            cooldown = min((retry + 1) * 20, 60)  # 第1次20s, 第2次40s, 上限60s
            _cleanup_stale_connections()
            if retry < 2:
                app._log("   [id={}/{}] 单章被反爬拦截(第{}/3次): [{}] | 冷却{}s...".format(
                    book_id, chap_label, retry + 1,
                    _classify_error(e)[0], cooldown))
                time.sleep(cooldown)
            else:
                app._log("   [id={}/{}] 单章被反爬拦截(3次): URL: {}".format(
                    book_id, chap_label, chap_url))
            return None  # 反爬不继续重试浪费资源

        except Exception as e:
            cat, is_conn = _classify_error(e)
            if is_conn:
                _cleanup_stale_connections()
            # 连接级错误用较长冷却，普通错误用短冷却
            wait = max(3, (_get_cooldown_seconds() if is_conn else 0) + 2)
            if retry < 2:
                tag = " | [SSL风暴+{}s]".format(_get_cooldown_seconds()) if is_conn and _ssl_error_streak > 2 else ""
                app._log("   [id={}/{}] 单章下载失败(第{}/3次): [{}] | {}{} | {}s后重试...".format(
                    book_id, chap_label, retry + 1, cat, e, tag, wait))
                time.sleep(wait)
            else:
                app._log("   [id={}/{}] 单章下载失败: [{}] | URL: {}".format(
                    book_id, chap_label, cat, chap_url))
                return None
    return None


def download_txt_with_retry(app, url, book_id, part_idx):
    """
    下载单个TXT分卷，带3次重试机制。
    使用流式下载(stream=True)避免大文件IncompleteRead。
    返回: 文本内容(str) 或 None(全部失败)
    """
    content = None
    req_start = time.time()
    # 进度汇报状态（用list以便在嵌套函数中修改）
    last_progress_report = [req_start]

    def _on_progress(downloaded_bytes, elapsed_sec):
        """流式下载进度回调，每约10秒打印一次"""
        now = time.time()
        if now - last_progress_report[0] >= 10:
            speed = downloaded_bytes / elapsed_sec / 1024 if elapsed_sec > 0 else 0
            app._log("   [id={}/卷{}] 下载中... {}KB | {}KB/s | 已耗时{}s".format(
                book_id, part_idx,
                round(downloaded_bytes / 1024),
                round(speed, 1),
                round(elapsed_sec)))
            last_progress_report[0] = now

    for retry in range(3):
        try:
            content = get_url_txt_streaming(url, progress_callback=_on_progress)
            req_cost = round((time.time() - req_start) * 1000)
            text_len = len(content) if content else 0
            # 最终完成汇总（含速度）
            speed = text_len / (req_cost / 1000) / 1024 if req_cost > 0 else 0
            app._log("   [id={}/卷{}] 下载{} | {}KB | {}KB/s | 总耗时{}ms".format(
                book_id, part_idx,
                "成功" if retry == 0 else "重试{}成功".format(retry + 1),
                round(text_len / 1024),
                round(speed, 1),
                req_cost))
            # 0字节视为无效响应，当失败处理（可能URL错误或被拦截）
            if text_len == 0:
                app._log("   [id={}/卷{}] 响应为空(0字节)，视为失败 | URL: {}".format(
                    book_id, part_idx, url))
                content = None
                if retry < 2:
                    time.sleep(2)
                    req_start = time.time()
                    continue
            return content
        except AntiCaptchaRedirect as e:
            # 反爬重定向 → 长冷却（流式下载被拦截说明问题严重）
            req_cost = round((time.time() - req_start) * 1000)
            cooldown = min((retry + 1) * 25, 60)  # 第1次25s, 第2次50s, 上限60s
            _cleanup_stale_connections()
            if retry < 2:
                app._log("   [id={}/卷{}] 被反爬拦截(第{}/3次): [{}] | 冷却{}s...".format(
                    book_id, part_idx, retry + 1,
                    _classify_error(e)[0], cooldown))
                time.sleep(cooldown)
                req_start = time.time()
            else:
                app._log("   [id={}/卷{}] 被反爬拦截(3次): URL: {} | [{}]".format(
                    book_id, part_idx, url, _classify_error(e)[0]))
        except Exception as e:
            req_cost = round((time.time() - req_start) * 1000)
            cat, is_conn = _classify_error(e)

            if is_conn:
                _cleanup_stale_connections()

            cooldown = _get_cooldown_seconds() if is_conn else 0
            wait = max(2, cooldown)

            if retry < 2:
                tag = ""
                if cooldown > 0:
                    tag = " | [SSL风暴#{} +{}s冷却]".format(
                        _ssl_error_streak, cooldown)
                app._log("   [id={}/卷{}] 下载失败(第{}/3次) | 耗时{}ms | {} | {}{} | {}s后重试...".format(
                    book_id, part_idx, retry + 1, req_cost,
                    cat, e, tag, wait))
                time.sleep(wait)
                req_start = time.time()  # 重置计时
            else:
                tag = " | [SSL风暴#{}]".format(_ssl_error_streak) if _ssl_error_streak > 2 else ""
                app._log("   [id={}/卷{}] 下载彻底失败(3次重试用尽) | 耗时{}ms | URL: {} | {} | {}{}".format(
                    book_id, part_idx, req_cost, url, cat, e, tag))
    return None

    app._post(app._book_done)


def load_book_index(app):
    """加载 book_index.json，返回 dict 或空字典"""
    try:
        if os.path.exists(BOOK_INDEX_FILE):
            with open(BOOK_INDEX_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        app._log("[索引] 加载失败: {}".format(e))
    return {}


def save_book_index(app, index):
    """保存索引到文件"""
    try:
        os.makedirs(os.path.dirname(BOOK_INDEX_FILE), exist_ok=True)
        with open(BOOK_INDEX_FILE, "w", encoding="utf-8") as f:
            json.dump(index, f, ensure_ascii=False, indent=2)
    except Exception as e:
        app._log("[索引] 保存失败: {}".format(e))


def update_book_entry(app, book_id, book_name, author, total_parts, downloaded_part_nums, file_path, detail_url, latest_chapter_num=None, is_completed=None, downloaded_part_labels=None):
    """更新/新增一本书的索引条目"""
    index = app._load_book_index()
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    entry = {
        "id": book_id,
        "name": book_name,
        "author": author or "未知",
        "file_path": file_path,
        "total_parts": total_parts,
        "downloaded_parts": sorted(downloaded_part_nums),
        "last_update": now_str,
        "detail_url": detail_url,
    }
    if downloaded_part_labels is not None:
        entry["downloaded_labels"] = downloaded_part_labels
    if latest_chapter_num is not None:
        entry["latest_chapter_num"] = latest_chapter_num
    if is_completed is not None:
        entry["is_completed"] = is_completed
    # 保留旧值（如果新值为空则不覆盖）
    old_entry = index.get(str(book_id), {})
    for k, v in entry.items():
        if v is not None:
            old_entry[k] = v
    index[str(book_id)] = old_entry
    app._save_book_index(index)
