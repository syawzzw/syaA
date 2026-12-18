# -*- coding: utf-8 -*-
"""论坛爬取：按帖号范围抓取并入库；离线镜像抓取。

这些函数在后台线程运行，不 import tkinter。它们通过 app（界面宿主）回调界面，
app 需要提供：
  app._log(msg)                      写运行日志（线程安全）
  app._post(fn)                      把 fn 投递到界面线程执行（取代 root.after）
  app._update_progress(pct, a, b) / app._crawl_done() / app._offline_crawl_done()
  app.<爬取状态>                     _crawl_total / _crawl_processed / crawl_stats /
                                    各类 _lock 与熔断计数器（目前仍由 SyaApp 持有）
  app.base_url / app.cookie_path / app.crawl_allow_uc   界面上用户填写的参数
"""
import json
import os
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

import requests

from ..db import is_western_designation, judge_current_film_is_exist, judge_performer, link_db_cmd
from .http import HEADERS, get_url_txt, parse_cookie_file
from .offline_site import generate_offline_index, update_offline_index
from .parse import (PAGE_DELETED, PAGE_LOGIN_REQUIRED, PAGE_SAFE_BLOCK, PAGE_UNKNOWN_SHORT,
                    classify_page_type, clean_performer_overflow, extract_field, extract_post_meta,
                    sanitize_dirname, extract_title_summary)


# 离线爬取保留分区白名单
_KEEP_SECTIONS = {
    "高清中文字幕", "综合讨论区", "其他", "TXT小说下载",
    "武侠虚幻", "激情都市", "青春校园", "原创小说", "卡通动漫",
}


# 离线网页目录 / 断点续爬记录（相对当前工作目录，与原 SyaApp 类属性一致）
_OFFLINE_ROOT = os.path.join(".", "output", "离线网页")
_OFFLINE_RES = os.path.join(".", "output", "离线网页", "_res")
_OFFLINE_DL_JSON = os.path.join(".", "output", "离线网页", "_downloaded.json")
_OFFLINE_SRC_ROOT = os.path.join(".", "output", "高清中文字幕网页源文件")

_CRAWLED_JSON_PATH = os.path.join(".", "output", "crawled.json")


def crawl_worker(app, begin, end, thread_num):
    crawled = {}  # [FIX 2026-07-15] 提前初始化，确保 finally 能访问
    total = end - begin
    # 重置爬取状态
    app._crawl_stop_reason = ""
    with app._cookie_invalid_lock:
        app._cookie_invalid_count = 0
    with app._safe_page_lock:
        app._safe_page_count = 0
    with app._net_fail_lock:
        app._net_fail_count = 0
    app._log("开始爬取：{} - {}，共 {} 个帖子，线程数：{}".format(begin, end, total, thread_num))
    try:
        cookie = parse_cookie_file(app.cookie_path.get())
        app._log("Cookie 读取成功，共 {} 条".format(len(cookie)))
    except Exception as e:
        app._log("读取 Cookie 失败：{}".format(e))
        app._post(app._crawl_done)
        return

    # 爬取前验证 Cookie 是否有效：访问一个帖子，检查页面类型
    app._log("正在验证 Cookie 有效性...")
    # 自动去除协议前缀（防止 https://https:// 重复）
    raw_host = app.base_url.get().strip().rstrip("/")
    if raw_host.startswith("http://") or raw_host.startswith("https://"):
        raw_host = re.sub(r"^https?://", "", raw_host, count=1)
    try:
        test_url = "https://{}/thread-{}-1-1.html".format(raw_host, begin)
        test_html = get_url_txt(test_url, cookie)
        test_type = classify_page_type(test_html)
        if test_type == PAGE_SAFE_BLOCK:
            app._log("[Cookie警告] 测试页面返回safe验证页（Cookie失效），请更新Cookie后重试")
            app._log("[Cookie警告] 终止爬取，未处理任何帖子")
            app._post(app._crawl_done)
            return
        elif test_type in (PAGE_LOGIN_REQUIRED, PAGE_DELETED):
            app._log("[Cookie警告] 测试页面返回{}，爬取将继续".format(
                "需要登录" if test_type == PAGE_LOGIN_REQUIRED else "帖子已删除"))
        app._log("Cookie 验证通过")
    except Exception as e:
        app._log("[Cookie验证] 请求失败：{}，将继续尝试爬取".format(e))

    # 加载已爬取记录（断点续爬）
    try:
        crawled = app._load_crawled_json()
        all_ids = list(range(begin, end))
        pending_ids = [pid for pid in all_ids if str(pid) not in crawled]
        skipped_crawled = len(all_ids) - len(pending_ids)

        if skipped_crawled > 0:
            app._log("[已爬取] 跳过已处理的 {} 个帖子（从crawled.json加载）".format(skipped_crawled))
            # [FIX 2026-07-17] 将跳过数计入进度条，避免进度从0%开始而非从已处理位置开始
            with app._crawl_processed_lock:
                app._crawl_processed += skipped_crawled
            skip_pct = app._crawl_processed * 100 // app._crawl_total if app._crawl_total > 0 else 0
            app._post(lambda _a0=skip_pct, _a1=app._crawl_processed, _a2=app._crawl_total: app._update_progress(_a0, _a1, _a2))
            if len(pending_ids) == 0:
                app._log("[已爬取] 范围内所有帖子均已处理，无需爬取")
                app._post(app._crawl_done)
                return

        # 智能分配线程：实际线程数不超过待处理帖子数
        actual_threads = min(thread_num, len(pending_ids))
        if actual_threads < thread_num:
            app._log("待处理帖子数({})小于线程数({})，调整为 {} 个线程".format(len(pending_ids), thread_num, actual_threads))

        each_num = len(pending_ids) // actual_threads
        remainder = len(pending_ids) % actual_threads
        threads = []
        curr_idx = 0
        for i in range(actual_threads):
            # 前 remainder 个线程多分配1个帖子，确保不遗漏
            batch_size = each_num + (1 if i < remainder else 0)
            batch_ids = pending_ids[curr_idx:curr_idx + batch_size]
            curr_idx += batch_size
            t = threading.Thread(
                target=app._crawl_range,
                args=(batch_ids[0], batch_ids[-1] + 1, cookie, crawled),
                daemon=True,
            )
            threads.append(t)
            t.start()
            app._log("线程 {} 启动：{} - {}（共{}个）".format(i, batch_ids[0], batch_ids[-1], len(batch_ids)))

        for t in threads:
            t.join()

        # 保存已爬取记录（无论正常结束还是中断都要保存，支持断点续爬）
        app._save_crawled_json(crawled)

        # 判断终止原因
        cookie_invalid = app._cookie_invalid_count >= app._cookie_invalid_threshold

        # 输出统计
        app._log("=" * 50)
        if app._crawl_stop_reason == "network_dead":
            app._log("[网络熔断] 爬取因连续 {} 次请求失败而终止！".format(app._net_fail_threshold))
            app._log("[网络熔断] 目标站点当前不可达，请检查：代理是否开启/节点是否可用/站点是否换域名")
            app._log("[网络熔断] 失败的帖子未标记为已爬取，网络恢复后重跑即可续爬")
        elif cookie_invalid:
            app._log("[Cookie失效] 爬取因Cookie失效而终止！")
            app._log("[Cookie失效] 请更新Cookie文件后重新爬取")
        elif not app.crawl_running:
            app._log("[用户中断] 爬取被用户手动停止")
        else:
            app._log("爬取完成！")
        app._log("新增: {} | 跳过已存在: {} | 非中文: {} | 无磁力: {} | 请求失败: {} | 其他跳过: {} | 无码跳过: {} | 已爬取跳过: {}".format(
            app.crawl_stats["new"],
            app.crawl_stats["exist"],
            app.crawl_stats["non_cn"],
            app.crawl_stats["no_magnet"],
            app.crawl_stats["fail"],
            app.crawl_stats["other"],
            app.crawl_stats.get("uc_skip", 0),
            skipped_crawled,
        ))
        total_processed = sum(app.crawl_stats.values()) + skipped_crawled
        app._log("进度: {}/{} ({}个帖子已处理)".format(total_processed, total, total_processed))
    except Exception as ex:
        app._log("[异常] _crawl_worker 异常退出: {}".format(str(ex)))
        import traceback
        app._log(traceback.format_exc())
    finally:
        # 无论正常结束、用户中断还是异常退出，都保存已爬取记录（支持断点续爬 + 防止关闭窗口丢失数据）[FIX 2026-07-15]
        if crawled:
            save_count = len(crawled)
            app._save_crawled_json(crawled)
            app._log("[已爬取] 已保存 {} 条记录到 crawled.json".format(save_count))
        app._post(app._crawl_done)


