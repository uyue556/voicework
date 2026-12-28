"""设置 / 关于 / Agent 三页（Codex 风格：中性表面、分类侧栏、行式设置项、圆角控件）。"""
from __future__ import annotations

import os
import re
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QComboBox,
    QFrame,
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
from .f_widgets import GeomMark, Pill, SegmentedControl, ToggleSwitch


def _label(text: str, px: int = 13, weight: int = 400, family: str = T.SANS,
           color: str = "TEXT", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    lb.setFont(T.qfont(px, weight, family))
    tok = T.token_of(color)
    if tok:
        T.style(lb, lambda w, tok=tok: f"color: {T.c(tok)}; background: transparent; border: none;")
    else:
        lb.setStyleSheet(f"color: {color}; background: transparent; border: none;")
    if wrap:
        lb.setWordWrap(True)
    return lb


def _input_qss(mono: bool = True, readonly: bool = False) -> str:
    family = T.MONO_QSS if mono else T.SANS_QSS
    color = T.TEXT_3 if readonly else T.TEXT
    return (
        f"QLineEdit, QSpinBox {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; "
        f"border-radius: 8px; padding: 0 10px; color: {color}; font-family: {family}; font-size: 12.5px; "
        f"selection-background-color: {T.ACCENT}; }}"
        f"QLineEdit:focus, QSpinBox:focus {{ border-color: {T.TEXT_3}; }}"
    )


def _style_line_edit(le: QLineEdit) -> None:
    """输入框：调色板（占位符/文本色）+ 样式表一起按当前主题重算。"""
    pal = le.palette()
    pal.setColor(QPalette.PlaceholderText, QColor(T.TEXT_3))
    pal.setColor(QPalette.Text, QColor(T.TEXT))
    le.setPalette(pal)
    le.setStyleSheet(_input_qss(mono=True))


def _ghost_btn(text: str, height: int = 32) -> QPushButton:
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    b.setFixedHeight(height)
    T.style(
        b,
        lambda w: (
            f"QPushButton {{ background: transparent; color: {T.TEXT}; border: 1px solid {T.LINE_STRONG}; "
            f"border-radius: 8px; padding: 0 14px; font-family: {T.SANS_QSS}; font-size: 12.5px; }}"
            f"QPushButton:hover {{ background: {T.BG_HOVER}; }}"
            f"QPushButton:disabled {{ color: {T.TEXT_3}; border-color: {T.LINE}; }}"
        ),
    )
    return b


def _primary_btn(text: str, height: int = 32) -> QPushButton:
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    b.setFixedHeight(height)
    T.style(
        b,
        lambda w: (
            f"QPushButton {{ background: {T.PRIMARY}; color: {T.ON_PRIMARY}; border: none; "
            f"border-radius: 999px; padding: 0 16px; font-family: {T.SANS_QSS}; font-size: 12.5px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {T.PRIMARY_HOVER}; }}"
            f"QPushButton:disabled {{ background: transparent; color: {T.TEXT_3}; border: 1px solid {T.LINE}; }}"
        ),
    )
    return b


def _agent_action_btn(text: str, variant: str = "disabled") -> QPushButton:
    """Agent 接入页行尾按钮（方案 B）：接入 / 移除同款 72×32 描边按钮，仅悬停反馈不同。

    - connect：悬停变深色实心（主操作引导）
    - remove：悬停变警示红描边（破坏性操作提示）
    - disabled：未安装 / 暂不支持，统一浅描边禁用态
    """
    b = QPushButton(text)
    b.setFocusPolicy(Qt.NoFocus)
    b.setFixedSize(72, 32)
    base = (
        f"QPushButton {{ background: transparent; color: {T.TEXT}; border: 1px solid {T.LINE_STRONG}; "
        f"border-radius: 9px; padding: 0; font-family: {T.SANS_QSS}; font-size: 12.5px; font-weight: 500; }}"
    )
    if variant == "connect":
        b.setCursor(Qt.PointingHandCursor)
        T.style(
            b,
            lambda w: base
            + f"QPushButton:hover {{ background: {T.TEXT}; color: {T.BG}; border-color: {T.TEXT}; }}"
            + f"QPushButton:pressed {{ background: {T.TEXT_2}; border-color: {T.TEXT_2}; }}",
        )
    elif variant == "remove":
        b.setCursor(Qt.PointingHandCursor)
        T.style(
            b,
            lambda w: base
            + f"QPushButton:hover {{ background: transparent; color: {T.ERR}; border-color: {T.ERR}; }}"
            + f"QPushButton:pressed {{ background: {T.BG_HOVER}; color: {T.ERR}; border-color: {T.ERR}; }}",
        )
    else:
        b.setCursor(Qt.ArrowCursor)
        b.setEnabled(False)
        T.style(
            b,
            lambda w: (
                f"QPushButton {{ background: transparent; color: {T.TEXT_3}; border: 1px solid {T.LINE}; "
                f"border-radius: 9px; padding: 0; font-family: {T.SANS_QSS}; font-size: 12.5px; font-weight: 500; }}"
            ),
        )
    return b


def _scroll_area(host: QWidget, obj_name: str = "PageScroll") -> QScrollArea:
    scroll = QScrollArea()
    scroll.setObjectName(obj_name)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setFrameShape(QFrame.NoFrame)
    # 滚动区只用静态边框规则 + 调色板背景，避免换肤时对整棵内容树重刷样式表
    scroll.setStyleSheet(f"QScrollArea#{obj_name} {{ border: none; }}")
    T.bg(scroll, "BG")
    scroll.setWidget(host)
    return scroll


def _centered_host(max_width: int, margin_h: int = 2) -> tuple[QWidget, QVBoxLayout]:
    """返回可放进 QScrollArea 的宿主：内容水平居中、最大宽度 max_width。"""
    host = QWidget()
    T.bg(host, "BG")
    hl = QHBoxLayout(host)
    hl.setContentsMargins(36, 28, 36, 40)
    hl.setSpacing(0)
    inner = QWidget()
    inner.setMaximumWidth(max_width)
    inner.setStyleSheet("background: transparent;")
    il = QVBoxLayout(inner)
    il.setContentsMargins(0, 0, 0, 0)
    il.setSpacing(0)
    il.setAlignment(Qt.AlignTop)
    hl.addStretch(1)
    hl.addWidget(inner, 100)
    hl.addStretch(1)
    return host, il


# ══ 设置页 ══════════════════════════════════════════════════════
class SettingsPage(QWidget):
    saved = Signal()
    wizardRequested = Signal()

    _CATEGORIES = (
        ("general", "通用"),
        ("appearance", "外观"),
        ("voice", "语音与路由"),
        ("models", "模型服务"),
        ("agents", "Agent 接入"),
        ("about", "关于"),
    )

    def __init__(self, on_saved: Callable[[], None] | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("SettingsPage")
        T.bg(self, "BG")
        self._on_saved = on_saved
        self._loading = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(450)
        self._save_timer.timeout.connect(self._auto_save)
        self._yaml = sio.load_yaml_raw()
        self._env = sio.load_env_values()
        self._env_vars: dict[str, str] = {}
        self._fields: dict[str, QLineEdit] = {}
        self._secret_fields: dict[str, QLineEdit] = {}
        self._sections: dict[str, QWidget] = {}
        self._cat_btns: dict[str, QPushButton] = {}
        self._category = "general"

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── 左：分类导航 ──
        nav = QWidget()
        nav.setFixedWidth(208)
        nav.setStyleSheet("background: transparent;")
        nv = QVBoxLayout(nav)
        nv.setContentsMargins(24, 30, 12, 20)
        nv.setSpacing(2)
        title = _label("设置", 22, 620, T.SANS, T.TEXT)
        title.setContentsMargins(10, 0, 0, 14)
        nv.addWidget(title)
        for key, text in self._CATEGORIES:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedHeight(32)
            T.style(
                b,
                lambda w: (
                    f"QPushButton {{ background: transparent; border: none; border-radius: 8px; text-align: left; "
                    f"padding: 0 10px; color: {T.TEXT_2}; font-family: {T.SANS_QSS}; font-size: 13.5px; }}"
                    f"QPushButton:hover {{ background: {T.BG_HOVER}; color: {T.TEXT}; }}"
                    f"QPushButton:checked {{ background: {T.BG_ACTIVE}; color: {T.TEXT}; font-weight: 600; }}"
                ),
            )
            b.clicked.connect(lambda _=False, k=key: self._switch_category(k))
            nv.addWidget(b)
            self._cat_btns[key] = b
        nv.addStretch(1)
        root.addWidget(nav, 0)

        # ── 右：滚动内容 + 底栏 ──
        right = QWidget()
        right.setStyleSheet("background: transparent;")
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)

        host = QWidget()
        T.bg(host, "BG")
        hl = QHBoxLayout(host)
        hl.setContentsMargins(20, 30, 36, 48)
        hl.setSpacing(0)
        inner = QWidget()
        inner.setMaximumWidth(680)
        inner.setStyleSheet("background: transparent;")
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(0)
        il.setAlignment(Qt.AlignTop)
        hl.addWidget(inner, 100)
        hl.addStretch(1)

        for key, builder in (
            ("general", self._build_general),
            ("appearance", self._build_appearance),
            ("voice", self._build_voice),
            ("models", self._build_models),
            ("agents", self._build_agents),
            ("about", self._build_about),
        ):
            sec = QWidget()
            sec.setStyleSheet("background: transparent;")
            sl = QVBoxLayout(sec)
            sl.setContentsMargins(0, 0, 0, 0)
            sl.setSpacing(0)
            builder(sl)
            sl.addStretch(1)
            sec.hide()
            il.addWidget(sec)
            self._sections[key] = sec
        il.addStretch(1)
        rv.addWidget(_scroll_area(host, "SettingsScroll"), 1)

        # 底部固定操作栏
        foot = QFrame()
        foot.setObjectName("SettingsFoot")
        foot.setFixedHeight(56)
        T.style(
            foot,
            lambda w: f"QFrame#SettingsFoot {{ background: {T.BG}; border: none; border-top: 1px solid {T.LINE}; }}",
        )
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(44, 0, 36, 0)
        fl.setSpacing(10)
        self._auto_hint = _label("修改后自动保存", 12, 400, T.SANS, T.TEXT_3)
        fl.addWidget(self._auto_hint, 0, Qt.AlignVCenter)
        self._status = _label("", 12, 400, T.SANS, T.OK)
        fl.addWidget(self._status, 0, Qt.AlignVCenter)
        fl.addStretch(1)
        self._reset_btn = _ghost_btn("恢复默认值", 32)
        self._reset_btn.setToolTip("把所有行为设置恢复为出厂默认（不影响 .env 中的 API 密钥）")
        self._reset_btn.clicked.connect(self._on_reset)
        fl.addWidget(self._reset_btn, 0, Qt.AlignVCenter)
        self._wizard_btn = _ghost_btn("模型配置向导", 32)
        self._wizard_btn.clicked.connect(self.wizardRequested.emit)
        fl.addWidget(self._wizard_btn, 0, Qt.AlignVCenter)
        rv.addWidget(foot, 0)
        root.addWidget(right, 1)

        self._switch_category("general")
        self.reload()

    # ── 分类切换 ────────────────────────────────────────────────
    def _switch_category(self, key: str) -> None:
        if key not in self._sections:
            return
        self._category = key
        for k, sec in self._sections.items():
            sec.setVisible(k == key)
        for k, b in self._cat_btns.items():
            b.blockSignals(True)
            b.setChecked(k == key)
            b.blockSignals(False)

    # ── 行式布局助手 ────────────────────────────────────────────
    def _sec_head(self, lay: QVBoxLayout, title: str, lead: str) -> None:
        lay.addWidget(_label(title, 22, 620, T.SANS, T.TEXT))
        lb = _label(lead, 13.5, 400, T.SANS, T.TEXT_2, wrap=True)
        lb.setContentsMargins(0, 6, 0, 4)
        lay.addWidget(lb)

    def _group_label(self, lay: QVBoxLayout, text: str) -> None:
        lb = _label(text, 12, 600, T.SANS, T.TEXT_3)
        lb.setContentsMargins(0, 22, 0, 4)
        lay.addWidget(lb)

    def _row(self, lay: QVBoxLayout) -> tuple[QFrame, QHBoxLayout]:
        row = QFrame()
        T.style(row, lambda w: f"QFrame {{ background: transparent; border: none; border-bottom: 1px solid {T.LINE}; }}")
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 13, 0, 13)
        h.setSpacing(24)
        lay.addWidget(row)
        return row, h

    @staticmethod
    def _row_text(title: str, desc: str = "") -> QWidget:
        w = QWidget()
        w.setStyleSheet("background: transparent; border: none;")
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(3)
        v.addWidget(_label(title, 14, 500, T.SANS, T.TEXT, wrap=True))
        if desc:
            v.addWidget(_label(desc, 12.5, 400, T.SANS, T.TEXT_2, wrap=True))
        return w

    def _add_info_row(self, lay: QVBoxLayout, title: str, desc: str, right: QWidget) -> None:
        _row, h = self._row(lay)
        h.addWidget(self._row_text(title, desc), 1)
        h.addWidget(right, 0, Qt.AlignVCenter)

    # ── 通用 ────────────────────────────────────────────────────
    def _build_general(self, lay: QVBoxLayout) -> None:
        self._sec_head(lay, "通用", "改动即时生效，不需要保存。")
        self._close_to_tray = self._make_toggle(
            lay, "关闭主窗口时隐藏到托盘", "关闭后仍在后台监听热键与语音；关掉则直接退出进程。",
            "ui.close_to_tray", bool(sio.get_path(self._yaml, "ui.close_to_tray", True)),
        )
        self._show_on_start = self._make_toggle(
            lay, "启动时打开主窗口", "关闭后启动只留在系统托盘；下次启动生效。",
            "ui.show_on_start", bool(sio.get_path(self._yaml, "ui.show_on_start", True)),
        )
        self._add_info_row(lay, "单实例保护", "重复启动只会唤醒已有窗口并退出，不会出现两个托盘图标。",
                           Pill("已启用", "ok"))
        self._idle = self._make_spin(
            lay, "会话空闲超时", "opencode 会话多久没有活动后释放（秒）。",
            10, 86400, int(sio.get_path(self._yaml, "opencode.idle_timeout_s", 300) or 300),
        )

    # ── 外观 ────────────────────────────────────────────────────
    def _build_appearance(self, lay: QVBoxLayout) -> None:
        self._sec_head(lay, "外观", "浅色与深色两套主题；切换后界面立即原地换色，不重建窗口。")
        self._group_label(lay, "主题")
        _row, h = self._row(lay)
        h.addWidget(self._row_text("颜色模式", "浅色为默认；深色按层级区分侧栏、画布与浮层。"), 1)
        self._theme = SegmentedControl([("light", "浅色"), ("dark", "深色")])
        self._theme.set_value(T.current_mode())
        self._theme.changed.connect(self._on_theme_changed)
        h.addWidget(self._theme, 0, Qt.AlignVCenter)
        self._group_label(lay, "字体")
        self._add_info_row(lay, "界面字体", "跟随系统无衬线（Segoe UI / 微软雅黑 UI）。",
                           self._code_chip("系统默认"))
        self._add_info_row(lay, "代码字体", "用于命令、会话 ID 与 Diff。", self._code_chip("Cascadia Mono"))

    @staticmethod
    def _code_chip(text: str) -> QLabel:
        lb = QLabel(text)
        lb.setFont(T.qfont(12, 400, T.MONO))
        T.style(
            lb,
            lambda w: (
                f"color: {T.TEXT_2}; background: {T.BG_SUBTLE}; border: 1px solid {T.LINE}; "
                f"border-radius: 7px; padding: 4px 10px;"
            ),
        )
        return lb

    # ── 语音与路由 ──────────────────────────────────────────────
    def _build_voice(self, lay: QVBoxLayout) -> None:
        self._sec_head(lay, "语音与路由", "语音与打字共用同一条链路：自动分流 → Agent 执行 → 语音播报。")
        self._tts_enabled = self._make_toggle(
            lay, "语音播报回复", "用 MiMo 流式 TTS 边收边播；关闭后只显示文字。",
            "tts.enabled", bool(sio.get_path(self._yaml, "tts.enabled", True)),
        )
        self._add_info_row(lay, "路由策略", "闲聊由 DeepSeek 直接回答；实时信息、文件与命令交给 opencode；界面操作交给电脑操控。",
                           Pill("自动分流", "accent"))
        self._add_field(lay, "hotkey.speak", "语音热键", "全局唤起聆听；活动时按 Esc 立即停止录音或播报。")
        self._confirm_timeout = self._make_spin(
            lay, "危险操作确认超时", "超时未答复按拒绝处理（秒）。",
            1, 120, int(sio.get_path(self._yaml, "safety.confirm_timeout_s", 8) or 8),
        )
        self._group_label(lay, "语音输入")
        self._add_field(lay, "hotkey.mode", "热键模式", "tap = 按一下开始聆听；hold = 按住说话、松开提交。", placeholder="tap")
        self._add_mic_row(lay)
        self._silence_stop = self._make_spin(
            lay, "静音自动结束（秒）", "已开口后连续静音超过该秒数自动结束聆听；0 = 关闭。",
            0, 300, int(sio.get_path(self._yaml, "asr.silence_stop_s", 30) or 0),
        )
        self._add_field(lay, "asr.hotwords", "识别热词", "逗号分隔；规范写法自动纠正常见变体，或用「错=>对」替换。", placeholder="voicework, PySide6, 某错词=>正确词")
        self._filler_toggle = self._make_toggle(
            lay, "过滤口头禅", "去掉独立成词的「嗯 / 呃 / 那个 / um…」，不误删正文。",
            "asr.filler_words", bool(sio.get_path(self._yaml, "asr.filler_words", True)),
        )
        self._notify_toggle = self._make_toggle(
            lay, "任务通知", "工作台任务「需要你 / 已完成 / 失败」时弹托盘气泡。",
            "notifications.enabled", bool(sio.get_path(self._yaml, "notifications.enabled", True)),
        )
        self._notify_voice_toggle = self._make_toggle(
            lay, "通知语音播报", "收到任务通知时用 TTS 主动播报一句（工作区静音时只记未读）。",
            "notifications.voice", bool(sio.get_path(self._yaml, "notifications.voice", True)),
        )

    # ── 模型服务 ────────────────────────────────────────────────
    def _build_models(self, lay: QVBoxLayout) -> None:
        self._sec_head(lay, "模型服务", "连接项与密钥写入 .env；模型名等写入 config/settings.yaml。")
        self._group_label(lay, "LLM · 对话与视觉")
        self._add_field(lay, "llm.model", "模型名", "默认 deepseek-flash，同时复用于电脑操控视觉识别。")
        self._add_field(lay, "llm.base_url", "接口地址", "OpenAI 兼容的 /chat/completions 端点。")
        self._group_label(lay, "TTS · 语音合成")
        self._add_field(lay, "tts.model", "模型名", "小米 MiMo 流式语音合成模型。")
        self._add_field(lay, "tts.base_url", "接口地址", "MiMo 兼容接口地址。")
        self._add_field(lay, "tts.voice", "音色", "留空使用默认音色。", placeholder="留空 = 默认")
        self._group_label(lay, "ASR · 语音识别")
        self._add_field(lay, "asr.endpoint", "服务地址", "火山流式语音识别 2.0 的 WebSocket 地址。")
        self._add_field(lay, "asr.resource_id", "Resource ID", "例如 volc.seedasr.sauc.duration。")

        self._group_label(lay, "API 密钥（掩码显示）")
        labels = {
            "VOLC_ASR_API_KEY": "火山引擎语音识别",
            "DEEPSEEK_API_KEY": "DeepSeek 对话与视觉",
            "MIMO_API_KEY": "小米 MiMo 语音合成",
        }
        for key in sio.SECRET_KEYS:
            val = self._env.get(key, "")
            le = self._make_secret_field(lay, key, labels.get(key, ""), val,
                                         placeholder="已配置" if val else "未配置")
            self._secret_fields[key] = le

    # ── Agent 接入 ──────────────────────────────────────────────
    def _build_agents(self, lay: QVBoxLayout) -> None:
        self._sec_head(lay, "Agent 接入", "对话侧与工作台共用本机 Agent 能力。")
        self._add_field(lay, "opencode.base_url", "opencode 地址", "本机 opencode 后台服务地址（HTTP + SSE）。")
        self._add_field(lay, "opencode.workdir", "工作目录", "Agent 执行任务的默认目录。")
        self._add_info_row(lay, "电脑操控", "dsh-skydive；视觉模型复用 LLM 配置，按需启动 Node sidecar。",
                           Pill("按需启动", "neutral"))
        self._add_info_row(lay, "MCP server", "向 Claude Code、opencode 等工具提供 voicework_status / list_agents / speak。",
                           self._code_chip("stdio"))
        self._group_label(lay, "Agent Hooks（工作台状态与语音审批）")
        self._add_info_row(lay, "Hook 回环服务", "接收 Claude Code 等 CLI Agent 的「执行中 / 需要批准 / 完成 / 出错」上报，"
                           "映射到工作台时间线与通知中心。", self._code_chip("127.0.0.1"))
        self._hook_approve_toggle = self._make_toggle(
            lay, "接管工具审批", "开启后 Claude Code 的 PreToolUse 会等待 HUD / 语音「确认 / 取消」再放行；关闭时仅观察状态。",
            "hooks.approve_tools", bool(sio.get_path(self._yaml, "hooks.approve_tools", False)),
        )
        hrow = QHBoxLayout()
        hrow.setSpacing(8)
        hrow.addStretch(1)
        b_install = QPushButton("安装 Claude Code Hooks")
        b_install.setCursor(Qt.PointingHandCursor)
        b_install.clicked.connect(self._on_install_hooks)
        b_uninstall = QPushButton("卸载 Hooks")
        b_uninstall.setCursor(Qt.PointingHandCursor)
        b_uninstall.clicked.connect(self._on_uninstall_hooks)
        hrow.addWidget(b_install)
        hrow.addWidget(b_uninstall)
        wrap = QWidget()
        wrap.setStyleSheet("background: transparent; border: none;")
        wrap.setLayout(hrow)
        lay.addWidget(wrap)

    # ── 关于 ────────────────────────────────────────────────────
    def _build_about(self, lay: QVBoxLayout) -> None:
        self._sec_head(lay, "关于", "voicework 0.1.0 · 本地优先的桌面语音助手与 Agent 工作台。")
        self._add_info_row(lay, "云端模型", "DeepSeek（对话与视觉）、火山 ASR、小米 MiMo TTS。", self._code_chip("3 类"))
        self._add_info_row(lay, "本机能力", "opencode、dsh-skydive 电脑操控、PySide6 桌面外壳。", self._code_chip("本地"))
        self._about_theme_chip = self._code_chip("当前 " + ("浅色" if T.current_mode() == "light" else "深色"))
        T.bind(self._about_theme_chip, lambda w: w.setText("当前 " + ("浅色" if T.current_mode() == "light" else "深色")))
        self._add_info_row(lay, "界面风格", "Codex 风格：中性表面、圆角卡片、浅色 / 深色双主题。",
                           self._about_theme_chip)

    # ── 语音输入 / Hooks 辅助 ───────────────────────────────────
    def _add_mic_row(self, lay: QVBoxLayout) -> None:
        _row, h = self._row(lay)
        h.addWidget(self._row_text("麦克风", "选择输入设备；设备被拔出或不可用时自动回退系统默认。"), 1)
        self._mic_combo = QComboBox()
        self._mic_combo.setFixedHeight(32)
        self._mic_combo.setMinimumWidth(220)
        self._mic_combo.setMaximumWidth(292)
        T.style(
            self._mic_combo,
            lambda w: (
                f"QComboBox {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; border-radius: 9px; "
                f"padding: 0 10px; color: {T.TEXT}; font-size: 12.5px; }}"
                f"QComboBox::drop-down {{ border: none; width: 22px; }}"
            ),
        )
        self._mic_combo.currentIndexChanged.connect(self._on_mic_changed)
        h.addWidget(self._mic_combo, 0, Qt.AlignVCenter)
        b_ref = QPushButton("刷新")
        b_ref.setCursor(Qt.PointingHandCursor)
        b_ref.setFixedHeight(30)
        b_ref.clicked.connect(self._reload_mics)
        h.addWidget(b_ref, 0, Qt.AlignVCenter)
        self._mic_combo.blockSignals(True)
        self._reload_mics(emit=False)
        saved = str(sio.get_path(self._yaml, "asr.input_device", "") or "").strip()
        idx = self._mic_combo.findData(saved) if saved else 0
        self._mic_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._mic_combo.blockSignals(False)

    def _reload_mics(self, emit: bool = True) -> None:
        from ..audio.mic import list_input_devices

        cur = str(self._mic_combo.currentData() or "") if emit else str(sio.get_path(self._yaml, "asr.input_device", "") or "")
        self._mic_combo.blockSignals(True)
        self._mic_combo.clear()
        self._mic_combo.addItem("系统默认设备", "")
        for d in list_input_devices():
            label = d["name"] + ("（默认）" if d.get("default") else "")
            self._mic_combo.addItem(label, str(d["index"]))
        idx = self._mic_combo.findData(cur)
        self._mic_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._mic_combo.blockSignals(False)

    def _on_mic_changed(self, *_args) -> None:
        if not self._loading:
            self._auto_save()

    def _hooks_url(self) -> str:
        from ..agents import hooks as hook_mod

        port = int(sio.get_path(self._yaml, "hooks.port", hook_mod.DEFAULT_PORT) or hook_mod.DEFAULT_PORT)
        token = hook_mod.load_or_create_token()
        return f"http://127.0.0.1:{port}/h/{token}/claude"

    def _on_install_hooks(self) -> None:
        from .. import dialogs as dlg
        from ..agents import hooks as hook_mod

        approve = bool(self._hook_approve_toggle.isChecked())
        out = hook_mod.install_claude_hooks(self._hooks_url(), approve_tools=approve)
        if not out.get("ok"):
            dlg.info(self, "安装失败", str(out.get("error") or "未知错误"))
            return
        dlg.info(self, "已安装 Claude Code Hooks",
                 f"已写入 {out.get('path')}\n新增 {out.get('added')} 个 hook 事件；原配置已备份：{out.get('backup') or '(无原配置)'}\n"
                 "重启 Claude Code 后生效。若使用「接管工具审批」，请保持 voicework 正在运行。")

    def _on_uninstall_hooks(self) -> None:
        from .. import dialogs as dlg
        from ..agents import hooks as hook_mod

        if not dlg.ask_yes_no(self, "卸载 Claude Code Hooks", "从 ~/.claude/settings.json 移除 voicework 写入的 hooks？",
                              yes_text="卸载", no_text="取消", default_yes=False):
            return
        out = hook_mod.uninstall_claude_hooks()
        if not out.get("ok"):
            dlg.info(self, "卸载失败", str(out.get("error") or "未知错误"))
            return
        dlg.info(self, "已卸载", f"已移除 {out.get('removed')} 条 voicework hook。")

    # ── 字段工厂 ────────────────────────────────────────────────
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

    def _add_field(self, parent_lay: QVBoxLayout, path: str, label: str, desc: str = "",
                   placeholder: str = "") -> QLineEdit:
        """连接字段读写 .env；其余字面值字段读写 yaml（保留 ${...} 占位符）。"""
        var = sio.MODEL_FIELD_ENV.get(path) or self._env_var_name(sio.get_path(self._yaml, path, ""))
        if var:
            self._env_vars[path] = var
            val = self._env.get(var) or sio.MODEL_FIELD_DEFAULTS.get(path, "")
            source = f".env → {var}"
        else:
            raw = sio.get_path(self._yaml, path, "")
            val = str(raw or "")
            source = f"settings.yaml → {path}"
        _row, h = self._row(parent_lay)
        left = QWidget()
        left.setStyleSheet("background: transparent; border: none;")
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(2)
        lv.addWidget(_label(label, 14, 500, T.SANS, T.TEXT))
        if desc:
            lv.addWidget(_label(desc, 12.5, 400, T.SANS, T.TEXT_2, wrap=True))
        lv.addWidget(_label(source, 11, 400, T.MONO, T.TEXT_3))
        h.addWidget(left, 1)
        le = QLineEdit(val)
        le.setFixedHeight(32)
        le.setFixedWidth(292)
        T.bind(le, _style_line_edit)
        if placeholder:
            le.setPlaceholderText(placeholder)
        le.editingFinished.connect(self._on_field_edited)
        h.addWidget(le, 0, Qt.AlignVCenter)
        self._fields[path] = le
        return le

    def _make_secret_field(self, parent_lay: QVBoxLayout, key: str, label: str, value: str,
                           placeholder: str = "") -> QLineEdit:
        _row, h = self._row(parent_lay)
        h.addWidget(self._row_text(key, label), 1)
        le = QLineEdit(value)
        le.setFixedHeight(32)
        le.setFixedWidth(292)
        le.setEchoMode(QLineEdit.Password)
        T.bind(le, _style_line_edit)
        le.setPlaceholderText(placeholder)
        le.editingFinished.connect(self._on_field_edited)
        h.addWidget(le, 0, Qt.AlignVCenter)
        return le

    def _make_spin(self, parent_lay: QVBoxLayout, title: str, desc: str, lo: int, hi: int, val: int) -> QSpinBox:
        _row, h = self._row(parent_lay)
        h.addWidget(self._row_text(title, desc), 1)
        sp = QSpinBox()
        sp.setButtonSymbols(QAbstractSpinBox.NoButtons)
        sp.setRange(lo, hi)
        sp.setValue(val)
        sp.setFixedHeight(32)
        sp.setFixedWidth(110)
        sp.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        T.style(sp, lambda w: _input_qss(mono=True) + " QSpinBox { padding-right: 10px; }")
        sp.valueChanged.connect(self._on_spin_changed)
        h.addWidget(sp, 0, Qt.AlignVCenter)
        return sp

    def _make_toggle(self, parent_lay: QVBoxLayout, title: str, desc: str, path: str, checked: bool) -> ToggleSwitch:
        _row, h = self._row(parent_lay)
        h.addWidget(self._row_text(title, desc), 1)
        sw = ToggleSwitch()
        sw.setChecked(checked)
        sw.toggled.connect(self._on_toggle_changed)
        h.addWidget(sw, 0, Qt.AlignVCenter)
        return sw

    # ── 自动保存触发 ────────────────────────────────────────────
    def _on_field_edited(self) -> None:
        if not self._loading:
            self._auto_save()

    def _on_spin_changed(self, *_args) -> None:
        if not self._loading:
            self._save_timer.start()

    def _on_toggle_changed(self, *_args) -> None:
        if not self._loading:
            self._save_timer.stop()
            self._auto_save()

    def _on_theme_changed(self, _key: str) -> None:
        if self._loading:
            return
        self._save_timer.stop()
        self._auto_save()

    def _auto_save(self) -> None:
        if self._loading:
            return
        self._on_save()

    # ── 数据 ────────────────────────────────────────────────────
    def reload(self) -> None:
        self._loading = True
        try:
            self._save_timer.stop()
            self._yaml = sio.load_yaml_raw()
            self._env = sio.load_env_values()
            for path, le in self._fields.items():
                if path in self._env_vars:
                    continue
                cur = sio.get_path(self._yaml, path, "")
                le.setText(str(cur or ""))
            for path, var in self._env_vars.items():
                le = self._fields.get(path)
                if le is None:
                    continue
                le.setText(self._env.get(var) or sio.MODEL_FIELD_DEFAULTS.get(path, ""))
                le.setCursorPosition(0)
            self._idle.setValue(int(sio.get_path(self._yaml, "opencode.idle_timeout_s", 300) or 300))
            self._confirm_timeout.setValue(int(sio.get_path(self._yaml, "safety.confirm_timeout_s", 8) or 8))
            self._close_to_tray.setChecked(bool(sio.get_path(self._yaml, "ui.close_to_tray", True)))
            self._show_on_start.setChecked(bool(sio.get_path(self._yaml, "ui.show_on_start", True)))
            self._tts_enabled.setChecked(bool(sio.get_path(self._yaml, "tts.enabled", True)))
            try:
                self._silence_stop.setValue(int(sio.get_path(self._yaml, "asr.silence_stop_s", 30) or 0))
                self._filler_toggle.setChecked(bool(sio.get_path(self._yaml, "asr.filler_words", True)))
                self._notify_toggle.setChecked(bool(sio.get_path(self._yaml, "notifications.enabled", True)))
                self._notify_voice_toggle.setChecked(bool(sio.get_path(self._yaml, "notifications.voice", True)))
                self._hook_approve_toggle.setChecked(bool(sio.get_path(self._yaml, "hooks.approve_tools", False)))
                saved_dev = str(sio.get_path(self._yaml, "asr.input_device", "") or "").strip()
                idx = self._mic_combo.findData(saved_dev) if saved_dev else 0
                self._mic_combo.blockSignals(True)
                self._mic_combo.setCurrentIndex(idx if idx >= 0 else 0)
                self._mic_combo.blockSignals(False)
            except Exception:  # noqa: BLE001
                pass
            self._theme.set_value(T.normalize_mode(sio.get_path(self._yaml, "ui.theme", T.current_mode())))
            for key, le in self._secret_fields.items():
                val = self._env.get(key, "")
                le.setText(val)
                le.setPlaceholderText("已配置" if val else "未配置")
        finally:
            self._loading = False

    def _on_reset(self) -> None:
        """恢复默认值：确认 → 备份当前配置 → 读取出厂基线 → 保留 chat.models → 写回并立即生效。"""
        from . import dialogs

        ok = dialogs.ask_yes_no(
            self,
            "恢复默认值",
            "将把所有行为设置恢复为出厂默认值：外观、语音与路由、模型服务地址与模型名、Agent 接入、Hooks 等都会回到默认。\n\n"
            "· 自定义对话模型档案（chat.models）会保留\n"
            "· .env 中的 API 密钥不受影响\n"
            "· 工作台数据、历史、记忆、MCP / 技能 / 插件配置不会改动",
            "当前配置会先备份到数据目录的 server_backups。",
            yes_text="恢复默认值", no_text="取消", default_yes=False,
        )
        if not ok:
            return
        defaults = sio.load_default_yaml()
        if not defaults:
            self._show_status("恢复失败：默认配置缺失或损坏", "err")
            return
        old = sio.load_yaml_raw()
        models = sio.get_path(old, "chat.models", None)
        if isinstance(models, list) and models:
            sio.set_path(defaults, "chat.models", models)
        try:
            import time

            from ..settings import DATA_DIR

            cur_path = sio.current_settings_path()
            if cur_path.is_file():
                bdir = DATA_DIR / "server_backups"
                bdir.mkdir(parents=True, exist_ok=True)
                bp = bdir / f"settings.{time.strftime('%Y%m%d-%H%M%S')}.yaml"
                bp.write_text(cur_path.read_text(encoding="utf-8"), encoding="utf-8")
            sio.save_yaml_raw(defaults)
        except Exception as e:  # noqa: BLE001
            self._show_status(f"恢复失败: {e}", "err")
            return
        self.reload()
        self._show_status("已恢复默认值 " + time.strftime("%H:%M"), "ok")
        if self._on_saved:
            self._on_saved()
        self.saved.emit()

    def _show_status(self, text: str, tone: str = "ok") -> None:
        key = "OK" if tone == "ok" else "ERR"
        T.style(self._status, lambda w, key=key: f"color: {T.c(key)}; background: transparent; border: none;")
        self._status.setText(text)
        if tone == "ok":
            QTimer.singleShot(2000, lambda: self._status.setText(""))

    def _on_save(self) -> None:
        if self._loading:
            return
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
            self._show_status(f".env 保存失败: {e}", "err")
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
        sio.set_path(self._yaml, "ui.theme", self._theme.value() or T.current_mode())
        sio.set_path(self._yaml, "tts.enabled", bool(self._tts_enabled.isChecked()))
        sio.set_path(self._yaml, "asr.silence_stop_s", int(self._silence_stop.value()))
        sio.set_path(self._yaml, "asr.filler_words", bool(self._filler_toggle.isChecked()))
        sio.set_path(self._yaml, "asr.input_device", str(self._mic_combo.currentData() or ""))
        sio.set_path(self._yaml, "notifications.enabled", bool(self._notify_toggle.isChecked()))
        sio.set_path(self._yaml, "notifications.voice", bool(self._notify_voice_toggle.isChecked()))
        sio.set_path(self._yaml, "hooks.approve_tools", bool(self._hook_approve_toggle.isChecked()))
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
            self._show_status(f"保存失败: {e}", "err")
            return
        import datetime

        self._show_status("已自动保存 / " + datetime.datetime.now().strftime("%H:%M"), "ok")
        if self._on_saved:
            self._on_saved()
        self.saved.emit()


