"""Persistent event journal and desktop viewer."""

import csv
import sqlite3
from contextlib import closing

from qtpy import QtWidgets as W

from appearance import action, card, controls, text
from pages import heading, warn


class Journal:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path, timeout=0.25)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY, stamp TEXT, source TEXT, category TEXT, detail TEXT)""")
            self._prune(db)

    @staticmethod
    def _prune(db):
        db.execute("DELETE FROM events WHERE id <= (SELECT MAX(id)-50000 FROM events)")

    def append(self, stamp, source, category, detail):
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            event = db.execute("INSERT INTO events(stamp, source, category, detail) VALUES (?, ?, ?, ?)",
                               (stamp, source, category, detail))
            if event.lastrowid % 256 == 0:
                self._prune(db)

    def query(self, category, search, limit=-1):
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db:
            return db.execute("""SELECT stamp, source, category, detail FROM events
                WHERE (? = '' OR category = ?) AND (INSTR(source || category || detail, ?) > 0 OR ? = '')
                ORDER BY id DESC LIMIT ?""", (category, category, search, search, limit)).fetchall()


class LogPage(W.QWidget):
    def __init__(self, journal, error=""):
        super().__init__()
        self.journal = journal
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(heading("运行日志", "记录连接、操作、指令返回、工况反馈和异常。"))
        panel, body = card()
        self.category = W.QComboBox()
        for category in ("全部类别", "系统", "通信", "设备", "指令", "执行", "反馈", "异常", "桥接"):
            self.category.addItem(category, category)
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("搜索设备、指令、错误码")
        self.export = action("导出 CSV", self._export)
        body.addLayout(controls(self.category, self.search, self.export))
        self.status = text(error or "最近 500 条匹配记录 · 导出包含全部匹配结果", "muted")
        self.status.setWordWrap(True)
        body.addWidget(self.status)
        self.table = W.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(("本地时间", "数据源", "类别", "事件详情"))
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, W.QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, W.QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, W.QHeaderView.ResizeToContents)
        header.setStretchLastSection(True)
        self.table.setMinimumHeight(410)
        body.addWidget(self.table, 1)
        layout.addWidget(panel, 1)
        self.category.currentIndexChanged.connect(self.refresh)
        self.search.textChanged.connect(self.refresh)
        self.export.setEnabled(journal is not None)

    def _filter(self):
        return self.category.currentData() if self.category.currentIndex() else "", self.search.text().strip()

    def refresh(self):
        if self.journal is None:
            return
        try:
            rows = list(self.journal.query(*self._filter(), limit=500))
        except sqlite3.Error as exc:
            self.status.setText(f"日志读取失败：{exc}")
            return
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(rows))
        for index, values in enumerate(rows):
            for column, value in enumerate(values):
                if column == 0:
                    value = value[:19].replace("T", " ")
                item = W.QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(index, column, item)
        self.table.setUpdatesEnabled(True)

    def _export(self):
        path, _ = W.QFileDialog.getSaveFileName(self, "导出运行日志", "Go2-运行日志.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as file:
                writer = csv.writer(file)
                writer.writerow(("时间", "数据源", "类别", "详情"))
                for row in self.journal.query(*self._filter()):
                    writer.writerow(["'" + value if value.startswith(("=", "+", "-", "@")) else value
                                     for value in row])
        except (OSError, sqlite3.Error) as exc:
            warn(self, "日志导出失败", str(exc))
