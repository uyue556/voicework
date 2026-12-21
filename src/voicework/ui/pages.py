"""设置 / 关于 / Agent 三页（方向 F 几何声场：米纸底、方角、衬线标题、红标签）。"""
from __future__ import annotations

import os
import re
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..agents import SUPPORTED_MCP_AGENTS
from . import settings_io as sio
from . import theme as T
from .f_widgets import GeomMark, ToggleSwitch


def _label(text: str, px: int = 13, weight: int = 400, family: str = T.SANS,
           color: str = T.INK, wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    lb.setFont(T.qfont(px, weight, family))
    lb.setStyleSheet(f"color: {color}; background: transparent;")
    if wrap:
        lb.setWordWrap(True)
    return lb


def _scroll_page(inner: QWidget) -> QScrollArea:
    """44px 外边距 + 内容最宽 1250 居中。"""
    inner.setMaximumWidth(1250)
    host = QWidget()
    host.setObjectName("PageHost")
    host.setStyleSheet(f"QWidget#PageHost {{ background: {T.PAPER}; }}")
    hl = QHBoxLayout(host)
    hl.setContentsMargins(44, 28, 44, 30)
    hl.setSpacing(0)
    hl.addStretch(1)
    hl.addWidget(inner, 100)
    hl.addStretch(1)
    scroll = QScrollArea()
    scroll.setObjectName("PageScroll")
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setStyleSheet(
        f"QScrollArea#PageScroll {{ background: {T.PAPER}; border: none; }}"
        f"QScrollBar:vertical {{ width: 10px; background: transparent; border: none; }}"
        f"QScrollBar::handle:vertical {{ background: {T.LINE}; min-height: 24px; border-radius: 0; margin: 0 3px; }}"
        f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}"
    )
    scroll.setWidget(host)
    return scroll


def _page_header(title: str, desc: str) -> QFrame:
    head = QFrame()
    head.setObjectName("PageHeader")
    head.setStyleSheet(
        f"QFrame#PageHeader {{ background: transparent; border: none; border-bottom: 1px solid {T.INK}; }}"
    )
    hl = QHBoxLayout(head)
    hl.setContentsMargins(0, 0, 0, 18)
    hl.setSpacing(24)
    left = QVBoxLayout()
    left.setContentsMargins(0, 0, 0, 0)
    left.setSpacing(8)
    left.addWidget(_label(title, 46, 900, T.SERIF_BLACK, T.INK))
    d = _label(desc, 14, 400, T.SANS, T.MUTED, wrap=True)
    d.setMaximumWidth(640)
    left.addWidget(d)
    hl.addLayout(left, 1)
    mark = GeomMark(55)
    hl.addWidget(mark, 0, Qt.AlignBottom | Qt.AlignRight)
    return head


def _group(title: str) -> tuple[QWidget, QVBoxLayout]:
    """带 2px 墨色顶线 + 红标签的分组。"""
    box = QWidget()
    v = QVBoxLayout(box)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(0)
    line = QFrame()
    line.setFixedHeight(2)
    line.setStyleSheet(f"background: {T.INK}; border: none;")
    v.addWidget(line)
    h = _label(title, 14, 700, T.SERIF, T.RED_DEEP)
    h.setContentsMargins(0, 10, 0, 4)
    v.addWidget(h)
    v.setAlignment(Qt.AlignTop)
    return box, v


