# -*- coding: utf-8 -*-
"""基础控件：圆角卡片、按钮、开关、分段控件、进度条、侧边栏、页面骨架。

共同点：
- 颜色全部取自 :mod:`theme`，并实现 ``restyle()``，切换主题时由 Theme 统一刷新。
- 圆角用 QPainter 自绘；阴影用 QGraphicsDropShadowEffect；过渡用 QPropertyAnimation。
"""
import time

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer, Signal, Property
from PySide6.QtGui import QColor, QCursor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QFrame, QGraphicsDropShadowEffect,
                               QHBoxLayout, QLabel, QLayout, QLineEdit, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QTreeWidget,
                               QVBoxLayout, QWidget)

from .theme import (F_BODY, F_MONO, F_SECTION, F_SMALL, F_TITLE, GAP, H_BTN, PAD_CARD, R_BTN, R_CARD, font,
                    theme)


def hrow(*items, spacing=8, stretch=True):
    """横向排一行：字符串会变成次级说明文字，None 表示撑开的空位。"""
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(0, 0, 0, 0)
    for it in items:
        if it is None:
            lay.addStretch(1)
        elif isinstance(it, str):
            lay.addWidget(Txt(it, "secondary"))
        elif isinstance(it, QLayout):
            lay.addLayout(it)
        else:
            lay.addWidget(it)
    if stretch:
        lay.addStretch(1)
    return lay


class Txt(QLabel):
    """带语义颜色的文字。role 是主题里的颜色名。"""

    def __init__(self, text="", role="fg", size=F_BODY, weight=QFont.Weight.Normal, parent=None):
        super().__init__(text, parent)
        self._role, self._size, self._weight = role, size, weight
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.restyle()
        theme.register(self)

    def set_role(self, role):
        self._role = role
        self.restyle()

    def restyle(self):
        self.setFont(font(self._size, self._weight))
        self.setStyleSheet("color:%s;background:transparent;" % theme.s(self._role))


class Hint(Txt):
    def __init__(self, text, parent=None):
        super().__init__(text, "tertiary", F_SMALL, parent=parent)


class HLine(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(1)
        self.restyle()
        theme.register(self)

    def restyle(self):
        self.setStyleSheet("background:%s;border:none;" % theme.s("card_border"))


class PillButton(QPushButton):
    """圆角按钮，悬停 / 按下有颜色过渡。

    variant：primary（强调色实心，一组操作里只放一个）/ normal（描边）/
    ghost（无底）/ danger（红字，破坏性操作）。size="small" 用于紧凑的行内按钮。
    """
    _PAD = 14

    def __init__(self, text, variant="normal", size=None, parent=None, tip="", clicked=None):
        super().__init__(text, parent)
        self._variant, self._size = variant, size
        self._hover = 0.0
        self._press = 0.0
        self._on = True
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFlat(True)
        self._fit()
        self._ha = QPropertyAnimation(self, b"hover", self)
        self._ha.setDuration(140)
        self._ha.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._pa = QPropertyAnimation(self, b"press", self)
        self._pa.setDuration(90)
        if tip:
            self.setToolTip(tip)
        if clicked is not None:
            self.clicked.connect(clicked)
        theme.register(self)

    def _get_hover(self):
        return self._hover

    def _set_hover(self, v):
        self._hover = v
        self.update()

    hover = Property(float, _get_hover, _set_hover)

    def _get_press(self):
        return self._press

    def _set_press(self, v):
        self._press = v
        self.update()

    press = Property(float, _get_press, _set_press)

    def _fit(self):
        small = self._size == "small"
        self.setFont(font(F_SMALL if small else F_BODY))
        pad = 10 if small else self._PAD
        self.setFixedHeight(26 if small else H_BTN)
        self.setMinimumWidth(self.fontMetrics().horizontalAdvance(self.text()) + pad * 2)

    def setText(self, text):
        super().setText(text)
        self._fit()

    def setEnabled(self, on):
        super().setEnabled(on)
        self._on = on
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor if on else Qt.CursorShape.ArrowCursor))
        self.update()

    def set_variant(self, variant):
        self._variant = variant
        self.update()

    def restyle(self):
        self.update()

    def enterEvent(self, e):
        self._anim(self._ha, 1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._anim(self._ha, 0.0)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        self._anim(self._pa, 1.0)
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._anim(self._pa, 0.0)
        super().mouseReleaseEvent(e)

    @staticmethod
    def _anim(a, end):
        a.stop()
        a.setStartValue(a.currentValue() if a.state() else a.endValue())
        a.setEndValue(end)
        a.start()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if not self._on:
            p.setOpacity(0.45)
        v = self._variant
        if v == "primary":
            bg = theme.mix("accent", "accent_hov", self._hover)
            if self._press > 0:
                bg = QColor(bg).darker(112)
            fg, pen = theme("accent_fg"), QPen(bg, 1)
            p.setPen(pen)
            p.setBrush(bg)
        elif v == "danger":
            bg = theme.mix("control", "control_hov", self._hover)
            fg, pen = theme("danger"), QPen(theme("border"), 1)
            p.setPen(pen)
            p.setBrush(bg)
        elif v == "ghost":
            bg = theme.mix("card", "control", self._hover)
            fg = theme("fg" if self._hover > 0.5 else "secondary")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
        else:
            bg = theme.mix("control", "control_hov", self._hover)
            if self._press > 0:
                bg = QColor(bg).darker(106)
            fg, pen = theme("fg"), QPen(theme("border"), 1)
            p.setPen(pen)
            p.setBrush(bg)
        p.drawRoundedRect(r, R_BTN, R_BTN)

        p.setPen(fg)
        p.setFont(self.font())
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())
        # 键盘焦点环
        if self.hasFocus():
            c = theme("accent")
            c.setAlpha(130)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(c, 3))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(-1.5, -1.5, 1.5, 1.5), R_BTN + 1.5, R_BTN + 1.5)