def crawl_range(app, begin, end, cookie, crawled=None):
    """爬取一个范围的帖子

    Args:
        begin: 起始帖号（含）
        end: 结束帖号（不含）
        cookie: Cookie字典
        crawled: 已爬取记录字典 {post_id_str: {status, reason, time}}，用于断点续爬
                 为None时不记录（兼容旧调用）
    """
    thread_id = threading.current_thread().name
    processed = 0
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")

    # 辅助函数：记录已爬取状态（如果crawled字典存在）
    def _record_crawled(post_id, status, reason=""):
        if crawled is not None:
            crawled[str(post_id)] = {
                "status": status,
                "reason": reason,
                "time": now_str,
            }

    for post_id in range(begin, end):
        if not app.crawl_running:
            reason = getattr(app, '_crawl_stop_reason', '')
            if reason == "cookie_invalid":
                app._log("[{}] Cookie失效，停止爬取".format(thread_id))
            elif reason == "network_dead":
                app._log("[{}] 网络熔断，停止爬取".format(thread_id))
            else:
                app._log("[{}] 爬取被用户中断".format(thread_id))
            return

        processed += 1
        # 更新整体进度（线程安全）
        with app._crawl_processed_lock:
            app._crawl_processed += 1
            done = app._crawl_processed
            total = app._crawl_total
        pct = done * 100 // total if total > 0 else 0
        app._post(lambda _a0=pct, _a1=done, _a2=total: app._update_progress(_a0, _a1, _a2))

        # 自动去除用户可能输入的协议前缀（防止 https://https:// 重复）
        raw_host = app.base_url.get().strip().rstrip("/")
        if raw_host.startswith("http://") or raw_host.startswith("https://"):
            raw_host = re.sub(r"^https?://", "", raw_host, count=1)
        next_url = "https://{}/thread-{}-1-1.html".format(raw_host, post_id)

        # 1. 请求页面
        app._log("[{}] >> 处理 post={} | {}".format(thread_id, post_id, next_url))
        try:
            html = get_url_txt(next_url, cookie)
        except Exception as e:
            app._log("[{}] [FAIL] 请求失败 | {} | 错误: {}".format(thread_id, next_url, e))
            app.crawl_stats["fail"] += 1
            # [FIX 2026-12-04] 网络熔断：连续 N 次请求异常（多为代理失效/
            # DNS污染/站点被封）自动停止，避免白扫整个区间。
            with app._net_fail_lock:
                app._net_fail_count += 1
                net_dead = app._net_fail_count >= app._net_fail_threshold
            if net_dead:
                app.crawl_running = False
                app._crawl_stop_reason = "network_dead"
                app._log("[{}] [熔断] 连续 {} 次请求失败，目标站点不可达（检查代理/节点/域名），自动停止爬取".format(
                    thread_id, app._net_fail_threshold))
                return
            # [FIX 2026-12-04] 失败的帖子不写入 crawled.json：
            # 跳过逻辑只看 post_id 是否存在（不区分 status），写入会导致
            # 该帖子下次被误判"已爬取"而永久漏掉。网络恢复后应重试。
            continue
        else:
            # [FIX 2026-12-04] 任何成功返回内容的响应（含删帖/过短/登录页）
            # 都证明传输层可达，清零网络失败计数。页面级异常另有计数器。
            with app._net_fail_lock:
                app._net_fail_count = 0

        # 检查页面是否有效（使用精确分类器区分不同异常类型）
        # 核心原则：只有 safe 反爬验证页才算真正的 Cookie 失效需要停止！
        # 登录页/删帖/短页面全部跳过，不计入 Cookie 失效计数。
        page_type = classify_page_type(html)

        if page_type == PAGE_SAFE_BLOCK:
            # 🛑 真正的 Cookie 失效！safe反爬验证页 → 停止爬取
            app._report_cookie_invalid(thread_id, next_url, reason="safe_page")
            if not app.crawl_running:
                app._log("[{}] Cookie已失效，终止爬取 | 已处理 {} 个帖子".format(thread_id, processed))
                return
            app.crawl_stats["other"] += 1
            _record_crawled(post_id, "safe_block")
            continue

        if page_type in (PAGE_LOGIN_REQUIRED, PAGE_DELETED, PAGE_UNKNOWN_SHORT):
            # ⏭️ 登录页/删帖/短页面 → 全部跳过，不计入Cookie失效计数！
            type_text = {
                PAGE_LOGIN_REQUIRED: "需要登录",
                PAGE_DELETED: "帖子已删除",
                PAGE_UNKNOWN_SHORT: "页面过短",
            }[page_type]
            app._log("[{}] [SKIP] {}（{}字节）| {} | {}".format(
                thread_id, type_text, len(html), next_url,
                "仅{}字节".format(len(html)) if page_type == PAGE_UNKNOWN_SHORT else ""))
            app.crawl_stats["other"] += 1
            _record_crawled(post_id, type_text.replace(" ", "_"))
            continue

        # 到这里说明是 PAGE_NORMAL 或其他可处理的页面 → 继续原有逻辑

        # 2. 提取磁力链接
        # 页面有效（到达此步说明通过 _classify_page_type 检查，非异常页面），重置Cookie失效计数和safe页计数
        # 网络失败计数已在请求成功处清零（见 get_url_txt 的 else 分支）
        with app._cookie_invalid_lock:
            app._cookie_invalid_count = 0
        with app._safe_page_lock:
            app._safe_page_count = 0

        # 【交叉验证】更新最近成功时间戳（证明Cookie有效）
        # 位置：确认页面有效且通过 _classify_page_type 检查之后、提取到磁力链接之前
        # 此时已通过 _classify_page_type 检查，说明Cookie能有效访问论坛
        with app._last_success_time_lock:
            app._last_success_time = time.time()

        mag = re.findall(r"magnet:\?xt=urn:btih:[a-zA-Z0-9]+", str(html))
        if not mag:
            app._log("[{}] [SKIP] 无磁力链接 | {}".format(thread_id, next_url))
            app.crawl_stats["no_magnet"] += 1
            _record_crawled(post_id, "no_magnet")
            continue

        # 3. 提取标题
        pos1 = html.find("<title>")
        pos2 = html.find("</title>")
        if pos1 == -1 or pos2 == -1:
            app._log("[{}] [SKIP] 无标题标签 | {}".format(thread_id, next_url))
            app.crawl_stats["other"] += 1
            _record_crawled(post_id, "no_title")
            continue
        title = html[pos1 + 7:pos2]

        # 4. 番号判断
        # 标题格式通常: [中文字幕]番号 描述 [自译征用] - 板块 - 站点
        # 需要跳过 [中文/无码/高清] 等前缀标签，提取真正的番号
        # 先去掉所有前缀方括号标签
        cleaned_title = title
        prefix_tags = ["[中文字幕]", "[无码]", "[高清]", "[原档]", "[破解]", "[字幕]", "[无码破解]", "[FC2]"]
        for tag in prefix_tags:
            if cleaned_title.startswith(tag):
                cleaned_title = cleaned_title[len(tag):].strip()

        # 在清理后的标题中找第一个 [ ，前面就是番号
        pos1 = cleaned_title.find("[")
        if pos1 == -1:
            # 没有方括号了，整个 cleaned_title 作为番号
            fanhao = cleaned_title.split(" - ")[0].strip()
            if not fanhao:
                app._log("[{}] [SKIP] 无法提取番号 | {} | 标题: {}".format(thread_id, next_url, title[:80]))
                app.crawl_stats["other"] += 1
                _record_crawled(post_id, "no_fanhao")
                continue
        else:
            fanhao = cleaned_title[:pos1 - 1].strip()

        # 番号太长（>80字符）说明提取有误，跳过
        if len(fanhao) > 80:
            app._log("[{}] [SKIP] 番号异常过长({}字符) | {} | 番号: {}".format(thread_id, len(fanhao), next_url, fanhao[:80]))
            app.crawl_stats["other"] += 1
            _record_crawled(post_id, "fanhao_too_long")
            continue

        designation = fanhao
        cn_type = ""
        if "无码破解" in title:
            fanhao += "-UC"
            cn_type = "无码破解"
        elif "自译征用" in title:
            fanhao += "-C"
            cn_type = "自译征用"
        elif "自提征用" in title:
            fanhao += "-C"
            cn_type = "自提征用"
        else:
            app._log("[非中文] [SKIP] 跳过 | {} | 标题: {}".format(next_url, title[:80]))
            app.crawl_stats["non_cn"] += 1
            _record_crawled(post_id, "non_cn")
            continue

        # 5. 热度
        hot_num = 0
        try:
            hot_num = int(re.findall(r"热度: [0-9]+", html)[0][4:])
        except (IndexError, ValueError):
            pass

        # 6. 演员（额外清洗：去占位符、统一分隔符、去残留字段前缀和尾部标点）
        performer = extract_field(html, "出演女优", "unknown")
        if performer and performer != "unknown":
            # 去占位符
            if performer.strip().lower() in ("zzz", "zzz ", " zzz", "未知", "无"):
                performer = "unknown"
            else:
                # 去策略2残留下来的【字段名】：前缀
                performer = re.sub(r"^【[^】]*】[：:]\s*", "", performer)
                # 去 meta description 溢出的【字段名】标签及后续内容
                # 但保留以【开头的合法艺名（如【藤村兰&ネオペイ】）
                if not performer.startswith("【"):
                    performer = re.sub(r"【[^】]*】.*$", "", performer).strip()
                # 去 HTML 属性残留（如 " />）
                performer = re.sub(r'["\']?\s*/?>\s*$', '', performer).strip()
                # 去前缀 - 号（如 -葉山さゆり）
                performer = performer.lstrip("-").strip()
                # 统一分隔符：顿号/全角空格/制表符 → 半角空格
                performer = re.sub(r"[、，,\t　]", " ", performer)
                # 去尾部残留标点
                performer = performer.rstrip(".;。、,，/\\")
                # 合并多余空格
                performer = re.sub(r"\s+", " ", performer).strip()
                # ★ 溢出污染防御：检测并截断超长 / HTML 溢出 / 跨字段吞噬的 performer
                performer = clean_performer_overflow(performer)

        # 7. 大小
        size = extract_field(html, "影片容量", "unknown")

        # 8. 有码（统一为"有码"/"无码"）
        mosaic = extract_field(html, "是否有码", "unknown")
        if mosaic and mosaic != "unknown":
            mosaic_lower = mosaic.lower()
            if any(kw in mosaic_lower for kw in ("有码", "马赛克", "モザイク", "mosaic")):
                mosaic = "有码"
            elif any(kw in mosaic_lower for kw in ("无码", "無码", "無修正", "无修正", " uncensored", "破解")):
                mosaic = "无码"

        # 9. 查看 / 回复
        view, reply = 0, 0
        for line in html.splitlines():
            if "查看:" in line:
                ret = re.findall(r">[0-9]+<", line)
                if len(ret) >= 2:
                    view = int(ret[0][1:-1])
                    reply = int(ret[1][1:-1])

        # 10. 影片名称
        film_name = extract_field(html, "影片名称", "unknown")

        # 提取到的信息汇总日志
        app._log("[{}] [INFO] 番号={} | 类型={} | 演员={} | 影片={} | 大小={} | 码={} | 热度={} | 查看/回复={}/{} | 磁力={}".format(
            thread_id, fanhao, cn_type, performer, film_name[:30], size, mosaic, hot_num, view, reply, mag[0]))

        # 10.5 跳过欧美片（根据番号格式自动识别）
        # 放在写磁力文件之前，避免欧美片磁力写入文件
        if is_western_designation(designation) or is_western_designation(title):
            app._log("[欧美] [SKIP] 跳过欧美片 | {} | 番号: {}".format(next_url, designation))
            app.crawl_stats.setdefault("western_skip", 0)
            app.crawl_stats["western_skip"] += 1
            _record_crawled(post_id, "western_skip", "欧美片: {}".format(designation[:50]))
            continue

        # 10.6 无码视频跳过（GUI开关控制，默认不勾选=不爬取无码）
        if cn_type == "无码破解" and not app.crawl_allow_uc.get():
            app._log("[无码] [SKIP] 跳过无码视频（未开启无码爬取开关）| {} | 番号: {}".format(next_url, fanhao))
            app.crawl_stats["uc_skip"] += 1
            _record_crawled(post_id, "uc_skip", "无码视频: {}".format(fanhao[:50]))
            continue

        # 11. 写磁力文件
        try:
            day_name = time.strftime("%Y-%m-%d")
            os.makedirs("./output/magnet", exist_ok=True)
            with open("./output/magnet/{}-magnet.txt".format(day_name), "a", encoding="utf-8") as f:
                if "-UC" not in fanhao:
                    if not judge_performer(performer):
                        f.write(mag[0] + "\n")
                    else:
                        app._log("[黑名单] [SKIP] 演员在黑名单，跳过磁力写入 | {} | 演员: {}".format(next_url, performer))
                else:
                    app._log("[无码] [SKIP] 跳过磁力写入 | {} | 番号: {}".format(next_url, fanhao))
        except Exception as e:
            app._log("[磁力] 写入磁力文件失败 | {} | 错误: {}".format(next_url, e))

        # 12. 判断已存在（按 designation 查重，同番号只保留一条）
        existing = judge_current_film_is_exist(designation)
        if existing:
            existing_key, existing_magnet, existing_extra = existing
            # 磁力不同时，合并到 magnet_extra 字段
            if mag[0] != existing_magnet:
                extra_entry = "[{}] {}|||{}".format(mosaic, fanhao, mag[0])
                new_extra = (existing_extra + "\n" + extra_entry) if existing_extra else extra_entry
                link_db_cmd("UPDATE av SET magnet_extra = ? WHERE numbers_name = ?", (new_extra, existing_key))
                app._log("[已存在] [合并磁力] 额外磁力已保存到 magnet_extra | {} | 番号: {} | 码制: {}".format(next_url, designation, mosaic))
                _record_crawled(post_id, "exist_merge", "已存在(合并磁力): {}".format(designation[:50]))
            else:
                app._log("[已存在] [SKIP] 磁力相同，跳过 | {} | 番号: {}".format(next_url, designation))
                _record_crawled(post_id, "exist", "已存在: {}".format(designation[:50]))
            app.crawl_stats["exist"] += 1
            continue

        # 13. 保存源文件
        try:
            os.makedirs("./output/高清中文字幕网页源文件", exist_ok=True)
            with open("./output/高清中文字幕网页源文件/{}.txt".format(fanhao), "w", encoding="utf-8") as f:
                f.write(html)
        except Exception as e:
            app._log("[源文件] 保存失败 | {} | 错误: {}".format(next_url, e))

        # 14. 写数据库
        try:
            os.makedirs("./output", exist_ok=True)
            with open("./output/磁力链接.txt", "a", encoding="utf-8") as f:
                out = title + "\n" + mag[0] + "\n"
                now_str = time.strftime("%Y-%m-%d %H:%M:%S")
                db_params = [fanhao, title, mag[0], hot_num, performer, size, mosaic, view, reply, designation, film_name, now_str, now_str]
                link_db_cmd(
                    "INSERT INTO av (numbers_name, name, magnet, hot_num, performer, size, mosaic, view, reply, designation, film_name, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    db_params,
                )
                f.write(out)
                app._log("[NEW] 入库成功 | {}".format(next_url))
                app._log("  +---- 入库参数 -----------------------------------------------------------")
                app._log("  | numbers_name = {}".format(fanhao))
                app._log("  | name(title)  = {}".format(title[:80]))
                app._log("  | magnet       = {}".format(mag[0]))
                app._log("  | hot_num      = {}".format(hot_num))
                app._log("  | performer    = {}".format(performer))
                app._log("  | size         = {}".format(size))
                app._log("  | mosaic       = {}".format(mosaic))
                app._log("  | view/reply   = {}/{}".format(view, reply))
                app._log("  | designation  = {}".format(designation))
                app._log("  | film_name    = {}".format(film_name[:60]))
                app._log("  +-------------------------------------------------------------------------")
                app.crawl_stats["new"] += 1
                _record_crawled(post_id, "new", "新增入库: {}".format(designation[:50]))
        except sqlite3.IntegrityError:
            # 主键冲突（多线程竞态），尝试合并磁力
            existing = judge_current_film_is_exist(designation)
            if existing:
                existing_key, existing_magnet, existing_extra = existing
                if mag[0] != existing_magnet:
                    extra_entry = "[{}] {}|||{}".format(mosaic, fanhao, mag[0])
                    new_extra = (existing_extra + "\n" + extra_entry) if existing_extra else extra_entry
                    link_db_cmd("UPDATE av SET magnet_extra = ? WHERE numbers_name = ?", (new_extra, existing_key))
                    app._log("[DUP-MERGE] 合并磁力 | {} | 番号: {}".format(next_url, designation))
                    _record_crawled(post_id, "dup_merge", "主键冲突(合并磁力): {}".format(designation[:50]))
                else:
                    app._log("[DUP] 磁力相同，跳过 | {} | 番号: {}".format(next_url, designation))
                    _record_crawled(post_id, "dup", "主键冲突(磁力相同): {}".format(designation[:50]))
            else:
                app._log("[DUP] 数据库已有 | {} | 番号: {}".format(next_url, fanhao))
                _record_crawled(post_id, "dup_exist", "主键冲突(已有): {}".format(fanhao[:50]))
            app.crawl_stats["exist"] += 1
        except UnicodeEncodeError:
            app._log("[编码异常] [FAIL] | {} | 标题: {}".format(next_url, title[:40]))
            try:
                os.makedirs("./output/异常影片", exist_ok=True)
                with open("./output/异常影片/{}.txt".format(fanhao), "w", encoding="utf-8") as f:
                    f.write(html)
            except Exception:
                pass
            app.crawl_stats["other"] += 1
            _record_crawled(post_id, "unicode_error", "编码异常: {}".format(title[:40]))
        except Exception as e:
            app._log("[DB错误] [FAIL] 写入失败 | {} | 番号={} | 错误: {}".format(next_url, fanhao, e))
            app.crawl_stats["other"] += 1
            _record_crawled(post_id, "db_error", "DB错误: {}".format(str(e)[:50]))

    app._log("[{}] 完成，处理了 {} 个帖子".format(thread_id, processed))


