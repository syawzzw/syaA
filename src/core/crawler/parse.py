# -*- coding: utf-8 -*-
"""论坛页面解析：纯函数，不依赖 Tk / 网络 / 数据库。

输入 HTML 字符串，输出页面类型、字段值、标题等结构化结果。
"""
import re

from ..textutil import clean_html_value

# 页面类型常量（classify_page_type 的返回值）
# 正常帖子页面：包含帖子内容区域（postlist、磁力链接等）
PAGE_NORMAL = "normal"
# 需要登录的帖子：权限不足，需要登录后才能访问（跳过，不计入Cookie失效）
PAGE_LOGIN_REQUIRED = "login_required"
# 帖子已删除/不存在/审核中（跳过，不计入Cookie失效）
PAGE_DELETED = "deleted"
# safe反爬验证页：这是真正的Cookie失效信号！（应停止爬取并提示更新Cookie）
PAGE_SAFE_BLOCK = "safe_block"
# 页面过短且无法判断类型（跳过，不计入Cookie失效）
PAGE_UNKNOWN_SHORT = "unknown_short"

# 已知的字段名列表（用于判断值的终止位置）
KNOWN_FIELDS = ["影片名称", "出演女优", "影片容量", "是否有码", "种子期限", "下载工具"]


def clean_performer_overflow(performer: str) -> str:
    """清洗 performer 字段的 HTML 溢出污染。

    防御措施：
    1. 长度截断: performer 合理上限约 30 字符（日本演员名 2-6 字符，
       多演员空格分隔一般不超过 30），超过时截断到第一个异常边界。
    2. HTML 属性残留检测: 以 " /> 、"/>、/> 等结尾说明有 HTML 溢出，回溯截断。
    3. 字段溢出检测: 包含其他已知字段标记（【影片容、【是否有码、
       【种子期限 等）或 [无码破解] 等标签，说明跨字段吞噬，只保留首段有效片段。
    4. 方括号溢出处理: 【后面跟的不是合法艺名格式（不以 】包裹的完整标签），
       而是其他字段内容时截断。

    Args:
        performer: 原始 performer 字符串（可能已被基础清洗过）

    Returns:
        清洗后的 performer 字符串
    """
    if not performer:
        return performer

    original = performer

    # ── 1. 长度合理性检查与截断 ──
    MAX_REASONABLE_LEN = 30
    if len(performer) <= MAX_REASONABLE_LEN:
        # 短字符串直接返回，无需溢出清洗
        return performer

    # ── 2. HTML 属性残留检测与截断 ──
    # 匹配尾部 " />、' />、"/>、'/>、/>、> 等闭合标记
    html_tail_patterns = [
        r'\s*"\s*/>\s*$',   # " />
        r"'\s*/>\s*$",     # ' />
        r'"\s*/>\s*$',     # " />
        r'"/>\s*$',        # "/>
        r'/?>\s*$',        # > 或 />
    ]
    for pat in html_tail_patterns:
        m = re.search(pat, performer)
        if m:
            # 从残留位置往回找，截断到残留之前
            performer = performer[:m.start()].strip()
            break

    if len(performer) <= MAX_REASONABLE_LEN:
        return performer.strip()

    # ── 3. 字段溢出检测：识别已知后续字段标记并截断 ──
    # 这些标记表明 performer 吞噬了后续字段的文本内容
    overflow_markers = [
        r'【影片容',       # 【影片容量
        r'【是否有码',
        r'【种子期限',
        r'【热度',
        r'\[无码破解\]',   # [无码破解]
        r'\[有码破解\]',
        r'\[中文字幕\]',
        r'98堂',          # 站点名称常出现在 description 溢出中
        r'堂\[原色',      # 如 98堂[原色花堂]
        r'人生勝ち組',     # SNOS-227 样例中的溢出文本特征
    ]

    for marker in overflow_markers:
        m = re.search(marker, performer)
        if m:
            # 截断到标记出现的位置
            performer = performer[:m.start()].strip()
            break

    if len(performer) <= MAX_REASONABLE_LEN:
        return performer.strip()

    # ── 4. 方括号/全角括号溢出处理 ──
    # 如果遇到 【 且后面没有对应的 】形成合法艺名格式，则在此截断
    # 合法艺名格式示例：【藤村兰&ネオペイ】（以】闭合）
    bracket_pos = performer.find('【')
    if bracket_pos > 0:
        # 检查 【之后是否有配对的 】
        after_bracket = performer[bracket_pos + 1:]
        if '】' not in after_bracket or after_bracket.index('】') > 20:
            # 没有 】 或 】距离太远，不是合法艺名，截断
            performer = performer[:bracket_pos].strip()

    if len(performer) <= MAX_REASONABLE_LEN:
        return performer.strip()

    # ── 5. 最终兜底：超过长度限制 ──
    # 优先尝试在词边界（空格）处截断，保留尽可能多的完整演员名；
    # 如果无法在空格处截断（纯超长无空格），则硬截断到合理长度。
    if len(performer) > MAX_REASONABLE_LEN:
        # 查找 MAX_REASONABLE_LEN 之前的最后一个空格，在此处截断
        truncate_at = performer.rfind(" ", 0, MAX_REASONABLE_LEN + 1)
        if truncate_at > 0:
            # 在空格处截断，保留完整的演员名片段
            performer = performer[:truncate_at].strip()
        else:
            # 无空格可利用，硬截断
            performer = performer[:MAX_REASONABLE_LEN].strip()

    return performer