class Field(QLineEdit):
    """圆角输入框（外观由全局样式表负责）。width 为 None 时自适应。"""

    def __init__(self, text="", width=None, placeholder="", parent=None):
        super().__init__(text, parent)
        self.setFont(font(F_BODY))
        self.setFixedHeight(H_BTN)
        if width:
            self.setFixedWidth(width)
        if placeholder:
            self.setPlaceholderText(placeholder)


class Combo(QComboBox):
    def __init__(self, items, current=None, width=None, editable=False, parent=None):
        super().__init__(parent)
        self.setFont(font(F_BODY))
        self.setFixedHeight(H_BTN)
        self.addItems(items)
        if current is not None:
            self.setCurrentText(current)
        if not editable:
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if width:
            self.setFixedWidth(width)


class ToggleSwitch(QWidget):
    """拨动开关（替代勾选框）。"""

    toggled = Signal(bool)

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self._checked = checked
        self._pos = 1.0 if checked else 0.0
        self.setFixedSize(38, 21)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # 动画属性不能叫 pos：那会命中 QWidget 自带的 pos 属性，圆点不会跟着动
        self._an = QPropertyAnimation(self, b"knob", self)
        self._an.setDuration(170)
        self._an.setEasingCurve(QEasingCurve.Type.OutCubic)
        theme.register(self)

    def _get(self):
        return self._pos

    def _set(self, v):
        self._pos = v
        self.update()

    knob = Property(float, _get, _set)

    def isChecked(self):
        return self._checked

    def setChecked(self, on):
        self._checked = bool(on)
        self._an.stop()
        self._an.setStartValue(self._pos)
        self._an.setEndValue(1.0 if on else 0.0)
        self._an.start()

    def mousePressEvent(self, _):
        self.toggle()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.toggle()
        else:
            super().keyPressEvent(e)

    def toggle(self):
        self.setChecked(not self._checked)
        self.toggled.emit(self._checked)

    def restyle(self):
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.mix("border", "accent", self._pos))
        p.drawRoundedRect(QRectF(self.rect()), 10.5, 10.5)
        x = 2.5 + self._pos * 17
        p.setBrush(QColor(0, 0, 0, 40))
        p.drawEllipse(QRectF(x, 3.5, 16, 16))
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(x, 2.5, 16, 16))