def report_cookie_invalid(app, thread_id, next_url, reason='login_page'):
    """报告Cookie失效，连续达到阈值则终止所有线程

    reason: login_page / safe_page / short_page

    【交叉验证机制】多线程并发时，个别线程遇到坏帖子(404/删帖/权限不足)
    可能被 _is_login_page() 误判为登录页。在判定Cookie真正失效前，检查最近
    是否有其他线程成功处理过帖子：
    - 如果在 _cookie_invalid_window(10秒) 内有任意线程成功 → 说明Cookie有效，
      这只是个别坏帖子，不累加计数（或仅记录警告），避免误判终止爬取
    - 如果超过窗口期没有任何线程成功 → 可能是真的Cookie失效，按原逻辑计数
    """
    # 交叉验证：检查最近是否有其他线程成功处理帖子
    need_cross_check = (reason in ("login_page", "short_page"))
    if need_cross_check:
        with app._last_success_time_lock:
            last_success = app._last_success_time
        elapsed_since_success = time.time() - last_success

        if elapsed_since_success < app._cookie_invalid_window:
            # 窗口期内有其他线程成功 → Cookie有效，这是个别坏帖子，不计入失效计数
            app._log("[Cookie误判防护] {} | {} | 距上次成功仅{:.1f}秒，跳过Cookie失效计数".format(
                thread_id, next_url, elapsed_since_success))
            return  # 不累加计数，不触发终止

    with app._cookie_invalid_lock:
        app._cookie_invalid_count += 1
        count = app._cookie_invalid_count

    reason_text = {
        "login_page": "遇到登录页",
        "safe_page": "被反爬safe页拦截",
        "short_page": "页面异常过短",
    }.get(reason, "遇到异常页面")

    if count >= app._cookie_invalid_threshold:
        app._log("[Cookie无效] 连续{}次{}，判定Cookie已失效！终止爬取".format(count, reason_text))
        app.crawl_running = False  # 通知所有线程停止
        app._crawl_stop_reason = "cookie_invalid"
    else:
        app._log("[Cookie可疑] 第{}次{} | {} | 继续观察...".format(count, reason_text, next_url))


