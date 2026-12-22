"""首次使用 / 设置页复用的模型配置向导（Codex 风格圆角卡片）。

填写 ASR、TTS、LLM 三类服务的 API Key、地址与模型名；
每类可选「预设」或「自定义接口」，保存后统一写入 .env 并同步 yaml provider。
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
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
           color: str = T.TEXT, wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    lb.setFont(T.qfont(px, weight, family))
    lb.setStyleSheet(f"color: {color}; background: transparent; border: none;")
    lb.setWordWrap(wrap)
    return lb


class ModelSetupDialog(FramelessDialog):
    """模型 API 配置向导；保存成功发出 saved 信号并 accept。"""

    saved = Signal()

    def __init__(self, parent=None, *, first_run: bool = False):
        super().__init__(parent, title="模型配置向导", build_title_bar=False)
        self._first_run = first_run
        self.setModal(True)
        self._frameless_resizable = True
        self.resize(760, 820)
        self.setMinimumSize(640, 540)
        self.setStyleSheet(self._qss())

        self._cfg = sio.load_model_config()
        self._rows: dict[str, dict[str, Any]] = {}

        root = self.body_layout
        root.setSpacing(0)
        root.setContentsMargins(0, 0, 0, 0)

        # ── 头部 ──
        head = QFrame()
        head.setObjectName("SetupHead")
        head.setStyleSheet(
            f"QFrame#SetupHead {{ background: {T.BG}; border: none; border-bottom: 1px solid {T.LINE}; }}"
        )
        hl = QHBoxLayout(head)
        hl.setContentsMargins(32, 20, 14, 18)
        hl.setSpacing(12)
        hl.addWidget(GeomMark(30), 0, Qt.AlignTop)
        hv = QVBoxLayout()
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(4)
        hv.addWidget(_label("模型配置向导", 18, 620, T.SANS, T.TEXT))
        sub = _label(
            "填写模型 API 后即可语音对话与播报。密钥只写入 .env，不会进入代码或 yaml；"
            "每类服务可用预设，也可以切换为自定义兼容接口。",
            12.5, 400, T.SANS, T.TEXT_2, wrap=True,
        )
        hv.addWidget(sub)
        hl.addLayout(hv, 1)
        self._controls = WindowControls(show_min=False, show_max=False, show_close=True)
        self._controls.closeClicked.connect(self.reject)
        hl.addWidget(self._controls, 0, Qt.AlignTop)
        root.addWidget(head)
        install_drag(self, head, double_click_maximize=False)

        # ── 滚动内容 ──
        inner = QWidget()
        inner.setStyleSheet(f"background: {T.BG};")
        il = QVBoxLayout(inner)
        il.setContentsMargins(28, 20, 28, 22)
        il.setSpacing(14)
        for svc in sio.MODEL_SERVICES:
            il.addWidget(self._build_service(svc))
        il.addStretch(1)

        scroll = QScrollArea()
        scroll.setObjectName("SetupScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(
            f"QScrollArea#SetupScroll {{ background: {T.BG}; border: none; }}"
            f"QScrollArea#SetupScroll > QWidget > QWidget {{ background: {T.BG}; }}"
        )
        scroll.setWidget(inner)
        root.addWidget(scroll, 1)

        # ── 固定底栏 ──
        foot = QFrame()
        foot.setObjectName("SetupFoot")
        foot.setFixedHeight(64)
        foot.setStyleSheet(
            f"QFrame#SetupFoot {{ background: {T.BG}; border: none; border-top: 1px solid {T.LINE}; }}"
        )
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(28, 0, 24, 0)
        fl.setSpacing(10)
        fl.setAlignment(Qt.AlignVCenter)
        self._status = _label("", 12.5, 400, T.SANS, T.ERR, wrap=True)
        fl.addWidget(self._status, 1)
        self._skip_btn = QPushButton("稍后填写" if first_run else "取消")
        self._skip_btn.setCursor(Qt.PointingHandCursor)
        self._skip_btn.setFocusPolicy(Qt.NoFocus)
        self._skip_btn.setFixedHeight(34)
        self._skip_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {T.TEXT}; border: 1px solid {T.LINE_STRONG}; "
            f"border-radius: 9px; padding: 0 16px; font-family: {T.SANS_QSS}; font-size: 13px; }}"
            f"QPushButton:hover {{ background: {T.BG_HOVER}; }}"
        )
        self._skip_btn.clicked.connect(self.reject)
        fl.addWidget(self._skip_btn)
        self._save_btn = QPushButton("保存并应用")
        self._save_btn.setCursor(Qt.PointingHandCursor)
        self._save_btn.setFocusPolicy(Qt.NoFocus)
        self._save_btn.setFixedHeight(34)
        self._save_btn.setStyleSheet(
            f"QPushButton {{ background: {T.PRIMARY}; color: {T.ON_PRIMARY}; border: none; "
            f"border-radius: 999px; padding: 0 20px; font-family: {T.SANS_QSS}; font-size: 13px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {T.PRIMARY_HOVER}; }}"
        )
        self._save_btn.clicked.connect(self._on_save)
        fl.addWidget(self._save_btn)
        root.addWidget(foot)
        if first_run:
            self._status.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
            self._status.setText("可先跳过，稍后在 设置 → 模型配置向导 中修改。")

    # ── 样式 ────────────────────────────────────────────────────
    def _qss(self) -> str:
        return (
            T.base_qss()
            + f" QDialog {{ background: {T.BG}; }} QLabel {{ background: transparent; }}"
        )

    def nativeEvent(self, eventType, message):  # noqa: N802
        res = hit_test_frameless(self, eventType, message, border=6)
        if res is not None:
            return res
        return super().nativeEvent(eventType, message)

    def _field_qss(self, readonly: bool = False) -> str:
        color = T.TEXT_3 if readonly else T.TEXT
        return (
            f"QLineEdit {{ background: {T.BG if readonly else T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; "
            f"border-radius: 8px; padding: 0 10px; color: {color}; font-family: {T.MONO_QSS}; font-size: 12.5px; "
            f"selection-background-color: {T.ACCENT}; }}"
            f"QLineEdit:focus {{ border-color: {T.TEXT_3}; }}"
        )

    def _field_row(self, parent_lay: QVBoxLayout, label: str, value: str, *,
                   mono: bool = False, password: bool = False, placeholder: str = "") -> QLineEdit:
        row = QWidget()
        row.setStyleSheet("background: transparent; border: none;")
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 4, 0, 4)
        h.setSpacing(12)
        lb = _label(label, 12.5, 400, T.SANS, T.TEXT_2)
        lb.setFixedWidth(112)
        h.addWidget(lb, 0, Qt.AlignVCenter)
        le = QLineEdit(value)
        le.setFixedHeight(32)
        le.setStyleSheet(self._field_qss())
        if password:
            le.setEchoMode(QLineEdit.Password)
        if placeholder:
            le.setPlaceholderText(placeholder)
        h.addWidget(le, 1)
        parent_lay.addWidget(row)
        return le

    # ── 单个服务卡片 ────────────────────────────────────────────
    def _build_service(self, svc: dict[str, Any]) -> QWidget:
        card = QFrame()
        card.setObjectName("SetupCard")
        card.setStyleSheet(
            f"QFrame#SetupCard {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE}; border-radius: 14px; }}"
        )
        v = QVBoxLayout(card)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(2)

        head = QWidget()
        head.setStyleSheet("background: transparent; border: none;")
        hh = QHBoxLayout(head)
        hh.setContentsMargins(0, 0, 0, 2)
        hh.setSpacing(10)
        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        title_row.addWidget(_label(svc["title"], 14, 600, T.SANS, T.TEXT))
        status = _label("", 11.5, 400, T.SANS, T.TEXT_3)
        title_row.addWidget(status, 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        title_col.addLayout(title_row)
        desc = _label(f"预设：{svc['preset']}　·　{svc['protocol']}", 12, 400, T.SANS, T.TEXT_3, wrap=True)
        title_col.addWidget(desc)
        hh.addLayout(title_col, 1)

        custom = ToggleSwitch()
        custom.setChecked(False)
        cust_col = QHBoxLayout()
        cust_col.setContentsMargins(0, 0, 0, 0)
        cust_col.setSpacing(8)
        cust_col.addWidget(_label("自定义接口", 12, 400, T.SANS, T.TEXT_2), 0, Qt.AlignVCenter)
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
        return card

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
                pal.setColor(QPalette.Text, QColor(T.TEXT))
                le.setPalette(pal)
            else:
                le.setText(svc["defaults"].get(f["key"], ""))
                le.setReadOnly(True)
                le.setStyleSheet(self._field_qss(readonly=True))
                pal = le.palette()
                pal.setColor(QPalette.Text, QColor(T.TEXT_3))
                le.setPalette(pal)

    def _on_custom_toggled(self, sid: str) -> None:
        self._apply_custom_state(sid)
        self._status.setText("")

    def _update_status(self, sid: str) -> None:
        row = self._rows[sid]
        has_key = bool(row["api_key"].text().strip())
        row["status"].setText("已配置" if has_key else "未填写 API Key")
        row["status"].setStyleSheet(
            f"color: {T.OK if has_key else T.TEXT_3}; background: transparent; border: none;"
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
            self._status.setStyleSheet(f"color: {T.ERR}; background: transparent;")
            self._status.setText("请检查：" + "；".join(errors[:2]))
            return
        try:
            sio.save_model_config(cfg)
        except Exception as e:  # noqa: BLE001
            self._status.setStyleSheet(f"color: {T.ERR}; background: transparent;")
            self._status.setText(f"保存失败: {type(e).__name__}: {e}")
            return
        self.saved.emit()
        self.accept()
