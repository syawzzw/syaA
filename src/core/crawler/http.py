# -*- coding: utf-8 -*-
"""HTTP 层：模块级 Session、Cookie 解析、SSL 错误恢复、反爬重定向检测。

不依赖 Tk。被论坛爬取与小说爬取共用。
"""
import time

import requests
import requests.adapters as adapters


def txt_to_table(inp_path):
    """从 tab 分隔的 txt 读取 cookie（旧格式）"""
    cookie = {}
    with open(inp_path, "r", encoding="utf-8") as f:
        for line in f.read().splitlines():
            pos1 = line.find("\t")
            if pos1 == -1:
                continue
            key = line[:pos1]
            rest = line[pos1 + 1:]
            pos2 = rest.find("\t")
            value = rest[:pos2] if pos2 != -1 else rest
            cookie[key] = value
    return cookie


def parse_cookie_file(inp_path):
    """
    自动识别并解析 Cookie 文件，支持两种格式：
    1. Netscape HTTP Cookie 格式（浏览器导出）：
       域名 \t 子域 \t 路径 \t 安全 \t 过期 \t key \t value
    2. 旧版 tab 分隔格式：key \t value \t ...
    """
    cookie = {}
    with open(inp_path, "r", encoding="utf-8") as f:
        lines = f.read().splitlines()

    # 判断是否为 Netscape 格式：第一行是否以 # 开头或含有多 tab 且第一列是域名
    is_netscape = False
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split("\t")
        # Netscape 格式至少7列，且第6列是 cookie name，第7列是 value
        if len(parts) >= 7:
            is_netscape = True
            break
        # 旧格式只有2-3列
        if len(parts) >= 2:
            break

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split("\t")
        if is_netscape and len(parts) >= 7:
            # Netscape: 域名 / 子域 / 路径 / 安全 / 过期 / key / value
            key = parts[5].strip()
            value = parts[6].strip()
            if key:
                cookie[key] = value
        elif len(parts) >= 2:
            # 旧格式: key / value [/ ...]
            key = parts[0].strip()
            value = parts[1].strip()
            if key:
                cookie[key] = value

    return cookie


HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36"
}

# ============================================================
#  网络层：独立 Session + 连接池管理 + SSL 错误恢复
# ============================================================

# 模块级 Session（替代 requests.get() 全局连接池）
# 好处：
#   1. 可在 SSL 错误时主动清理连接池，避免复用陈旧连接
#   2. 可统一配置 pool_connections / pool_maxsize / retries
#   3. 连接状态可观测、可控
_http_session = requests.Session()
# 连接池：同一主机最多保持2个连接，总池大小10（单线程够用）
_http_session.mount('https://', adapters.HTTPAdapter(
    pool_connections=10, pool_maxsize=10, max_retries=0))
_http_session.mount('http://', adapters.HTTPAdapter(
    pool_connections=10, pool_maxsize=10, max_retries=0))

# SSL 错误风暴计数器（跨请求共享）
_ssl_error_streak = 0       # 连续 SSL 错误次数
_last_ssl_error_time = 0    # 上次 SSL 错误时间戳


def _classify_error(e):
    """对异常进行分类，返回 (分类名称, 是否为SSL/连接级错误) 元组。
    
    用于日志输出和自动恢复决策：
    - SSL/连接级错误 → 需要清理连接池 + 可能冷却
    - 超时 → 重试即可
    - HTTP 错误 → 服务端问题
    """
    e_str = str(e)
    err_type = type(e).__name__

    # SSL / 连接池陈旧
    if 'SSLError' in err_type or 'SSLEOFError' in err_type:
        return 'SSL连接错误', True
    if 'IncompleteRead' in err_type:
        return 'IncompleteRead(连接中断)', True
    if 'Connection broken' in e_str:
        return '连接断开(Connection broken)', True
    if 'NewConnectionError' in err_type or 'ConnectionRefused' in e_str:
        return '连接被拒绝', True
    # 反爬重定向
    if 'AntiCaptchaRedirect' in err_type:
        return '反爬重定向(验证码/Google)', True
    if 'ConnectTimeoutError' in err_type or 'timeout' in err_type.lower():
        return '连接超时', False
    if 'ReadTimeout' in err_type or 'read timed out' in e_str:
        return '读取超时', False
    # HTTP 状态码类
    if hasattr(e, 'response') and e.response is not None:
        return 'HTTP {}'.format(e.response.status_code), False
    return '{}'.format(err_type), False


def _cleanup_stale_connections():
    """关闭 Session 连接池中所有陈旧连接。
    
    在检测到 SSL/连接断开后调用，强制下次请求建立全新连接。
    """
    try:
        _http_session.close()
    except Exception:
        pass


def _get_cooldown_seconds():
    """根据连续 SSL 错误情况计算冷却秒数。
    
    策略：
      - 前2次：正常重试间隔（由调用方控制）
      - 第3次起：每次额外加 3s（3s → 6s → 9s ... 上限15s）
      - 距离上次 SSL 错误超过 60s 则重置计数器
    """
    global _ssl_error_streak, _last_ssl_error_time
    now = time.time()

    # 超过60s没有SSL错误，重置计数
    if now - _last_ssl_error_time > 60:
        _ssl_error_streak = 0

    _ssl_error_streak += 1
    _last_ssl_error_time = now

    if _ssl_error_streak <= 2:
        return 0  # 前两次不额外冷却
    extra = min((_ssl_error_streak - 2) * 3, 15)
    return extra


