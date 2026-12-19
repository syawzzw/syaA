# -*- coding: utf-8 -*-
"""结果区的富文本片段：指标卡、条形图、小节标题。

QTextBrowser 用的是 Qt 富文本引擎，只认表格 / bgcolor / 百分比宽度这一类子集，
不支持 flex、圆角和字符对齐，所以这里全部用表格来排版。
"""
import html

from .theme import theme


def esc(s):
    return html.escape(str(s if s is not None else ""))


def bars(rows, max_cnt, width=260, unit=""):
    """条形图。rows: [(标签, 数量, 颜色名)]；width 是条的最大宽度（像素）。

    Qt 富文本只认单元格的像素宽度，百分比不生效，所以这里直接算出填充与余量的像素数。
    """
    out = ["<table cellspacing='0' cellpadding='3'>"]
    for label, cnt, role in rows:
        fill = max(3, int(round(cnt / max(max_cnt, 1) * width)))
        out.append(
            "<tr>"
            "<td align='right' style='color:{s};padding-right:14px;'>{label}</td>"
            "<td><table width='{w}' cellspacing='0' cellpadding='0'><tr>"
            "<td width='{f}' bgcolor='{c}'><p style='margin:0;font-size:5pt;'>&nbsp;</p></td>"
            "<td width='{r}' bgcolor='{track}'><p style='margin:0;font-size:5pt;'>&nbsp;</p></td>"
            "</tr></table></td>"
            "<td style='padding-left:10px;'>{cnt}{unit}</td>"
            "</tr>".format(s=theme.s("secondary"), label=esc(label), w=width, f=fill, r=width - fill,
                           c=theme.s(role), track=theme.s("control"), cnt=cnt, unit=unit))
    out.append("</table>")
    return "".join(out)


def metrics(items, per_row=7):
    """一排指标卡。items: [(数值, 说明, 颜色名或 None)]；超出 per_row 个自动换行。"""
    pct = max(1, 100 // min(len(items), per_row))
    cells = "".join(
        "<td width='{pct}%' bgcolor='{bg}' align='center'>"
        "<p style='margin:2px 0 0 0;color:{c};font-size:17pt;font-weight:700;'>{v}</p>"
        "<p style='margin:0;color:{s};font-size:9pt;'>{label}</p></td>".format(
            pct=pct, bg=theme.s("control"), c=theme.s(role or "fg"), v=esc(v), s=theme.s("secondary"),
            label=esc(label))
        for v, label, role in items)
    return "<table width='100%' cellspacing='10' cellpadding='8'><tr>{}<td width='1%'></td></tr></table>".format(cells)


def section(title):
    return ("<p style='color:{c};font-weight:700;margin-top:14px;margin-bottom:4px;'>{t}</p>"
            .format(c=theme.s("accent"), t=esc(title)))
