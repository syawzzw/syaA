# -*- coding: utf-8 -*-
"""主题：亮 / 暗两套设计令牌、字体解析、全局样式表。

所有颜色都从这里取，控件不写死色值；切换主题时调用 :func:`apply`，
已登记的控件会各自刷新。
"""
import os
import weakref

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase

# ============================================================
#  设计令牌
# ============================================================
THEMES = {
    "light": {
        "bg":          "#EEE8DD",   # 窗口底色
        "sidebar":     "#F5F0E6",
        "card":        "#FDFBF7",
        "card_border": "#E4DCCD",
        "control":     "#F1EBDF",   # 普通按钮 / 输入框底
        "control_hov": "#E8E0D0",
        "border":      "#D9D0BD",
        "field":       "#FFFFFF",
        "fg":          "#231F1A",
        "secondary":   "#5A5142",
        "tertiary":    "#736957",
        "accent":      "#A66912",
        "accent_hov":  "#B8771A",
        "accent_fg":   "#FFFFFF",
        "accent_soft": "#F3E4C6",
        "danger":      "#B7413C",
        "ok":          "#5F7A22",
        "ok2":         "#6A7F1F",
        "warn":        "#9E6500",
        "bad":         "#B7413C",
        "info":        "#2A6FA8",
        "shadow":      (60, 45, 20, 46),
        "sel":         "#F1E3C4",
        "row_alt":     "#F8F4EC",
        "link":        "#2A6FA8",
    },
    "dark": {
        "bg":          "#120F0C",
        "sidebar":     "#181410",
        "card":        "#1D1914",
        "card_border": "#2E2619",
        "control":     "#262019",
        "control_hov": "#30281F",
        "border":      "#352C1F",
        "field":       "#14110D",
        "fg":          "#EFE7D8",
        "secondary":   "#C4B79F",
        "tertiary":    "#9A8C72",
        "accent":      "#E8A33D",
        "accent_hov":  "#F2B85C",
        "accent_fg":   "#241A08",
        "accent_soft": "#33270F",
        "danger":      "#E5695E",
        "ok":          "#9CB567",
        "ok2":         "#B3B86A",
        "warn":        "#E8A33D",
        "bad":         "#E5695E",
        "info":         "#6FA8DC",
        "shadow":      (0, 0, 0, 110),
        "sel":         "#33270F",
        "row_alt":     "#1A1611",
        "link":        "#6FA8DC",
    },
}

# 圆角 / 尺寸（逻辑像素，Qt 按 DPI 自动放大）
R_CARD = 12
R_BTN = 8
R_FIELD = 8
PAD_CARD = 16
GAP = 10
H_BTN = 30
H_FIELD = 30

# 字号（磅）
F_BODY = 12
F_SMALL = 11
F_SECTION = 13
F_TITLE = 20
F_MONO = 11

MONO_FAMILY = "Cascadia Mono, Consolas, Microsoft YaHei UI"

FONT_FAMILY = "Microsoft YaHei UI"


def resolve_font():
    """优先用 MiSans / HarmonyOS Sans，其次微软雅黑。"""
    global FONT_FAMILY
    for name in ("MiSans", "HarmonyOS Sans SC"):
        if name in QFontDatabase.families():
            FONT_FAMILY = name
            return name
    for path in ("C:/Windows/Fonts/MiSans-Regular.otf", "C:/Windows/Fonts/HarmonyOS_Sans_SC_Regular.ttf"):
        if os.path.exists(path):
            QFontDatabase.addApplicationFont(path)
            if name in QFontDatabase.families():
                FONT_FAMILY = name
                return name
    return FONT_FAMILY


def font(size=F_BODY, weight=QFont.Weight.Normal, mono=False):
    f = QFont("Consolas" if mono else FONT_FAMILY)
    if mono:
        f.setFamilies(["Cascadia Mono", "Consolas", FONT_FAMILY])
    f.setPointSizeF(size)
    f.setWeight(weight)
    return f


# ============================================================
#  当前主题
# ============================================================
class Theme(QObject):
    """当前主题的取色入口。``t("accent")`` 返回 QColor，``t.s("accent")`` 返回色值字符串。"""

    changed = Signal(str)
    _widgets = weakref.WeakSet()
    name = "light"
    data = THEMES["light"]

    # ---- 取色 ----
    def __call__(self, key):
        return QColor(self.data[key])

    def s(self, key):
        return self.data[key]

    def mix(self, a, b, t):
        """在两个颜色名之间插值"""
        ca, cb = self(a), self(b)
        return QColor(int(ca.red() + (cb.red() - ca.red()) * t),
                      int(ca.green() + (cb.green() - ca.green()) * t),
                      int(ca.blue() + (cb.blue() - ca.blue()) * t))

    # ---- 登记与刷新 ----
    def register(self, w):
        """登记一个实现了 restyle() 的控件，切换主题时会被调用。"""
        Theme._widgets.add(w)
        return w

    def apply(self, name):
        Theme.name = name
        Theme.data = THEMES[name]
        self.changed.emit(name)

    def restyle_all(self):
        for w in list(Theme._widgets):
            try:
                w.restyle()
            except RuntimeError:        # 控件已被销毁
                pass
            except Exception:
                pass


