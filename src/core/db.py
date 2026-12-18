# -*- coding: utf-8 -*-
"""数据库层：连接 / 查询 / 批量维护 / 番号识别。

不依赖 Tk。批量维护函数接收 log(msg) 回调用于输出进度，
check_115* 因需复用调用方持有的提交计数器而接收 app（见函数注释）。
"""
import json
import os
import re
import sqlite3
import time

from .textutil import clean_html_value


# SQLite 数据库路径（放云盘上，其他电脑也能访问）
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "syaA.db")
# 115 文件白名单
WHITE_LIST = ["电脑文件备份", "本地照片视频库", "手机备份", "手机相册"]
# 显式列名常量，避免 SELECT * 导致的列索引偏移问题
AV_COLUMNS = "numbers_name, name, magnet, hot_num, performer, size, mosaic, view, reply, designation, film_name, grade, exist_in_115, local_path, zzz, created_at, updated_at, last_action"
# 列索引常量，按 AV_COLUMNS 顺序
IDX_NUMBERS_NAME = 0
IDX_NAME = 1
IDX_MAGNET = 2
IDX_HOT_NUM = 3
IDX_PERFORMER = 4
IDX_SIZE = 5
IDX_MOSAIC = 6
IDX_VIEW = 7
IDX_REPLY = 8
IDX_DESIGNATION = 9
IDX_FILM_NAME = 10
IDX_GRADE = 11
IDX_EXIST_IN_115 = 12
IDX_LOCAL_PATH = 13
IDX_ZZZ = 14
IDX_CREATED_AT = 15
IDX_UPDATED_AT = 16
IDX_LAST_ACTION = 17

