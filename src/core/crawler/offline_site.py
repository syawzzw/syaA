# -*- coding: utf-8 -*-
"""离线镜像站点：收集帖子元信息、生成分区页 / 主页 / 搜索索引。

纯函数，只读写 output/离线网页 下的文件，不依赖 Tk 与网络。
"""
import json
import os
import re

from .parse import extract_post_meta, sanitize_dirname


# 离线网页根目录（相对当前工作目录，与原 SyaApp 类属性一致）
_OFFLINE_ROOT = os.path.join(".", "output", "离线网页")
_OFFLINE_RES = os.path.join(".", "output", "离线网页", "_res")
_OFFLINE_DL_JSON = os.path.join(".", "output", "离线网页", "_downloaded.json")
_OFFLINE_SRC_ROOT = os.path.join(".", "output", "高清中文字幕网页源文件")


def update_offline_index(section_name, pub_date, page_name, post_dir, post_id):
    """增量更新分区页（单个帖子保存后调用）"""
    section_dir = sanitize_dirname(section_name)
    date_dir = sanitize_dirname(pub_date)

    # 帖子相对路径（从分区页所在目录到帖子目录）
    # 分区页路径: output/离线网页/{section}/index.html
    # 帖子路径: output/离线网页/{section}/{date}/{page_name}/index.html
    post_rel_path = "{}/{}/index.html".format(date_dir, page_name)

    # 提取帖子元数据
    index_html_path = os.path.join(post_dir, "index.html")
    meta = extract_post_meta(index_html_path)

    # 更新搜索数据
    update_search_data(section_name, pub_date, page_name, post_rel_path, post_id, meta)

    # 重新生成分区页
    section_index_path = os.path.join(_OFFLINE_ROOT, section_dir, "index.html")
    generate_section_page(section_dir, section_name)

    # 刷新主页
    generate_offline_homepage()


def generate_section_page(section_dir, section_name):
    """生成分区索引页"""
    section_path = os.path.join(_OFFLINE_ROOT, section_dir)
    if not os.path.exists(section_path):
        return

    # 收集该分区下所有帖子
    posts = []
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

            post_id = 0
            m = re.match(r'post_(\d+)_', page_name)
            if m:
                post_id = int(m.group(1))

            meta = extract_post_meta(index_html)
            posts.append({
                "name": page_name,
                "date": date_name,
                "rel_path": "{}/{}/index.html".format(date_name, page_name),
                "post_id": post_id,
                "title": meta["title"],
                "view": meta["view"],
                "reply": meta["reply"],
                "hot": meta["hot"],
                "tags": meta["tags"],
            })

    # 按日期降序排列
    posts.sort(key=lambda p: p["date"], reverse=True)

    # 按日期分组
    from collections import OrderedDict
    date_groups = OrderedDict()
    for p in posts:
        d = p["date"]
        if d not in date_groups:
            date_groups[d] = []
        date_groups[d].append(p)

    # 生成按日期分组的 HTML
    groups_html = []
    for date_str, group_posts in date_groups.items():
        cards_html = []
        for p in group_posts:
            tags_html = ""
            if p["tags"]:
                tags_html = " ".join('<span class="tag">{}</span>'.format(t) for t in p["tags"])
            cards_html.append(
                '<div class="post-card">'
                '<span class="tags">{}</span>'
                '<a href="{}" class="title">{}</a>'
                '<span class="stats">浏览:{} 回复:{} 热度:{}</span>'
                '</div>'.format(
                    tags_html,
                    p["rel_path"],
                    p["title"][:80] if p["title"] else p["name"],
                    p["view"], p["reply"], p["hot"],
                )
            )
        # 默认展开第一个日期组，其余折叠
        is_first = len(groups_html) == 0
        checked = "checked" if is_first else ""
        groups_html.append(
            '<div class="date-group">'
            '<input type="checkbox" id="d_{idx}" class="date-toggle" {checked}>'
            '<label for="d_{idx}" class="date-header">'
            '<span class="date-arrow">▶</span>'
            '<span class="date-text">{date}</span>'
            '<span class="date-count">({count})</span>'
            '</label>'
            '<div class="date-content">'
            '{cards}'
            '</div>'
            '</div>'.format(
                idx=len(groups_html),
                checked=checked,
                date=date_str,
                count=len(group_posts),
                cards="\n".join(cards_html),
            )
        )

    html_content = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{section_name} - 离线网页</title>