# ── 设置页 ────────────────────────────────────────────────────
class SettingsPage(QWidget):
    saved = Signal()
    wizardRequested = Signal()

    def __init__(self, on_saved: Callable[[], None] | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("SettingsPage")
        self.setAutoFillBackground(True)
        self._on_saved = on_saved
        self._yaml = sio.load_yaml_raw()
        self._env = sio.load_env_values()

        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(0)
        il.addWidget(_page_header(
            "设置",
            "模型 API 与密钥写入 .env（可用预设或自定义兼容接口）；其它项写入 config/settings.yaml。改完保存后立即生效。",
        ))
        il.addSpacing(26)

        self._env_vars: dict[str, str] = {}
        self._fields: dict[str, QLineEdit] = {}
        self._secret_fields: dict[str, QLineEdit] = {}

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(46)
        grid.setVerticalSpacing(24)
        grid.setAlignment(Qt.AlignTop)

        # 第 1 行左：模型服务（LLM / VLM）
        box, v = _group("模型服务")
        for path, text in (
            ("llm.model", "LLM 模型"),
            ("llm.base_url", "LLM 地址"),
            ("vlm.model", "VLM 模型"),
            ("vlm.base_url", "VLM 地址"),
        ):
            self._add_field(v, path, text)
        grid.addWidget(box, 0, 0)

        # 第 1 行右：语音与热键
        box, v = _group("语音与热键")
        for path, text in (
            ("asr.endpoint", "ASR 地址"),
            ("asr.resource_id", "ASR Resource"),
            ("hotkey.speak", "语音热键"),
        ):
            self._add_field(v, path, text)
        self._confirm_timeout = self._make_spin(v, "确认超时 (s)", 1, 120,
                                                int(sio.get_path(self._yaml, "safety.confirm_timeout_s", 8) or 8))
        grid.addWidget(box, 0, 1)

        # 第 2 行左：TTS 语音
        box, v = _group("TTS 语音")
        for path, text in (
            ("tts.model", "TTS 模型"),
            ("tts.base_url", "TTS 地址"),
            ("tts.voice", "TTS 音色"),
        ):
            self._add_field(v, path, text, placeholder="留空 = 默认" if path == "tts.voice" else "")
        grid.addWidget(box, 1, 0)

        # 第 2 行右：opencode
        box, v = _group("opencode")
        for path, text in (
            ("opencode.base_url", "opencode 地址"),
            ("opencode.workdir", "工作目录"),
        ):
            self._add_field(v, path, text)
        self._idle = self._make_spin(v, "会话空闲超时 (s)", 10, 86400,
                                     int(sio.get_path(self._yaml, "opencode.idle_timeout_s", 300) or 300))
        grid.addWidget(box, 1, 1)

        # 第 3 行左：API 密钥（掩码）
        box, v = _group("API 密钥（掩码）")
        for key in sio.SECRET_KEYS:
            val = self._env.get(key, "")
            le = self._make_field(v, key, val, placeholder="已配置" if val else "未配置", mono=True)
            le.setEchoMode(QLineEdit.Password)
            self._secret_fields[key] = le
        grid.addWidget(box, 2, 0)

        # 第 3 行右：播报与界面（开关集中分组）
        box, v = _group("播报与界面")
        self._tts_enabled = self._make_toggle(v, "语音播报回复", "tts.enabled",
                                              bool(sio.get_path(self._yaml, "tts.enabled", True)))
        self._show_on_start = self._make_toggle(v, "启动时打开主窗口", "ui.show_on_start",
                                                bool(sio.get_path(self._yaml, "ui.show_on_start", True)))
        self._close_to_tray = self._make_toggle(v, "关闭主窗口时隐藏到托盘", "ui.close_to_tray",
                                                bool(sio.get_path(self._yaml, "ui.close_to_tray", True)))
        grid.addWidget(box, 2, 1)

        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        il.addLayout(grid)
        il.addStretch(1)

        # 底部固定操作栏（滚动区外，始终可见）
        foot_bar = QFrame()
        foot_bar.setObjectName("SettingsFootBar")
        foot_bar.setFixedHeight(72)
        foot_bar.setStyleSheet(
            f"QFrame#SettingsFootBar {{ background: {T.PAPER}; border: none; border-top: 1px solid {T.INK}; }}"
        )
        fb = QHBoxLayout(foot_bar)
        fb.setContentsMargins(44, 0, 44, 0)
        fb.setSpacing(0)
        fb.addStretch(1)
        foot = QWidget()
        foot.setMaximumWidth(1250)
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(12)
        fl.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        self._save_btn = QPushButton("保存设置")
        self._save_btn.setObjectName("SaveButton")
        self._save_btn.setCursor(Qt.PointingHandCursor)
        self._save_btn.setFixedHeight(44)
        self._save_btn.setStyleSheet(
            f"QPushButton#SaveButton {{ background: {T.RED_DEEP}; color: {T.PAPER}; border: none; "
            f"padding: 0 28px; font-family: '{T.SANS}'; font-size: 14px; font-weight: 600; }}"
            f"QPushButton#SaveButton:hover {{ background: {T.RED_HOVER}; }}"
        )
        self._save_btn.clicked.connect(self._on_save)
        fl.addWidget(self._save_btn)

        self._reset_btn = QPushButton("恢复当前值")
        self._reset_btn.setObjectName("GhostButton")
        self._reset_btn.setCursor(Qt.PointingHandCursor)
        self._reset_btn.setFixedHeight(44)
        self._reset_btn.setStyleSheet(
            f"QPushButton#GhostButton {{ background: transparent; color: {T.INK}; border: 1px solid {T.INK}; "
            f"padding: 0 20px; font-family: '{T.SANS}'; font-size: 14px; font-weight: 400; }}"
            f"QPushButton#GhostButton:hover {{ background: {T.PAPER_2}; }}"
        )
        self._reset_btn.clicked.connect(self._on_reset)
        fl.addWidget(self._reset_btn)

        self._wizard_btn = QPushButton("模型配置向导")
        self._wizard_btn.setObjectName("GhostButton")
        self._wizard_btn.setCursor(Qt.PointingHandCursor)
        self._wizard_btn.setFixedHeight(44)
        self._wizard_btn.setStyleSheet(
            f"QPushButton#GhostButton {{ background: transparent; color: {T.INK}; border: 1px solid {T.INK}; "
            f"padding: 0 20px; font-family: '{T.SANS}'; font-size: 14px; font-weight: 400; }}"
            f"QPushButton#GhostButton:hover {{ background: {T.PAPER_2}; }}"
        )
        self._wizard_btn.clicked.connect(self.wizardRequested.emit)
        fl.addWidget(self._wizard_btn)

        self._status = _label("", 13, 400, T.SANS, T.BLUE_DEEP)
        fl.addWidget(self._status, 0, Qt.AlignVCenter)
        fl.addStretch(1)
        fb.addWidget(foot, 100)
        fb.addStretch(1)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(_scroll_page(inner), 1)
        root.addWidget(foot_bar, 0)

    # ── 字段工厂 ────────────────────────────────────────────────
    @staticmethod
    def _field_qss(mono: bool = True, readonly: bool = False) -> str:
        family = T.MONO if mono else T.SANS
        color = T.MUTED if readonly else T.INK
        line = T.LINE if readonly else T.INK_2
        focus = "" if readonly else f"QLineEdit:focus, QSpinBox:focus {{ border-bottom: 1px solid {T.INK}; }}"
        return (
            f"QLineEdit, QSpinBox {{ background: transparent; border: none; "
            f"border-bottom: 1px solid {line}; border-radius: 0; padding: 0 2px; "
            f"color: {color}; font-family: '{family}'; font-size: 13px; }}"
            + focus
        )

    @staticmethod
    def _env_var_name(raw: Any) -> str:
        if isinstance(raw, str):
            m = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", raw.strip())
            if m:
                return m.group(1)
        return ""

    def _env_value(self, var: str) -> str:
        if not var:
            return ""
        return self._env.get(var) or os.environ.get(var, "") or ""

    def _add_field(self, parent_lay: QVBoxLayout, path: str, label: str, placeholder: str = "") -> QLineEdit:
        """模型连接字段可编辑并读写 .env；其余字段读写 yaml 字面值。"""
        var = sio.MODEL_FIELD_ENV.get(path) or self._env_var_name(sio.get_path(self._yaml, path, ""))
        if var:
            self._env_vars[path] = var
            val = self._env.get(var) or sio.MODEL_FIELD_DEFAULTS.get(path, "")
            le = self._make_field(parent_lay, label, val, placeholder=placeholder)
        else:
            raw = sio.get_path(self._yaml, path, "")
            le = self._make_field(parent_lay, label, str(raw or ""), placeholder=placeholder)
        self._fields[path] = le
        return le

    def _env_field_value(self, path: str, var: str) -> str:
        return self._env.get(var) or sio.MODEL_FIELD_DEFAULTS.get(path, "")

    def _render_env_fields(self) -> None:
        for path, var in self._env_vars.items():
            le = self._fields.get(path)
            if le is None:
                continue
            le.setText(self._env_field_value(path, var))
            le.setCursorPosition(0)

    def _row(self, parent_lay: QVBoxLayout, label: str) -> tuple[QFrame, QHBoxLayout]:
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
        parent_lay.addWidget(row)
        return row, h

    def _make_field(self, parent_lay: QVBoxLayout, label: str, value: str,
                    placeholder: str = "", mono: bool = False) -> QLineEdit:
        _row, h = self._row(parent_lay, label)
        le = QLineEdit(value)
        le.setFixedHeight(34)
        pal = le.palette()
        pal.setColor(QPalette.PlaceholderText, QColor(T.MUTED))
        pal.setColor(QPalette.Text, QColor(T.INK))
        le.setStyleSheet(self._field_qss(mono=mono))
        if placeholder:
            le.setPlaceholderText(placeholder)
        le.setPalette(pal)
        h.addWidget(le, 1)
        return le

    def _make_spin(self, parent_lay: QVBoxLayout, label: str, lo: int, hi: int, val: int) -> QSpinBox:
        _row, h = self._row(parent_lay, label)
        sp = QSpinBox()
        sp.setButtonSymbols(QAbstractSpinBox.NoButtons)
        sp.setRange(lo, hi)
        sp.setValue(val)
        sp.setFixedHeight(34)
        sp.setStyleSheet(self._field_qss())
        h.addWidget(sp, 1)
        return sp

    def _make_toggle(self, parent_lay: QVBoxLayout, text: str, path: str, checked: bool) -> ToggleSwitch:
        row = QFrame()
        row.setObjectName("FieldRow")
        row.setStyleSheet(
            f"QFrame#FieldRow {{ background: transparent; border: none; border-bottom: 1px solid {T.LINE_2}; }}"
        )
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 11, 0, 11)
        h.setSpacing(16)
        tx = QVBoxLayout()
        tx.setContentsMargins(0, 0, 0, 0)
        tx.setSpacing(2)
        tx.addWidget(_label(text, 14, 600, T.SANS, T.INK))
        tx.addWidget(_label(path, 12, 400, T.MONO, T.MUTED))
        h.addLayout(tx, 1)
        sw = ToggleSwitch()
        sw.setChecked(checked)
        h.addWidget(sw, 0, Qt.AlignVCenter)
        parent_lay.addWidget(row)
        return sw

    # ── 数据 ────────────────────────────────────────────────────
    def reload(self) -> None:
        self._yaml = sio.load_yaml_raw()
        self._env = sio.load_env_values()
        for path, le in self._fields.items():
            if path in self._env_vars:
                continue
            cur = sio.get_path(self._yaml, path, "")
            le.setText(str(cur or ""))
        self._render_env_fields()
        self._idle.setValue(int(sio.get_path(self._yaml, "opencode.idle_timeout_s", 300) or 300))
        self._confirm_timeout.setValue(int(sio.get_path(self._yaml, "safety.confirm_timeout_s", 8) or 8))
        self._close_to_tray.setChecked(bool(sio.get_path(self._yaml, "ui.close_to_tray", True)))
        self._show_on_start.setChecked(bool(sio.get_path(self._yaml, "ui.show_on_start", True)))
        self._tts_enabled.setChecked(bool(sio.get_path(self._yaml, "tts.enabled", True)))
        for key, le in self._secret_fields.items():
            val = self._env.get(key, "")
            le.setText(val)
            le.setPlaceholderText("已配置" if val else "未配置")

    def _on_reset(self) -> None:
        self.reload()
        self._status.setStyleSheet(f"color: {T.BLUE_DEEP}; background: transparent;")
        self._status.setText("已恢复当前值")
        QTimer.singleShot(2000, lambda: self._status.setText(""))

    def _on_save(self) -> None:
        self._yaml = sio.load_yaml_raw()
        # 1) 模型连接字段 + 密钥 → .env（空值不覆盖已有值）
        env_updates: dict[str, str] = {}
        for key, le in self._secret_fields.items():
            val = le.text().strip()
            if val:
                env_updates[key] = val
        for path, var in self._env_vars.items():
            le = self._fields.get(path)
            if le is None:
                continue
            val = le.text().strip()
            if val:
                env_updates[var] = val
        try:
            sio.save_env_values(env_updates)
        except Exception as e:  # noqa: BLE001
            self._status.setStyleSheet(f"color: {T.RED_DEEP}; background: transparent;")
            self._status.setText(f".env 保存失败: {e}")
            return
        # 2) 字面值字段 → yaml（保留 ${...} 占位符）
        for path, le in self._fields.items():
            if path in self._env_vars:
                continue
            cur = sio.get_path(self._yaml, path, "")
            if isinstance(cur, str) and cur.startswith("${") and cur.endswith("}"):
                continue
            sio.set_path(self._yaml, path, le.text().strip())
        sio.set_path(self._yaml, "opencode.idle_timeout_s", int(self._idle.value()))
        sio.set_path(self._yaml, "safety.confirm_timeout_s", int(self._confirm_timeout.value()))
        sio.set_path(self._yaml, "ui.close_to_tray", bool(self._close_to_tray.isChecked()))
        sio.set_path(self._yaml, "ui.show_on_start", bool(self._show_on_start.isChecked()))
        sio.set_path(self._yaml, "tts.enabled", bool(self._tts_enabled.isChecked()))
        # 3) 根据预设/自定义同步 provider
        merged_env = dict(self._env)
        merged_env.update(env_updates)
        cfg = sio.load_model_config(env=merged_env)
        for svc in sio.MODEL_SERVICES:
            custom = sio.service_is_custom(svc["id"], cfg[svc["id"]])
            provider = svc["provider_custom"] if custom else svc["provider_preset"]
            sio.set_path(self._yaml, svc["yaml_provider"], provider)
        try:
            sio.save_yaml_raw(self._yaml)
        except Exception as e:  # noqa: BLE001
            self._status.setStyleSheet(f"color: {T.RED_DEEP}; background: transparent;")
            self._status.setText(f"保存失败: {e}")
            return
        import datetime

        self._status.setStyleSheet(f"color: {T.BLUE_DEEP}; background: transparent;")
        self._status.setText("已保存 / " + datetime.datetime.now().strftime("%H:%M"))
        QTimer.singleShot(2000, lambda: self._status.setText(""))
        if self._on_saved:
            self._on_saved()
        self.saved.emit()