# ══ 关于页 ══════════════════════════════════════════════════════
class AboutPage(QWidget):
    _ROWS: list[tuple[str, str]] = [
        ("界面框架", "PySide6 (Qt 6)"),
        ("语音识别", "火山豆包流式 ASR 2.0"),
        ("意图与闲聊", "DeepSeek / 关闭思考"),
        ("桌面执行", "本机 opencode / SSE"),
        ("语音播报", "MiMo TTS / 边收边播"),
        ("电脑操控", "dsh-skydive / 视觉 LLM + 原生桥"),
        ("配置文件", "config/settings.yaml"),
        ("密钥文件", ".env（只写密钥）"),
        ("历史记录", "data/history.jsonl"),
        ("界面行为", "ui.close_to_tray / ui.show_on_start / ui.theme"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AboutPage")
        T.bg(self, "BG")
        host, il = _centered_host(720)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(10)
        top.addWidget(GeomMark(28), 0, Qt.AlignVCenter)
        name = _label("voicework", 16, 650, T.SANS, T.TEXT)
        top.addWidget(name, 0, Qt.AlignVCenter)
        ver = Pill("0.1.0", "neutral")
        top.addWidget(ver, 0, Qt.AlignVCenter)
        top.addStretch(1)
        il.addLayout(top)
        il.addSpacing(22)

        il.addWidget(_label("说出来，它就去做。", 30, 620, T.SANS, T.TEXT))
        para = _label(
            "本地优先的 Windows 语音助手：按 Ctrl+Alt+Space 说一句，识别、判断、执行、播报在一张桌面上完成。"
            "能直接回答的就直接说给你听，要动手的交给本机 opencode 或电脑操控。",
            14.5, 400, T.SANS, T.TEXT_2, wrap=True,
        )
        para.setContentsMargins(0, 10, 0, 8)
        il.addWidget(para)

        grid = QHBoxLayout()
        grid.setContentsMargins(0, 18, 0, 0)
        grid.setSpacing(40)
        grid.setAlignment(Qt.AlignTop)
        for start, end in ((0, 6), (6, 10)):
            col = QVBoxLayout()
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(0)
            for k, v in self._ROWS[start:end]:
                row = QFrame()
                T.style(row, lambda w: f"QFrame {{ background: transparent; border: none; border-bottom: 1px solid {T.LINE}; }}")
                rh = QHBoxLayout(row)
                rh.setContentsMargins(0, 11, 0, 11)
                rh.setSpacing(12)
                kl = _label(k, 13.5, 400, T.SANS, T.TEXT_2)
                kl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                rh.addWidget(kl, 0, Qt.AlignVCenter)
                rh.addStretch(1)
                vl = _label(v, 12.5, 400, T.MONO, T.TEXT)
                vl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                rh.addWidget(vl, 0, Qt.AlignVCenter)
                col.addWidget(row)
            grid.addLayout(col, 1)
        il.addLayout(grid)

        kbd = QFrame()
        T.style(kbd, lambda w: f"QFrame {{ background: transparent; border: none; border-top: 1px solid {T.LINE}; }}")
        kl = QHBoxLayout(kbd)
        kl.setContentsMargins(0, 16, 0, 0)
        kl.setSpacing(12)
        kt = QVBoxLayout()
        kt.setContentsMargins(0, 0, 0, 0)
        kt.setSpacing(2)
        kt.addWidget(_label("全局听写", 14, 500, T.SANS, T.TEXT))
        kt.addWidget(_label("说完一句自动停下；按 Esc 打断播报与 opencode 任务。", 12.5, 400, T.SANS, T.TEXT_2))
        kl.addLayout(kt, 1)
        for k in ("Ctrl", "Alt", "Space"):
            kc = QLabel(k)
            kc.setFont(T.qfont(12, 400, T.MONO))
            T.style(
                kc,
                lambda w: (
                    f"color: {T.TEXT_2}; background: {T.BG_SUBTLE}; border: 1px solid {T.LINE}; "
                    f"border-radius: 6px; padding: 4px 9px;"
                ),
            )
            kl.addWidget(kc, 0, Qt.AlignVCenter)
        kw = QVBoxLayout()
        kw.setContentsMargins(0, 24, 0, 0)
        kw.addWidget(kbd)
        il.addLayout(kw)
        il.addStretch(1)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(_scroll_area(host, "AboutScroll"))


# ══ Agent 接入页 ════════════════════════════════════════════════
def sort_agent_infos(infos: list[Any]) -> list[Any]:
    """Agent 接入页默认排序：已接入 voicework 的最前，其次已安装（可写入优先），未安装置底；同级保持原顺序。"""

    def _tier(a: Any) -> int:
        if getattr(a, "voicework_connected", False):
            return 0
        if getattr(a, "installed", False):
            return 1 if getattr(a, "key", "") in SUPPORTED_MCP_AGENTS else 2
        return 3

    return [a for _, a in sorted(enumerate(infos), key=lambda p: (_tier(p[1]), p[0]))]


class AgentsPage(QWidget):
    """本机 agent 接入管理：探测 + 状态 + 接入 voicework MCP（确认后写入，自动备份）。"""

    def __init__(self, on_reprobe: Callable[[], None] | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("AgentsPage")
        T.bg(self, "BG")
        self._on_reprobe = on_reprobe
        self._cards: dict[str, dict] = {}
        self._infos: dict[str, Any] = {}
        self._rows_lay: QVBoxLayout | None = None

        host, il = _centered_host(960, margin_h=36)
        il.addWidget(_label("Agent 接入", 24, 620, T.SANS, T.TEXT))
        desc = _label(
            "本机已安装的 coding agent 与 voice&work 接入状态（含 Claude、Gemini、Copilot、Hermes、Kimi Code、"
            "CodeBuddy、Qwen、Qoder、iFlow、TRAE、WorkBuddy、MiniMax Code、DeepSeek Harness、ZCode 等）。"
            "接入后 voice&work 会作为 MCP server 出现在它们里。",
            13.5, 400, T.SANS, T.TEXT_2, wrap=True,
        )
        desc.setContentsMargins(0, 8, 0, 0)
        il.addWidget(desc)
        self._cc = _label("", 12, 400, T.MONO, T.TEXT_3, wrap=True)
        self._cc.setContentsMargins(0, 10, 0, 0)
        il.addWidget(self._cc)
        il.addSpacing(14)

        self._card = QFrame()
        self._card.setObjectName("AgentCard")
        T.style(
            self._card,
            lambda w: f"QFrame#AgentCard {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE}; border-radius: 14px; }}",
        )
        self._list_box = QVBoxLayout(self._card)
        self._list_box.setContentsMargins(0, 2, 0, 2)
        self._list_box.setSpacing(0)
        il.addWidget(self._card)

        row = QHBoxLayout()
        row.setContentsMargins(0, 16, 0, 0)
        self._reprobe = _ghost_btn("重新探测", 32)
        self._reprobe.clicked.connect(self._on_reprobe_clicked)
        row.addWidget(self._reprobe, 0)
        row.addStretch(1)
        il.addLayout(row)
        il.addStretch(1)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(_scroll_area(host, "AgentsScroll"))

    def _on_reprobe_clicked(self) -> None:
        if self._on_reprobe:
            self._on_reprobe()

    def set_agents(self, infos: list[Any], cc_status=None) -> None:
        """刷新列表。infos: list[AgentInfo]；cc_status: CCStatus | None。"""
        while self._list_box.count():
            it = self._list_box.takeAt(0)
            if it.widget():
                w = it.widget()
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._cards.clear()
        self._infos = {a.key: a for a in infos}

        if cc_status is not None and getattr(cc_status, "available", False):
            names = ", ".join(f"{k}={v['name']}" for k, v in cc_status.current.items()) or "无"
            self._cc.setText(f"CC Switch：已连接（{names}）")
        else:
            self._cc.setText("CC Switch：未检测到（%USERPROFILE%\\.cc-switch）")

        if not infos:
            empty = _label("未探测到可管理的 Agent。", 13, 400, T.SANS, T.TEXT_3)
            empty.setContentsMargins(16, 14, 16, 14)
            self._list_box.addWidget(empty)
            return

        # 已接入的 Agent 默认排前（仅调整展示顺序，不改动 infos 原列表）
        infos = sort_agent_infos(infos)
        for i, a in enumerate(infos):
            row = QFrame()
            row.setObjectName("AgentRow")
            is_last = i == len(infos) - 1
            T.style(
                row,
                lambda w, last=is_last: (
                    "QFrame#AgentRow {{ background: transparent; border: none; "
                    + ("" if last else f"border-bottom: 1px solid {T.LINE};")
                    + " }}"
                ),
            )
            h = QHBoxLayout(row)
            h.setContentsMargins(16, 11, 14, 11)
            h.setSpacing(14)

            name_w = QWidget()
            name_w.setFixedWidth(188)
            name_w.setStyleSheet("background: transparent; border: none;")
            nv = QVBoxLayout(name_w)
            nv.setContentsMargins(0, 0, 0, 0)
            nv.setSpacing(2)
            nv.addWidget(_label(a.name, 13.5, 600, T.SANS, T.TEXT if a.installed else T.TEXT_2))
            status_txt = "已安装" if a.installed else "未安装"
            vendor = getattr(a, "vendor", "")
            if vendor:
                status_txt = f"{vendor} · {status_txt}"
            nv.addWidget(_label(status_txt, 11.5, 400, T.SANS, T.TEXT_3))
            h.addWidget(name_w, 0, Qt.AlignVCenter)

            exe = a.exe or "—"
            cfg_note = f"{a.mcp_count} 个 MCP" if a.config_exists else "无配置文件"
            if a.note:
                cfg_note += f"（{a.note}）"
            desc_txt = f"{exe} / {cfg_note}"
            if a.voicework_connected:
                desc_txt += " / 已接入 voice&work"
            desc = _label(desc_txt, 11.5, 400, T.MONO, T.TEXT_3, wrap=True)
            h.addWidget(desc, 1, Qt.AlignVCenter)

            if not a.installed:
                btn = _agent_action_btn("未安装", "disabled")
            elif a.key not in SUPPORTED_MCP_AGENTS:
                btn = _agent_action_btn("暂不支持", "disabled")
                btn.setToolTip("该 Agent 的 MCP 配置暂不支持自动写入")
            elif a.voicework_connected:
                btn = _agent_action_btn("移除", "remove")
                btn.clicked.connect(lambda _=False, key=a.key: self._toggle(key))
            else:
                btn = _agent_action_btn("接入", "connect")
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