<style>
body {{ font-family: "Microsoft YaHei", sans-serif; margin: 0; padding: 20px; background: #f5f5f5; }}
h1 {{ color: #333; border-bottom: 2px solid #3366CC; padding-bottom: 10px; }}
.back-link {{ margin-bottom: 16px; }}
.back-link a {{ color: #3366CC; text-decoration: none; }}
.count {{ color: #888; margin-bottom: 16px; }}

/* 日期折叠组 */
.date-group {{ margin-bottom: 8px; }}
.date-toggle {{ display: none; }}
.date-header {{
display: flex; align-items: center; cursor: pointer;
background: #e8e8e8; padding: 8px 14px; border-radius: 4px;
font-size: 15px; font-weight: bold; color: #333;
user-select: none; transition: background 0.15s;
}}
.date-header:hover {{ background: #d0d0e8; }}
.date-arrow {{ display: inline-block; width: 16px; transition: transform 0.2s; font-size: 12px; color: #666; }}
.date-text {{ margin-right: 8px; }}
.date-count {{ color: #888; font-weight: normal; font-size: 13px; }}
.date-content {{ display: none; padding: 4px 0 4px 16px; }}
.date-toggle:checked + .date-header .date-arrow {{ transform: rotate(90deg); }}
.date-toggle:checked + .date-header {{ background: #d0d0e8; }}
.date-toggle:checked ~ .date-content {{ display: block; }}

.post-card {{ display: flex; align-items: center; background: #fff; margin: 4px 0; padding: 8px 14px; border-radius: 4px; box-shadow: 0 1px 2px rgba(0,0,0,0.08); }}
.post-card .tags {{ flex-shrink: 0; margin-right: 10px; }}
.post-card .tag {{ display: inline-block; background: #e8f0fe; color: #3366CC; padding: 2px 6px; border-radius: 3px; font-size: 12px; margin-right: 3px; }}
.post-card .title {{ flex: 1; color: #333; text-decoration: none; font-size: 14px; }}
.post-card .title:hover {{ color: #3366CC; }}
.post-card .stats {{ flex-shrink: 0; color: #888; font-size: 12px; margin-left: 10px; }}
</style>
</head>
<body>
<div class="back-link"><a href="../index.html">← 返回主页</a></div>
<h1>{section_name}</h1>
<div class="count">共 {count} 个帖子，{dates} 个日期</div>
{groups}
</body>
</html>""".format(
        section_name=section_name,
        count=len(posts),
        dates=len(date_groups),
        groups="\n".join(groups_html) if groups_html else "<p>暂无帖子</p>",
    )

    section_index_path = os.path.join(section_path, "index.html")
    try:
        with open(section_index_path, "w", encoding="utf-8") as f:
            f.write(html_content)
    except Exception:
        pass


def generate_offline_homepage():
    """生成离线网页主页（含搜索栏，搜索数据内嵌到 script 标签）"""
    # 收集所有分区
    sections = []
    if os.path.exists(_OFFLINE_ROOT):
        for name in os.listdir(_OFFLINE_ROOT):
            if name.startswith("_"):
                continue
            section_path = os.path.join(_OFFLINE_ROOT, name)
            if os.path.isdir(section_path):
                count = 0
                for date_name in os.listdir(section_path):
                    date_path = os.path.join(section_path, date_name)
                    if os.path.isdir(date_path):
                        count += len([
                            d for d in os.listdir(date_path)
                            if os.path.isdir(os.path.join(date_path, d))
                        ])
                sections.append({"name": name, "count": count})

    # 收集搜索数据
    search_data = load_search_data()

    # 将搜索数据内嵌到 script 标签（file:// 下 fetch 不可用）
    search_json = json.dumps(search_data, ensure_ascii=False)

    sections_html = []
    for s in sections:
        sections_html.append(
            '<div class="section-card">'
            '<a href="{dir}/index.html" class="section-link">{name}</a>'
            '<span class="section-count">{count} 个帖子</span>'
            '</div>'.format(
                dir=s["name"], name=s["name"], count=s["count"],
            )
        )

    html_content = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>离线网页主页</title>
<style>
body {{ font-family: "Microsoft YaHei", sans-serif; margin: 0; padding: 20px; background: #f5f5f5; max-width: 900px; margin: 0 auto; }}
h1 {{ color: #333; border-bottom: 2px solid #3366CC; padding-bottom: 10px; }}
.search-bar {{ margin: 16px 0; }}
.search-bar input {{ width: 60%; padding: 8px 12px; font-size: 14px; border: 1px solid #ccc; border-radius: 4px; }}
.search-bar button {{ padding: 8px 16px; font-size: 14px; background: #3366CC; color: #fff; border: none; border-radius: 4px; cursor: pointer; }}
.search-results {{ margin: 12px 0; }}
.search-results .post-card {{ display: flex; align-items: center; background: #fff; margin: 6px 0; padding: 10px 16px; border-radius: 4px; box-shadow: 0 1px 3px rgba(0,0,0,0.1); }}
.search-results .post-card .title {{ flex: 1; color: #333; text-decoration: none; font-size: 14px; }}
.search-results .post-card .title:hover {{ color: #3366CC; }}
.search-results .post-card .meta {{ color: #888; font-size: 12px; margin-left: 10px; }}
.section-card {{ display: flex; align-items: center; background: #fff; margin: 6px 0; padding: 12px 16px; border-radius: 4px; box-shadow: 0 1px 3px rgba(0,0,0,0.1); }}
.section-link {{ flex: 1; color: #3366CC; text-decoration: none; font-size: 16px; font-weight: bold; }}
.section-link:hover {{ text-decoration: underline; }}
.section-count {{ color: #888; font-size: 13px; }}
</style>
</head>
<body>
<h1>离线网页</h1>
<div class="search-bar">
<input type="text" id="searchInput" placeholder="搜索帖子标题..." onkeyup="doSearch()">
<button onclick="doSearch()">搜索</button>
</div>
<div class="search-results" id="searchResults"></div>
<h2>分区列表</h2>
{sections}
<script>
var searchData = {search_json};
function doSearch() {{
var q = document.getElementById('searchInput').value.trim().toLowerCase();
var container = document.getElementById('searchResults');
if (!q) {{ container.innerHTML = ''; return; }}
var results = [];
for (var i = 0; i < searchData.length; i++) {{
    var item = searchData[i];
    if (item.title && item.title.toLowerCase().indexOf(q) >= 0) {{
        results.push(item);
    }}
}}
var html = '';
for (var i = 0; i < results.length; i++) {{
    var r = results[i];
    html += '<div class="post-card"><a href="' + r.path + '" class="title">' + r.title + '</a><span class="meta">' + r.section + ' | ' + r.date + '</span></div>';
}}
container.innerHTML = html || '<p style="color:#888;">未找到匹配结果</p>';
}}
</script>
</body>
</html>""".format(
        sections="\n".join(sections_html) if sections_html else "<p>暂无分区</p>",
        search_json=search_json,
    )

    homepage_path = os.path.join(_OFFLINE_ROOT, "index.html")
    try:
        with open(homepage_path, "w", encoding="utf-8") as f:
            f.write(html_content)
    except Exception:
        pass


def generate_offline_index():
    """全量生成主页 + 所有分区页"""
    # 收集所有分区目录
    if not os.path.exists(_OFFLINE_ROOT):
        return

    section_dirs = []
    for name in os.listdir(_OFFLINE_ROOT):
        if name.startswith("_"):
            continue
        section_path = os.path.join(_OFFLINE_ROOT, name)
        if os.path.isdir(section_path):
            section_dirs.append(name)

    # 为每个分区生成分区页
    for section_dir in section_dirs:
        generate_section_page(section_dir, section_dir)

    # 生成主页
    generate_offline_homepage()


def load_search_data():
    """加载搜索数据 JSON"""
    search_file = os.path.join(_OFFLINE_ROOT, "_search_data.json")
    try:
        if os.path.exists(search_file):
            with open(search_file, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return []


def update_search_data(section_name, pub_date, page_name, post_rel_path, post_id, meta):
    """增量更新搜索数据"""
    search_file = os.path.join(_OFFLINE_ROOT, "_search_data.json")
    search_data = load_search_data()

    # 移除已有的同 post_id 记录
    search_data = [item for item in search_data if item.get("post_id") != post_id]

    # 添加新记录
    search_data.append({
        "post_id": post_id,
        "title": meta.get("title", page_name),
        "section": section_name,
        "date": pub_date,
        "path": "{}/{}".format(
            sanitize_dirname(section_name), post_rel_path
        ),
        "view": meta.get("view", 0),
        "reply": meta.get("reply", 0),
        "hot": meta.get("hot", 0),
    })

    try:
        with open(search_file, "w", encoding="utf-8") as f:
            json.dump(search_data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