class Toggle(QWidget):
    """带文字的开关，用法对齐勾选框：isChecked() / setChecked()。"""

    toggled = Signal(bool)

    def __init__(self, text, checked=False, parent=None):
        super().__init__(parent)
        self._sw = ToggleSwitch(checked)
        self._sw.toggled.connect(self.toggled)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(7)
        self._label = Txt(text, "fg")
        lay.addWidget(self._sw)
        lay.addWidget(self._label)
        lay.addStretch(1)

    def isChecked(self):
        return self._sw.isChecked()

    def setChecked(self, on):
        self._sw.setChecked(on)


class Segmented(QWidget):
    """分段控件：选中底块滑动。"""

    changed = Signal(int)

    def __init__(self, items, current=0, parent=None):
        super().__init__(parent)
        self._items = items
        self._cur = current
        self._pos = float(current)
        self.setFixedHeight(H_BTN)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)
        self._btns = []
        for i, t in enumerate(items):
            b = QPushButton(t)
            b.setFont(font(F_SMALL))
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, idx=i: self.select(idx))
            lay.addWidget(b)
            self._btns.append(b)
        # 动画属性不能叫 pos：那会命中 QWidget 自带的 pos 属性，滑块不会跟着动
        self._an = QPropertyAnimation(self, b"segPos", self)
        self._an.setDuration(200)
        self._an.setEasingCurve(QEasingCurve.Type.OutCubic)
        theme.register(self)
        self.restyle()

    def _get(self):
        return self._pos

    def _set(self, v):
        self._pos = v
        self.update()

    segPos = Property(float, _get, _set)

    def current(self):
        return self._cur

    def select(self, i, emit=True):
        self._cur = i
        self._an.stop()
        self._an.setStartValue(self._pos)
        self._an.setEndValue(float(i))
        self._an.start()
        if emit:
            self.changed.emit(i)

    def restyle(self):
        for i, b in enumerate(self._btns):
            b.setStyleSheet("QPushButton{background:transparent;border:none;padding:0 14px;color:%s;}"
                             % theme.s("fg" if i == self._cur else "secondary"))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(theme("border"), 1))
        p.setBrush(theme("control"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), R_BTN, R_BTN)
        seg = (self.width() - 4) / len(self._items)
        p.setPen(QPen(theme("card_border"), 1))
        p.setBrush(theme("card"))
        p.drawRoundedRect(QRectF(2 + self._pos * seg, 2, seg, self.height() - 4), R_BTN - 2, R_BTN - 2)