def extract_field(html, field_name, default='unknown'):
    """从HTML中提取【字段名】：值，四策略逐级降级。"""
    candidates = []

    # 策略1: <font> 标签区域
    pat_font = r"<font[^>]*>\s*【{}】[：:]\s*(.*?)\s*</font>".format(field_name)
    for m in re.findall(pat_font, html, re.DOTALL):
        val = clean_html_value(m)
        if val:
            candidates.append(val)

    # 策略2: 正文纯文本
    pat_body = r"【{}】[：:]\s*(.*?)(?:<br|<BR|\n|【)".format(field_name)
    for m in re.findall(pat_body, html):
        val = clean_html_value(m)
        if val:
            candidates.append(val)

    # 策略3: meta description
    other_fields = [f for f in KNOWN_FIELDS if f != field_name]
    stop_pattern = "|".join(re.escape("【" + f + "】") for f in other_fields)
    if stop_pattern:
        pat_meta = r"【{}】[：:]\s*((?:(?!{}).)*)".format(field_name, stop_pattern)
        for m in re.findall(pat_meta, html):
            val = clean_html_value(m)
            if val:
                candidates.append(val)

    # 策略4: 简单兜底
    pat_simple = r"【{}】[：:]\s*([^<\"【]+)".format(field_name)
    for m in re.findall(pat_simple, html):
        val = clean_html_value(m)
        if val:
            candidates.append(val)

    # 选最佳值
    for val in candidates:
        if "【" not in val and len(val) <= 80 and "<" not in val:
            return val
    for val in candidates:
        if "【" not in val and len(val) <= 100:
            return val
    for val in candidates:
        if len(val) <= 100:
            return val
    # 所有候选都含【或超长，说明提取有问题，返回默认值
    return default


def classify_page_type(html):
    """精确分类页面类型，返回 PAGE_xxx 常量

    核心原则：只有 safe 反爬验证页才算真正的 Cookie 失效需要停止！
    其他异常页面（登录页、删帖、短页面）全部跳过即可。

    返回值:
        PAGE_NORMAL          - 正常帖子页面
        PAGE_LOGIN_REQUIRED  - 需要登录的帖子（权限不足）
        PAGE_DELETED        - 删帖/不存在/审核中
        PAGE_SAFE_BLOCK     - safe反爬验证 = 真正的Cookie失效（🛑停止爬取）
        PAGE_UNKNOWN_SHORT   - 过短无法判断
    """
    if not html:
        return PAGE_UNKNOWN_SHORT

    # ✅ 正常帖子特征 → 直接返回正常
    # 包含 Discuz 帖子列表区域或帖子内容区域
    if "postlist" in html or 'id="post_' in html or "ajaxdialog" in html:
        return PAGE_NORMAL
    # 包含磁力链接格式 → 正常帖子内容
    if "magnet:?xt=urn:btih:" in html:
        return PAGE_NORMAL

    # 🛑 safe验证页 → 这是真正的Cookie失效！（~861字节，随机人名title，含 safeid + mainv2.js）
    if is_safe_page(html):
        return PAGE_SAFE_BLOCK

    # ⚠️ 删帖/不存在提示 → 跳过即可（必须在 id="ct" 检查之前！
    #   因为 Discuz 的删帖/权限提示页也包含 id="ct" 和 viewthread）
    delete_signs = [
        "指定的主题不存在",
        "已被删除",
        "正在被审核",
        "不存在或已被删除",
    ]
    for sign in delete_signs:
        if sign in html:
            return PAGE_DELETED

    # 包含 Discuz 典型帖子 DOM 结构（此时已排除删帖页，可安全判定为正常）
    if 'id="ct"' in html and ("viewthread" in html or "mod=viewthread" in html):
        return PAGE_NORMAL

    # ⚠️ 需要登录的帖子 / 权限不足页面 → 跳过即可
    title = extract_title(html)
    login_signs = ["member.php?mod=logging", "请先登录", "您需要登录", "loginform"]
    has_login_signs = any(s in html for s in login_signs)

    if has_login_signs and (title == "提示信息" or title.startswith("提示信息")):
        # 进一步区分是"删帖提示"还是"需要登录"
        if any(s in html for s in delete_signs):
            return PAGE_DELETED
        return PAGE_LOGIN_REQUIRED

    # 其他情况根据 title 判断
    if title == "提示信息" or title.startswith("提示信息"):
        # 没有明确的删帖文字，但有登录特征 → 归类为需登录
        if has_login_signs:
            return PAGE_LOGIN_REQUIRED
        return PAGE_DELETED  # 默认归为删帖

    # 服务器错误
    if "502 Bad Gateway" in title or "503 Service" in title:
        return PAGE_DELETED

    # 页面过短但没匹配到任何特征
    if len(html) < 500:
        return PAGE_UNKNOWN_SHORT

    return PAGE_NORMAL  # 兜底：默认当正常处理


