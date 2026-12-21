"""首次使用 / 设置页复用的模型配置向导（方向 F：米纸底、方角、墨线、朱红主按钮）。

填写 ASR、TTS、LLM、VLM 四类服务的 API Key、地址与模型名；
每类可选「预设」或「自定义接口」，保存后统一写入 .env 并同步 yaml provider。
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import settings_io as sio
from . import theme as T
from .f_widgets import GeomMark, ToggleSwitch
from .title_bar import FramelessDialog, WindowControls, hit_test_frameless, install_drag


def _label(text: str, px: int = 13, weight: int = 400, family: str = T.SANS,
           color: str = T.INK) -> QLabel:
    lb = QLabel(text)
    lb.setFont(T.qfont(px, weight, family))
    lb.setStyleSheet(f"color: {color}; background: transparent;")
    return lb


class ModelSetupDialog(FramelessDialog):
    """模型 API 配置向导；保存成功发出 saved 信号并 accept。"""

    saved = Signal()

    def __init__(self, parent=None, *, first_run: bool = False):
        super().__init__(parent, title="模型配置向导", build_title_bar=False)
        self._first_run = first_run
        self.setModal(True)
        self._frameless_resizable = True
        self.resize(800, 860)
        self.setMinimumSize(680, 560)
        self.setStyleSheet(self._qss())

        self._cfg = sio.load_model_config()
        self._rows: dict[str, dict[str, Any]] = {}

        root = self.body_layout
        root.setSpacing(0)

        # ── 报头 ──
        head = QFrame()
        head.setObjectName("SetupHead")
        head.setStyleSheet(
            f"QFrame#SetupHead {{ background: {T.PAPER}; border: none; border-bottom: 1px solid {T.INK}; }}"
        )
        hl = QHBoxLayout(head)
        hl.setContentsMargins(36, 20, 36, 18)
        hl.setSpacing(12)
        hl.addWidget(GeomMark(28), 0, Qt.AlignTop)
        hv = QVBoxLayout()
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(4)
        hv.addWidget(_label("模型配置向导", 24, 900, T.SERIF_BLACK, T.INK))
        sub = _label(
            "填写模型 API 后即可语音对话与播报。密钥只写入 .env，不会进入代码或 yaml；"
            "每类服务可用预设，也可以切换为自定义兼容接口。",
            13, 400, T.SANS, T.MUTED,
        )
        sub.setWordWrap(True)
        hv.addWidget(sub)
        hl.addLayout(hv, 1)
        self._controls = WindowControls(show_min=False, show_max=False, show_close=True)
        self._controls.closeClicked.connect(self.reject)
        hl.addWidget(self._controls, 0, Qt.AlignTop)
        root.addWidget(head)
        install_drag(self, head, double_click_maximize=False)

        # ── 滚动内容 ──
        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(36, 22, 36, 24)
        il.setSpacing(26)
        for svc in sio.MODEL_SERVICES:
            il.addWidget(self._build_service(svc))
        il.addStretch(1)

        scroll = QScrollArea()
        scroll.setObjectName("SetupScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(
            f"QScrollArea#SetupScroll {{ background: {T.PAPER}; border: none; }}"
            f"QScrollArea#SetupScroll > QWidget > QWidget {{ background: {T.PAPER}; }}"
            f"QScrollBar:vertical {{ width: 10px; background: transparent; border: none; }}"
            f"QScrollBar::handle:vertical {{ background: {T.LINE}; min-height: 24px; border-radius: 0; margin: 0 3px; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}"
        )
        scroll.setWidget(inner)
        root.addWidget(scroll, 1)

        # ── 固定底栏 ──
        foot = QFrame()
        foot.setObjectName("SetupFoot")
        foot.setFixedHeight(76)
        foot.setStyleSheet(
            f"QFrame#SetupFoot {{ background: {T.PAPER}; border: none; border-top: 1px solid {T.INK}; }}"
        )
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(36, 0, 36, 0)
        fl.setSpacing(12)
        fl.setAlignment(Qt.AlignVCenter)
        self._status = _label("", 13, 400, T.SANS, T.RED_DEEP)
        self._status.setWordWrap(True)
        fl.addWidget(self._status, 1)
        self._skip_btn = QPushButton("稍后填写" if first_run else "取消")
        self._skip_btn.setObjectName("GhostButton")
        self._skip_btn.setCursor(Qt.PointingHandCursor)
        self._skip_btn.setFixedHeight(42)
        self._skip_btn.setStyleSheet(
            f"QPushButton#GhostButton {{ background: transparent; color: {T.INK}; border: 1px solid {T.INK}; "
            f"padding: 0 20px; font-family: '{T.SANS}'; font-size: 14px; }}"
            f"QPushButton#GhostButton:hover {{ background: {T.PAPER_2}; }}"
        )
        self._skip_btn.clicked.connect(self.reject)
        fl.addWidget(self._skip_btn)
        self._save_btn = QPushButton("保存并应用")
        self._save_btn.setObjectName("SaveButton")
        self._save_btn.setCursor(Qt.PointingHandCursor)
        self._save_btn.setFixedHeight(42)
        self._save_btn.setStyleSheet(
            f"QPushButton#SaveButton {{ background: {T.RED_DEEP}; color: {T.PAPER}; border: none; "
            f"padding: 0 26px; font-family: '{T.SANS}'; font-size: 14px; font-weight: 600; }}"
            f"QPushButton#SaveButton:hover {{ background: {T.RED_HOVER}; }}"
        )
        self._save_btn.clicked.connect(self._on_save)
        fl.addWidget(self._save_btn)
        root.addWidget(foot)
        if first_run:
            self._status.setStyleSheet(f"color: {T.MUTED}; background: transparent;")
            self._status.setText("可先跳过，稍后在 设置 → 模型配置向导 或 模型服务 中修改。")

    # ── 样式 ────────────────────────────────────────────────────
    def _qss(self) -> str:
        return (
            f"QDialog {{ background: {T.PAPER}; border: 1px solid {T.INK}; }}"
            f"QLabel {{ background: transparent; }}"
            f"QToolTip {{ background: {T.INK}; color: {T.PAPER}; border: none; padding: 4px 8px; font-size: 12px; }}"
        )

    def nativeEvent(self, eventType, message):  # noqa: N802
        res = hit_test_frameless(self, eventType, message, border=6)
        if res is not None:
            return res
        return super().nativeEvent(eventType, message)

    def _field_qss(self, readonly: bool = False) -> str:
        color = T.MUTED if readonly else T.INK
        line = T.LINE if readonly else T.INK_2
        focus = "" if readonly else f"QLineEdit:focus {{ border-bottom: 1px solid {T.INK}; }}"
        return (
            f"QLineEdit {{ background: transparent; border: none; "
            f"border-bottom: 1px solid {line}; border-radius: 0; padding: 0 2px; "
            f"color: {color}; font-family: '{T.SANS}'; font-size: 13px; }}"
            + focus
        )

    def _field_row(self, parent_lay: QVBoxLayout, label: str, value: str, *,
                   mono: bool = False, password: bool = False, placeholder: str = "") -> QLineEdit:
        row = QFrame()
        row.setObjectName("FieldRow")
        row.setStyleSheet(
            f"QFrame#FieldRow {{ background: transparent; border: none; border-bottom: 1px solid {T.LINE_2}; }}"
        )
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 5, 0, 5)
        h.setSpacing(12)
        lb = _label(label, 13, 400, T.SANS, T.INK_2)
        lb.setFixedWidth(132)
        h.addWidget(lb, 0, Qt.AlignVCenter)
        le = QLineEdit(value)
        le.setFixedHeight(34)
        le.setStyleSheet(self._field_qss())
        if mono:
            le.setFont(T.qfont(13, 400, T.MONO))
            le.setStyleSheet(self._field_qss().replace(f"'{T.SANS}'", f"'{T.MONO}'"))
        pal = le.palette()
        pal.setColor(QPalette.PlaceholderText, QColor(T.MUTED))
        pal.setColor(QPalette.Text, QColor(T.INK))
        le.setPalette(pal)
        if password:
            le.setEchoMode(QLineEdit.Password)
        if placeholder:
            le.setPlaceholderText(placeholder)
        h.addWidget(le, 1)
        parent_lay.addWidget(row)
        return le

    # ── 单个服务分组 ────────────────────────────────────────────
    def _build_service(self, svc: dict[str, Any]) -> QWidget:
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        line = QFrame()
        line.setFixedHeight(2)
        line.setStyleSheet(f"background: {T.INK}; border: none;")
        v.addWidget(line)

        head = QFrame()
        head.setStyleSheet("background: transparent; border: none;")
        hh = QHBoxLayout(head)
        hh.setContentsMargins(0, 10, 0, 2)
        hh.setSpacing(12)
        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(10)
        title_row.addWidget(_label(svc["title"], 14, 700, T.SERIF, T.RED_DEEP))
        status = _label("", 12, 400, T.SANS, T.MUTED)
        title_row.addWidget(status, 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        title_col.addLayout(title_row)
        desc = _label(f"预设：{svc['preset']}　｜　{svc['protocol']}", 12, 400, T.SANS, T.MUTED)
        desc.setWordWrap(True)
        title_col.addWidget(desc)
        hh.addLayout(title_col, 1)

        custom = ToggleSwitch()
        custom.setChecked(False)
        cust_col = QHBoxLayout()
        cust_col.setContentsMargins(0, 0, 0, 0)
        cust_col.setSpacing(8)
        cust_col.addWidget(_label("自定义接口", 12, 400, T.SANS, T.INK_2), 0, Qt.AlignVCenter)
        cust_col.addWidget(custom, 0, Qt.AlignVCenter)
        hh.addLayout(cust_col, 0)
        v.addWidget(head)

        vals = self._cfg.get(svc["id"], {})
        api_key = self._field_row(
            v, "API Key", vals.get("api_key", ""), mono=True, password=True,
            placeholder="已配置可留空；未填写则标记未配置",
        )
        fields: dict[str, QLineEdit] = {}
        for f in svc["conn"]:
            fields[f["key"]] = self._field_row(v, f["label"], vals.get(f["key"], ""))

        row = {
            "svc": svc,
            "api_key": api_key,
            "fields": fields,
            "toggle": custom,
            "status": status,
            "preset": svc["preset"],
            "protocol": svc["protocol"],
        }
        self._rows[svc["id"]] = row
        custom.setChecked(sio.service_is_custom(svc["id"], vals))
        self._apply_custom_state(svc["id"])
        custom.toggled.connect(lambda _=False, sid=svc["id"]: self._on_custom_toggled(sid))
        api_key.textChanged.connect(lambda _t, sid=svc["id"]: self._update_status(sid))
        self._update_status(svc["id"])
        return box

    def _apply_custom_state(self, sid: str) -> None:
        row = self._rows[sid]
        svc = row["svc"]
        is_custom = row["toggle"].isChecked()
        for f in svc["conn"]:
            le = row["fields"][f["key"]]
            if is_custom:
                le.setReadOnly(False)
                le.setStyleSheet(self._field_qss())
                pal = le.palette()
                pal.setColor(QPalette.Text, QColor(T.INK))
                le.setPalette(pal)
            else:
                le.setText(svc["defaults"].get(f["key"], ""))
                le.setReadOnly(True)
                le.setStyleSheet(self._field_qss(readonly=True))
                pal = le.palette()
                pal.setColor(QPalette.Text, QColor(T.MUTED))
                le.setPalette(pal)

    def _on_custom_toggled(self, sid: str) -> None:
        self._apply_custom_state(sid)
        self._status.setText("")

    def _update_status(self, sid: str) -> None:
        row = self._rows[sid]
        has_key = bool(row["api_key"].text().strip())
        row["status"].setText("已配置" if has_key else "未填写 API Key")
        row["status"].setStyleSheet(
            f"color: {T.BLUE_DEEP if has_key else T.MUTED}; background: transparent;"
        )

    # ── 保存 ────────────────────────────────────────────────────
    def _collect(self) -> tuple[dict[str, dict[str, str]], list[str]]:
        cfg: dict[str, dict[str, str]] = {}
        errors: list[str] = []
        for svc in sio.MODEL_SERVICES:
            row = self._rows[svc["id"]]
            custom = row["toggle"].isChecked()
            item: dict[str, str] = {"api_key": row["api_key"].text().strip()}
            for f in svc["conn"]:
                val = row["fields"][f["key"]].text().strip() if custom else svc["defaults"].get(f["key"], "")
                if not val:
                    errors.append(f"{svc['title']} 的 {f['label']} 不能为空")
                    val = svc["defaults"].get(f["key"], "")
                item[f["key"]] = val
            cfg[svc["id"]] = item
        return cfg, errors

    def _on_save(self) -> None:
        cfg, errors = self._collect()
        if errors:
            self._status.setStyleSheet(f"color: {T.RED_DEEP}; background: transparent;")
            self._status.setText("请检查：" + "；".join(errors[:2]))
            return
        try:
            sio.save_model_config(cfg)
        except Exception as e:  # noqa: BLE001
            self._status.setStyleSheet(f"color: {T.RED_DEEP}; background: transparent;")
            self._status.setText(f"保存失败: {type(e).__name__}: {e}")
            return
        self.saved.emit()
        self.accept()