def _is_safe_page_html(html):
    """检测HTML是否为论坛反爬safe验证页（模块级工具函数）"""
    if not html:
        return False
    if "static/safe/js/" in html and "safeid" in html:
        return True
    if "mainv2.js" in html and len(html) < 2000:
        return True
    return False


def get_url_txt(url_inp, cookie):
    """请求页面并返回HTML文本。
    
    内置safe页自动重试：如果第一次拿到safe验证页，等待1秒后重试，
    最多重试2次。safe页是论坛JS反爬机制，有时重试就能拿到正常页面。
    """
    for attempt in range(3):
        html = _http_session.get(url_inp, allow_redirects=True,
                                  headers=HEADERS, cookies=cookie).text
        if not _is_safe_page_html(html):
            return html
        # 拿到safe页，等待后重试
        if attempt < 2:
            time.sleep(1 + attempt)  # 1秒、2秒
    return html  # 3次都是safe页，返回safe页让调用方处理


def get_url_txt_without_cookie(url_inp):
    """普通页面请求（非流式）。

    内部自动处理 SSL 错误恢复：连续 SSL 失败时会清理连接池并适当冷却。
    新增反爬检测：检测到可疑重定向（google.com/验证码/cf挑战）时抛出 AntiCaptchaRedirect 异常。
    """
    global _ssl_error_streak
    for attempt in range(3):
        try:
            resp = _http_session.get(
                url_inp, allow_redirects=True, headers=HEADERS, timeout=30)
            resp.raise_for_status()

            # === 反爬重定向检测 ===
            # 检查重定向链：如果最终URL不是目标域名，可能是被反爬重定向了
            final_url = resp.url.lower()
            suspicious_hosts = ['google.com', 'google', 'challenges.cloudflare.com']
            for host in suspicious_hosts:
                if host in final_url:
                    redirect_chain = [r.url for r in resp.history] + [resp.url]
                    raise AntiCaptchaRedirect(
                        "检测到反爬重定向: {} → 最终: {}".format(
                            url_inp, resp.url))

            # 成功则重置计数
            _ssl_error_streak = 0
            return resp.text
        except AntiCaptchaRedirect:
            raise  # 直接抛出，不重试（反爬重试也没用）
        except Exception as e:
            cat, is_conn = _classify_error(e)
            if is_conn:
                _cleanup_stale_connections()
            cooldown = _get_cooldown_seconds() if is_conn else 0
            wait = max(2, cooldown)

            if attempt < 2:
                tag = "[SSL风暴+{}s冷却]".format(cooldown) if cooldown > 0 else ""
                print("[网络] get_url 请求失败(第{}/3次) | {} | {} | {}s后重试...".format(
                    attempt + 1, cat, e, wait))
                time.sleep(wait)
            else:
                print("[网络] get_url 彻底失败(3次) | {} | URL: {} | {}".format(
                    cat, url_inp, e))
                raise
    return ""  # 不应到达


class AntiCaptchaRedirect(Exception):
    """反爬重定向异常：被网站防护系统重定向到验证码/google等页面"""
    pass


def get_url_txt_streaming(url_inp, timeout=120, progress_callback=None):
    """流式下载大文件TXT，分块读取避免连接中断导致IncompleteRead。

    适用于 sudugu.org 等 TXT 直链下载场景（单文件可达数MB）。
    参数:
        url_inp: 下载地址
        timeout: 读超时(秒)，两次数据包间的最大等待时间。默认120秒。
                实测该站 ~12KB/s，8KB块约0.7s/块，120s足够容忍短暂卡顿。
        progress_callback: 可选回调函数 fn(downloaded_bytes, elapsed_sec)，
                          每读取一个chunk后调用。用于实时汇报下载进度。
    返回:
        str: 文本内容
    抛出:
        requests.RequestException: 连接/读取失败
    """
    # connect_timeout=30s 给服务端足够响应时间（实测TTFB约2.7s）
    # read_timeout 控制在两次chunk之间，只要持续有数据就不会触发
    resp = _http_session.get(
        url_inp,
        allow_redirects=True,
        headers=HEADERS,
        timeout=(30, timeout),
        stream=True,
    )
    resp.raise_for_status()

    # === 反爬重定向检测（与 get_url_txt_without_cookie 一致）===
    final_url = resp.url.lower()
    for host in ['google.com', 'google', 'challenges.cloudflare.com']:
        if host in final_url:
            raise AntiCaptchaRedirect(
                "检测到反爬重定向(流式): {} → 最终: {}".format(
                    url_inp, resp.url))

    chunks = []
    total = 0
    t0 = time.time()
    for chunk in resp.iter_content(chunk_size=8192):
        if chunk:
            chunks.append(chunk)
            total += len(chunk)
            if progress_callback:
                progress_callback(total, time.time() - t0)
    raw = b''.join(chunks)
    return raw.decode('utf-8', errors='replace')
