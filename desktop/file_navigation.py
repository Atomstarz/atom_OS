"""Navigation widgets for Atom Files. Never probe a bookmarked path while painting."""
from pathlib import Path

from PyQt5.QtCore import Qt, QSize
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton,
                             QShortcut, QSizePolicy, QStackedWidget, QStyledItemDelegate,
                             QStyle)

from identity import icon


class PlaceDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(40, 38)

    def paint(self, painter, option, index):
        # Let Qt paint selection, hover, and the keyboard focus indicator.
        symbol = index.data(Qt.UserRole + 1)
        compact = option.rect.width() < 80
        if not symbol and compact:
            return
        self.initStyleOption(option, index)
        label, option.text = option.text, ""
        option.widget.style().drawControl(QStyle.CE_ItemViewItem, option, painter, option.widget)
        palette = option.palette
        selected = option.state & QStyle.State_Selected
        color = palette.highlightedText().color() if selected else palette.text().color()
        painter.save()
        painter.setPen(color)
        rect = option.rect.adjusted(10, 0, -6, 0)
        if compact and symbol == "star":
            font = option.font
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(option.rect, Qt.AlignCenter, label[:2].upper())
        elif symbol:
            point = option.rect.center()
            x = point.x() - 8 if compact else rect.left()
            icon(symbol, color.name()).paint(painter, x, point.y()-8, 18, 18)
            rect.adjust(28, 0, 0, 0)
        else:
            font = option.font
            font.setPixelSize(11)
            font.setBold(True)
            painter.setFont(font)
            painter.setOpacity(.75)
        if not compact:
            text = painter.fontMetrics().elidedText(label, Qt.ElideRight, rect.width())
            painter.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.restore()


class EntryDelegate(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        model = index.model()
        column = index.column()
        if column == 0 and model.isDir(index) and not model.fileInfo(index).isSymLink():
            color = option.widget.palette().highlightedText().color()
            option.icon = icon("folder", color.name())
        elif column == 2:
            info = model.fileInfo(index)
            if info.isSymLink():
                option.text = "Ссылка"
            elif info.isDir():
                option.text = "Папка"
            else:
                option.text = info.suffix()[:10].upper() or "Файл"
        elif column == 3:
            option.text = model.lastModified(index).toString("dd.MM.yyyy  HH:mm")


class PathEdit(QLineEdit):
    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() != Qt.PopupFocusReason:
            self.parentWidget().reset()


class Location(QStackedWidget):
    """Show up to three path components, plus a menu for omitted ancestors."""
    def __init__(self, enter, go, cancel):
        super().__init__()
        self.go = go
        self.current = None
        self.setMinimumWidth(75)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.bar = QFrame()
        self.bar.setObjectName("crumbs")
        self.addWidget(self.bar)
        self.edit = PathEdit()
        self.edit.setAccessibleName("Текущая папка")
        self.edit.returnPressed.connect(enter)
        self.addWidget(self.edit)
        QShortcut(QKeySequence(Qt.Key_Escape), self.edit, activated=cancel).setContext(Qt.WidgetShortcut)
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(3, 0, 3, 0)
        row.setSpacing(0)
        self.more = self.button()
        self.more.setText("…")
        self.more.setToolTip("Все родительские папки")
        self.more.setAccessibleName(self.more.toolTip())
        self.more.clicked.connect(self.parents_menu)
        row.addWidget(self.more)
        self.parts = []
        for i in range(3):
            sep = QLabel("›")
            sep.setObjectName("dim")
            row.addWidget(sep)
            button = self.button()
            button.clicked.connect(lambda _, n=i: self.visit(n))
            row.addWidget(button, int(i == 2))
            self.parts.append((sep, button))

    @staticmethod
    def button():
        button = QPushButton()
        button.setObjectName("crumb")
        button.setMinimumWidth(0)
        return button

    def visit(self, n):
        if n == 2:
            self.begin()
        else:
            self.go(self.current.parents[1-n])

    def parents_menu(self):
        menu = QMenu(self)
        for folder in self.current.parents:
            title = menu.fontMetrics().elidedText(str(folder), Qt.ElideMiddle, 320)
            menu.addAction(title.replace("&", "&&")).triggered.connect(
                lambda _, path=folder: self.go(path))
        menu.exec_(self.more.mapToGlobal(self.more.rect().bottomLeft()))
        menu.deleteLater()

    def begin(self):
        self.setCurrentWidget(self.edit)
        self.edit.setFocus()
        self.edit.selectAll()

    def reset(self):
        self.edit.setText(str(self.current))
        self.setCurrentWidget(self.bar)

    def show_path(self, folder):
        if self.current != folder:
            self.current = folder
            self.arrange()
        self.reset()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.current:
            self.arrange()

    def arrange(self):
        # Keep the leaf available even on a small tiled desktop.
        home = Path.home()
        chain = [self.current]
        while len(chain) < 3 and chain[-1] not in (home, chain[-1].parent):
            chain.append(chain[-1].parent)
        width = self.width() - 12
        if chain[-1] != chain[-1].parent:
            width -= 32
        while len(chain) > 1 and width < 100 * len(chain):
            chain.pop()
        self.more.setVisible(chain[-1] != chain[-1].parent)
        for i, (sep, button) in enumerate(self.parts):
            visible = i >= 3 - len(chain)
            button.setVisible(visible)
            sep.setVisible(visible and (i > 3-len(chain) or not self.more.isHidden()))
            if visible:
                part = chain[2-i]
                name = "Домой" if part == home else part.name or "/"
                label = button.fontMetrics().elidedText(name, Qt.ElideMiddle,
                                                         max(12, width // len(chain) - 23))
                button.setText(label.replace("&", "&&"))
                hint = "   ·   Изменить путь   Ctrl+L" if i == 2 else ""
                button.setToolTip(str(part) + hint)
                button.setAccessibleName(str(part) + hint)