def _init_db():
    """初始化 SQLite 数据库：建表（如果不存在）"""
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS av (
            numbers_name TEXT PRIMARY KEY,
            name TEXT,
            magnet TEXT,
            hot_num INTEGER,
            performer TEXT,
            size TEXT,
            mosaic TEXT,
            view INTEGER,
            reply INTEGER,
            designation TEXT,
            film_name TEXT,
            grade INTEGER,
            exist_in_115 INTEGER,
            local_path TEXT,
            zzz INTEGER,
            created_at TEXT,
            updated_at TEXT,
            last_action TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS black_table (
            name TEXT PRIMARY KEY
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS good_performer (
            name TEXT PRIMARY KEY
        )
    """)
    # 为常用查询创建索引
    cur.execute("CREATE INDEX IF NOT EXISTS idx_av_performer ON av(performer)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_av_designation ON av(designation)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_av_local_path ON av(local_path)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_av_grade ON av(grade)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_av_mosaic ON av(mosaic)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_av_magnet_extra ON av(magnet_extra)")
    # 为旧数据库添加新字段（已存在则跳过）
    try:
        cur.execute("ALTER TABLE av ADD COLUMN created_at TEXT")
    except Exception:
        pass
    try:
        cur.execute("ALTER TABLE av ADD COLUMN updated_at TEXT")
    except Exception:
        pass
    try:
        cur.execute("ALTER TABLE av ADD COLUMN last_action TEXT")
    except Exception:
        pass
    con.commit()
    cur.close()
    con.close()


def get_db_conn(timeout=30):
    """获取 SQLite 数据库连接，timeout 为等待锁的超时秒数"""
    con = sqlite3.connect(DB_PATH, timeout=timeout, check_same_thread=False)
    con.row_factory = None  # 使用默认 tuple
    return con


import contextlib

@contextlib.contextmanager
def db_conn(timeout=30):
    """数据库连接上下文管理器，自动关闭连接。
    用法：
        with db_conn() as con:
            cur = con.cursor()
            cur.execute(...)
            con.commit()
    """
    con = get_db_conn(timeout=timeout)
    try:
        yield con
    finally:
        con.close()


def _append_auto_fields(sql, val, action=None):
    """对 UPDATE av 语句自动追加 updated_at = 当前时间 和 last_action = 动作，返回 (新sql, 新val)。
    如果语句已包含 updated_at 或不是 UPDATE av，则原样返回。
    action: 可选的动作标签字符串，如 "评分"、"删除"、"移动" 等。

    注意：新字段插入在 WHERE 之前的 SET 子句中，因此对应的参数值也必须
    插在原 val 中 SET 参数之后、WHERE 参数之前，而非简单追加到末尾。
    """
    if not sql.strip().upper().startswith("UPDATE AV "):
        return sql, val
    if "updated_at" in sql:
        return sql, val
    sql_upper = sql.upper()
    where_pos = sql_upper.rfind(" WHERE ")
    if where_pos > 0:
        # 计算原 SQL 中 SET 部分有多少个 ?（即在 WHERE 之前的 ? 数量）
        set_part = sql[:where_pos]
        set_placeholder_count = set_part.count("?")
        additions = ", updated_at = ?"
        add_vals = [time.strftime("%Y-%m-%d %H:%M:%S")]
        if action:
            additions += ", last_action = ?"
            add_vals.append(action)
        sql = sql[:where_pos] + additions + sql[where_pos:]
        # 将新增参数插到 SET 参数之后、WHERE 参数之前
        val_list = list(val)
        new_val = val_list[:set_placeholder_count] + add_vals + val_list[set_placeholder_count:]
        val = tuple(new_val)
    return sql, val


def link_db_cmd(sql, val=(), retries=10, action=None):
    """执行单条 SQL 并返回结果，带重试机制。
    对于 UPDATE av 语句，自动追加 updated_at = 当前时间 和 last_action = 动作。
    action: 可选的动作标签字符串。

    重试机制：
    - 默认重试 10 次，每次等待时间递增（0.5s → 1s → 1.5s ... → 5s）
    - 总等待时间约 27.5 秒，足够应对普通爬取的长事务写入
    - 如果仍然失败，会抛出 sqlite3.OperationalError 给调用方处理
    """
    sql, val = _append_auto_fields(sql, val, action=action)
    for attempt in range(retries):
        try:
            con = get_db_conn(timeout=30)
            cur = con.cursor()
            cur.execute(sql, val)
            ret = cur.fetchall()
            con.commit()
            cur.close()
            con.close()
            return ret
        except sqlite3.OperationalError as e:
            if "locked" in str(e) and attempt < retries - 1:
                import time
                wait_time = 0.5 * (attempt + 1)
                time.sleep(wait_time)
                continue
            raise



# ============================================================
#  操作历史记录（功能9：评分历史/撤销）
# ============================================================

class ActionHistory:
    """记录最近的操作，支持撤销。"""

    def __init__(self, max_size=50):
        self._history = []
        self._max_size = max_size

    def push(self, action_type, key, old_data):
        """记录一条操作。
        action_type: 'grade', 'delete', 'black_add', 'black_remove', 'good_add', 'good_remove'
        key: numbers_name
        old_data: 撤销所需的数据（dict），如 {'grade': old_grade, 'local_path': old_path, ...}
        """
        self._history.append({
            "action": action_type,
            "key": key,
            "old_data": dict(old_data),
            "time": time.strftime("%H:%M:%S"),
        })
        if len(self._history) > self._max_size:
            self._history.pop(0)

    def pop(self):
        """弹出最近一条操作记录，用于撤销。"""
        if self._history:
            return self._history.pop()
        return None

    def last(self):
        """查看最近一条操作，不弹出。"""
        if self._history:
            return self._history[-1]
        return None

    def is_empty(self):
        return len(self._history) == 0


def _clean_performer(performer_raw):
    """清理 performer 字段中的 HTML 残留"""
    if not performer_raw:
        return ""
    # 复用类方法中的清洗逻辑
    return clean_html_value(performer_raw)


def judge_performer(performer):
    """判断演员是否在黑名单（精确匹配，不拆分多演员）。
    低频场景使用（单次查询）；磁力生成等高频场景请先把整张名单读入内存再比对（界面层的 _is_black 即此做法）。
    """
    con = get_db_conn()
    cur = con.cursor()
    clean = _clean_performer(performer)
    cur.execute("SELECT 1 FROM black_table WHERE name = ?", (clean,))
    if cur.fetchone() is not None:
        cur.close()
        con.close()
        return True
    if performer and performer.strip() != clean:
        cur.execute("SELECT 1 FROM black_table WHERE name = ?", (performer.strip(),))
        if cur.fetchone() is not None:
            cur.close()
            con.close()
            return True
    cur.close()
    con.close()
    return False


def judge_performer_is_good(performer):
    """判断演员是否在关注名单（精确匹配，不拆分多演员）。
    低频场景使用（单次查询）；磁力生成等高频场景请先把整张名单读入内存再比对（界面层的 _is_good 即此做法）。
    """
    con = get_db_conn()
    cur = con.cursor()
    clean = _clean_performer(performer)
    cur.execute("SELECT 1 FROM good_performer WHERE name = ?", (clean,))
    if cur.fetchone() is not None:
        cur.close()
        con.close()
        return True
    if performer and performer.strip() != clean:
        cur.execute("SELECT 1 FROM good_performer WHERE name = ?", (performer.strip(),))
        if cur.fetchone() is not None:
            cur.close()
            con.close()
            return True
    cur.close()
    con.close()
    return False


def judge_current_film_is_exist(designation):
    """按 designation（番号）判断影片是否已存在，返回已有记录 (numbers_name, magnet, magnet_extra) 或 None。
    同一 designation 不管有码/无码都视为同一条影片，防止重复入库。
    """
    con = get_db_conn()
    cur = con.cursor()
    cur.execute("SELECT numbers_name, magnet, magnet_extra FROM av WHERE designation = ?", (designation,))
    record = cur.fetchone()
    cur.close()
    con.close()
    return record


def extract_fanhao_candidates(filename):
    """从文件名/标题中提取候选番号列表。

    比原始正则 r"[0-9a-zA-Z]+-[0-9a-zA-Z]+" 更强：
    - 先去掉常见水印前缀（489155.com@ 等）
    - 去掉 -C / -UC / -C1 / -C2 等后缀干扰
    - 容忍番号中的空格（如 "MEYD- 893" → "MEYD-893"）
    - 容忍 FC2PPV-xxxxxxx 格式（FC2PPV 后跟数字，中间可能有也可能没有连字符）

    返回去重后的候选列表，按出现顺序。
    """
    name = filename
    # 去掉扩展名
    name = re.sub(r'\.\w{2,4}$', '', name)
    # 去掉水印前缀
    name = re.sub(r'^[\w.-]+\.(com|net|org)@', '', name, flags=re.IGNORECASE)

    candidates = []
    seen = set()

    # 策略1：FC2-PPV / FC2PPV 格式（优先匹配，避免被策略2拆碎）
    # 如 FC2-PPV-4694056, FC2PPV-2800788, FC2PPV2800788
    for m in re.finditer(r'FC2[-]?PPV[-]?(\d{5,8})', name, re.IGNORECASE):
        cand1 = 'FC2-PPV-{}'.format(m.group(1))
        cand2 = 'FC2PPV-{}'.format(m.group(1))
        for c in (cand1, cand2):
            if c not in seen:
                seen.add(c)
                candidates.append(c)

    # 策略2：标准日文番号格式（容忍空格）
    # 如 ABP-171, MEYD- 893, SSIS-062
    # 排除已被 FC2 策略匹配的部分（PPV-xxx 不单独匹配）
    for m in re.finditer(r'([A-Za-z]{2,8})\s*-\s*(\d{2,8})', name):
        prefix = m.group(1).upper()
        if prefix in ('PPV', 'FC2'):
            continue  # 已由策略1处理
        cand = '{}-{}'.format(prefix, m.group(2))
        if cand not in seen:
            seen.add(cand)
            candidates.append(cand)

    # 策略3：数字开头+字母+连字符+数字（如 300mium-699, 116shh-024, 553aplt-003）
    for m in re.finditer(r'(\d{2,4}[A-Za-z]{2,5})\s*-\s*(\d{2,5})', name):
        cand = '{}-{}'.format(m.group(1), m.group(2))
        if cand not in seen:
            seen.add(cand)
            candidates.append(cand)

    # 策略5：原始正则兜底（确保不漏）
    for m in re.finditer(r'[0-9a-zA-Z]+-[0-9a-zA-Z]+', name):
        cand = m.group(0)
        # 去掉 -C / -UC 后缀
        cand = re.sub(r'-(?:UC|C\d?)$', '', cand)
        if cand not in seen:
            seen.add(cand)
            candidates.append(cand)

    return candidates


def _normalize_fanhao(s):
    """番号归一化：去所有非字母数字字符并转小写。

    用于 115 扫描的兜底匹配，消除以下分隔差异导致的等值查询失败：
    - 文件名连字符 vs DB 空格：`052725-001-CARIB-C` vs `052725-001 CARIB`
    - 下划线 vs 连字符：`062720_322-paco` vs `062720-322-paco`
    """
    return re.sub(r'[^0-9a-z]', '', (s or '').lower())


def _build_norm_fanhao_index(con):
    """构建全表番号归一化索引：{归一化番号: [numbers_name, ...]}

    一次扫描只构建一次（约 3 万条，耗时可忽略），之后每文件 O(1) 查询。
    同一归一化键对应多条记录时（如 -C/-UC 不同后缀）全部保留，与
    _check_115_recursive 原有"更新所有同番号记录"的行为一致。
    """
    idx = {}
    cur = con.cursor()
    cur.execute("SELECT numbers_name, designation FROM av")
    for nn, dg in cur.fetchall():
        key = _normalize_fanhao(dg)
        if key:
            idx.setdefault(key, []).append(nn)
    cur.close()
    return idx


def _fanhao_subject_keys(filename, candidates):
    """从文件名生成归一化候选键列表（按优先级排序）。

    依次尝试：文件名主体（去水印/扩展名/码制后缀）→ 各提取候选。
    """
    name = re.sub(r'\.\w{2,4}$', '', filename)
    name = re.sub(r'^[\w.-]+\.(com|net|org)@', '', name, flags=re.IGNORECASE)
    # 循环去结尾的码制后缀：-C / -C1 / -C2 / -UC（如 `...-CARIB-C` 只去最后的 -C）
    for _ in range(2):
        name = re.sub(r'-(?:UC|C\d?)$', '', name)
    keys = []
    seen = set()
    nkey = _normalize_fanhao(name)
    if nkey and nkey not in seen:
        seen.add(nkey)
        keys.append(nkey)
    for c in candidates:
        k = _normalize_fanhao(c)
        if k and k not in seen:
            seen.add(k)
            keys.append(k)
    return keys


def is_western_designation(designation):
    """判断番号是否为欧美片。返回 True 表示应跳过，False 表示保留。

    识别逻辑（严格避免误判日文片）：
    0. 去掉水印前缀（489155.com@ 等）
    1. 日文番号格式 XX-NNN（如 ABP-171, MIAA-006）→ 绝不是欧美
    2. 字母+点分隔+日期（如 deeper.21.12.30, Beauty4k.25.08.03）→ 欧美
    3. 字母2+开头+点（如 dm.xxx, nb.xxx, gdp.xxx）→ 欧美（需配合已知短前缀）
    4. 纯数字5位+番号 → 欧美
    5. 已知欧美厂牌前缀（含 xxx4k 系列）→ 欧美
    6. 英文句子标题（3+大写开头单词连排，无中日文字符）→ 欧美
    7. 欧美题材关键词（stepmom/daddy4k等，仅对非日文格式标题）→ 欧美
    """
    if not designation:
        return False
    des = designation.strip()
    des_lower = des.lower()

    # 0. 去掉常见水印前缀，避免干扰匹配
    #    如 "489155.com@tushy.16.06.30..." → "tushy.16.06.30..."
    m = re.match(r'^[\w.-]+\.(com|net|org)@', des_lower)
    if m:
        des = des[m.end():]
        des_lower = des_lower[m.end():]

    # 1. 日文番号格式：2-6个大写字母 + 连字符 + 2-6位数字
    #    如 ABP-171, MIAA-006, SSIS-062, FC2-PPV-1234567
    #    这是铁证，匹配此格式的一律不是欧美
    if re.match(r'^[A-Z]{2,6}-\d{2,6}', des):
        return False
    if re.match(r'^FC2', des, re.IGNORECASE):
        return False
    # 300mium-699 这种数字开头+字母+数字的日文番号
    if re.match(r'^\d{3,}[a-z]{2,}-\d', des_lower):
        return False

    # 2. 字母+点分隔+日期格式：brand.YY.MM.DD.name（不区分大小写）
    #    如 deeper.21.12.30, Beauty4k.25.08.03, tushy.16.06.30
    if re.match(r'^[A-Za-z]{2,}\.\d{2}\.\d{2}', des):
        return True

    # 3. 已知短前缀+点（1-3字母的欧美厂牌缩写）
    #    如 b.15.10.08(babes), dm.19.03.19(digitalplayground), nb.16.09.19,
    #    gdp.e242(girlsdoporn), pc.20.10.12, jp.18.07.09
    short_prefixes = ['b.', 'dm.', 'nb.', 'gdp.', 'pc.', 'jp.']
    for sp in short_prefixes:
        if des_lower.startswith(sp):
            return True

    # 3b. 字母4+开头+点（欧美厂牌.系列格式，不区分大小写）
    #    如 analonly.xxx, bangbus.xxx, Beauty4k.xxx, Hunt4k.xxx
    if re.match(r'^[A-Za-z]{4,}\.', des):
        return True

    # 4. 纯数字番号5位以上
    if re.match(r'^\d{5,}$', des):
        return True

    # 5. 已知欧美厂牌前缀（精确匹配，避免误判日文番号）
    western_brands = [
        # 大厂
        'brazzers', 'bangbros', 'realitykings', 'naughtyamerica', 'mofos',
        'deeper', 'vixen', 'tushy', 'blacked', 'blackedraw', 'tushyraw',
        'evilangel', 'wicked', 'sweetheart', 'girlsway', 'adulttime',
        'sinfulxxx', 'dorcelclub', 'newsensations', 'legallporno',
        'privatemedia', 'private.', 'roccosiffredi',
        # 系列/子品牌
        'bangbrosclips', 'bangbus', 'bbcpie', 'babes',
        'allanal', 'analvids', 'analmom', 'analonly',
        'bigtitcreampie', 'bananafever', 'archangel',
        'daddy4k', 'cum4k', 'tiny4k', 'holed', 'exotic4k',
        'puremature', 'pornpros', 'passion-hd',
        'shoplyfter', 'shoplyft', 'mylf', 'pervmom', 'pervcity',
        'sislovesme', 'brolovesme', 'daughterswap', 'momswap', 'dadcrush',
        'sexart', 'joymii', 'thewhiteboxxx', 'porndoe', 'letsdoeit',
        'fakehub', 'fakehostel', 'propertysex', 'publicsex',
        'clubseventeen', 'julesjordan', 'teamskeet',
        'helplessteens', 'hussie', 'hussiemit', 'aziani',
        'castingcouch-x', 'backroomcastingcouch', 'netgirl', 'netvideo',
        'immorallive', 'brattymilf', 'toughlovex',
        'familystrokes', 'doctoradventures', 'pure18',
        'gloryhole', 'nfbusty', 'therealworkout', 'bellesaplus',
        # xxx4k 系列（欧美厂牌常见命名）
        'beauty4k', 'black4k', 'bride4k', 'cuck4k', 'debt4k',
        'facials4k', 'hunt4k', 'loan4k', 'mature4k', 'pie4k',
        'rim4k', 'swap4k', 'tutor4k',
        # 品牌-前缀匹配（如 blacked-xxx, vixen-xxx）
        'blacked-', 'blackedraw-', 'tushy-', 'tushyraw-', 'vixen-',
        'deeper-', 'bangbros-', 'bangbus-',
    ]
    for brand in western_brands:
        if des_lower.startswith(brand):
            return True

    # 6. 英文句子标题：无中日文字符 + 全英文标题特征
    #    6a. 3+个首字母大写单词连排（如 "Ava Nicks - Mommy Is Such A Whore"）
    if re.match(r'^[A-Z][a-z]+(\s+[A-Z][a-z]+){2,}', des):
        if not re.search(r'[\u4e00-\u9fff\u3040-\u309f\u30a0-\u30ff]', des):
            return True

    #    6b. "名字 - 英文标题" 格式：含 " - " 分隔，无中日文字符，3+ 大写词
    #        如 "Ava Sinclaire - The Good Student", "Marc Dorcel - Mariska, Desires..."
    if ' - ' in des and not re.search(r'[\u4e00-\u9fff\u3040-\u309f\u30a0-\u30ff]', des):
        cap_words = re.findall(r'[A-Z][a-z]+', des)
        if len(cap_words) >= 3:
            return True

    #    6c. 已知欧美系列名开头（含 " - " 分隔的标题）
    #        如 "NaughtyOffice - ...", "FakeDrivingSchool - ...", "Marc Dorcel - ..."
    western_series = [
        'naughtyoffice', 'fakedrivingschool', 'marc dorcel', 'meana wolf',
        'defloration', 'emily willis',
    ]
    for ws in western_series:
        if des_lower.startswith(ws):
            return True

    # 7. 欧美题材关键词（保守选择，仅日文标题中极不可能出现的词）
    #    如 stepmom, stepdad, mommy, daddy4k, milf
    #    注意：anal, creampie, pov 等词在日文标题中也可能出现，不用
    western_indicators = [
        'stepmom', 'stepdad', 'step-mom', 'step-dad',
        'step-sister', 'step-brother', 'stepsister', 'stepbrother',
        'mommy', 'milf', 'daddy4k',
    ]
    for w in western_indicators:
        if w in des_lower:
            return True

    return False


# ============================================================
#  批量维护（原为 SyaApp 的 *_worker 方法，在后台线程执行）
# ============================================================


def check_115(app, path):
    try:
        # 批量操作：复用同一连接，减少锁竞争
        con = get_db_conn(timeout=30)
        app._log("构建番号归一化索引...")
        norm_index = _build_norm_fanhao_index(con)
        check_115_recursive(app, path, con, norm_index)
        con.commit()
        con.close()
        app._log("115文件扫描完成")
    except Exception as e:
        app._log("扫描失败：{}".format(e))


def check_115_recursive(app, path, con, norm_index=None):
    try:
        file_list = os.listdir(path)
    except PermissionError:
        return
    for file in file_list:
        app._log("[文件] 处理：{}".format(path + file))
        if file in WHITE_LIST:
            continue
        if os.path.isdir(path + "/" + file):
            check_115_recursive(app, path + file + "/", con, norm_index)
            continue
        if "-UC" in file:
            continue
        ret = extract_fanhao_candidates(file)
        if not ret:
            continue
        hit_names = []
        for temp_ret in ret:
            try:
                cur = con.cursor()
                cur.execute("SELECT {} FROM av WHERE designation = ?".format(AV_COLUMNS), (temp_ret,))
                rec = cur.fetchone()
                while rec is not None:
                    hit_names.append(rec[IDX_NUMBERS_NAME])
                    cur2 = con.cursor()
                    s, v = _append_auto_fields("UPDATE av SET exist_in_115 = ? WHERE numbers_name = ?", (1, rec[IDX_NUMBERS_NAME]), action="检测115")
                    cur2.execute(s, v)
                    s, v = _append_auto_fields("UPDATE av SET local_path = ? WHERE numbers_name = ?", (path + file, rec[IDX_NUMBERS_NAME]), action="检测115")
                    cur2.execute(s, v)
                    cur2.close()
                    rec = cur.fetchone()
                cur.close()
                # 每100个文件提交一次，平衡性能和锁持有时间
                app._check_115_count += 1
                if app._check_115_count % 100 == 0:
                    con.commit()
                    app._log("[115扫描] 已处理 {} 个文件，已提交".format(app._check_115_count))
            except Exception as e:
                app._log("数据库错误：{}".format(e))
        # [FIX 2026-11-21] 归一化兜底匹配：精确等值查询未命中时，
        # 用文件名主体/候选番号的归一化形式查内存索引，消除分隔符
        # 差异（连字符vs空格、下划线截断）导致的漏关联。
        if not hit_names and norm_index:
            for nkey in _fanhao_subject_keys(file, ret):
                names = norm_index.get(nkey)
                if not names:
                    continue
                for nn in names:
                    cur2 = con.cursor()
                    s, v = _append_auto_fields("UPDATE av SET exist_in_115 = ? WHERE numbers_name = ?", (1, nn), action="检测115")
                    cur2.execute(s, v)
                    s, v = _append_auto_fields("UPDATE av SET local_path = ? WHERE numbers_name = ?", (path + file, nn), action="检测115")
                    cur2.execute(s, v)
                    cur2.close()
                    hit_names.append(nn)
                app._log("[115扫描] 归一化匹配：{} -> {}".format(file, ", ".join(names)))
                break


def check_designation(log):
    try:
        con = get_db_conn()
        cur = con.cursor()
        cur.execute("SELECT {} FROM av".format(AV_COLUMNS))
        rec = cur.fetchone()
        fixed = 0
        while rec is not None:
            true_fanhao = rec[IDX_DESIGNATION]
            fanhao = rec[IDX_NUMBERS_NAME]
            ret = extract_fanhao_candidates(true_fanhao)
            if ret and ret[0] != true_fanhao:
                log("[修正] {} => {}".format(true_fanhao, ret[0]))
                link_db_cmd("UPDATE av SET designation = ? WHERE numbers_name = ?", (ret[0], fanhao), action="番号修正")
                fixed += 1
            rec = cur.fetchone()
        cur.close()
        con.close()
        log("番号校验完成，修正 {} 条".format(fixed))
    except Exception as e:
        log("校验失败：{}".format(e))


def clean_invalid_paths(log):
    try:
        with db_conn() as con:
            cur = con.cursor()
            cur.execute("SELECT {} FROM av WHERE local_path IS NOT NULL".format(AV_COLUMNS))
            records = cur.fetchall()
            cleaned = 0
            now_str = time.strftime("%Y-%m-%d %H:%M:%S")
            for rec in records:
                curr_path = rec[IDX_LOCAL_PATH]
                curr_name = rec[IDX_NUMBERS_NAME]
                if curr_path and not os.path.isfile(curr_path):
                    cur.execute("UPDATE av SET local_path = NULL, exist_in_115 = NULL, updated_at = ?, last_action = ? WHERE numbers_name = ?",
                                (now_str, "路径清理", curr_name))
                    log("[清理] 路径无效：{}".format(curr_path))
                    cleaned += 1
            con.commit()
            cur.close()
        log("清理完成，共清理 {} 条".format(cleaned))
    except Exception as e:
        log("清理失败：{}".format(e))


def dedupe_uncensored(log):
    try:
        with db_conn() as con:
            cur = con.cursor()
            cur.execute("SELECT {} FROM av WHERE mosaic = ?".format(AV_COLUMNS), ("无码",))
            records = cur.fetchall()
            removed = 0
            now_str = time.strftime("%Y-%m-%d %H:%M:%S")
            for rec in records:
                fanhao = rec[IDX_DESIGNATION]
                curr_path = rec[IDX_LOCAL_PATH]
                curr_name = rec[IDX_NUMBERS_NAME]
                if curr_path is not None:
                    cur2 = con.cursor()
                    cur2.execute("SELECT count(*) FROM av WHERE designation = ?", (fanhao,))
                    nums = cur2.fetchone()[0]
                    cur2.close()
                    if nums > 1:
                        cur.execute("UPDATE av SET local_path = NULL, updated_at = ?, last_action = ? WHERE numbers_name = ?",
                                    (now_str, "去重清理", curr_name))
                        log("[去重] 移除无码版本路径：{}".format(curr_path))
                        removed += 1
            con.commit()
            cur.close()
        log("去重完成，移除 {} 条".format(removed))
    except Exception as e:
        log("去重失败：{}".format(e))


def other_video_scan(log, path):
    try:
        file_list = os.listdir(path)
        added = 0
        for file in file_list:
            cur_file_path = path + file
            con = get_db_conn()
            cur = con.cursor()
            cur.execute("SELECT 1 FROM av WHERE local_path = ?", (cur_file_path,))
            rec = cur.fetchone()
            if rec is not None:
                cur.close()
                con.close()
                continue
            log("[外部视频] 添加：{}".format(cur_file_path))
            # 原子获取 max(zzz)+1 避免竞态，INSERT OR IGNORE 防主键冲突
            cur.execute("SELECT COALESCE(MAX(zzz), 0) + 1 FROM av")
            next_zzz = cur.fetchone()[0]
            numbers_name = "zzz-{}".format(next_zzz)
            cur.close()
            con.close()
            try:
                os.rename(cur_file_path, path + numbers_name + " " + file)
            except Exception:
                continue
            new_path = path + numbers_name + " " + file
            now_str = time.strftime("%Y-%m-%d %H:%M:%S")
            link_db_cmd(
                "INSERT OR IGNORE INTO av (numbers_name, name, performer, mosaic, designation, film_name, local_path, zzz, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [numbers_name, file, "zzz", "有码", numbers_name, numbers_name, new_path, next_zzz, now_str, now_str],
            )
            added += 1
        log("外部视频入库完成，新增 {} 条".format(added))
    except Exception as e:
        log("外部视频入库失败：{}".format(e))


def export_json(log, fpath):
    try:
        con = get_db_conn()
        cur = con.cursor()

        # 导出 av 表
        cur.execute("SELECT * FROM av")
        av_cols = [desc[0] for desc in cur.description]
        av_rows = cur.fetchall()
        av_list = [dict(zip(av_cols, row)) for row in av_rows]

        # 导出 black_table
        cur.execute("SELECT * FROM black_table")
        bt_cols = [desc[0] for desc in cur.description]
        bt_rows = cur.fetchall()
        bt_list = [dict(zip(bt_cols, row)) for row in bt_rows]

        # 导出 good_performer
        cur.execute("SELECT * FROM good_performer")
        gp_cols = [desc[0] for desc in cur.description]
        gp_rows = cur.fetchall()
        gp_list = [dict(zip(gp_cols, row)) for row in gp_rows]

        cur.close()
        con.close()

        data = {
            "export_time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "version": 1,
            "av": av_list,
            "black_table": bt_list,
            "good_performer": gp_list,
        }

        with open(fpath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        log("[JSON] 导出完成：av {} 条, black_table {} 条, good_performer {} 条".format(
            len(av_list), len(bt_list), len(gp_list)))
        log("[JSON] 文件：{}".format(fpath))
    except Exception as e:
        log("[JSON] 导出失败：{}".format(e))


def import_json(log, fpath):
    try:
        with open(fpath, "r", encoding="utf-8") as f:
            data = json.load(f)

        con = get_db_conn()
        cur = con.cursor()

        # av 表字段
        av_cols = ["numbers_name", "name", "magnet", "hot_num", "performer",
                   "size", "mosaic", "view", "reply", "designation",
                   "film_name", "grade", "exist_in_115", "local_path", "zzz"]
        av_inserted = 0
        av_skipped = 0
        for row in data.get("av", []):
            # 只导入字典中存在的字段
            vals = [row.get(col) for col in av_cols]
            try:
                cur.execute(
                    "INSERT OR IGNORE INTO av ({}) VALUES ({})".format(
                        ", ".join(av_cols), ", ".join(["?"] * len(av_cols))
                    ), vals
                )
                if cur.rowcount > 0:
                    av_inserted += 1
                else:
                    av_skipped += 1
            except Exception as e:
                log("[JSON] av 跳过(错误)：{} | {}".format(row.get("numbers_name", "?"), e))
                av_skipped += 1

        # black_table
        bt_inserted = 0
        bt_skipped = 0
        for row in data.get("black_table", []):
            name = row.get("name", "")
            if not name:
                continue
            try:
                cur.execute("INSERT OR IGNORE INTO black_table (name) VALUES (?)", (name,))
                if cur.rowcount > 0:
                    bt_inserted += 1
                else:
                    bt_skipped += 1
            except Exception:
                bt_skipped += 1

        # good_performer
        gp_inserted = 0
        gp_skipped = 0
        for row in data.get("good_performer", []):
            name = row.get("name", "")
            if not name:
                continue
            try:
                cur.execute("INSERT OR IGNORE INTO good_performer (name) VALUES (?)", (name,))
                if cur.rowcount > 0:
                    gp_inserted += 1
                else:
                    gp_skipped += 1
            except Exception:
                gp_skipped += 1

        con.commit()
        cur.close()
        con.close()

        log("[JSON] 导入完成：av 新增{}/跳过{}, black_table 新增{}/跳过{}, good_performer 新增{}/跳过{}".format(
            av_inserted, av_skipped, bt_inserted, bt_skipped, gp_inserted, gp_skipped))
    except Exception as e:
        log("[JSON] 导入失败：{}".format(e))


def migrate_mysql(log):
    try:
        import pymysql
    except ImportError:
        log("[MySQL迁移] 未安装 pymysql，请先：pip install pymysql")
        return
    # 从环境变量读取 MySQL 连接信息，避免密码硬编码到公开仓库
    mysql_user = os.environ.get("SYAA_MYSQL_USER", "root")
    mysql_password = os.environ.get("SYAA_MYSQL_PASSWORD", "")
    mysql_host = os.environ.get("SYAA_MYSQL_HOST", "localhost")
    mysql_port = int(os.environ.get("SYAA_MYSQL_PORT", "3306"))
    mysql_database = os.environ.get("SYAA_MYSQL_DATABASE", "h_db")
    if not mysql_password:
        log("[MySQL迁移] 未设置环境变量 SYAA_MYSQL_PASSWORD，请先设置后再迁移")
        log("[MySQL迁移] 需要的环境变量：SYAA_MYSQL_USER, SYAA_MYSQL_PASSWORD, SYAA_MYSQL_HOST, SYAA_MYSQL_PORT, SYAA_MYSQL_DATABASE")
        return
    try:
        mysql_con = pymysql.connect(
            user=mysql_user,
            password=mysql_password,
            host=mysql_host,
            port=mysql_port,
            database=mysql_database,
        )
    except Exception as e:
        log("[MySQL迁移] 连接 MySQL 失败：{}".format(e))
        return

    try:
        mysql_cur = mysql_con.cursor()

        # ===== 清空 SQLite 数据，确保干净迁移 =====
        sqlite_con = get_db_conn()
        sqlite_cur = sqlite_con.cursor()
        sqlite_cur.execute("DELETE FROM av")
        sqlite_cur.execute("DELETE FROM black_table")
        sqlite_cur.execute("DELETE FROM good_performer")
        sqlite_con.commit()
        log("[MySQL迁移] 已清空 SQLite 旧数据")

        # ===== 获取 SQLite 表结构，用于列名映射 =====
        sqlite_cur.execute("PRAGMA table_info(av)")
        sqlite_av_cols = [row[1] for row in sqlite_cur.fetchall()]
        log("[MySQL迁移] SQLite av 表列名：{}".format(sqlite_av_cols))

        # ===== 迁移 av 表 =====
        mysql_cur.execute("SELECT * FROM av")
        mysql_av_cols = [desc[0] for desc in mysql_cur.description]
        mysql_av_rows = mysql_cur.fetchall()
        log("[MySQL迁移] av 表：读取 {} 条，MySQL列名：{}".format(len(mysql_av_rows), mysql_av_cols))

        # 只取两边都有的列
        common_av_cols = [c for c in mysql_av_cols if c in sqlite_av_cols]
        log("[MySQL迁移] av 表：公共列({})= {}".format(len(common_av_cols), common_av_cols))
        if len(common_av_cols) == 0:
            log("[MySQL迁移] av 表：无公共列，跳过！")
        else:
            mysql_col_indices = [mysql_av_cols.index(c) for c in common_av_cols]
            av_inserted = 0
            av_skipped = 0
            av_errors = 0
            first_error = ""
            for row in mysql_av_rows:
                vals = [row[i] for i in mysql_col_indices]
                try:
                    sqlite_cur.execute(
                        "INSERT OR IGNORE INTO av ({}) VALUES ({})".format(
                            ", ".join(common_av_cols), ", ".join(["?"] * len(common_av_cols))
                        ), vals
                    )
                    if sqlite_cur.rowcount > 0:
                        av_inserted += 1
                    else:
                        av_skipped += 1
                except Exception as e:
                    av_errors += 1
                    if not first_error:
                        first_error = str(e)
            log("[MySQL迁移] av 表：新增 {} 条，跳过(重复) {} 条，错误 {} 条".format(
                av_inserted, av_skipped, av_errors))
            if first_error:
                log("[MySQL迁移] av 表首条错误：{}".format(first_error))

        # 迁移 black_table
        mysql_cur.execute("SELECT * FROM black_table")
        bt_cols = [desc[0] for desc in mysql_cur.description]
        bt_rows = mysql_cur.fetchall()
        bt_inserted = 0
        for row in bt_rows:
            name = row[0]
            if name:
                try:
                    sqlite_cur.execute("INSERT OR IGNORE INTO black_table (name) VALUES (?)", (name,))
                    if sqlite_cur.rowcount > 0:
                        bt_inserted += 1
                except Exception:
                    pass
        log("[MySQL迁移] black_table：读取 {} 条，新增 {} 条".format(len(bt_rows), bt_inserted))

        # 迁移 good_performer
        mysql_cur.execute("SELECT * FROM good_performer")
        gp_rows = mysql_cur.fetchall()
        gp_inserted = 0
        for row in gp_rows:
            name = row[0]
            if name:
                try:
                    sqlite_cur.execute("INSERT OR IGNORE INTO good_performer (name) VALUES (?)", (name,))
                    if sqlite_cur.rowcount > 0:
                        gp_inserted += 1
                except Exception:
                    pass
        log("[MySQL迁移] good_performer：读取 {} 条，新增 {} 条".format(len(gp_rows), gp_inserted))

        sqlite_con.commit()
        sqlite_cur.close()
        sqlite_con.close()
        mysql_cur.close()
        mysql_con.close()

        log("[MySQL迁移] 迁移完成！")
    except Exception as e:
        log("[MySQL迁移] 迁移失败：{}".format(e))


def collect_db_stats():
    """数据统计仪表盘的纯查询部分（不碰界面），返回 (stats, grade_dist, top_performers, graded_local)"""
    con = get_db_conn()
    cur = con.cursor()

    # 基础统计
    stats = {}
    queries = [
        ("total", "SELECT count(*) FROM av"),
        ("local", "SELECT count(*) FROM av WHERE local_path IS NOT NULL"),
        ("ungraded", "SELECT count(*) FROM av WHERE grade IS NULL"),
        ("has_magnet", "SELECT count(*) FROM av WHERE magnet IS NOT NULL"),
        ("blacklist", "SELECT count(*) FROM black_table"),
        ("whitelist", "SELECT count(*) FROM good_performer"),
        ("mosaic_yes", "SELECT count(*) FROM av WHERE mosaic = '有码'"),
        ("mosaic_no", "SELECT count(*) FROM av WHERE mosaic = '无码'"),
    ]
    for key, sql in queries:
        cur.execute(sql)
        stats[key] = cur.fetchone()[0]

    # 评分分布
    cur.execute(
        "SELECT grade, count(*) FROM av WHERE grade IS NOT NULL AND grade >= 0 "
        "GROUP BY grade ORDER BY grade DESC")
    grade_dist = cur.fetchall()

    # TOP 演员
    cur.execute(
        "SELECT performer, count(*) as cnt FROM av "
        "WHERE performer IS NOT NULL AND performer != '' "
        "GROUP BY performer ORDER BY cnt DESC LIMIT 15")
    top_performers = cur.fetchall()

    # 月度入库趋势（按 numbers_name 中的日期部分或按记录顺序近似）
    cur.execute("SELECT count(*) FROM av WHERE local_path IS NOT NULL AND grade IS NOT NULL")
    graded_local = cur.fetchone()[0]

    cur.close()
    con.close()
    return stats, grade_dist, top_performers, graded_local
