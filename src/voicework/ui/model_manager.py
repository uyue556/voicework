"""自定义对话模型管理弹窗：增删改 settings.yaml 的 chat.models，并把 API Key 写进 .env。"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import settings_io as sio
from . import theme as T
from .dialogs import _dialog_button, _label
from .title_bar import FramelessDialog

_MODEL_KEYS = ("id", "label", "base_url", "api_key", "model", "temperature", "max_tokens", "thinking")


def _field_qss() -> str:
    return (
        f"QLineEdit, QDoubleSpinBox, QSpinBox {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; "
        f"border-radius: 8px; padding: 0 10px; color: {T.TEXT}; font-family: {T.SANS_QSS}; font-size: 13px; }}"
        f"QLineEdit:focus, QDoubleSpinBox:focus, QSpinBox:focus {{ border-color: {T.TEXT_3}; }}"
        f"QLineEdit:disabled {{ color: {T.TEXT_3}; }}"
    )


def _env_var_from_value(raw: Any) -> str:
    s = str(raw or "").strip()
    if s.startswith("${") and s.endswith("}"):
        return s[2:-1].strip()
    return ""


def _next_env_var(existing: list[str]) -> str:
    used = set(existing)
    for i in range(1, 1000):
        name = f"CUSTOM_MODEL_{i}_API_KEY"
        if name not in used:
            return name
    return "CUSTOM_MODEL_API_KEY"


class CustomModelsDialog(FramelessDialog):
    """管理自定义对话模型（OpenAI 兼容端点）。"""

    saved = Signal()

    def __init__(self, parent=None):
        super().__init__(parent, title="自定义对话模型", subtitle="OpenAI 兼容接口；API Key 写入 .env，配置写入 settings.yaml 的 chat.models")
        self.setMinimumSize(780, 520)
        self._loading = False
        self._yaml = sio.load_yaml_raw()
        self._env = sio.load_env_values()
        self._models: list[dict[str, Any]] = []
        chat = self._yaml.get("chat") if isinstance(self._yaml.get("chat"), dict) else {}
        for m in (chat.get("models") or []):
            if isinstance(m, dict):
                item = {k: m.get(k, "") for k in _MODEL_KEYS}
                item["temperature"] = float(m.get("temperature", 0.1) or 0.1)
                item["max_tokens"] = int(m.get("max_tokens", 1024) or 1024)
                item["thinking"] = str(m.get("thinking") or "disabled")
                self._models.append(item)

        body = QHBoxLayout()
        body.setSpacing(16)
        self.body_layout.addLayout(body, 1)

        # ── 左：列表 + 增删 ──
        left = QVBoxLayout()
        left.setSpacing(8)
        self._list = QListWidget()
        self._list.setFixedWidth(220)
        self._list.setStyleSheet(
            f"QListWidget {{ background: {T.BG_SUBTLE}; border: 1px solid {T.LINE}; border-radius: 10px; "
            f"padding: 6px; color: {T.TEXT}; font-family: {T.SANS_QSS}; font-size: 13px; outline: none; }}"
            f"QListWidget::item {{ padding: 8px 8px; border-radius: 7px; }}"
            f"QListWidget::item:selected {{ background: {T.BG_ACTIVE}; color: {T.TEXT}; }}"
        )
        left.addWidget(self._list, 1)
        row = QHBoxLayout()
        row.setSpacing(8)
        b_add = _dialog_button("新增", primary=False)
        b_add.clicked.connect(self._on_add)
        b_del = _dialog_button("删除", primary=False)
        b_del.clicked.connect(self._on_delete)
        row.addWidget(b_add)
        row.addWidget(b_del)
        left.addLayout(row)
        body.addLayout(left, 0)

        # ── 右：表单 ──
        right = QVBoxLayout()
        right.setSpacing(10)
        self._empty_hint = _label("左侧还没有自定义模型，点「新增」添加一个。", 13, 400, T.SANS, T.TEXT_3, wrap=True)
        right.addWidget(self._empty_hint)
        self._form_host = QWidget()
        form = QFormLayout(self._form_host)
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        self._f_label = QLineEdit()
        self._f_label.setPlaceholderText("显示名称，例如：DeepSeek V3")
        self._f_model = QLineEdit()
        self._f_model.setPlaceholderText("接口的模型名，例如：deepseek-chat")
        self._f_base = QLineEdit()
        self._f_base.setPlaceholderText("https://api.deepseek.com 或兼容端点地址")
        self._f_key = QLineEdit()
        self._f_key.setEchoMode(QLineEdit.Password)
        self._f_key.setPlaceholderText("留空表示不需要密钥 / 保持已配置值")
        for f in (self._f_label, self._f_model, self._f_base, self._f_key):
            f.setFixedHeight(34)
            f.setStyleSheet(_field_qss())
        self._f_temp = QDoubleSpinBox()
        self._f_temp.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self._f_temp.setRange(0.0, 2.0)
        self._f_temp.setSingleStep(0.05)
        self._f_temp.setDecimals(2)
        self._f_temp.setFixedHeight(34)
        self._f_temp.setStyleSheet(_field_qss())
        self._f_max = QSpinBox()
        self._f_max.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self._f_max.setRange(64, 32768)
        self._f_max.setFixedHeight(34)
        self._f_max.setStyleSheet(_field_qss())
        self._f_think = QCheckBox("关闭思考（thinking disabled）")
        self._f_think.setStyleSheet(f"QCheckBox {{ color: {T.TEXT}; font-size: 13px; }}")

        for title, w in (
            ("显示名称", self._f_label),
            ("模型名", self._f_model),
            ("Base URL", self._f_base),
            ("API Key", self._f_key),
            ("温度", self._f_temp),
            ("最大 tokens", self._f_max),
            ("", self._f_think),
        ):
            if title:
                lb = _label(title, 12.5, 500, T.SANS, T.TEXT_2, wrap=False)
                form.addRow(lb, w)
            else:
                form.addRow("", w)
        right.addWidget(self._form_host)
        right.addStretch(1)

        self._status = _label("", 12.5, 400, T.SANS, T.TEXT_2, wrap=True)
        right.addWidget(self._status)
        body.addLayout(right, 1)

        # ── 底部按钮 ──
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self._btn_test = _dialog_button("测试连接", primary=False)
        self._btn_test.clicked.connect(self._on_test)
        foot.addWidget(self._btn_test)
        foot.addStretch(1)
        cancel = _dialog_button("取消", primary=False)
        cancel.clicked.connect(self.reject)
        foot.addWidget(cancel)
        save = _dialog_button("保存并关闭", primary=True)
        save.clicked.connect(self._on_save)
        foot.addWidget(save)
        self.body_layout.addLayout(foot)

        # 绑定表单字段变化 → 实时写回当前模型草稿
        self._f_label.textChanged.connect(lambda _t: self._on_form_changed("label", self._f_label.text()))
        self._f_model.textChanged.connect(lambda _t: self._on_form_changed("model", self._f_model.text()))
        self._f_base.textChanged.connect(lambda _t: self._on_form_changed("base_url", self._f_base.text()))
        self._f_key.textChanged.connect(lambda _t: self._on_form_changed("api_key_value", self._f_key.text()))
        self._f_temp.valueChanged.connect(lambda v: self._on_form_changed("temperature", round(float(v), 2)))
        self._f_max.valueChanged.connect(lambda v: self._on_form_changed("max_tokens", int(v)))
        self._f_think.toggled.connect(lambda on: self._on_form_changed("thinking", "disabled" if on else "enabled"))
        self._list.currentRowChanged.connect(self._on_row_changed)

        self._reload_list(select=0 if self._models else -1)

    # ── 列表 / 表单 ────────────────────────────────────────────
    def _reload_list(self, select: int = -1) -> None:
        self._loading = True
        try:
            self._list.clear()
            for m in self._models:
                self._list.addItem(str(m.get("label") or m.get("model") or "(未命名模型)"))
            if 0 <= select < len(self._models):
                self._list.setCurrentRow(select)
        finally:
            self._loading = False
        self._on_row_changed(select)

    def _current_index(self) -> int:
        return self._list.currentRow()

    def _on_row_changed(self, idx: int) -> None:
        if self._loading:
            return
        has = 0 <= idx < len(self._models)
        self._empty_hint.setVisible(not has)
        self._form_host.setVisible(has)
        self._btn_test.setEnabled(has)
        if not has:
            return
        m = self._models[idx]
        self._loading = True
        try:
            self._f_label.setText(str(m.get("label") or ""))
            self._f_model.setText(str(m.get("model") or ""))
            self._f_base.setText(str(m.get("base_url") or ""))
            var = _env_var_from_value(m.get("api_key"))
            self._f_key.setText(self._env.get(var, "") if var else str(m.get("api_key") or ""))
            self._f_key.setPlaceholderText(f"留空保持 {var} 不变" if var else "可留空（不需要密钥）")
            self._f_temp.setValue(float(m.get("temperature", 0.1) or 0.1))
            self._f_max.setValue(int(m.get("max_tokens", 1024) or 1024))
            self._f_think.setChecked(str(m.get("thinking") or "disabled") != "enabled")
        finally:
            self._loading = False

    def _on_form_changed(self, key: str, value: Any) -> None:
        if self._loading:
            return
        idx = self._current_index()
        if not (0 <= idx < len(self._models)):
            return
        m = self._models[idx]
        if key == "api_key_value":
            var = _env_var_from_value(m.get("api_key"))
            if not var:
                var = _next_env_var([_env_var_from_value(x.get("api_key")) for x in self._models])
                m["api_key"] = "${" + var + "}"
            if str(value).strip():
                self._env[var] = str(value).strip()
            return
        m[key] = value
        if key == "label":
            item = self._list.item(idx)
            if item is not None:
                item.setText(str(value or m.get("model") or "(未命名模型)"))

    def _on_add(self) -> None:
        used_env = [_env_var_from_value(x.get("api_key")) for x in self._models] + list(self._env.keys())
        existing_ids = {str(x.get("id") or "") for x in self._models}
        n = 1
        while f"model-{n}" in existing_ids:
            n += 1
        var = _next_env_var(used_env)
        self._models.append({
            "id": f"model-{n}", "label": "", "model": "", "base_url": "",
            "api_key": "${" + var + "}", "temperature": 0.1, "max_tokens": 1024, "thinking": "disabled",
        })
        self._reload_list(select=len(self._models) - 1)
        self._status.setText("")
        self._f_label.setFocus()

    def _on_delete(self) -> None:
        idx = self._current_index()
        if not (0 <= idx < len(self._models)):
            return
        self._models.pop(idx)
        self._reload_list(select=min(idx, len(self._models) - 1))
        self._status.setText("")

    # ── 测试连接 ────────────────────────────────────────────────
    def _on_test(self) -> None:
        idx = self._current_index()
        if not (0 <= idx < len(self._models)):
            return
        m = self._models[idx]
        model = str(m.get("model") or "").strip()
        base_url = str(m.get("base_url") or "").strip()
        if not model or not base_url:
            self._status.setText("请先填写「模型名」和「Base URL」")
            return
        var = _env_var_from_value(m.get("api_key"))
        api_key = (self._env.get(var, "") if var else str(m.get("api_key") or "")).strip() or "not-needed"
        try:
            from openai import OpenAI

            self._status.setText("正在测试连接…")
            from PySide6.QtWidgets import QApplication

            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                client = OpenAI(api_key=api_key, base_url=base_url, timeout=15.0, max_retries=0)
                resp = client.chat.completions.create(
                    model=model,
                    messages=[{"role": "user", "content": "ping"}],
                    max_tokens=1,
                    temperature=0,
                )
            finally:
                QApplication.restoreOverrideCursor()
            _ = resp
            self._status.setText(f"连接成功：{model}")
        except Exception as e:  # noqa: BLE001
            self._status.setText(f"连接失败：{type(e).__name__}: {str(e)[:160]}")

    # ── 保存 ────────────────────────────────────────────────────
    def _on_save(self) -> None:
        # 校验
        cleaned: list[dict[str, Any]] = []
        env_updates: dict[str, str] = {}
        seen_ids: set[str] = set()
        for i, m in enumerate(self._models):
            model = str(m.get("model") or "").strip()
            base_url = str(m.get("base_url") or "").strip()
            label = str(m.get("label") or model).strip()
            if not model or not base_url:
                self._list.setCurrentRow(i)
                self._status.setText("每个模型都需要填写「模型名」和「Base URL」")
                return
            mid = str(m.get("id") or "").strip()
            while not mid or mid in seen_ids:
                mid = f"model-{len(seen_ids) + 1}"
                if mid in seen_ids:
                    mid += "-x"
            seen_ids.add(mid)
            var = _env_var_from_value(m.get("api_key"))
            key_val = self._env.get(var, "") if var else str(m.get("api_key") or "")
            if var and key_val:
                env_updates[var] = key_val
            entry: dict[str, Any] = {
                "id": mid,
                "label": label or model,
                "base_url": base_url,
                "api_key": f"${{{var}}}" if (var and key_val) else "",
                "model": model,
                "temperature": round(float(m.get("temperature", 0.1) or 0.0), 2),
                "max_tokens": int(m.get("max_tokens", 1024) or 1024),
                "thinking": "disabled" if str(m.get("thinking") or "disabled") != "enabled" else "enabled",
            }
            cleaned.append(entry)
        try:
            data = sio.load_yaml_raw()
            chat = data.get("chat") if isinstance(data.get("chat"), dict) else {}
            chat.setdefault("default_route", "auto")
            chat.setdefault("default_agent", "opencode")
            chat.setdefault("default_workspace", "")
            chat.setdefault("default_chat_model", "")
            chat.setdefault("default_agent_model", "")
            chat["models"] = cleaned
            data["chat"] = chat
            sio.save_env_values(env_updates)
            sio.save_yaml_raw(data)
        except Exception as e:  # noqa: BLE001
            self._status.setText(f"保存失败：{type(e).__name__}: {e}")
            return
        self.saved.emit()
        self.accept()