def extract_title(html):
    """从 HTML 中提取 <title> 标签内容"""
    pos1 = html.find("<title>")
    pos2 = html.find("</title>")
    if pos1 != -1 and pos2 != -1:
        return html[pos1 + 7:pos2].strip()
    return ""


def is_login_page(html):
    """兼容接口：保持向后兼容

    内部调用 _classify_page_type()，将非正常页面统一视为"登录页"。
    新代码应优先使用 _classify_page_type() 获取更精确的分类结果。

    注意：PAGE_DELETED 和 PAGE_LOGIN_REQUIRED 在此接口中返回 True，
          但调用处应使用 _classify_page_type() 来区分这两种情况，
          避免将删帖/权限不足误判为 Cookie 失效。
    """
    page_type = classify_page_type(html)
    # safe_block、deleted、login_required、unknown_short 都算"非正常"
    return page_type != PAGE_NORMAL


def is_safe_page(html):
    """检测是否为论坛反爬 safe 验证页（JS验证页）。
    特征：页面短小，含 static/safe/js/ 和 safeid 变量，title为随机人名。
    这种页面不是登录页也不是正常帖子，是反爬拦截。"""
    if not html:
        return False
    # 核心特征：safe JS 验证脚本
    if "static/safe/js/" in html and "safeid" in html:
        return True
    # 辅助特征：页面很短 + mainv2.js
    if "mainv2.js" in html and len(html) < 2000:
        return True
    return False


def sanitize_dirname(name):
    """清理目录名中的非法字符（Windows + Unicode 特殊字符），并截断到合理长度"""
    # Windows 非法字符: \ / : * ? " < > |
    # Unicode 特殊字符: ❤️ ￥ ~ 等表情符号和符号（保留中文、英文、数字、常用标点）
    cleaned = re.sub(r'[\\/:*?"<>|]', '', name)
    # 去掉 emoji 和特殊 Unicode 符号（保留 CJK、ASCII 可打印字符、常用标点、空格）
    # 注意: []内需要用\\s，因为raw string中\s不会被解释为转义
    cleaned = re.sub(r'[^\w\u4e00-\u9fff\-_.()\[\]{}，。！？、；：""''《》【】\\s]', '', cleaned)
    # 清理多余空白
    cleaned = re.sub(r'\s+', ' ', cleaned).strip().strip('.')
    return cleaned[:80] if len(cleaned) > 80 else cleaned


def extract_title_summary(title, max_len=30):
    """从标题中提取摘要用于目录名，截断到 max_len 字符"""
    # 去除 HTML 实体和多余空白
    summary = title.replace("&nbsp;", " ").strip()
    summary = re.sub(r'\s+', ' ', summary)
    if len(summary) > max_len:
        summary = summary[:max_len]
    return summary


def extract_post_meta(index_html_path):
    """从帖子的 index.html 提取元数据（标题、浏览、回复、热度、标签）"""
    meta = {
        "title": "",
        "view": 0,
        "reply": 0,
        "hot": 0,
        "tags": [],
    }
    try:
        with open(index_html_path, "r", encoding="utf-8") as f:
            html = f.read()

        # 标题
        pos1 = html.find("<title>")
        pos2 = html.find("</title>")
        if pos1 != -1 and pos2 != -1:
            meta["title"] = html[pos1 + 7:pos2].strip()

        # 浏览/回复
        for line in html.splitlines():
            if "查看:" in line:
                ret = re.findall(r">[0-9]+<", line)
                if len(ret) >= 2:
                    meta["view"] = int(ret[0][1:-1])
                    meta["reply"] = int(ret[1][1:-1])
                break

        # 热度
        try:
            hot_match = re.findall(r"热度: [0-9]+", html)
            if hot_match:
                meta["hot"] = int(hot_match[0][4:])
        except (IndexError, ValueError):
            pass

        # 标签（提取 [中文字幕] [无码] 等前缀标签）
        tag_matches = re.findall(r'\[(中文字幕|无码|高清|原档|破解|字幕|无码破解|FC2)\]', html[:500])
        meta["tags"] = list(set(tag_matches))

    except Exception:
        pass
    return meta