# ── 关于页 ────────────────────────────────────────────────────
class AboutPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AboutPage")
        self.setAutoFillBackground(True)
        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(0)

        # 首屏：徽章 + 大标题 + 说明
        hero = QFrame()
        hero.setObjectName("AboutHero")
        hero.setStyleSheet(
            f"QFrame#AboutHero {{ background: transparent; border: none; border-bottom: 1px solid {T.INK}; }}"
        )
        hv = QVBoxLayout(hero)
        hv.setContentsMargins(0, 0, 0, 24)
        hv.setSpacing(0)
        badge = QFrame()
        badge.setObjectName("AboutBadge")
        badge.setStyleSheet(
            f"QFrame#AboutBadge {{ border: 1px solid {T.INK}; background: transparent; }}"
        )
        bl = QHBoxLayout(badge)
        bl.setContentsMargins(12, 0, 12, 0)
        bl.setSpacing(8)
        sq = QLabel()
        sq.setFixedSize(9, 9)
        sq.setStyleSheet(f"background: {T.RED}; border: none;")
        bl.addWidget(sq, 0, Qt.AlignVCenter)
        bl.addWidget(_label("voice&work 0.1.0", 13, 500, T.SANS, T.INK), 0, Qt.AlignVCenter)
        badge.setFixedHeight(30)
        badge.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        hv.addWidget(badge, 0, Qt.AlignLeft)
        hv.addSpacing(14)
        hv.addWidget(_label("说出来，它就去做。", 52, 900, T.SERIF_BLACK, T.INK))
        hv.addSpacing(12)
        para = _label(
            "本地优先的 Windows 语音助手：按 Ctrl+Alt+Space 说一句，识别、判断、执行、播报在一张小桌面上完成。"
            "回答得了的直接说给你听，要动手的交给本机 opencode 去做。",
            15, 400, T.SANS, T.INK_2, wrap=True,
        )
        para.setMaximumWidth(680)
        para.setStyleSheet(f"color: {T.INK_2}; background: transparent; line-height: 1.8;")
        hv.addWidget(para)
        il.addWidget(hero)
        il.addSpacing(26)

        # 两栏：运行方式 / 本机数据
        cols = QHBoxLayout()
        cols.setContentsMargins(0, 0, 0, 0)
        cols.setSpacing(46)
        cols.setAlignment(Qt.AlignTop)
        left, lv = self._about_col(
            "运行方式",
            [
                ("界面框架", "PySide6 (Qt 6)"),
                ("语音识别", "火山豆包流式 ASR 2.0"),
                ("意图与闲聊", "DeepSeek / 关闭思考"),
                ("桌面执行", "本机 opencode / SSE"),
                ("播报", "MiMo TTS / 边收边播"),
                ("视觉定位", "Qwen3-VL / 0–999 归一化"),
            ],
        )
        right, rv = self._about_col(
            "本机数据",
            [
                ("配置文件", "config/settings.yaml"),
                ("密钥文件", ".env（只写密钥）"),
                ("历史记录", "data/history.jsonl"),
                ("界面行为", "ui.close_to_tray / ui.show_on_start"),
                ("Agent 接入", "Agent 页管理 MCP"),
                ("版本", "0.1.0"),
            ],
        )
        cols.addWidget(left, 1)
        cols.addWidget(right, 1)
        il.addLayout(cols)

        # 底部：全局听写 + 键帽
        kbd = QFrame()
        kbd.setObjectName("AboutKbd")
        kbd.setStyleSheet(
            f"QFrame#AboutKbd {{ background: transparent; border: none; border-top: 2px solid {T.INK}; }}"
        )
        kl = QHBoxLayout(kbd)
        kl.setContentsMargins(0, 14, 0, 0)
        kl.setSpacing(16)
        kt = QVBoxLayout()
        kt.setContentsMargins(0, 0, 0, 0)
        kt.setSpacing(2)
        kt.addWidget(_label("全局听写", 14, 600, T.SANS, T.INK))
        kt.addWidget(_label("说完一句自动停下；按 Esc 打断播报与 opencode 任务", 13, 400, T.SANS, T.MUTED))
        kl.addLayout(kt, 1)
        keys = QHBoxLayout()
        keys.setContentsMargins(0, 0, 0, 0)
        keys.setSpacing(6)
        for k in ("Ctrl", "Alt", "Space"):
            kc = QLabel(k)
            kc.setFont(T.qfont(12, 400, T.MONO))
            kc.setStyleSheet(
                f"color: {T.INK}; border: 1px solid {T.INK}; padding: 4px 10px; background: transparent;"
            )
            keys.addWidget(kc, 0, Qt.AlignVCenter)
        kl.addLayout(keys)
        kbd.setContentsMargins(0, 0, 0, 0)
        kv = QVBoxLayout()
        kv.setContentsMargins(0, 28, 0, 0)
        kv.setSpacing(0)
        kv.addWidget(kbd)
        il.addLayout(kv)
        il.addStretch(1)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(_scroll_page(inner))

    @staticmethod
    def _about_col(title: str, rows: list[tuple[str, str]]) -> tuple[QWidget, QVBoxLayout]:
        box, v = _group(title)
        for k, val in rows:
            row = QFrame()
            row.setObjectName("AboutRow")
            row.setStyleSheet(
                f"QFrame#AboutRow {{ background: transparent; border: none; border-bottom: 1px solid {T.LINE_2}; }}"
            )
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 10, 0, 10)
            h.setSpacing(16)
            h.addWidget(_label(k, 14, 400, T.SANS, T.MUTED), 0, Qt.AlignVCenter)
            h.addStretch(1)
            vl = _label(val, 13, 400, T.MONO, T.INK)
            vl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            h.addWidget(vl, 0, Qt.AlignVCenter)
            v.addWidget(row)
        return box, v


