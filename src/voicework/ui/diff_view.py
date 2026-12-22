"""行级 Diff 查看器（纯 QPainter 绘制，支持点击行走行内批注；颜色跟随主题）。"""
from __future__ import annotations

import re

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import QWidget

from . import theme as T

_LINE_H = 20
_PAD_X = 10
_GUTTER_W = 54

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


class DiffView(QWidget):
    """把 unified diff 文本画成行级视图；点某一行发出 lineClicked(file, line_no)。"""

    lineClicked = Signal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []
        self._max_w = 320
        self._empty_text = "暂无改动"
        self.setMouseTracking(True)
        self.setFont(T.qfont(12, 400, T.MONO))

    def set_empty_text(self, text: str) -> None:
        self._empty_text = text
        self.updateGeometry()
        self.update()

    def set_diff(self, diff_text: str, annotations: list | None = None) -> None:
        ann_map: dict[tuple[str, int], list[str]] = {}
        for a in annotations or []:
            try:
                key = (str(getattr(a, "file_path", "")), int(getattr(a, "line_no", 0)))
                ann_map.setdefault(key, []).append(str(getattr(a, "note", "")))
            except Exception:  # noqa: BLE001
                continue
        rows: list[dict] = []
        cur_file = ""
        new_no = 0
        old_no = 0
        seen_files: set[str] = set()
        for raw in (diff_text or "").splitlines():
            line = raw.rstrip("\r")
            if line.startswith("diff --git "):
                m = re.search(r" b/(.+)$", line)
                cur_file = m.group(1).strip() if m else cur_file
                old_no = new_no = 0
                continue
            if line.startswith("+++ "):
                p = line[4:].strip()
                if p != "/dev/null":
                    cur_file = p[2:] if p.startswith("b/") else p
                if cur_file and cur_file not in seen_files:
                    seen_files.add(cur_file)
                    rows.append({"kind": "file", "text": f"文件  {cur_file}", "file": "", "line": 0})
                continue
            if line.startswith("--- ") or line.startswith("index ") or line.startswith("new file mode") \
                    or line.startswith("deleted file mode") or line.startswith("similarity index") \
                    or line.startswith("old mode") or line.startswith("new mode") or line.startswith("Binary files"):
                continue
            m = _HUNK_RE.match(line)
            if m:
                new_no = int(m.group(1))
                rows.append({"kind": "hunk", "text": line, "file": "", "line": 0})
                continue
            if line.startswith("\\ No newline"):
                continue
            if line.startswith("+"):
                rows.append({"kind": "add", "text": line, "file": cur_file, "line": new_no})
                for note in ann_map.get((cur_file, new_no), []):
                    rows.append({"kind": "note", "text": f"批注  {note}", "file": cur_file, "line": new_no})
                new_no += 1
            elif line.startswith("-"):
                rows.append({"kind": "del", "text": line, "file": cur_file, "line": max(new_no - 1, 0)})
                old_no += 1
            elif line.startswith(" "):
                rows.append({"kind": "ctx", "text": line, "file": cur_file, "line": new_no})
                old_no += 1
                new_no += 1
            else:
                # 未识别的行（如手工拼接的新文件 hunk 之外内容）忽略
                continue
        self._rows = rows
        metrics = QFontMetrics(self.font())
        max_w = 320
        for r in rows:
            max_w = max(max_w, metrics.horizontalAdvance(r["text"]) + _GUTTER_W + _PAD_X * 2 + 20)
        self._max_w = min(max_w, 2400)
        self.updateGeometry()
        self.resize(self._max_w, max(len(rows), 1) * _LINE_H)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._max_w, max(len(self._rows), 1) * _LINE_H + 8)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def _row_at(self, y: int) -> dict | None:
        idx = y // _LINE_H
        if 0 <= idx < len(self._rows):
            return self._rows[idx]
        return None

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            row = self._row_at(int(event.position().y()))
            if row and row.get("file") and row.get("line"):
                self.lineClicked.emit(str(row["file"]), int(row["line"]))
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.fillRect(self.rect(), QColor(T.BG))
        if not self._rows:
            p.setPen(QColor(T.TEXT_3))
            p.setFont(T.qfont(13, 400, T.SANS))
            p.drawText(24, 32, self._empty_text)
            p.end()
            return
        h = self.height()
        p.setFont(self.font())
        y = 0
        for r in self._rows:
            if y > event.rect().bottom() + _LINE_H:
                break
            kind = r["kind"]
            text = r["text"]
            if kind == "file":
                p.fillRect(0, y, self.width(), _LINE_H, QColor(T.BG_SUBTLE))
                p.setPen(QColor(T.TEXT))
                p.setFont(T.qfont(12, 600, T.MONO))
                p.drawText(_PAD_X, y + 14, text)
                p.setFont(self.font())
            elif kind == "hunk":
                p.fillRect(0, y, self.width(), _LINE_H, QColor(T.BG_SUBTLE))
                p.setPen(QColor(T.TEXT_3))
                p.drawText(_PAD_X, y + 14, text)
            elif kind == "add":
                p.fillRect(0, y, self.width(), _LINE_H, QColor(T.ADD_BG))
                p.setPen(QColor(T.TEXT_3))
                p.drawText(4, y + 14, str(r["line"]))
                p.setPen(QColor(T.ADD_FG))
                p.drawText(_GUTTER_W, y + 14, text)
            elif kind == "del":
                p.fillRect(0, y, self.width(), _LINE_H, QColor(T.DEL_BG))
                p.setPen(QColor(T.TEXT_3))
                p.drawText(4, y + 14, " ")
                p.setPen(QColor(T.DEL_FG))
                p.drawText(_GUTTER_W, y + 14, text)
            elif kind == "note":
                p.fillRect(0, y, self.width(), _LINE_H, QColor(T.BG))
                p.setPen(QColor(T.ACCENT))
                p.drawText(_GUTTER_W, y + 14, text)
            else:
                p.setPen(QColor(T.TEXT_3))
                p.drawText(4, y + 14, str(r["line"]) if r.get("line") else " ")
                p.setPen(QColor(T.TEXT_2))
                p.drawText(_GUTTER_W, y + 14, text)
            y += _LINE_H
        if y < h:
            p.fillRect(0, y, self.width(), h - y, QColor(T.BG))
        p.end()
