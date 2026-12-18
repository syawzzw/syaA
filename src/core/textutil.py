# -*- coding: utf-8 -*-
"""文本清洗：爬虫与数据库共用的叶子模块（不依赖 Tk / 网络 / 数据库）。"""
import re


def clean_html_value(val):
    """统一清洗：去HTML标签、HTML实体、残缺标签、多余空白"""
    if not val:
        return ""
    # 1. 去完整HTML标签 <...>
    val = re.sub(r"<[^>]*>", "", val)
    # 2. 去残缺HTML闭合标签（如 </td></tr></ 这种没有闭合 > 的）
    val = re.sub(r"</[a-zA-Z][^>]*$", "", val)
    # 3. 去残缺HTML开头标签（如 tyle="font-size:14px"> 这种被截断的属性）
    val = re.sub(r'^[a-zA-Z]+=["\'][^"\']*["\']>', "", val)
    # 4. 解码常见HTML实体
    val = val.replace("&nbsp;", " ")
    val = val.replace("&amp;", "&")
    val = val.replace("&lt;", "<")
    val = val.replace("&gt;", ">")
    val = val.replace("&quot;", '"')
    val = val.replace("&#39;", "'")
    # 5. 去HTML实体数字形式 &#NNN;
    val = re.sub(r"&#\d+;", "", val)
    # 6. 去残余的 </ 或 <
    val = re.sub(r"</?$", "", val)
    # 7. 合并多余空白
    val = re.sub(r"\s+", " ", val).strip()
    # 8. 去首尾引号
    val = val.strip('"').strip()
    return val