class PillProgress(QWidget):
    """圆角进度条。总量未知时走不确定动画（左右滑动的短条）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._v = 0.0
        self._ind = False
        self._phase = 0.0
        self.setFixedHeight(6)
        self._an = QPropertyAnimation(self, b"value", self)
        self._an.setDuration(220)
        self._an.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._tick = QTimer(self)
        self._tick.setInterval(30)
        self._tick.timeout.connect(self._advance)
        theme.register(self)

    def _get(self):
        return self._v

    def _set(self, v):
        self._v = v
        self.update()

    value = Property(float, _get, _set)

    def set_indeterminate(self, on):
        if on == self._ind:
            return
        self._ind = on
        if on:
            self._tick.start()
        else:
            self._tick.stop()
        self.update()

    def set_value(self, cur, total):
        if total <= 0:
            self.set_indeterminate(True)
            return
        self.set_indeterminate(False)
        self._an.stop()
        self._an.setStartValue(self._v)
        self._an.setEndValue(max(0.0, min(1.0, cur / float(total))))
        self._an.start()

    def _advance(self):
        self._phase = (self._phase + 0.035) % 1.0
        self.update()

    def restyle(self):
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme("control_hov"))
        p.drawRoundedRect(QRectF(self.rect()), 3, 3)
        if self._ind:
            w = max(40.0, self.width() * 0.28)
            x = (self.width() + w) * self._phase - w
            p.setBrush(theme("accent"))
            p.drawRoundedRect(QRectF(x, 0, w, self.height()), 3, 3)
        elif self._v > 0.003:
            p.setBrush(theme("accent"))
            p.drawRoundedRect(QRectF(0, 0, max(6.0, self.width() * self._v), self.height()), 3, 3)


class ProgressRow(QWidget):
    """一行实时进度：进度条 + 文字。空闲时整行隐藏（进度指示是瞬态的）。"""

    def __init__(self, key, parent=None):
        super().__init__(parent)
        self._key = key
        self._seq = -1
        self.bar = PillProgress()
        self.label = Txt("", "secondary", F_SMALL)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(self.bar, 1)
        lay.addWidget(self.label)
        self.hide()

    def render(self, st):
        seq = st.get("seq", 0)
        changed = seq != self._seq
        self._seq = seq
        phase = st.get("phase", "idle")
        if phase == "idle":
            self.hide()
            return
        self.show()
        cur, total = st.get("cur", 0), st.get("total", 0)
        t0 = st.get("t0") or 0
        elapsed = (time.time() - t0) if t0 else 0
        if phase == "done":
            if changed:
                self.bar.set_value(total or 1, total or 1)
                msg = st.get("done") or "完成"
                if elapsed:
                    msg += " · 耗时 " + fmt_dur(elapsed)
                self.label.setText(msg)
            return
        if changed:
            self.bar.set_value(cur, total)
        parts = []
        if st.get("text"):
            parts.append(st["text"])
        if total > 0:
            parts.append("{}/{}".format(cur, total))
        parts.append("已用 " + fmt_dur(elapsed))
        self.label.setText(" · ".join(parts))


def fmt_dur(sec):
    sec = int(sec)
    if sec < 60:
        return "{}s".format(sec)
    if sec < 3600:
        return "{}m{:02d}s".format(sec // 60, sec % 60)
    return "{}h{:02d}m".format(sec // 3600, sec % 3600 // 60)


class ShadowCard(QFrame):
    """圆角卡片：1px 描边 + 柔和投影，可带标题与副标题。"""

    def __init__(self, title="", sub="", parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(PAD_CARD, PAD_CARD - 2, PAD_CARD, PAD_CARD)
        outer.setSpacing(0)
        self._sub = None
        if title:
            head = QHBoxLayout()
            head.setSpacing(8)
            head.setContentsMargins(0, 0, 0, 12)
            tick = QFrame()
            tick.setFixedSize(3, 14)
            tick.setObjectName("tick")
            tick.setStyleSheet("background:%s;border-radius:1.5px;border:none;" % theme.s("accent"))
            self._tick = tick
            head.addWidget(tick)
            head.addWidget(Txt(title, "fg", F_SECTION, QFont.Weight.DemiBold))
            head.addSpacing(6)
            if sub:
                self._sub = Txt(sub, "secondary", F_SMALL)
                head.addWidget(self._sub, 1)
            else:
                head.addStretch(1)
            outer.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(GAP)
        outer.addLayout(self.body)
        eff = QGraphicsDropShadowEffect(self)
        eff.setBlurRadius(24)
        eff.setOffset(0, 5)
        self._shadow = eff
        self.setGraphicsEffect(eff)
        theme.register(self)
        self.restyle()

    def restyle(self):
        self._shadow.setColor(QColor(*theme.data["shadow"]))
        if getattr(self, "_tick", None) is not None:
            self._tick.setStyleSheet("background:%s;border-radius:1.5px;border:none;" % theme.s("accent"))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(theme("card_border"), 1))
        p.setBrush(theme("card"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), R_CARD, R_CARD)


def shadow_margins():
    """给放了阴影卡片的外层布局留出投影空间"""
    return (10, 8, 10, 12)


class MonoView(QPlainTextEdit):
    """只读的等宽文本区（结果、日志）。"""

    def __init__(self, placeholder="", mono=True, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFont(font(F_MONO, mono=mono))
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._placeholder = placeholder
        self._pp = None
        theme.register(self)
        self.textChanged.connect(self._refresh)
        self._refresh()

    def setPlaceholder(self, text):
        self._placeholder = text
        self._refresh()

    def _refresh(self):
        """空内容时在视口左上角显示提示；已有内容时移除。"""
        if self._pp is not None:
            self._pp.deleteLater()
            self._pp = None
        if self._placeholder and self.toPlainText() == "":
            self._pp = Txt(self._placeholder, "tertiary", F_BODY, parent=self.viewport())
            self._pp.setWordWrap(True)
            self._place_pp()
            self._pp.show()

    def _place_pp(self):
        if self._pp is not None:
            # 提示文字占满视口宽度，长句子按视口宽度换行
            self._pp.setFixedWidth(max(160, self.viewport().width() - 24))
            self._pp.adjustSize()
            self._pp.move(12, 10)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_pp()

    def set_text(self, text):
        self.setPlainText(text)

    def append(self, text):
        self.insertPlainText(text)

    def append_line(self, line):
        self.append(line + "\n")
        sb = self.verticalScrollBar()
        sb.setValue(sb.maximum())


class Tree(QTreeWidget):
    """带圆角边框的表格，列宽按内容给初值。"""

    def __init__(self, columns, widths=None, stretch_last=False, parent=None):
        super().__init__(parent)
        self.setColumnCount(len(columns))
        self.setHeaderLabels(columns)
        self.setAlternatingRowColors(True)
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setFont(font(F_BODY))
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for i, w in enumerate(widths or []):
            self.setColumnWidth(i, w)
        if stretch_last:
            self.header().setStretchLastSection(True)
        self.header().setHighlightSections(False)

    def set_row_color(self, item, role):
        for c in range(item.columnCount()):
            item.setForeground(c, theme(role))


class Toast(QLabel):
    """窗口底部的轻提示，几秒后自动消失。"""

    def __init__(self, parent):
        super().__init__(parent)
        self._t = QTimer(self)
        self._t.setSingleShot(True)
        self._t.timeout.connect(self.hide)
        self.hide()

    def show_text(self, text, ms=2600):
        self.setText(text)
        self.setFont(font(F_BODY))
        self.setStyleSheet("background:%s;color:%s;border:1px solid %s;border-radius:10px;"
                           "padding:8px 16px;" % (theme.s("card"), theme.s("fg"), theme.s("card_border")))
        self.adjustSize()
        pw = self.parentWidget().width()
        self.move((pw - self.width()) // 2, self.parentWidget().height() - self.height() - 74)
        self.show()
        self.raise_()
        self._t.start(ms)


# ============================================================
#  对话框
# ============================================================
def ask_yesno(parent, title, text, danger=False):
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    yes, no = box.addButton("确定", QMessageBox.ButtonRole.AcceptRole), box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(no)
    box.setIcon(QMessageBox.Icon.Warning if danger else QMessageBox.Icon.Question)
    box.exec()
    return box.clickedButton() is yes


def show_error(parent, title, text):
    QMessageBox.critical(parent, title, text)


def show_info(parent, title, text):
    QMessageBox.information(parent, title, text)


def pick_open(parent, title, filters="所有文件 (*)"):
    path, _ = QFileDialog.getOpenFileName(parent, title, "", filters)
    return path


def pick_dir(parent, title="选择目录"):
    path = QFileDialog.getExistingDirectory(parent, title)
    return path.replace("/", "\\") + "\\" if path else ""


def pick_save(parent, title, default_name, filters="文本文件 (*.txt)"):
    path, _ = QFileDialog.getSaveFileName(parent, title, default_name, filters)
    return path


# ============================================================
#  侧边栏
# ============================================================
class SideNavItem(QWidget):
    clicked = Signal(str)

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self._name = name
        self._active = False
        self._hover = 0.0
        self.setFixedHeight(34)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._an = QPropertyAnimation(self, b"hover", self)
        self._an.setDuration(130)
        theme.register(self)

    def _get(self):
        return self._hover

    def _set(self, v):
        self._hover = v
        self.update()

    hover = Property(float, _get, _set)

    def set_active(self, on):
        self._active = on
        self.update()

    def restyle(self):
        self.update()

    def enterEvent(self, e):
        self._an.stop()
        self._an.setStartValue(self._hover)
        self._an.setEndValue(1.0)
        self._an.start()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._an.stop()
        self._an.setStartValue(self._hover)
        self._an.setEndValue(0.0)
        self._an.start()
        super().leaveEvent(e)

    def mousePressEvent(self, _):
        self.clicked.emit(self._name)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit(self._name)
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(10, 1, -8, -1)
        if self._active:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme("accent_soft"))
            p.drawRoundedRect(r, R_BTN, R_BTN)
            p.setBrush(theme("accent"))
            p.drawRoundedRect(QRectF(10, 9, 3, self.height() - 18), 1.5, 1.5)
        elif self._hover > 0.01:
            c = theme("fg")
            c.setAlpha(int(16 * self._hover))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(r, R_BTN, R_BTN)
        if self.hasFocus():
            c = theme("accent")
            c.setAlpha(120)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(c, 2))
            p.drawRoundedRect(r, R_BTN, R_BTN)
        p.setFont(font(F_BODY, QFont.Weight.DemiBold if self._active else QFont.Weight.Normal))
        p.setPen(theme("fg" if self._active else "secondary"))
        p.drawText(QRectF(24, 0, self.width() - 32, self.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._name)


class SideNav(QWidget):
    """左侧导航：品牌 + 分组 + 页面项。"""

    selected = Signal(str)

    def __init__(self, meta, parent=None):
        super().__init__(parent)
        self.setFixedWidth(200)
        self._items = {}
        self._group_labels = []
        self._meta = meta
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 16, 0, 10)
        lay.setSpacing(0)
        brand = Txt("syaA 工具箱", "fg", 14, QFont.Weight.DemiBold)
        brand.setContentsMargins(24, 6, 0, 14)
        lay.addWidget(brand)
        last = None
        for name, (group, _desc) in meta.items():
            if group != last:
                lay.addSpacing(12 if last is None else 14)
                g = Txt(group, "tertiary", F_SMALL, QFont.Weight.DemiBold)
                g.setContentsMargins(24, 0, 0, 4)
                g.setFixedHeight(22)
                lay.addWidget(g)
                last = group
            it = SideNavItem(name)
            it.clicked.connect(self._click)
            lay.addWidget(it)
            self._items[name] = it
        lay.addStretch(1)
        self._foot = Txt("v2 · PySide6", "tertiary", F_SMALL)
        self._foot.setContentsMargins(24, 0, 0, 0)
        lay.addWidget(self._foot)

    def _click(self, name):
        self.select(name)
        self.selected.emit(name)

    def select(self, name):
        for n, it in self._items.items():
            it.set_active(n == name)
            if n != name:
                it.clearFocus()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), theme("sidebar"))
        p.setPen(theme("card_border"))
        p.drawLine(self.width() - 1, 0, self.width() - 1, self.height())


# ============================================================
#  页面骨架
# ============================================================
class PageBase(QWidget):
    """页头（标题 + 一句话说明）+ 可滚动的卡片区域。"""

    def __init__(self, title, desc, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.title, self.desc = title, desc
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 14)
        lay.setSpacing(0)
        head = QVBoxLayout()
        head.setSpacing(4)
        self._title = Txt(title, "fg", F_TITLE, QFont.Weight.DemiBold)
        head.addWidget(self._title)
        self._ul = QFrame()
        self._ul.setFixedSize(30, 3)
        head.addWidget(self._ul, 0, Qt.AlignmentFlag.AlignLeft)
        head.addSpacing(4)
        self._desc = Txt(desc, "secondary", F_BODY)
        head.addWidget(self._desc)
        lay.addLayout(head)
        lay.addSpacing(16)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.body = QVBoxLayout(holder)
        m = shadow_margins()
        self.body.setContentsMargins(m[0], m[1], m[2] + 2, m[3])
        self.body.setSpacing(14)
        self.scroll.setWidget(holder)
        lay.addWidget(self.scroll, 1)
        theme.register(self)
        self._restyle_header()     # 构建期间只刷新页头：子类的 restyle 依赖还没建好的控件

    def add(self, widget):
        self.body.addWidget(widget)
        return widget

    def add_stretch(self):
        self.body.addStretch(1)

    def _restyle_header(self):
        self._ul.setStyleSheet("background:%s;border-radius:1.5px;border:none;" % theme.s("accent"))

    def restyle(self):
        self._restyle_header()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), theme("bg"))

