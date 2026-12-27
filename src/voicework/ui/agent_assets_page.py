"""Agent 资产页：MCP / 技能 / 插件的独立管理页面（左侧 Agent 列表 + 右侧资产卡片）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..agents.assets import KIND_MCP, KIND_PLUGIN, KIND_SKILL, AgentAssetService
from . import dialogs
from . import theme as T

_TITLES = {
    KIND_MCP: ("MCP", "管理各个 Agent 的 MCP 服务：查看、启用停用、增删改，或一键接入 voicework。"),
    KIND_SKILL: ("技能", "浏览与编辑各个 Agent 的 SKILL.md 技能：新建、修改、复制到其他 Agent、删除。"),
    KIND_PLUGIN: ("插件", "盘点各个 Agent 的插件：opencode 可启用停用 / 卸载 / 安装本地插件，其余（Claude Code、WorkBuddy、Gemini、DeepSeek Harness）只读浏览。"),
}
_EMPTY = {
    KIND_MCP: "该 Agent 还没有配置 MCP 服务。",
    KIND_SKILL: "该 Agent 还没有技能。点击「新建技能」创建一个。",
    KIND_PLUGIN: "该 Agent 未发现插件。",
}


def _label(text: str, px: int = 13, weight: int = 400, color: str = "", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    lb.setFont(T.qfont(px, weight, T.SANS))
    T.style(lb, lambda w, c=color or T.TEXT: f"color: {c}; background: transparent; border: none;")
    if wrap:
        lb.setWordWrap(True)
    return lb


def _btn(text: str, mode: str = "ghost", small: bool = True) -> QPushButton:
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedHeight(28 if small else 34)
    b.setFont(T.qfont(12 if small else 13, 500, T.SANS))

    def _qss(_w=None) -> str:
        if mode == "primary":
            return (f"QPushButton {{ background: {T.TEXT}; color: {T.BG}; border: none; border-radius: 8px; "
                    f"padding: 0 12px; font-weight: 550; }} QPushButton:hover {{ background: {T.TEXT_2}; }}")
        return (f"QPushButton {{ background: transparent; color: {T.TEXT_2}; border: 1px solid {T.LINE}; "
                f"border-radius: 8px; padding: 0 10px; }} QPushButton:hover {{ background: {T.BG_HOVER}; "
                f"color: {T.TEXT}; }}")

    T.style(b, _qss)
    return b


def _scroll(inner: QWidget) -> QScrollArea:
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setFrameShape(QFrame.NoFrame)
    sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    sc.setStyleSheet("QScrollArea { background: transparent; border: none; } QScrollArea > QWidget > QWidget { background: transparent; }")
    sc.setWidget(inner)
    return sc


def _open_path(path: str, is_file: bool = False) -> None:
    if not path:
        return
    p = Path(path)
    target = p.parent if is_file else p
    if target.exists():
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))


# ── 对话框 ──────────────────────────────────────────────────────
class McpEditDialog(QDialog):
    def __init__(self, parent=None, item: Any = None):
        super().__init__(parent)
        self._item = item
        self.setWindowTitle("编辑 MCP" if item is not None else "添加 MCP")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(8)

        def _row(label: str, w: QWidget) -> None:
            lay.addWidget(_label(label, 12, 500, T.TEXT_2))
            lay.addWidget(w)

        self._name = QLineEdit(getattr(item, "name", "") if item is not None else "")
        self._name.setPlaceholderText("例如 context7（字母/数字/._-）")
        self._name.setFixedHeight(32)
        _row("名称", self._name)
        self._transport = QComboBox()
        self._transport.setFixedHeight(32)
        for label, val in (("stdio（本地命令）", "stdio"), ("http", "http"), ("sse", "sse")):
            self._transport.addItem(label, val)
        meta = getattr(item, "meta", {}) or {} if item is not None else {}
        idx = self._transport.findData(str(meta.get("transport") or "stdio"))
        self._transport.setCurrentIndex(max(0, idx))
        _row("传输方式", self._transport)
        self._command = QLineEdit(str(meta.get("command") or ""))
        self._command.setPlaceholderText("启动命令，例如 npx")
        self._command.setFixedHeight(32)
        _row("命令（stdio）", self._command)
        self._args = QPlainTextEdit(" ".join(meta.get("args") or []))
        self._args.setPlaceholderText("参数，按空格或换行分隔，例如 -y @upstash/context7-mcp")
        self._args.setFixedHeight(58)
        _row("参数（stdio）", self._args)
        env_lines = "\n".join(f"{k}={v}" for k, v in (meta.get("env") or {}).items())
        self._env = QPlainTextEdit(env_lines)
        self._env.setPlaceholderText("环境变量，每行 KEY=VALUE（可留空）")
        self._env.setFixedHeight(58)
        _row("环境变量（stdio）", self._env)
        self._url = QLineEdit(str(meta.get("url") or ""))
        self._url.setPlaceholderText("远程 MCP 地址，例如 https://example.com/mcp")
        self._url.setFixedHeight(32)
        _row("URL（http / sse）", self._url)
        hdr_lines = "\n".join(f"{k}: {v}" for k, v in (meta.get("headers") or {}).items())
        self._headers = QPlainTextEdit(hdr_lines)
        self._headers.setPlaceholderText("请求头，每行 Key: Value（可留空）")
        self._headers.setFixedHeight(58)
        _row("请求头（http / sse）", self._headers)
        self._enabled = QCheckBox("启用")
        self._enabled.setChecked(bool(getattr(item, "enabled", True)) if item is not None else True)
        lay.addWidget(self._enabled)
        self._transport.currentIndexChanged.connect(self._sync_visibility)
        self._sync_visibility()
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = _btn("取消")
        cancel.clicked.connect(self.reject)
        ok = _btn("保存", "primary")
        ok.clicked.connect(self._on_ok)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)

    def _sync_visibility(self) -> None:
        remote = str(self._transport.currentData() or "stdio") != "stdio"
        for w in (self._command, self._args, self._env):
            w.setEnabled(not remote)
        for w in (self._url, self._headers):
            w.setEnabled(remote)

    def _on_ok(self) -> None:
        if not self._name.text().strip():
            dialogs.info(self, "无法保存", "请填写名称")
            return
        if str(self._transport.currentData()) == "stdio" and not self._command.text().strip():
            dialogs.info(self, "无法保存", "stdio 类型需要填写启动命令")
            return
        self.accept()

    @staticmethod
    def _kv_lines(text: str, sep: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for line in (text or "").splitlines():
            line = line.strip()
            if not line or sep not in line:
                continue
            k, v = line.split(sep, 1)
            if k.strip():
                out[k.strip()] = v.strip()
        return out

    def data(self) -> dict[str, Any]:
        transport = str(self._transport.currentData() or "stdio")
        raw_args = self._args.toPlainText().replace("\r", " ").replace("\n", " ")
        args = [a for a in raw_args.split(" ") if a.strip()]
        return {
            "name": self._name.text().strip(),
            "transport": transport,
            "command": self._command.text().strip(),
            "args": args,
            "env": self._kv_lines(self._env.toPlainText(), "="),
            "url": self._url.text().strip(),
            "headers": self._kv_lines(self._headers.toPlainText(), ":"),
            "enabled": bool(self._enabled.isChecked()),
        }


class SkillEditDialog(QDialog):
    def __init__(self, parent=None, name: str = "", content: str = "", is_new: bool = True):
        super().__init__(parent)
        self.setWindowTitle("新建技能" if is_new else f"编辑技能：{name}")
        self.setMinimumSize(640, 480)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(8)
        lay.addWidget(_label("技能名（目录名，字母/数字/._-）", 12, 500, T.TEXT_2))
        self._name = QLineEdit(name)
        self._name.setFixedHeight(32)
        self._name.setReadOnly(not is_new)
        lay.addWidget(self._name)
        lay.addWidget(_label("SKILL.md 内容（支持 YAML frontmatter：name / description）", 12, 500, T.TEXT_2))
        self._content = QPlainTextEdit(content)
        self._content.setFont(T.qfont(13, 400, T.MONO))
        lay.addWidget(self._content, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = _btn("取消")
        cancel.clicked.connect(self.reject)
        ok = _btn("保存", "primary")
        ok.clicked.connect(self._on_ok)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)

    def _on_ok(self) -> None:
        if not self._name.text().strip():
            dialogs.info(self, "无法保存", "请填写技能名")
            return
        self.accept()

    def data(self) -> tuple[str, str]:
        return self._name.text().strip(), self._content.toPlainText()


class SkillCopyDialog(QDialog):
    def __init__(self, parent, targets: list[tuple[str, str]]):
        super().__init__(parent)
        self.setWindowTitle("复制到其他 Agent")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(6)
        lay.addWidget(_label("选择目标 Agent（目标已存在同名技能会跳过）：", 12, 400, T.TEXT_2))
        self._boxes: list[tuple[str, QCheckBox]] = []
        for key, name in targets:
            cb = QCheckBox(f"{name}  ({key})")
            cb.setChecked(False)
            lay.addWidget(cb)
            self._boxes.append((key, cb))
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = _btn("取消")
        cancel.clicked.connect(self.reject)
        ok = _btn("复制", "primary")
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)

    def selected(self) -> list[str]:
        return [k for k, cb in self._boxes if cb.isChecked()]


# ── 页面 ────────────────────────────────────────────────────────
class AgentAssetsPage(QWidget):
    def __init__(self, kind: str, service: AgentAssetService | None = None, parent=None):
        super().__init__(parent)
        self.kind = kind
        self._svc = service or AgentAssetService()
        self._agents: list[dict[str, Any]] = []
        self._current_agent = ""
        self._filter = ""
        self._agent_btns: dict[str, QPushButton] = {}
        self._build_ui()
        self.reload()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 12)
        root.setSpacing(10)
        title, sub = _TITLES.get(self.kind, (self.kind, ""))
        head = QHBoxLayout()
        head.setSpacing(10)
        left = QVBoxLayout()
        left.setSpacing(4)
        left.addWidget(_label(title, 24, 620, T.TEXT))
        left.addWidget(_label(sub, 13, 400, T.TEXT_2))
        head.addLayout(left)
        head.addStretch(1)
        self._search = QLineEdit()
        self._search.setFixedHeight(32)
        self._search.setFixedWidth(190)
        self._search.setPlaceholderText("筛选 Agent…")
        T.style(self._search, lambda w: (
            f"QLineEdit {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; border-radius: 9px; "
            f"padding: 0 10px; color: {T.TEXT}; font-size: 13px; }}"))
        self._search.textChanged.connect(self._on_filter)
        head.addWidget(self._search, 0, Qt.AlignVCenter)
        b_ref = _btn("刷新", "ghost")
        b_ref.clicked.connect(self.reload)
        head.addWidget(b_ref, 0, Qt.AlignVCenter)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        root.addLayout(body, 1)
        # 左：Agent 列表
        self._agent_host = QWidget()
        self._agent_host.setStyleSheet("background: transparent;")
        self._agent_box = QVBoxLayout(self._agent_host)
        self._agent_box.setContentsMargins(0, 2, 2, 2)
        self._agent_box.setSpacing(2)
        self._agent_box.setAlignment(Qt.AlignTop)
        sc = _scroll(self._agent_host)
        sc.setFixedWidth(228)
        body.addWidget(sc)
        # 右：详情
        right = QVBoxLayout()
        right.setSpacing(8)
        rh = QHBoxLayout()
        rh.setSpacing(8)
        self._agent_title = _label("", 16, 600, T.TEXT)
        rh.addWidget(self._agent_title)
        self._agent_badge = _label("", 11.5, 400, T.TEXT_3)
        rh.addWidget(self._agent_badge)
        rh.addStretch(1)
        self._tools: dict[str, QPushButton] = {}

        def _tool(key: str, text: str, mode: str = "ghost") -> None:
            b = _btn(text, mode)
            self._tools[key] = b
            rh.addWidget(b)

        if self.kind == KIND_MCP:
            _tool("add", "+ 添加 MCP", "primary")
            _tool("install", "接入 voicework")
            _tool("uninstall", "移除 voicework")
            _tool("open", "打开配置目录")
        elif self.kind == KIND_SKILL:
            _tool("add", "+ 新建技能", "primary")
            _tool("open", "打开技能目录")
        elif self.kind == KIND_PLUGIN:
            _tool("add", "安装本地插件")
            _tool("open", "打开插件目录")
        right.addLayout(rh)
        self._agent_path = _label("", 11, 400, T.TEXT_3, wrap=True)
        right.addWidget(self._agent_path)
        self._hint = _label("", 12, 400, T.TEXT_2, wrap=True)
        right.addWidget(self._hint)
        self._cards_host = QWidget()
        self._cards_host.setStyleSheet("background: transparent;")
        self._cards_box = QVBoxLayout(self._cards_host)
        self._cards_box.setContentsMargins(0, 4, 6, 4)
        self._cards_box.setSpacing(8)
        self._cards_box.setAlignment(Qt.AlignTop)
        right.addWidget(_scroll(self._cards_host), 1)
        body.addLayout(right, 1)

    # ── 数据刷新 ────────────────────────────────────────────────
    def reload(self) -> None:
        try:
            self._agents = self._svc.agents(self.kind)
        except Exception as e:  # noqa: BLE001
            self._agents = []
            self._hint.setText(f"探测失败：{type(e).__name__}: {e}")
        keys = [a["key"] for a in self._agents]
        if self._current_agent not in keys:
            # 优先选有内容的已安装 Agent
            preferred = next((a["key"] for a in self._agents if a["installed"] and a["count"] > 0), "")
            self._current_agent = preferred or (keys[0] if keys else "")
        self._rebuild_agent_list()
        self._refresh_cards()

    def _on_filter(self, text: str) -> None:
        self._filter = (text or "").strip().lower()
        self._rebuild_agent_list()

    def _rebuild_agent_list(self) -> None:
        while self._agent_box.count():
            it = self._agent_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        self._agent_btns = {}
        visible = [a for a in self._agents if not self._filter or self._filter in a["name"].lower() or self._filter in a["key"].lower()]
        # 未检测到的折叠在底部，降低噪音
        shown = [a for a in visible if a["installed"] or a["count"] > 0]
        others = [a for a in visible if a not in shown]
        for a in shown + others:
            b = QPushButton()
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(38)
            b.setFont(T.qfont(12.5, 500 if a["key"] == self._current_agent else 400, T.SANS))
            mark = "● " if a["installed"] or a["count"] > 0 else "○ "
            suffix = f"  {a['count']}" if a["count"] else ""
            b.setText(f"{mark}{a['name']}{suffix}")
            b.setToolTip(a.get("path") or "")
            key = a["key"]
            b.clicked.connect(lambda _=False, k=key: self._select_agent(k))
            self._apply_agent_btn_style(b, key == self._current_agent, bool(a["installed"] or a["count"] > 0))
            self._agent_box.addWidget(b)
            self._agent_btns[key] = b

    def _apply_agent_btn_style(self, b: QPushButton, active: bool, ok: bool) -> None:
        def _qss(_w=None) -> str:
            bg = T.BG_ACTIVE if active else "transparent"
            color = T.TEXT if active else (T.TEXT_2 if ok else T.TEXT_3)
            return (f"QPushButton {{ background: {bg}; color: {color}; border: none; border-radius: 9px; "
                    f"padding: 0 10px; text-align: left; }} QPushButton:hover {{ background: {T.BG_HOVER}; }}")
        T.style(b, _qss)

    def select_agent(self, key: str) -> None:
        if any(a["key"] == key for a in self._agents):
            self._current_agent = key
            self._rebuild_agent_list()
            self._refresh_cards()

    def _select_agent(self, key: str) -> None:
        self._current_agent = key
        for k, b in self._agent_btns.items():
            a = next((x for x in self._agents if x["key"] == k), None)
            self._apply_agent_btn_style(b, k == key, bool(a and (a["installed"] or a["count"] > 0)))
        self._refresh_cards()

    def _clear_cards(self) -> None:
        while self._cards_box.count():
            it = self._cards_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

    def _refresh_cards(self) -> None:
        self._clear_cards()
        agent = self._current_agent
        if not agent:
            self._agent_title.setText("未选择 Agent")
            self._agent_path.setText("")
            return
        info = next((a for a in self._agents if a["key"] == agent), None) or {}
        self._agent_title.setText(str(info.get("name") or agent))
        st = "已检测" if info.get("installed") else "未检测到命令"
        self._agent_badge.setText(f"{agent} · {st}")
        self._hint.setText("")
        try:
            res = self._svc.list_assets(self.kind, agent)
        except Exception as e:  # noqa: BLE001
            res = {"ok": False, "items": [], "error": f"{type(e).__name__}: {e}"}
        self._agent_path.setText(str(res.get("path") or (res.get("roots") or [""])[0] or ""))
        if not res.get("ok", True):
            self._hint.setText("⚠ " + str(res.get("error") or "读取失败"))
        items = res.get("items") or []
        self._bind_tools(agent, res)
        if not items:
            if self.kind == KIND_SKILL:
                self._hint.setText(_EMPTY[self.kind] + ("" if res.get("roots") else "（该 Agent 暂无已知技能目录）"))
            else:
                self._hint.setText(_EMPTY.get(self.kind, "暂无内容"))
            return
        for item in items:
            self._cards_box.addWidget(self._build_card(agent, item))

    def _bind_tools(self, agent: str, res: dict[str, Any]) -> None:
        for b in self._tools.values():
            try:
                if b.receivers(b.clicked) > 0:
                    b.clicked.disconnect()
            except Exception:  # noqa: BLE001
                pass
        if self.kind == KIND_MCP:
            self._tools["add"].clicked.connect(self._on_mcp_add)
            self._tools["install"].clicked.connect(lambda: self._on_voicework(True))
            self._tools["uninstall"].clicked.connect(lambda: self._on_voicework(False))
            self._tools["open"].clicked.connect(lambda: _open_path(str(res.get("path") or ""), True))
            self._tools["uninstall"].setEnabled(agent in _mk_supported())
        elif self.kind == KIND_SKILL:
            self._tools["add"].clicked.connect(self._on_skill_add)
            roots = res.get("roots") or []
            self._tools["open"].clicked.connect(lambda: _open_path(roots[0] if roots else ""))
        elif self.kind == KIND_PLUGIN:
            supports_install = agent == "opencode"
            self._tools["add"].setEnabled(supports_install)
            self._tools["add"].clicked.connect(self._on_plugin_install)
            roots = res.get("roots") or []
            self._tools["open"].clicked.connect(lambda: _open_path(roots[0] if roots else ""))

    def _build_card(self, agent: str, item: Any) -> QFrame:
        card = QFrame()
        T.style(card, lambda w: f"QFrame {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE}; border-radius: 10px; }}")
        outer = QVBoxLayout(card)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        dot = QLabel()
        dot.setFixedSize(7, 7)
        T.style(dot, lambda w: f"background: {T.OK if item.enabled else T.TEXT_3}; border-radius: 3px; border: none;")
        top.addWidget(dot, 0, Qt.AlignVCenter)
        top.addWidget(_label(str(item.name), 13.5, 600, T.TEXT), 0, Qt.AlignVCenter)
        meta = item.meta or {}
        if self.kind == KIND_MCP:
            badge = str(meta.get("transport") or "stdio").upper()
            if item.name == "voicework":
                badge += " · voicework"
        elif self.kind == KIND_SKILL:
            badge = f"技能 · {meta.get('size', 0)} B"
        else:
            ver = str(meta.get("version") or "")
            badge = ("插件" + (f" · v{ver}" if ver else ""))
        top.addWidget(_label(badge, 11, 400, T.TEXT_3), 0, Qt.AlignVCenter)
        if self.kind != KIND_MCP and not item.enabled:
            top.addWidget(_label("（未启用）", 11, 400, T.TEXT_3), 0, Qt.AlignVCenter)
        top.addStretch(1)
        if self.kind == KIND_MCP:
            b_t = _btn("停用" if item.enabled else "启用")
            b_t.clicked.connect(lambda _=False, it=item: self._on_mcp_toggle(it))
            b_e = _btn("编辑")
            b_e.clicked.connect(lambda _=False, it=item: self._on_mcp_edit(it))
            b_d = _btn("删除")
            b_d.clicked.connect(lambda _=False, it=item: self._on_mcp_delete(it))
            for b in (b_t, b_e, b_d):
                top.addWidget(b)
        elif self.kind == KIND_SKILL:
            b_e = _btn("编辑")
            b_e.clicked.connect(lambda _=False, it=item: self._on_skill_edit(it))
            b_c = _btn("复制到…")
            b_c.clicked.connect(lambda _=False, it=item: self._on_skill_copy(it))
            b_d = _btn("删除")
            b_d.clicked.connect(lambda _=False, it=item: self._on_skill_delete(it))
            for b in (b_e, b_c, b_d):
                top.addWidget(b)
        else:
            if meta.get("toggle") and not item.readonly:
                b_t = _btn("停用" if item.enabled else "启用")
                b_t.clicked.connect(lambda _=False, it=item: self._on_plugin_toggle(it))
                top.addWidget(b_t)
            if meta.get("uninstall") and not item.readonly:
                b_u = _btn("卸载")
                b_u.clicked.connect(lambda _=False, it=item: self._on_plugin_uninstall(it))
                top.addWidget(b_u)
            b_o = _btn("打开目录")
            b_o.clicked.connect(lambda _=False, it=item: _open_path(it.path, Path(it.path).is_file()))
            top.addWidget(b_o)
        outer.addLayout(top)
        if item.description:
            outer.addWidget(_label(str(item.description), 12, 400, T.TEXT_2, wrap=True))
        p = str(item.path or "")
        if p and self.kind != KIND_MCP:
            outer.addWidget(_label(p, 10.5, 400, T.TEXT_3, wrap=True))
        return card

    # ── MCP 事件 ────────────────────────────────────────────────
    def _on_mcp_add(self) -> None:
        dlg = McpEditDialog(self, None)
        if dlg.exec() != QDialog.Accepted:
            return
        d = dlg.data()
        out = self._svc.mcp_save(self._current_agent, d["name"], d)
        if not out.get("ok"):
            dialogs.info(self, "保存失败", str(out.get("error") or "未知错误"))
            return
        self.reload()

    def _on_mcp_edit(self, item: Any) -> None:
        dlg = McpEditDialog(self, item)
        if dlg.exec() != QDialog.Accepted:
            return
        d = dlg.data()
        out = self._svc.mcp_save(self._current_agent, d["name"], d, original_name=item.name)
        if not out.get("ok"):
            dialogs.info(self, "保存失败", str(out.get("error") or "未知错误"))
            return
        self.reload()

    def _on_mcp_delete(self, item: Any) -> None:
        if not dialogs.ask_yes_no(self, "删除 MCP", f"从 {self._current_agent} 删除 MCP「{item.name}」？",
                                  "修改前会自动备份原配置文件。", yes_text="删除", no_text="取消", default_yes=False):
            return
        out = self._svc.mcp_delete(self._current_agent, item.name)
        if not out.get("ok"):
            dialogs.info(self, "删除失败", str(out.get("error") or "未知错误"))
            return
        self.reload()

    def _on_mcp_toggle(self, item: Any) -> None:
        out = self._svc.mcp_set_enabled(self._current_agent, item.name, not item.enabled)
        if not out.get("ok"):
            dialogs.info(self, "操作失败", str(out.get("error") or "未知错误"))
            return
        self.reload()

    def _on_voicework(self, install: bool) -> None:
        agent = self._current_agent
        out = self._svc.mcp_install_voicework(agent) if install else self._svc.mcp_uninstall_voicework(agent)
        if not out.get("ok") and str(out.get("error") or ""):
            dialogs.info(self, "操作失败", str(out.get("error") or "未知错误"))
            return
        self.reload()

    # ── 技能事件 ────────────────────────────────────────────────
    def _on_skill_add(self) -> None:
        tpl = "---\nname: my-skill\ndescription: 用一句话说明这个技能做什么、什么时候使用\n---\n\n# My Skill\n\n在这里写具体步骤与注意事项。\n"
        dlg = SkillEditDialog(self, "", tpl, is_new=True)
        if dlg.exec() != QDialog.Accepted:
            return
        name, content = dlg.data()
        out = self._svc.skill_save(self._current_agent, name, content)
        if not out.get("ok"):
            dialogs.info(self, "保存失败", str(out.get("error") or "未知错误"))
            return
        self.reload()

    def _on_skill_edit(self, item: Any) -> None:
        res = self._svc.skill_read(self._current_agent, item.name)
        if not res.get("ok"):
            dialogs.info(self, "读取失败", str(res.get("error") or "未知错误"))
            return
        dlg = SkillEditDialog(self, item.name, str(res.get("content") or ""), is_new=False)
        if dlg.exec() != QDialog.Accepted:
            return
        name, content = dlg.data()
        out = self._svc.skill_save(self._current_agent, name, content, original_name=item.name)
        if not out.get("ok"):
            dialogs.info(self, "保存失败", str(out.get("error") or "未知错误"))
            return
        self.reload()

    def _on_skill_copy(self, item: Any) -> None:
        targets = [(k, name) for k, name in [(a["key"], a["name"]) for a in self._svc.agents(KIND_SKILL)] if k != self._current_agent]
        dlg = SkillCopyDialog(self, targets)
        if dlg.exec() != QDialog.Accepted:
            return
        chosen = dlg.selected()
        if not chosen:
            return
        out = self._svc.skill_copy(self._current_agent, item.name, chosen)
        msg = f"已复制到 {len(out.get('copied') or [])} 个 Agent。"
        if out.get("skipped"):
            msg += "\n跳过：" + "；".join(out["skipped"])
        if out.get("errors"):
            msg += "\n失败：" + "；".join(out["errors"])
        dialogs.info(self, "复制技能", msg)
        self.reload()

    def _on_skill_delete(self, item: Any) -> None:
        if not dialogs.ask_yes_no(self, "删除技能", f"从 {self._current_agent} 删除技能「{item.name}」？",
                                  "会先备份 SKILL.md。", yes_text="删除", no_text="取消", default_yes=False):
            return
        out = self._svc.skill_delete(self._current_agent, item.name)
        if not out.get("ok"):
            dialogs.info(self, "删除失败", str(out.get("error") or "未知错误"))
            return
        self.reload()

    # ── 插件事件 ────────────────────────────────────────────────
    def _on_plugin_toggle(self, item: Any) -> None:
        out = self._svc.plugin_set_enabled(self._current_agent, item.name, not item.enabled)
        if not out.get("ok"):
            dialogs.info(self, "操作失败", str(out.get("error") or "未知错误"))
            return
        self.reload()

    def _on_plugin_uninstall(self, item: Any) -> None:
        if not dialogs.ask_yes_no(self, "卸载插件", f"从 opencode 配置中移除插件「{item.name}」？",
                                  "只修改配置引用，不删除磁盘上的插件源码目录。", yes_text="卸载", no_text="取消", default_yes=False):
            return
        out = self._svc.plugin_uninstall(self._current_agent, item.name)
        if not out.get("ok"):
            dialogs.info(self, "卸载失败", str(out.get("error") or "未知错误"))
            return
        self.reload()

    def _on_plugin_install(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择本地插件目录（含 package.json）")
        if not path:
            return
        out = self._svc.plugin_install_local(self._current_agent, path)
        if not out.get("ok"):
            dialogs.info(self, "安装失败", str(out.get("error") or "未知错误"))
            return
        dialogs.info(self, "已安装本地插件", f"已写入 {self._current_agent} 配置：\n{out.get('package', '')}")
        self.reload()


def _mk_supported() -> set[str]:
    from ..agents.assets import mcp_adapter

    return {a for a in __import__("voicework.agents.registry", fromlist=["SUPPORTED_MCP_AGENTS"]).SUPPORTED_MCP_AGENTS
            if mcp_adapter.supported(a)}