def load_crawled_json(app):
    """加载普通爬取已爬取记录

    Returns:
        dict: {post_id_str: {status, reason, time}} 格式的字典
              文件不存在或读取失败时返回空字典
    """
    with app._crawled_lock:
        try:
            if os.path.exists(_CRAWLED_JSON_PATH):
                with open(_CRAWLED_JSON_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data if isinstance(data, dict) else {}
            return {}
        except Exception:
            return {}


def save_crawled_json(app, crawled_data):
    """保存普通爬取已爬取记录到JSON文件

    Args:
        crawled_data: {post_id_str: {status, reason, time}} 格式的字典
    """
    with app._crawled_lock:
        try:
            os.makedirs(os.path.dirname(_CRAWLED_JSON_PATH), exist_ok=True)
            with open(_CRAWLED_JSON_PATH, "w", encoding="utf-8") as f:
                json.dump(crawled_data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            app._log("[已爬取] 保存记录失败：{}".format(e))


def offline_crawl_worker(app, begin, end, concurrent_pages):
    """离线爬取工作线程：并发下载帖子页面及所有资源，保存为本地网页"""
    # 自动去除协议前缀（防止 https://https:// 重复）
    base = app.base_url.get().strip().rstrip("/")
    if base.startswith("http://") or base.startswith("https://"):
        base = re.sub(r"^https?://", "", base, count=1)
    total = end - begin
    app._log("[离线] 开始离线爬取：{} - {}，共 {} 个帖子，并发页数：{}".format(
        begin, end, total, concurrent_pages))

    # 读取 Cookie
    try:
        cookie = parse_cookie_file(app.cookie_path.get())
        app._log("[离线] Cookie 读取成功，共 {} 条".format(len(cookie)))
    except Exception as e:
        app._log("[离线] 读取 Cookie 失败：{}".format(e))
        app._post(app._offline_crawl_done)
        return

    # 预验证 Cookie
    app._log("[离线] 正在验证 Cookie 有效性...")
    try:
        test_url = "https://{}/thread-{}-1-1.html".format(base, begin)
        test_html = get_url_txt(test_url, cookie)
        test_type = classify_page_type(test_html)
        if test_type == PAGE_SAFE_BLOCK:
            app._log("[离线] Cookie无效！测试页面返回safe验证页，请更新Cookie后重试")
            app._crawl_stop_reason = "cookie_invalid"
            app._post(app._offline_crawl_done)
            return
        app._last_success_time = time.time()
        app._log("[离线] Cookie 验证通过")
    except Exception as e:
        app._log("[离线] Cookie验证请求失败：{}，将继续尝试".format(e))

    # 加载已下载记录（去重）
    downloaded = {}
    try:
        if os.path.exists(_OFFLINE_DL_JSON):
            with open(_OFFLINE_DL_JSON, "r", encoding="utf-8") as f:
                downloaded = json.load(f)
        app._log("[离线] 已加载 {} 条下载记录".format(len(downloaded)))
    except Exception:
        downloaded = {}

    # 确保目录存在
    os.makedirs(_OFFLINE_ROOT, exist_ok=True)
    os.makedirs(_OFFLINE_RES, exist_ok=True)
    os.makedirs(_OFFLINE_SRC_ROOT, exist_ok=True)

    # [FIX 2026-12-04] 重置网络熔断计数
    with app._net_fail_lock:
        app._net_fail_count = 0

    # 构建待处理帖子列表（跳过已保存的）
    all_ids = list(range(begin, end))
    pending_ids = [pid for pid in all_ids if str(pid) not in downloaded or downloaded[str(pid)].get("status") != "saved"]
    skipped_count = len(all_ids) - len(pending_ids)
    if skipped_count > 0:
        app._log("[离线] 跳过已保存的 {} 个帖子".format(skipped_count))

    # 按并发页数分批处理
    batch_size = concurrent_pages
    batches = [pending_ids[i:i + batch_size] for i in range(0, len(pending_ids), batch_size)]

    # 并发进度跟踪
    worker_status = {}  # {worker_idx: {"current": pid, "status": "...", "done": N}}
    last_heartbeat = time.time()

    for batch_idx, batch in enumerate(batches):
        if not app.crawl_running:
            app._log("[离线] 爬取被用户中断")
            break

        if app._crawl_stop_reason == "cookie_invalid":
            app._log("[离线] Cookie失效，终止爬取")
            break

        if app._crawl_stop_reason == "network_dead":
            app._log("[离线] 网络熔断，终止爬取")
            break

        # 使用 ThreadPoolExecutor 并发处理当前批次
        with ThreadPoolExecutor(max_workers=concurrent_pages) as executor:
            futures = {}
            for w_idx, post_id in enumerate(batch):
                future = executor.submit(
                    app._offline_process_post,
                    post_id, base, cookie, downloaded,
                )
                futures[future] = post_id
                worker_status[w_idx] = {"current": post_id, "status": "processing", "done": 0}

            for future in as_completed(futures):
                post_id = futures[future]
                try:
                    future.result()
                except Exception as e:
                    app._log("[离线] post={} 处理异常: {}".format(post_id, e))

                # 更新进度
                with app._crawl_processed_lock:
                    app._crawl_processed += 1
                    done = app._crawl_processed
                    tot = app._crawl_total
                pct = done * 100 // tot if tot > 0 else 0
                app._post(lambda _a0=pct, _a1=done, _a2=tot: app._update_progress(_a0, _a1, _a2))

        # 保存下载记录（每批次后持久化）
        with app._offline_dl_lock:
            try:
                with open(_OFFLINE_DL_JSON, "w", encoding="utf-8") as f:
                    json.dump(downloaded, f, ensure_ascii=False, indent=2)
            except Exception as e:
                app._log("[离线] 保存下载记录失败: {}".format(e))

        # 心跳汇报（并发>1时，每30秒输出一次进度摘要）
        if concurrent_pages > 1 and time.time() - last_heartbeat > 30:
            last_heartbeat = time.time()
            with app._crawl_processed_lock:
                done = app._crawl_processed
                tot = app._crawl_total
            app._log("[离线] 心跳 | 进度: {}/{} ({}%) | 已保存: {}".format(
                done, tot, done * 100 // tot if tot > 0 else 0,
                app.crawl_stats.get("offline_saved", 0)))

    # 最终保存下载记录
    with app._offline_dl_lock:
        try:
            with open(_OFFLINE_DL_JSON, "w", encoding="utf-8") as f:
                json.dump(downloaded, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # 生成全量索引
    try:
        generate_offline_index()
        app._log("[离线] 主页/分区页已生成")
    except Exception as e:
        app._log("[离线] 生成索引失败: {}".format(e))

    # 输出统计
    app._log("=" * 50)
    if app._crawl_stop_reason == "network_dead":
        app._log("[离线][网络熔断] 连续 {} 次请求失败，目标站点不可达！".format(app._net_fail_threshold))
        app._log("[离线][网络熔断] 请检查代理/节点/域名后重跑，失败的帖子未标记已保存，会自动续爬")
    elif app._crawl_stop_reason == "cookie_invalid":
        app._log("[离线] Cookie失效，爬取终止！")
    elif not app.crawl_running:
        app._log("[离线] 用户手动停止")
    else:
        app._log("[离线] 爬取完成！")
    app._log("[离线] 已保存: {} | 请求失败: {} | 跳过(无效/非白名单): {}".format(
        app.crawl_stats.get("offline_saved", 0),
        app.crawl_stats.get("fail", 0),
        app.crawl_stats.get("other", 0),
    ))
    app._log("[离线] 进度: {}/{}".format(app._crawl_processed, app._crawl_total))

    app._post(app._offline_crawl_done)


def offline_process_post(app, post_id, base, cookie, downloaded):
    """处理单个离线帖子：请求页面 → 验证 → 提取信息 → 下载资源 → 改写HTML → 保存"""
    pid_str = str(post_id)
    thread_id = threading.current_thread().name

    if not app.crawl_running:
        return

    url = "https://{}/thread-{}-1-1.html".format(base, post_id)

    # 1. 请求页面
    try:
        html = get_url_txt(url, cookie)
    except Exception as e:
        app._log("[离线][{}] post={} 请求失败: {}".format(thread_id, post_id, e))
        app.crawl_stats["fail"] += 1
        # [FIX 2026-12-04] 网络熔断 + 失败不写入 _downloaded.json
        with app._net_fail_lock:
            app._net_fail_count += 1
            net_dead = app._net_fail_count >= app._net_fail_threshold
        if net_dead:
            app.crawl_running = False
            app._crawl_stop_reason = "network_dead"
            app._log("[离线][{}] [熔断] 连续 {} 次请求失败，目标站点不可达（检查代理/节点/域名），自动停止".format(
                thread_id, app._net_fail_threshold))
        return
    else:
        # 任何成功响应都证明传输层可达，清零网络失败计数
        with app._net_fail_lock:
            app._net_fail_count = 0

    # 2. 检查页面有效性（使用精确分类器区分不同异常类型）
    # 核心原则：只有 safe 反爬验证页才算真正的 Cookie 失效！
    page_type = classify_page_type(html)

    if page_type == PAGE_SAFE_BLOCK:
        # 🛑 真正的 Cookie 失效！safe反爬验证页
        app._log("[离线][{}] post={} Cookie失效（safe验证页）".format(thread_id, post_id))
        with app._cookie_invalid_lock:
            app._cookie_invalid_count += 1
            if app._cookie_invalid_count >= app._cookie_invalid_threshold:
                app.crawl_running = False
                app._crawl_stop_reason = "cookie_invalid"
        app.crawl_stats["other"] += 1
        with app._offline_dl_lock:
            downloaded[pid_str] = {"name": "", "section": "", "date": "", "status": "invalid", "skip_reason": "safe_page"}
        return

    if page_type == PAGE_DELETED:
        # ⏭️ 帖子已删除/不存在 → 跳过，不计入Cookie失效计数
        app._log("[离线][{}] post={} 帖子已删除或不存在，跳过".format(thread_id, post_id))
        app.crawl_stats["other"] += 1
        with app._offline_dl_lock:
            downloaded[pid_str] = {"name": "", "section": "", "date": "", "status": "invalid", "skip_reason": "deleted"}
        return

    if page_type == PAGE_LOGIN_REQUIRED:
        # ⏭️ 需要登录 → 跳过，不计入Cookie失效计数
        app._log("[离线][{}] post={} 需要登录才能访问，跳过".format(thread_id, post_id))
        app.crawl_stats["other"] += 1
        with app._offline_dl_lock:
            downloaded[pid_str] = {"name": "", "section": "", "date": "", "status": "invalid", "skip_reason": "login_required"}
        return

    if page_type == PAGE_UNKNOWN_SHORT:
        # ⏭️ 页面过短 → 跳过，不计入Cookie失效计数
        app._log("[离线][{}] post={} 页面无效（仅{}字节）".format(thread_id, post_id, len(html)))
        app.crawl_stats["other"] += 1
        with app._offline_dl_lock:
            downloaded[pid_str] = {"name": "", "section": "", "date": "", "status": "invalid", "skip_reason": "page_too_short"}
        return

    # 页面有效（通过 _classify_page_type 检查），重置 Cookie 失效计数和 safe 页计数
    # 网络失败计数已在请求成功处清零（见 get_url_txt 的 else 分支）
    with app._cookie_invalid_lock:
        app._cookie_invalid_count = 0
    with app._safe_page_lock:
        app._safe_page_count = 0

    # 3. Cookie二次验证：距上次成功超过60秒则验证
    now = time.time()
    with app._last_success_time_lock:
        last_success = app._last_success_time
    if app._crawl_verify_post_id and now - last_success > 60:
        verify_url = "https://{}/thread-{}-1-1.html".format(base, app._crawl_verify_post_id)
        try:
            verify_html = get_url_txt(verify_url, cookie)
            verify_type = classify_page_type(verify_html)
            if verify_type == PAGE_SAFE_BLOCK:  # 只有 safe 页才算 Cookie 失效
                app._log("[离线][{}] Cookie二次验证失败（safe页）！终止爬取".format(thread_id))
                app.crawl_running = False
                app._crawl_stop_reason = "cookie_invalid"
                with app._offline_dl_lock:
                    downloaded[pid_str] = {"name": "", "section": "", "date": "", "status": "invalid", "skip_reason": "cookie_verify_fail"}
                return
            # 其他异常类型（deleted/login_required/unknown_short）不计入Cookie失效
            with app._last_success_time_lock:
                app._last_success_time = time.time()
        except Exception:
            pass  # 验证请求失败不终止，继续

    with app._last_success_time_lock:
        app._last_success_time = time.time()

    # 4. 提取标题 → page_name
    pos1 = html.find("<title>")
    pos2 = html.find("</title>")
    title = ""
    if pos1 != -1 and pos2 != -1:
        title = html[pos1 + 7:pos2].strip()

    # 尝试从标题提取番号
    fanhao = ""
    cleaned_title = title
    prefix_tags = ["[中文字幕]", "[无码]", "[高清]", "[原档]", "[破解]", "[字幕]", "[无码破解]", "[FC2]"]
    for tag in prefix_tags:
        if cleaned_title.startswith(tag):
            cleaned_title = cleaned_title[len(tag):].strip()

    bracket_pos = cleaned_title.find("[")
    if bracket_pos == -1:
        fanhao = cleaned_title.split(" - ")[0].strip()
    else:
        fanhao = cleaned_title[:bracket_pos - 1].strip() if bracket_pos > 0 else cleaned_title.split(" - ")[0].strip()

    # 番号后缀
    if "无码破解" in title:
        fanhao += "-UC"
    elif "自译征用" in title or "自提征用" in title:
        fanhao += "-C"

    # 构建 page_name
    if fanhao and len(fanhao) <= 80:
        summary = extract_title_summary(title, 30)
        page_name = "post_{}_{}".format(post_id, fanhao)
        if summary:
            page_name += "_" + summary
    else:
        summary = extract_title_summary(title, 30)
        if summary:
            page_name = "post_{}_{}".format(post_id, summary)
        else:
            page_name = "post_{}".format(post_id)

    page_name = sanitize_dirname(page_name)

    # 5. 提取发布日期
    pub_date = "未知日期"
    # 格式1: 发表于 2026-03-19
    date_match = re.search(r'发表于\s*(\d{4}-\d{2}-\d{2})', html)
    if date_match:
        pub_date = date_match.group(1)
    else:
        # 格式2: title="2026-04-16"
        date_matches = re.findall(r'title="(\d{4}-\d{2}-\d{2})"', html)
        if date_matches:
            pub_date = date_matches[0]
    date_dir = sanitize_dirname(pub_date)

    # 6. 提取分区名（同时支持新老格式）
    # 注意：默认值用 "unknown" 而非 "其他"，避免提取失败时误入白名单
    section_name = "unknown"
    section_matches = re.findall(r'<a[^>]*href="forum\-\d+\-1\.html"[^>]*>([^<]+)</a>', html)
    if not section_matches:
        section_matches = re.findall(r'<a[^>]*href="forum\.php\?mod=forumdisplay[^"]*"[^>]*>([^<]+)</a>', html)
    for s in section_matches:
        if s != "返回列表":
            section_name = s
            break
    section_dir = sanitize_dirname(section_name.strip())

    # 7. 分区白名单过滤
    if section_name not in _KEEP_SECTIONS:
        app._log("[离线][{}] post={} 跳过（分区不在白名单: {}）".format(thread_id, post_id, section_name))
        app.crawl_stats["other"] += 1
        with app._offline_dl_lock:
            downloaded[pid_str] = {
                "name": page_name, "section": section_name, "date": pub_date,
                "status": "skipped", "skip_reason": "section_not_in_whitelist",
            }
        return

    # 7.5 欧美片过滤（在下载资源前拦截，避免浪费带宽和磁盘空间）
    # 用标题和番号分别判断，任一命中即跳过
    designation_for_check = fanhao
    # 去掉 -C / -UC 后缀
    if designation_for_check.endswith("-UC"):
        designation_for_check = designation_for_check[:-3]
    elif designation_for_check.endswith("-C"):
        designation_for_check = designation_for_check[:-2]
    if is_western_designation(designation_for_check) or is_western_designation(title):
        app._log("[离线][{}] post={} 跳过（欧美片: {}）".format(thread_id, post_id, designation_for_check[:50]))
        app.crawl_stats["other"] += 1
        with app._offline_dl_lock:
            downloaded[pid_str] = {
                "name": page_name, "section": section_name, "date": pub_date,
                "status": "skipped", "skip_reason": "western_video",
            }
        return

    # 8. 创建帖子目录
    post_dir = os.path.join(_OFFLINE_ROOT, section_dir, date_dir, page_name)
    os.makedirs(post_dir, exist_ok=True)

    # 9. 下载帖子图片（zoomfile + src，带Referer防盗链）
    img_urls = set()
    for m in re.finditer(r'(?:zoomfile|file|src)\s*=\s*["\']([^"\']+\.(?:jpg|jpeg|png|gif|webp|bmp))', html, re.IGNORECASE):
        img_urls.add(m.group(1))

    # 过滤掉 data: URI 和空值
    img_urls = {u for u in img_urls if u and not u.startswith("data:")}

    downloaded_imgs = {}  # {原始URL: 本地相对路径}

    def _download_single_img(img_url):
        """下载单张图片，返回 (原始URL, 本地文件名) 或 None"""
        try:
            # 补全 URL
            if img_url.startswith("//"):
                full_url = "https:" + img_url
            elif img_url.startswith("/"):
                full_url = "https://" + base + img_url
            elif img_url.startswith("http"):
                full_url = img_url
            else:
                full_url = "https://" + base + "/" + img_url

            # 文件名用 basename
            parsed = urlparse(full_url)
            img_filename = os.path.basename(parsed.path)
            if not img_filename:
                img_filename = "img_{}.jpg".format(hash(img_url) % 100000)

            img_local_path = os.path.join(post_dir, img_filename)
            if os.path.exists(img_local_path):
                return (img_url, img_filename)

            resp = requests.get(
                full_url,
                headers={"Referer": "https://" + base, "User-Agent": HEADERS["User-Agent"]},
                timeout=(5, 15),
            )
            if resp.status_code == 200 and len(resp.content) > 0:
                with open(img_local_path, "wb") as f:
                    f.write(resp.content)
                return (img_url, img_filename)
        except Exception:
            pass
        return None

    if img_urls:
        with ThreadPoolExecutor(max_workers=4) as img_executor:
            img_futures = {img_executor.submit(_download_single_img, u): u for u in img_urls}
            for future in as_completed(img_futures):
                result = future.result()
                if result:
                    downloaded_imgs[result[0]] = result[1]

    # 10. 下载 CSS/JS 到共享目录
    # 正则匹配 .css/.js（含 ?query 后缀），排除 data: URI
    css_js_urls = set()
    for m in re.finditer(r'(?:href|src)\s*=\s*["\']([^"\']+\.(?:css|js)(?:\?[^"\']*)?)', html, re.IGNORECASE):
        css_js_urls.add(m.group(1))

    css_js_urls = {u for u in css_js_urls if u and not u.startswith("data:")}

    downloaded_res = {}  # {原始URL: 本地文件名}

    for res_url in css_js_urls:
        try:
            if res_url.startswith("//"):
                full_url = "https:" + res_url
            elif res_url.startswith("/"):
                full_url = "https://" + base + res_url
            elif res_url.startswith("http"):
                full_url = res_url
            else:
                full_url = "https://" + base + "/" + res_url

            parsed = urlparse(full_url)
            res_filename = os.path.basename(parsed.path)
            if not res_filename:
                res_filename = "res_{}".format(hash(res_url) % 100000)

            res_local_path = os.path.join(_OFFLINE_RES, res_filename)
            if not os.path.exists(res_local_path):
                resp = requests.get(
                    full_url,
                    headers={"Referer": "https://" + base, "User-Agent": HEADERS["User-Agent"]},
                    timeout=(5, 15),
                )
                if resp.status_code == 200 and len(resp.content) > 0:
                    with open(res_local_path, "wb") as f:
                        f.write(resp.content)
            # 无论本次下载是否成功，只要文件已存在就加入改写映射
            if os.path.exists(res_local_path):
                downloaded_res[res_url] = res_filename
        except Exception:
            pass

    # 额外：扫描 _res 目录，对 HTML 中引用但下载失败（文件名存在于 _res）的资源也做改写
    # 这能修复旧帖子重新爬取时因网络问题漏改写的情况
    try:
        existing_res_files = set(os.listdir(_OFFLINE_RES))
    except Exception:
        existing_res_files = set()
    for res_url in list(css_js_urls):
        if res_url in downloaded_res:
            continue
        # 从URL中提取文件名（去掉query string）
        try:
            if res_url.startswith("//"):
                full_url = "https:" + res_url
            elif res_url.startswith("/"):
                full_url = "https://" + base + res_url
            elif res_url.startswith("http"):
                full_url = res_url
            else:
                full_url = "https://" + base + "/" + res_url
            parsed = urlparse(full_url)
            fname = os.path.basename(parsed.path)
            if fname and fname in existing_res_files:
                downloaded_res[res_url] = fname
        except Exception:
            pass

    # 11. HTML改写
    rewritten_html = html

    # 删 <base href> 标签
    rewritten_html = re.sub(r'<base[^>]*href="[^"]*"[^>]*/?>', '', rewritten_html, flags=re.IGNORECASE)

    # 图片 src 改本地路径
    for orig_url, local_name in downloaded_imgs.items():
        # 构建从帖子目录到图片的相对路径（图片就在帖子目录内）
        local_rel = local_name
        # 替换所有出现该URL的 src/zoomfile/file 属性
        # 先转义URL中的正则特殊字符
        escaped_url = re.escape(orig_url)
        rewritten_html = re.sub(
            r'((?:zoomfile|file|src)\s*=\s*["\'])' + escaped_url + r'(["\'])',
            r'\g<1>' + local_rel + r'\g<2>',  # [FIX 2026-07-13] 使用 \g<> 避免 local_name 以数字开头时反向引用歧义（\1+222→被解析为\122）
            rewritten_html,
            flags=re.IGNORECASE,
        )

    # static/ 开头的路径补全为 https://{domain}/static/
    rewritten_html = re.sub(
        r'((?:href|src)\s*=\s*["\'])/?(static/)',
        r'\1https://' + base + r'/\2',
        rewritten_html,
        flags=re.IGNORECASE,
    )

    # CSS/JS 改相对路径 → ../../../_res/filename
    # 帖子目录: output/离线网页/{section}/{date}/{page_name}/index.html
    # _res 目录: output/离线网页/_res/
    # 相对路径: ../../../_res/（3层 ../）
    res_rel_prefix = "../../../_res/"
    for orig_url, local_name in downloaded_res.items():
        escaped_url = re.escape(orig_url)
        rewritten_html = re.sub(
            r'((?:href|src)\s*=\s*["\'])' + escaped_url + r'(["\'])',
            r'\g<1>' + res_rel_prefix + local_name + r'\g<2>',  # [FIX 2026-07-13] 同上，使用 \g<> 避免歧义
            rewritten_html,
            flags=re.IGNORECASE,
        )

    # 12. 保存 index.html
    index_path = os.path.join(post_dir, "index.html")
    try:
        with open(index_path, "w", encoding="utf-8") as f:
            f.write(rewritten_html)
    except Exception as e:
        app._log("[离线][{}] post={} 保存index.html失败: {}".format(thread_id, post_id, e))

    # 13. 同步保存源文件到 output/高清中文字幕网页源文件/{日期}/
    try:
        src_dir = os.path.join(_OFFLINE_SRC_ROOT, date_dir)
        os.makedirs(src_dir, exist_ok=True)
        src_path = os.path.join(src_dir, "{}.txt".format(page_name))
        with open(src_path, "w", encoding="utf-8") as f:
            f.write(html)
    except Exception as e:
        app._log("[离线][{}] post={} 保存源文件失败: {}".format(thread_id, post_id, e))

    # 14. 调用 _offline_crawl_insert 同步入库
    try:
        app._offline_crawl_insert(html, page_name, post_id, url)
    except Exception as e:
        app._log("[离线][{}] post={} 入库异常: {}".format(thread_id, post_id, e))

    # 15. 记录到 _downloaded.json
    with app._offline_dl_lock:
        downloaded[pid_str] = {
            "name": page_name,
            "section": section_name,
            "date": pub_date,
            "status": "saved",
            "skip_reason": "",
        }

    app.crawl_stats["offline_saved"] = app.crawl_stats.get("offline_saved", 0) + 1
    app._log("[离线][{}] post={} 已保存 → {}/{}/{}/".format(
        thread_id, post_id, section_dir, date_dir, page_name))

    # 16. 增量更新主页 + 分区页 + 搜索数据
    try:
        update_offline_index(section_name, pub_date, page_name, post_dir, post_id)
    except Exception as e:
        app._log("[离线][{}] post={} 更新索引失败: {}".format(thread_id, post_id, e))


def offline_crawl_insert(app, html, page_name, post_id, url):
    """离线爬取入库逻辑：复用普通爬取的11步过滤，不符合条件的静默跳过"""
    thread_id = threading.current_thread().name

    # 1. 提取磁力链接
    mag = re.findall(r"magnet:\?xt=urn:btih:[a-zA-Z0-9]+", str(html))
    if not mag:
        return

    # 2. 提取标题
    pos1 = html.find("<title>")
    pos2 = html.find("</title>")
    if pos1 == -1 or pos2 == -1:
        return
    title = html[pos1 + 7:pos2]

    # 3. 番号判断
    cleaned_title = title
    prefix_tags = ["[中文字幕]", "[无码]", "[高清]", "[原档]", "[破解]", "[字幕]", "[无码破解]", "[FC2]"]
    for tag in prefix_tags:
        if cleaned_title.startswith(tag):
            cleaned_title = cleaned_title[len(tag):].strip()

    bracket_pos = cleaned_title.find("[")
    if bracket_pos == -1:
        fanhao = cleaned_title.split(" - ")[0].strip()
        if not fanhao:
            return
    else:
        fanhao = cleaned_title[:bracket_pos - 1].strip()

    if len(fanhao) > 80:
        return

    designation = fanhao
    cn_type = ""
    if "无码破解" in title:
        fanhao += "-UC"
        cn_type = "无码破解"
    elif "自译征用" in title:
        fanhao += "-C"
        cn_type = "自译征用"
    elif "自提征用" in title:
        fanhao += "-C"
        cn_type = "自提征用"
    else:
        # 非中文，跳过
        return

    # 4. 热度
    hot_num = 0
    try:
        hot_num = int(re.findall(r"热度: [0-9]+", html)[0][4:])
    except (IndexError, ValueError):
        pass

    # 5. 演员
    performer = extract_field(html, "出演女优", "unknown")
    if performer and performer != "unknown":
        if performer.strip().lower() in ("zzz", "zzz ", " zzz", "未知", "无"):
            performer = "unknown"
        else:
            performer = re.sub(r"^【[^】]*】[：:]\s*", "", performer)
            if not performer.startswith("【"):
                performer = re.sub(r"【[^】]*】.*$", "", performer).strip()
            performer = re.sub(r'["\']?\s*/?>\s*$', '', performer).strip()
            performer = performer.lstrip("-").strip()
            performer = re.sub(r"[、，,\t　]", " ", performer)
            performer = performer.rstrip(".;。、,，/\\")
            performer = re.sub(r"\s+", " ", performer).strip()
            # ★ 溢出污染防御：检测并截断超长 / HTML 溢出 / 跨字段吞噬的 performer
            performer = clean_performer_overflow(performer)

    # 6. 大小
    size = extract_field(html, "影片容量", "unknown")

    # 7. 有码
    mosaic = extract_field(html, "是否有码", "unknown")
    if mosaic and mosaic != "unknown":
        mosaic_lower = mosaic.lower()
        if any(kw in mosaic_lower for kw in ("有码", "马赛克", "モザイク", "mosaic")):
            mosaic = "有码"
        elif any(kw in mosaic_lower for kw in ("无码", "無码", "無修正", "无修正", " uncensored", "破解")):
            mosaic = "无码"

    # 8. 查看/回复
    view, reply = 0, 0
    for line in html.splitlines():
        if "查看:" in line:
            ret = re.findall(r">[0-9]+<", line)
            if len(ret) >= 2:
                view = int(ret[0][1:-1])
                reply = int(ret[1][1:-1])

    # 9. 影片名称
    film_name = extract_field(html, "影片名称", "unknown")

    app._log("[离线+入库][{}] post={} | 番号={} | 类型={} | 演员={} | 热度={}".format(
        thread_id, post_id, fanhao, cn_type, performer[:30], hot_num))

    # 10. 写磁力文件
    try:
        day_name = time.strftime("%Y-%m-%d")
        os.makedirs("./output/magnet", exist_ok=True)
        with open("./output/magnet/{}-magnet.txt".format(day_name), "a", encoding="utf-8") as f:
            if "-UC" not in fanhao:
                if not judge_performer(performer):
                    f.write(mag[0] + "\n")
    except Exception:
        pass

    # 11. 跳过欧美片
    if is_western_designation(designation):
        return

    # 12. 查重
    existing = judge_current_film_is_exist(designation)
    if existing:
        existing_key, existing_magnet, existing_extra = existing
        if mag[0] != existing_magnet:
            extra_entry = "[{}] {}|||{}".format(mosaic, fanhao, mag[0])
            new_extra = (existing_extra + "\n" + extra_entry) if existing_extra else extra_entry
            link_db_cmd("UPDATE av SET magnet_extra = ? WHERE numbers_name = ?", (new_extra, existing_key))
            app._log("[离线+入库][{}] post={} 合并磁力 | 番号={}".format(thread_id, post_id, designation))
        app.crawl_stats.setdefault("exist", 0)
        app.crawl_stats["exist"] += 1
        return

    # 13. 入库
    try:
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")
        db_params = [fanhao, title, mag[0], hot_num, performer, size, mosaic, view, reply, designation, film_name, now_str, now_str]
        link_db_cmd(
            "INSERT INTO av (numbers_name, name, magnet, hot_num, performer, size, mosaic, view, reply, designation, film_name, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            db_params,
        )
        app._log("[离线+入库][{}] post={} 入库成功 | 番号={}".format(thread_id, post_id, fanhao))
        app.crawl_stats.setdefault("new", 0)
        app.crawl_stats["new"] += 1
    except sqlite3.IntegrityError:
        existing = judge_current_film_is_exist(designation)
        if existing:
            existing_key, existing_magnet, existing_extra = existing
            if mag[0] != existing_magnet:
                extra_entry = "[{}] {}|||{}".format(mosaic, fanhao, mag[0])
                new_extra = (existing_extra + "\n" + extra_entry) if existing_extra else extra_entry
                link_db_cmd("UPDATE av SET magnet_extra = ? WHERE numbers_name = ?", (new_extra, existing_key))
        app.crawl_stats.setdefault("exist", 0)
        app.crawl_stats["exist"] += 1
    except Exception as e:
        app._log("[离线+入库][{}] post={} 入库失败: {}".format(thread_id, post_id, e))


def collect_offline_posts(app):
    """遍历离线网页目录，收集所有已保存帖子的信息"""
    posts = []  # [{section, date, name, path, post_id, title, view, reply, hot, tags}]
    if not os.path.exists(_OFFLINE_ROOT):
        return posts

    for section_name in os.listdir(_OFFLINE_ROOT):
        section_path = os.path.join(_OFFLINE_ROOT, section_name)
        if not os.path.isdir(section_path) or section_name.startswith("_"):
            continue

        for date_name in os.listdir(section_path):
            date_path = os.path.join(section_path, date_name)
            if not os.path.isdir(date_path):
                continue

            for page_name in os.listdir(date_path):
                page_path = os.path.join(date_path, page_name)
                if not os.path.isdir(page_path):
                    continue

                index_html = os.path.join(page_path, "index.html")
                if not os.path.exists(index_html):
                    continue

                # 从 page_name 提取 post_id
                post_id = 0
                m = re.match(r'post_(\d+)_', page_name)
                if m:
                    post_id = int(m.group(1))

                meta = extract_post_meta(index_html)
                posts.append({
                    "section": section_name,
                    "date": date_name,
                    "name": page_name,
                    "path": page_path,
                    "post_id": post_id,
                    "title": meta["title"],
                    "view": meta["view"],
                    "reply": meta["reply"],
                    "hot": meta["hot"],
                    "tags": meta["tags"],
                })

    return posts
