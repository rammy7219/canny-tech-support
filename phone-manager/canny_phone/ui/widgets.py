"""Shared pieces: tables, formatting and the look of the app."""

from datetime import datetime

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QLabel, QPushButton, QTableView

STYLE = """
QWidget { font-size: 13px; color: #12233d; }
QMainWindow, QTabWidget::pane, QStackedWidget, QDialog, QMessageBox { background: #f5f7fb; }
#sidebar { background: #0b1f3a; }
#sidebar QLabel { color: #c9d5e8; }
#sidebar #brand { color: white; font-size: 17px; font-weight: 700; }
#devices { background: transparent; border: none; color: white; outline: none; }
#devices::item { padding: 10px; border-radius: 8px; margin: 2px 0; color: white; }
#devices::item:selected { background: #f5a623; color: #0b1f3a; }
QTabWidget::pane { border: none; }
QTabBar::tab { padding: 9px 16px; background: transparent; color: #4a5b76; border-bottom: 3px solid transparent; }
QTabBar::tab:selected { color: #0b1f3a; font-weight: 600; border-bottom-color: #f5a623; }
QPushButton { background: white; border: 1px solid #b9c4d6; border-radius: 6px; padding: 7px 14px; }
QPushButton:hover { border-color: #0b1f3a; }
QPushButton:focus { border: 2px solid #1d5fbf; }
QPushButton:disabled { color: #8290a6; background: #edf0f5; border-color: #d8deea; }
QPushButton#primary { background: #0b1f3a; color: white; border-color: #0b1f3a; font-weight: 600; }
QPushButton#primary:disabled { background: #a5b0c2; border-color: #a5b0c2; color: white; }
QPushButton#danger { color: #a8201a; border-color: #d9a3a0; }
QPushButton#danger:disabled { color: #c39b99; border-color: #e4d5d4; }
QLineEdit { background: white; border: 1px solid #b9c4d6; border-radius: 6px; padding: 6px 8px; }
QTableView, QListWidget, QPlainTextEdit { background: white; border: 1px solid #d8deea; border-radius: 6px;
    selection-background-color: #dbe7fb; selection-color: #12233d; alternate-background-color: #f8fafd; }
QTableView::item { padding: 0 4px; }
QListWidget::item { padding: 5px; }
QHeaderView::section { background: #e8ecf3; border: none; border-right: 1px solid #d3dae6; padding: 6px; font-weight: 600; }
QProgressBar { border: none; border-radius: 5px; background: #dfe5ef; height: 10px; text-align: center; }
QProgressBar::chunk { background: #f5a623; border-radius: 5px; }
#heading { font-size: 20px; font-weight: 700; }
#hint { color: #4a5b76; }
#warning { background: #fff4dc; border: 1px solid #f0cf8c; border-radius: 6px; padding: 8px; }
"""


def size_text(size: int | None) -> str:
    if size is None:
        return "Unknown"
    value = float(size)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            return f"{value:.0f} {unit}" if unit in ("bytes", "KB") else f"{value:.1f} {unit}"
        value /= 1000


def date_text(date: datetime | None) -> str:
    return date.strftime("%d %b %Y, %H:%M") if date else ""


def duration_text(seconds: int) -> str:
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def button(text: str, action, name: str = "") -> QPushButton:
    result = QPushButton(text)
    result.setObjectName(name)
    result.clicked.connect(lambda: action())
    return result


def label(text: str = "", name: str = "") -> QLabel:
    result = QLabel(text)
    result.setObjectName(name)
    result.setTextFormat(Qt.TextFormat.PlainText)  # names and errors come from the phone
    result.setWordWrap(True)
    return result


class TableModel(QAbstractTableModel):
    """Rows are any objects; each column is (header, text function, sort function or None)."""

    def __init__(self, columns):
        super().__init__()
        self.columns = columns
        self.rows = []

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.columns[section][0]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            text = str(self.columns[index.column()][1](self.rows[index.row()]))
            if role == Qt.ItemDataRole.DisplayRole:
                return text.replace("\n", " ")
            return text[:800] if len(text) > 40 and "<" not in text else None  # tooltips would render HTML


class _Proxy(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.needle = ""
        self.only = None

    def filterAcceptsRow(self, row, parent):
        model = self.sourceModel()
        item = model.rows[row]
        if self.only and not self.only(item):
            return False
        return not self.needle or any(self.needle in str(c[1](item)).casefold() for c in model.columns)

    def lessThan(self, left, right):
        model = self.sourceModel()
        _, text, key = model.columns[left.column()]
        key = key or (lambda row: str(text(row)).casefold())
        return key(model.rows[left.row()]) < key(model.rows[right.row()])


class Table(QTableView):
    def __init__(self, columns, stretch: int, widths=()):
        super().__init__()
        self.model_ = TableModel(columns)
        self.proxy = _Proxy()
        self.proxy.setSourceModel(self.model_)
        self.setModel(self.proxy)
        self.setSortingEnabled(True)
        self.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(30)
        self.horizontalHeader().setHighlightSections(False)
        self.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for column, width in enumerate(widths):
            self.setColumnWidth(column, width)
        self.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)

    def set_rows(self, rows):
        self.model_.set_rows(rows)

    def refilter(self, needle="", only=None):
        self.proxy.beginFilterChange()
        self.proxy.needle, self.proxy.only = needle.strip().casefold(), only
        self.proxy.endFilterChange()

    def shown(self) -> list:
        return [self.model_.rows[self.proxy.mapToSource(self.proxy.index(r, 0)).row()]
                for r in range(self.proxy.rowCount())]

    def selected(self) -> list:
        return [self.model_.rows[self.proxy.mapToSource(i).row()] for i in self.selectionModel().selectedRows()]