theme = Theme()


# ============================================================
#  全局样式表（标准控件的外观）
# ============================================================
def build_qss():
    t = theme.s
    return """
    QWidget {{ background: transparent; }}
    QMainWindow, QDialog {{ background: {bg}; }}
    QToolTip {{ background: {card}; color: {fg}; border: 1px solid {border};
                border-radius: 5px; padding: 5px 8px; }}
    QComboBox {{ background: {control}; color: {fg}; border: 1px solid {border};
                 border-radius: {r}px; padding: 0 10px; min-height: {h}px; }}
    QComboBox:hover {{ background: {control_hov}; }}
    QComboBox::drop-down {{ border: none; width: 22px; }}
    QComboBox::down-arrow {{ image: none; width: 0; }}
    QComboBox QAbstractItemView {{ background: {card}; color: {fg};
        border: 1px solid {border}; border-radius: 6px; padding: 4px;
        selection-background-color: {accent_soft}; selection-color: {fg}; outline: 0; }}
    QComboBox QAbstractItemView::item {{ min-height: 28px; padding: 0 8px; }}
    QMenu {{ background: {card}; color: {fg}; border: 1px solid {border};
             border-radius: 8px; padding: 6px; }}
    QMenu::item {{ padding: 6px 22px; border-radius: 5px; }}
    QMenu::item:selected {{ background: {accent_soft}; }}
    QMenu::separator {{ height: 1px; background: {card_border}; margin: 4px 8px; }}
    QLineEdit {{ background: {field}; color: {fg}; border: 1px solid {border};
                 border-radius: {r}px; padding: 0 10px; selection-background-color: {accent_soft}; }}
    QLineEdit:focus {{ border: 1px solid {accent}; }}
    QLineEdit:disabled {{ color: {tertiary}; }}
    QPlainTextEdit, QTextEdit {{ background: {field}; color: {fg};
        border: 1px solid {card_border}; border-radius: {r}px; padding: 8px;
        selection-background-color: {accent_soft}; }}
    QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {border}; border-radius: 4px; min-height: 28px; }}
    QScrollBar::handle:vertical:hover {{ background: {tertiary}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QSplitter::handle:vertical {{ height: 6px; background: transparent; }}
    QSplitter::handle:vertical:hover {{ background: {border}; }}
    QSplitter::handle:horizontal {{ width: 6px; background: transparent; }}
    QSplitter::handle:horizontal:hover {{ background: {border}; }}
    QScrollBar:horizontal {{ background: transparent; height: 9px; margin: 2px; }}
    QScrollBar::handle:horizontal {{ background: {border}; border-radius: 4px; min-width: 28px; }}
    QHeaderView::section {{ background: {control}; color: {secondary}; border: none;
        border-bottom: 1px solid {card_border}; padding: 7px 8px; }}
    QTreeView, QTableWidget {{ background: {card}; alternate-background-color: {row_alt};
        border: 1px solid {card_border}; border-radius: {r}px; padding: 2px; outline: 0; }}
    QTreeView::item, QTableWidget::item {{ padding: 5px 6px; border: none; }}
    QTreeView::item:selected, QTableWidget::item:selected {{ background: {sel}; color: {fg}; }}
    QTreeView::item:hover, QTableWidget::item:hover {{ background: {control}; }}
    QCheckBox {{ color: {fg}; spacing: 7px; }}
    QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {border};
        border-radius: 4px; background: {field}; }}
    QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent};
        image: none; }}
    QMessageBox {{ background: {card}; }}
    QMessageBox QLabel {{ color: {fg}; min-width: 300px; }}
    QFileDialog {{ background: {bg}; }}
    """.format(bg=t("bg"), card=t("card"), card_border=t("card_border"), border=t("border"),
               control=t("control"), control_hov=t("control_hov"), field=t("field"), fg=t("fg"),
               secondary=t("secondary"), tertiary=t("tertiary"), accent=t("accent"),
               accent_soft=t("accent_soft"), sel=t("sel"), row_alt=t("row_alt"),
               r=R_FIELD, h=H_FIELD - 2)