# ── Agent 页 ──────────────────────────────────────────────────
class AgentsPage(QWidget):
    """本机 agent 接入管理：探测 + 状态 + 接入 voicework MCP（确认后写入，自动备份）。"""

    def __init__(self, on_reprobe: Callable[[], None] | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("AgentsPage")
        self.setAutoFillBackground(True)
        self._on_reprobe = on_reprobe
        self._cards: dict[str, dict] = {}
        self._infos: dict[str, Any] = {}

        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(0)
        il.addWidget(_page_header(
            "Agent",
            "本机已安装的 coding agent 与 voice&work 接入状态（含 Claude、Gemini、Copilot、Hermes、"
            "Kimi Code、CodeBuddy、Qwen、Qoder、iFlow、TRAE、WorkBuddy、MiniMax Code、DeepSeek Harness、ZCode 等）。"
            "接入后 voice&work 会作为 MCP server 出现在它们里。",
        ))
        il.addSpacing(14)
        self._cc = _label("", 12, 400, T.MONO, T.MUTED, wrap=True)
        il.addWidget(self._cc)
        il.addSpacing(14)

        self._list_box = QVBoxLayout()
        self._list_box.setContentsMargins(0, 0, 0, 0)
        self._list_box.setSpacing(0)
        il.addLayout(self._list_box)

        self._reprobe = QPushButton("重新探测")
        self._reprobe.setObjectName("GhostButton")
        self._reprobe.setCursor(Qt.PointingHandCursor)
        self._reprobe.setFixedHeight(36)
        self._reprobe.setStyleSheet(
            f"QPushButton#GhostButton {{ background: transparent; color: {T.INK}; border: 1px solid {T.INK}; "
            f"padding: 0 16px; font-family: '{T.SANS}'; font-size: 13px; font-weight: 600; }}"
            f"QPushButton#GhostButton:hover {{ background: {T.PAPER_2}; }}"
        )
        self._reprobe.clicked.connect(self._on_reprobe_clicked)
        il.addSpacing(18)
        il.addWidget(self._reprobe, 0, Qt.AlignLeft)
        il.addStretch(1)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(_scroll_page(inner))

    def _on_reprobe_clicked(self) -> None:
        if self._on_reprobe:
            self._on_reprobe()

    def set_agents(self, infos: list[Any], cc_status=None) -> None:
        """刷新列表。infos: list[AgentInfo]；cc_status: CCStatus | None。"""
        while self._list_box.count():
            it = self._list_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._cards.clear()
        self._infos = {a.key: a for a in infos}

        if cc_status is not None and getattr(cc_status, "available", False):
            names = ", ".join(f"{k}={v['name']}" for k, v in cc_status.current.items()) or "无"
            self._cc.setText(f"CC Switch：已连接（{names}）")
        else:
            self._cc.setText("CC Switch：未检测到（%USERPROFILE%\\.cc-switch）")

        for a in infos:
            row = QFrame()
            row.setObjectName("AgentRow")
            row.setStyleSheet(
                f"QFrame#AgentRow {{ background: transparent; border: none; border-bottom: 1px solid {T.LINE_2}; }}"
            )
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 12, 0, 12)
            h.setSpacing(14)

            name_w = QWidget()
            name_w.setFixedWidth(180)
            nv = QVBoxLayout(name_w)
            nv.setContentsMargins(0, 0, 0, 0)
            nv.setSpacing(2)
            nv.addWidget(_label(a.name, 14, 600, T.SANS, T.INK if a.installed else T.MUTED))
            status_txt = "已安装" if a.installed else "未安装"
            vendor = getattr(a, "vendor", "")
            if vendor:
                status_txt = f"{vendor} · {status_txt}"
            nv.addWidget(_label(status_txt, 12, 400, T.MONO,
                                T.BLUE_DEEP if a.installed else T.MUTED))
            h.addWidget(name_w, 0, Qt.AlignVCenter)

            exe = a.exe or "—"
            cfg_note = f"{a.mcp_count} 个 MCP" if a.config_exists else "无配置文件"
            if a.note:
                cfg_note += f"（{a.note}）"
            desc_txt = f"{exe} / {cfg_note}"
            if a.voicework_connected:
                desc_txt += " / 已接入 voice&work"
            desc = _label(desc_txt, 12, 400, T.MONO, T.MUTED, wrap=True)
            h.addWidget(desc, 1, Qt.AlignVCenter)

            btn = QPushButton()
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(32)
            btn.setMinimumWidth(88)
            mode = "primary"
            if not a.installed:
                btn.setText("未安装")
                btn.setEnabled(False)
                mode = "disabled"
            elif a.key not in SUPPORTED_MCP_AGENTS:
                btn.setText("暂不支持")
                btn.setEnabled(False)
                mode = "disabled"
            elif a.voicework_connected:
                btn.setText("移除")
                mode = "ghost"
            else:
                btn.setText("接入")
                mode = "primary"
            if mode == "primary":
                btn.setStyleSheet(
                    f"QPushButton {{ background: {T.INK}; color: {T.PAPER}; border: none; padding: 0 16px; "
                    f"font-family: '{T.SANS}'; font-size: 13px; font-weight: 600; }}"
                    f"QPushButton:hover {{ background: {T.RED_DEEP}; }}"
                )
            elif mode == "ghost":
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {T.INK}; border: 1px solid {T.INK}; "
                    f"padding: 0 16px; font-family: '{T.SANS}'; font-size: 13px; font-weight: 600; }}"
                    f"QPushButton:hover {{ background: {T.PAPER_2}; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {T.MUTED}; border: 1px solid {T.LINE}; "
                    f"padding: 0 16px; font-family: '{T.SANS}'; font-size: 13px; }}"
                )
            if a.installed and a.key in SUPPORTED_MCP_AGENTS:
                btn.clicked.connect(lambda _=False, key=a.key: self._toggle(key))
            h.addWidget(btn, 0, Qt.AlignVCenter)

            self._cards[a.key] = {"card": row, "btn": btn}
            self._list_box.addWidget(row)

    def _toggle(self, key: str) -> None:
        """接入 / 移除（带确认）。失败时弹出错误提示并写日志，不静默吞掉异常。"""
        from ..agents import install_voicework_mcp, uninstall_voicework_mcp
        from ..agents.registry import detect_one
        from ..settings import DATA_DIR
        from . import dialogs

        info = detect_one(key)
        backup_dir = DATA_DIR / "server_backups"
        try:
            if info.voicework_connected:
                ok = dialogs.ask_yes_no(
                    self,
                    "移除 voice&work 接入",
                    f"从 {info.name} 的配置中移除 voice&work MCP？\n\n文件：{info.config_file}\n（会先自动备份原文件）",
                    yes_text="移除",
                    no_text="取消",
                    default_yes=False,
                )
                if not ok:
                    return
                res = uninstall_voicework_mcp(key, backup_dir=backup_dir)
            else:
                ok = dialogs.ask_yes_no(
                    self,
                    "接入 voice&work",
                    f"把 voice&work 作为 MCP server 写入 {info.name}？\n\n文件：{info.config_file}\n（会先自动备份原文件）",
                    yes_text="接入",
                    no_text="取消",
                    default_yes=False,
                )
                if not ok:
                    return
                res = install_voicework_mcp(key, backup_dir=backup_dir)
        except Exception as e:  # noqa: BLE001
            import traceback

            try:
                log = DATA_DIR / "agents_install.log"
                with log.open("a", encoding="utf-8") as f:
                    f.write(f"[{key}] {type(e).__name__}: {e}\n{traceback.format_exc()}\n")
            except Exception:  # noqa: BLE001
                pass
            dialogs.info(
                self,
                "接入失败" if not info.voicework_connected else "移除失败",
                f"写入 {info.name} 配置失败：{type(e).__name__}: {e}\n\n文件：{info.config_file}",
            )
            return

        if res.get("changed"):
            dialogs.info(
                self,
                "完成",
                f"已更新 {info.name} 配置。\n\n新开终端 / 重启 {info.name} 后生效。\n备份：{res.get('backup') or '无'}",
            )
        if self._on_reprobe:
            self._on_reprobe()
