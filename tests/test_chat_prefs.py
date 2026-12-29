"""对话输入卡片三项功能测试：工作区 / 路由模式 / 自定义模型（含会话偏好持久化与 app 接线）。"""
from __future__ import annotations

import asyncio
import os
import shutil
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from voicework.agent import events as ev
from voicework.agent.events import Event, EventBus
from voicework.agent.runtime import AgentRuntime
from voicework.brain.llm import LLMClient, find_chat_model, list_chat_models
from voicework.chat_prefs import (
    ROUTE_AUTO,
    defaults_from_settings,
    normalize_prefs,
    prefs_from_meta,
)
from voicework.history import HistoryEntry, HistoryStore, new_entry
from voicework.settings import Settings
from voicework.ui import settings_io as sio

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def temp_settings(tmp_path, monkeypatch):
    import voicework.settings as st

    (tmp_path / "config").mkdir()
    shutil.copy2(ROOT / "config" / "settings.yaml", tmp_path / "config" / "settings.yaml")
    (tmp_path / ".env").write_text(
        "DEEPSEEK_API_KEY=dk\nMIMO_API_KEY=mk\nVOLC_ASR_API_KEY=ak\n", encoding="utf-8"
    )
    monkeypatch.setattr(st, "APP_HOME", tmp_path)
    monkeypatch.setattr(st, "CONFIG_DIR", tmp_path / "config")
    monkeypatch.setattr(sio, "CONFIG_DIR", tmp_path / "config")
    return tmp_path


# ── 偏好工具 ──────────────────────────────────────────────────────
def test_defaults_and_normalize_and_meta_merge():
    s = Settings({
        "llm": {"model": "deepseek-flash"},
        "opencode": {"workdir": "C:/default"},
        "chat": {
            "default_route": "agent",
            "default_agent": "claude",
            "default_workspace": "",
            "default_chat_model": "m1",
            "default_agent_model": "p/m",
        },
    })
    d = defaults_from_settings(s)
    assert d == {"workspace": "C:/default", "route": "agent", "agent": "claude",
                 "chat_model": "m1", "agent_model": "p/m"}

    # 非法路由回退设置里的默认路由；空工作区回退默认工作区；空 Agent 回退默认 Agent
    n = normalize_prefs({"workspace": "", "route": "bogus", "agent": "", "chat_model": "", "agent_model": None}, s)
    assert n == {"workspace": "C:/default", "route": "agent", "agent": "claude",
                 "chat_model": "", "agent_model": ""}
    n2 = normalize_prefs({"workspace": "", "route": "bogus"}, Settings({"opencode": {"workdir": "C:/d"}}))
    assert n2["route"] == "auto" and n2["agent"] == "opencode"
    # 旧值 route=opencode 兼容映射为 agent
    assert normalize_prefs({"route": "opencode"}, s)["route"] == "agent"

    # meta 里显式保存的空串优先（=明确选择“跟随默认”），缺省键用默认值
    m = prefs_from_meta({"route": "chat", "chat_model": ""}, s)
    assert m["route"] == "chat"
    assert m["chat_model"] == ""          # 显式空串覆盖 default_chat_model
    assert m["agent_model"] == "p/m"      # 缺失 → 默认值
    assert m["agent"] == "claude"         # 缺失 → 默认 Agent
    assert m["workspace"] == "C:/default"
    # 旧会话 meta：route=opencode → agent；旧数据无 agent → 默认 Agent
    leg = prefs_from_meta({"route": "opencode"}, Settings({"chat": {"default_route": "auto"}}))
    assert leg["route"] == "agent" and leg["agent"] == "opencode"


# ── 历史 meta 与 entry.route ─────────────────────────────────────
def test_history_prefs_and_route_roundtrip(tmp_path):
    store = HistoryStore(tmp_path / "history.jsonl")
    store.append(new_entry("q1", assistant="a1", thread_id="t1", route="auto_chat", agent="claude"))
    e = store.load()[0]
    assert e.route == "auto_chat" and e.agent == "claude"
    old = HistoryEntry.from_dict({"ts": 1.0, "user": "old"})
    assert old.route == "" and old.agent == ""  # 旧记录缺字段兼容

    assert store.get_prefs("t1") == {}
    assert store.set_prefs("t1", {"workspace": "C:/a", "route": "agent", "agent": "claude",
                                  "chat_model": "m1", "agent_model": "p/m"})
    assert store.get_prefs("t1") == {
        "workspace": "C:/a", "route": "agent", "agent": "claude", "chat_model": "m1", "agent_model": "p/m",
    }
    # 重命名 / 更新偏好互不破坏
    assert store.rename_conversation("t1", "新标题")
    assert store.set_prefs("t1", {"route": "chat"})
    assert store.get_prefs("t1")["workspace"] == "C:/a"
    assert store.get_prefs("t1")["route"] == "chat"
    assert store.get_prefs("t1")["agent"] == "claude"
    conv = store.conversations("")[0]
    assert conv.title == "新标题"
    # 会话级 opencode 工作区
    assert store.get_session_workspace("t1") == ""
    assert store.set_session_workspace("t1", "C:/ws")
    assert store.get_session_workspace("t1") == "C:/ws"
    # 删除会话清掉 meta
    assert store.delete_conversation("t1")
    assert store.get_prefs("t1") == {}


# ── 自定义对话模型档案与 LLMClient ───────────────────────────────
def test_chat_model_profiles_and_llm_override():
    s = Settings({
        "llm": {
            "provider": "deepseek", "api_key": "base-key", "base_url": "https://api.deepseek.com",
            "model": "deepseek-flash", "thinking": "disabled", "temperature": 0.1, "max_tokens": 1024,
        },
        "chat": {"models": [
            {"id": "m1", "label": "我的模型", "model": "mm-1", "base_url": "https://my.example/v1",
             "api_key": "${CUSTOM_KEY}", "temperature": 0.4, "max_tokens": 2048},
            {"id": "", "label": "空 id 忽略", "model": "x"},  # 非法项忽略
        ]},
        "opencode": {"workdir": "C:/default"},
    })
    opts = list_chat_models(s)
    assert [o["id"] for o in opts] == ["", "m1"]
    assert opts[0]["label"] == "DeepSeek V4.1 Flash"
    assert opts[1]["label"] == "我的模型" and opts[1]["model"] == "mm-1"
    prof = find_chat_model(s, "m1")
    assert prof is not None
    assert find_chat_model(s, "") is None and find_chat_model(s, "gone") is None

    base = LLMClient(s)
    assert base.model == "deepseek-flash" and base._provider == "deepseek"
    assert base._extra_body() == {"thinking": {"type": "disabled"}}
    custom = LLMClient(s, profile=prof)
    assert custom.model == "mm-1"
    assert custom._provider == "custom"
    assert custom._temperature == 0.4 and custom._max_tokens == 2048
    assert custom._extra_body() is None  # 自定义端点不发送 DeepSeek 专属参数
    assert str(custom._client.base_url).rstrip("/") == "https://my.example/v1"


# ── 运行时：路由 / 模型 / 工作区 ──────────────────────────────────
class _FakeSessions:
    def __init__(self):
        self.session_id = ""
        self.workdir = ""
        self.resumed: list[str] = []
        self.forgot = 0

    def set_workdir(self, w: str) -> None:
        self.workdir = w

    def resume(self, sid: str) -> None:
        self.resumed.append(sid)
        self.session_id = sid

    def forget(self) -> None:
        self.forgot += 1
        self.session_id = ""

    async def new_session(self, title: str = "") -> str:
        self.session_id = self.session_id or f"ses_{self.forgot + 1}"
        return self.session_id


class _FakeRunner:
    def __init__(self, bus: EventBus, sessions: _FakeSessions | None = None):
        self._bus = bus
        self._sessions = sessions
        self.prompts: list[str] = []
        self.models: list[str] = []
        self.fail: Exception | None = None

    async def run(self, text: str, model: str = "") -> None:
        self.prompts.append(text)
        self.models.append(model)
        if self.fail is not None:
            raise self.fail
        if self._sessions is not None and not self._sessions.session_id:
            await self._sessions.new_session()
        self._bus.emit(Event(ev.EVT_ASSISTANT_DELTA, {"delta": "已完成"}))


def _runtime(tmp_path, settings: Settings) -> AgentRuntime:
    store = HistoryStore(tmp_path / "history.jsonl")
    rt = AgentRuntime(settings, EventBus())
    rt._history = store
    return rt


def test_forced_chat_route_skips_classifier_and_uses_custom_model(tmp_path, monkeypatch):
    settings = Settings({
        "llm": {"provider": "deepseek", "api_key": "k", "base_url": "https://api.deepseek.com", "model": "deepseek-flash"},
        "tts": {"enabled": False},
        "opencode": {"workdir": "C:/default"},
        "chat": {"models": [
            {"id": "m1", "label": "M1", "model": "mm-1", "base_url": "https://my.example/v1", "api_key": "sk-x"},
        ]},
    })
    rt = _runtime(tmp_path, settings)
    rt.set_prefs({"workspace": "C:/a", "route": "chat", "chat_model": "m1", "agent_model": ""})

    calls = {"classify": 0, "models": []}

    async def fake_classify(text, llm=None):
        calls["classify"] += 1
        return "chat"

    monkeypatch.setattr("voicework.opencode.intent.classify_route", fake_classify)

    class _LLM:
        def __init__(self, s, profile=None):
            calls["models"].append((profile or {}).get("model") if profile else s.llm.get("model"))

        async def chat_stream(self, messages, tools=None):
            yield "好的"

    monkeypatch.setattr("voicework.brain.llm.LLMClient", _LLM)
    asyncio.run(rt._reply("今天天气怎么样，随便聊聊"))
    assert calls["classify"] == 0  # 强制路由跳过分流
    assert calls["models"] == ["mm-1"]
    row = rt._get_history().load()[-1]
    assert row.route == "chat" and row.agent == ""
    assert rt._get_history().get_prefs(row.thread_id) == {
        "workspace": "C:/a", "route": "chat", "agent": "opencode", "chat_model": "m1", "agent_model": "",
    }


def test_forced_opencode_route_workspace_and_agent_model(tmp_path, monkeypatch):
    # 故意不配 LLM Key：强制 opencode 不应被 LLM Key 检查拦住
    settings = Settings({
        "llm": {"api_key": ""},
        "tts": {"enabled": False},
        "opencode": {"workdir": "C:/default"},
        "chat": {},
    })
    rt = _runtime(tmp_path, settings)
    sessions = _FakeSessions()
    runner = _FakeRunner(rt._bus, sessions)
    rt._opencode_runner = runner
    rt._opencode_sessions = sessions
    rt._opencode_client = object()

    async def fake_classify(text, llm=None):
        raise AssertionError("强制路由不应调用分类器")

    monkeypatch.setattr("voicework.opencode.intent.classify_route", fake_classify)
    # 旧值 route=opencode 兼容映射为 route=agent（所选 Agent 缺省 opencode）
    rt.set_prefs({"workspace": "C:/a", "route": "opencode", "chat_model": "", "agent_model": "p/m#fast"})
    asyncio.run(rt._reply("随便说句话也强制走 opencode"))
    assert runner.prompts == ["随便说句话也强制走 opencode"]
    assert runner.models == ["p/m#fast"]
    assert sessions.workdir == "C:/a"
    assert rt._session_workspace == "C:/a"
    row = rt._get_history().load()[-1]
    assert row.route == "agent" and row.session_id and row.agent == "opencode"
    assert rt._get_history().get_session_workspace(row.thread_id) == "C:/a"

    # 第二轮（未配 agent_model）：沿用同一会话，不重复调用模型切换
    rt._prefs["agent_model"] = ""
    asyncio.run(rt._reply("继续"))
    assert runner.models[-1] == ""
    assert sessions.forgot == 0 and sessions.session_id

    # 会话内改工作区 → 下一条任务不复用旧会话
    rt._prefs["workspace"] = "C:/b"
    asyncio.run(rt._reply("换工作区"))
    assert sessions.workdir == "C:/b"
    assert sessions.forgot >= 1


def test_switch_conversation_restores_prefs_and_workspace_mismatch_drops_session(tmp_path):
    settings = Settings({"tts": {"enabled": False}, "opencode": {"workdir": "C:/default"}, "chat": {}})
    store = HistoryStore(tmp_path / "history.jsonl")
    store.append(new_entry("q", assistant="a", thread_id="ta", session_id="ses_1", route="opencode"))
    store.set_prefs("ta", {"workspace": "C:/a", "route": "chat", "chat_model": "", "agent_model": "p/m"})
    store.set_session_workspace("ta", "C:/a")
    rt = AgentRuntime(settings, EventBus())
    rt._history = store

    res = rt.switch_conversation("ta")
    assert res["ok"] and res["session_id"] == "ses_1"
    assert res["prefs"]["route"] == "chat" and res["prefs"]["workspace"] == "C:/a"
    assert rt.prefs()["agent_model"] == "p/m"

    # 工作区已变 → 不再恢复旧 opencode 会话
    store.set_prefs("ta", {"workspace": "C:/b"})
    res2 = rt.switch_conversation("ta")
    assert res2["ok"] and res2["session_id"] == ""
    assert res2["prefs"]["workspace"] == "C:/b"
    assert rt._resume_session_id == ""


# ── 对话页输入卡片 ────────────────────────────────────────────────
def test_chat_page_composer_prefs_chips_and_captions(qapp, tmp_path):
    from PySide6.QtWidgets import QLabel

    from voicework.ui.chat_page import ChatPage

    store = HistoryStore(tmp_path / "history.jsonl")
    store.append(HistoryEntry(ts=1.0, user="u1", assistant="a1", thread_id="t1", route="chat"))
    store.append(HistoryEntry(ts=2.0, user="u2", assistant="a2", thread_id="t1", route="auto_agent",
                              tools=[{"text": "ls", "ok": True}]))
    store.append(HistoryEntry(ts=3.0, user="u3", assistant="a3", thread_id="t1", route="computer"))
    store.append(HistoryEntry(ts=4.0, user="u4", assistant="a4", thread_id="t1", route="agent", agent="claude",
                              tools=[{"text": "ls", "ok": True}]))
    page = ChatPage(store)
    events: list[dict] = []
    openings: list[str] = []
    page.prefsChanged.connect(events.append)
    page.prefsMenuOpening.connect(openings.append)
    try:
        page.set_chat_options(
            [{"value": "C:/a", "label": "项目A", "hint": "C:/a"}, {"value": "C:/default", "label": "默认目录", "hint": "C:/default"}],
            [{"value": "", "label": "DeepSeek V4.1 Flash", "hint": "deepseek-flash"},
             {"value": "m1", "label": "我的模型", "hint": "mm-1"}],
            [{"value": "p/m", "label": "模型M · p/m"}],
            "默认模型：opencode/big",
            agents=[
                {"key": "opencode", "label": "opencode", "executable": True, "detail": "内置通道"},
                {"key": "claude", "label": "Claude Code", "executable": True, "detail": "CLI 无头模板"},
                {"key": "dsh", "label": "DeepSeek Harness", "executable": False, "detail": "仅终端交互 · 未配置无头模板"},
            ],
        )
        page.set_prefs({"workspace": "C:/a", "route": "auto", "agent": "opencode",
                        "chat_model": "", "agent_model": ""})
        c = page.composer
        assert c._proj._text == "项目A"
        assert c._agent._text == "opencode"
        assert c._route._text == "自动分流"
        assert c._model._text == "DeepSeek V4.1 Flash"

        # 旧路由值 opencode → 新语义 agent；Agent 切换发偏好变更
        page._apply_pref("route", "opencode")
        page._apply_pref("agent", "claude")
        page._apply_pref("chat_model", "m1")
        page._apply_pref("agent_model", "p/m")
        page._apply_pref("workspace", "C:/default")
        assert c._route._text == "交给 Agent"
        assert c._agent._text == "Claude Code"
        assert c._model._text == "我的模型"
        assert c._proj._text == "默认目录"
        assert "Agent：Claude Code · 模型：模型M · p/m" in c._model.toolTip()
        assert len(events) == 5 and events[-1]["workspace"] == "C:/default"
        assert events[1]["agent"] == "claude" and events[0]["route"] == "agent"
        page._apply_pref("route", "opencode")  # 规范化为 agent 后与当前相同：不重复发信号
        assert len(events) == 5
        page._apply_pref("route", "bogus")      # 非法值忽略
        assert page.prefs()["route"] == "agent"
        page._apply_pref("agent", "")           # 空 Agent 忽略
        assert page.prefs()["agent"] == "claude"

        # 菜单打开前会请求刷新候选项
        page.prefsMenuOpening.emit("model")
        assert openings == ["model"]

        # 历史消息按实际路由与所选 Agent 显示说明行 / 元信息
        page.open_conversation("t1")
        qapp.processEvents()
        caps = [w.text() for w in page.findChildren(QLabel)]
        assert "仅直接回答" in caps
        assert "自动分流 · 交给 Agent 执行" in caps
        assert "仅电脑操控" in caps
        assert "仅交给 Agent" in caps
        # 旧记录（无 agent 字段）回退 opencode；新记录用实际 Agent 显示名
        texts = [w.text() for w in page.findChildren(QLabel)]
        assert any("Claude Code" in t for t in texts)
        assert any(t.startswith("opencode · ") for t in texts)
    finally:
        page.close()


# ── 自定义模型管理弹窗 ───────────────────────────────────────────
def test_custom_models_dialog_saves_yaml_and_env(temp_settings, qapp):
    from voicework.ui.model_manager import CustomModelsDialog

    dlg = CustomModelsDialog()
    saved: list[int] = []
    dlg.saved.connect(lambda: saved.append(1))
    try:
        assert dlg._models == []
        dlg._on_add()
        dlg._f_label.setText("我的模型")
        dlg._f_model.setText("my-chat")
        dlg._f_base.setText("https://my.example/v1")
        dlg._f_key.setText("sk-secret")
        dlg._f_temp.setValue(0.35)
        dlg._f_max.setValue(2048)
        dlg._on_save()
        assert saved == [1]
        raw = sio.load_yaml_raw(temp_settings / "config" / "settings.yaml")
        models = raw["chat"]["models"]
        assert len(models) == 1
        m = models[0]
        assert m["label"] == "我的模型" and m["model"] == "my-chat"
        assert m["base_url"] == "https://my.example/v1"
        assert m["api_key"] == "${CUSTOM_MODEL_1_API_KEY}"
        assert m["temperature"] == 0.35 and m["max_tokens"] == 2048
        assert sio.load_env_values(temp_settings / ".env")["CUSTOM_MODEL_1_API_KEY"] == "sk-secret"

        # 重新打开能回显；修改后再次保存
        dlg2 = CustomModelsDialog()
        assert dlg2._f_label.text() == "我的模型"
        assert dlg2._f_key.text() == "sk-secret"
        dlg2._f_label.setText("改名模型")
        dlg2._on_save()
        raw2 = sio.load_yaml_raw(temp_settings / "config" / "settings.yaml")
        assert raw2["chat"]["models"][0]["label"] == "改名模型"
    finally:
        dlg.close()


# ── 应用层接线（偏好持久化 / 切换会话 / 新对话 / 提交）────────────
def test_app_chat_prefs_flow_and_options(temp_settings, qapp, monkeypatch):
    import voicework.ui.app as app_mod
    import voicework.workbench.model_catalog as mc
    from voicework.settings import load_settings
    from voicework.ui.main_window import MainWindow

    # 在临时配置里放一条自定义模型与默认值，并伪造 opencode 模型列表
    raw = sio.load_yaml_raw(temp_settings / "config" / "settings.yaml")
    raw["chat"] = {
        "default_route": "chat",
        "default_agent": "opencode",
        "default_workspace": "C:/work/default",
        "default_chat_model": "m1",
        "default_agent_model": "",
        "models": [
            {"id": "m1", "label": "我的模型", "model": "mm-1", "base_url": "https://my.example/v1", "api_key": "sk-x"},
        ],
    }
    sio.save_yaml_raw(raw, temp_settings / "config" / "settings.yaml")
    monkeypatch.setattr(
        mc, "list_models_sync",
        lambda agent_key, settings: ([mc.ModelOption("p/m", "模型M · p/m")], "默认模型：p/big"),
    )
    # 固定对话 Agent 候选（不依赖本机实际安装情况）
    import voicework.agent.chat_agents as chat_agents

    monkeypatch.setattr(
        chat_agents, "list_chat_agents",
        lambda settings=None, **k: [
            chat_agents.ChatAgentOption("opencode", "opencode", "opencode", True, "ready", "内置通道"),
            chat_agents.ChatAgentOption("claude", "Claude Code", "cli", True, "ready", "CLI 无头模板"),
        ],
    )
    monkeypatch.setattr(
        chat_agents, "agent_executable",
        lambda key, settings=None, **k: str(key) in ("opencode", "claude"),
    )

    info_calls: list[tuple] = []
    monkeypatch.setattr("voicework.ui.dialogs.info", lambda parent, title, text, *a, **k: info_calls.append((title, text)))

    settings = load_settings()
    store = HistoryStore(temp_settings / "history.jsonl")
    store.append(new_entry("旧问题", assistant="旧回答", thread_id="ta", session_id="ses_1"))
    store.set_prefs("ta", {"workspace": "C:/a", "route": "opencode", "chat_model": "gone", "agent_model": "p/m"})
    store.set_session_workspace("ta", "C:/a")

    mw = MainWindow(history=store, page="chat")
    mw.show()
    rt = AgentRuntime(settings, EventBus())
    rt._history = store
    submitted: list[tuple[str, dict]] = []
    rt.submit_text = lambda text: submitted.append((text, rt.prefs()))  # type: ignore[method-assign]

    app = object.__new__(app_mod.VoiceworkApp)
    app._settings = settings
    app._applied_theme = "light"
    app._main_window = mw
    app._runtime = rt
    app._workbench_store = None
    app._workbench_orch = None
    app._workbench_bridge = None
    app._hud = type("H", (), {"push_level": lambda self, v: None})()
    app._last_state = ("idle", "")
    app._current_prefs = normalize_prefs(defaults_from_settings(settings), settings)
    app._draft_prefs = dict(app._current_prefs)
    app._chat_cfg_sig = ""
    app._refresh_status = lambda: None
    app._mark_model_setup_done = lambda: None
    mw.conversationPrefsChanged.connect(app._on_chat_prefs_changed)
    mw.conversationPrefsMenuOpening.connect(app._on_chat_prefs_menu_opening)
    mw.modelsManageRequested.connect(app._on_manage_models)
    try:
        # 1) 候选刷新：工作区、对话模型、opencode 模型、对话 Agent 列表
        app._refresh_chat_options()
        assert [o["value"] for o in mw._chat._chat_model_options] == ["", "m1"]
        assert mw._chat._agent_model_options[0]["value"] == "p/m"
        assert mw._chat._agent_model_hint.startswith("默认模型")
        assert any(o["value"] == "C:/work/default" for o in mw._chat._workspace_options)
        assert [o["key"] for o in mw._chat._agent_options] == ["opencode", "claude"]

        # 2) 新对话默认值：chat 段默认值生效
        app._on_new_conversation()
        assert app._current_prefs == {
            "workspace": "C:/work/default", "route": "chat", "agent": "opencode",
            "chat_model": "m1", "agent_model": "",
        }
        assert mw._chat.prefs() == app._current_prefs
        assert mw._chat.composer._route._text == "直接回答"
        assert mw._chat.composer._agent._text == "opencode"
        assert mw._chat.composer._model._text == "我的模型"

        # 3) 新对话草稿态改偏好 → 只更新草稿与运行时，不写 meta（旧路由值 opencode 归一化为 agent）
        mw._chat._apply_pref("route", "opencode")
        mw._chat._apply_pref("agent", "claude")
        mw._chat._apply_pref("agent_model", "p/m")
        assert app._draft_prefs["route"] == "agent" and app._draft_prefs["agent"] == "claude"
        assert app._draft_prefs["agent_model"] == "p/m"
        assert rt.prefs()["route"] == "agent" and rt.prefs()["agent"] == "claude"
        assert mw._chat.composer._agent._text == "Claude Code"

        # 4) 提交时把当前偏好交给运行时
        app._on_chat_submit("你好")
        assert submitted[-1][0] == "你好"
        assert submitted[-1][1]["route"] == "agent" and submitted[-1][1]["agent"] == "claude"
        assert submitted[-1][1]["agent_model"] == "p/m"

        # 5) 切到历史会话：加载 meta 偏好（旧 route=opencode → agent）；被删除的自定义模型回退默认
        mw._chat.open_conversation("ta")
        app._on_select_conversation("ta")
        assert app._current_prefs == {
            "workspace": "C:/a", "route": "agent", "agent": "opencode",
            "chat_model": "", "agent_model": "p/m",
        }
        assert mw._chat.prefs() == app._current_prefs
        assert rt.prefs()["workspace"] == "C:/a"
        assert store.get_prefs("ta")["chat_model"] == ""

        # 6) 活动会话改偏好 → 持久化到 meta
        mw._chat._apply_pref("chat_model", "m1")
        assert store.get_prefs("ta")["chat_model"] == "m1"
        mw._chat._apply_pref("agent", "claude")
        assert store.get_prefs("ta")["agent"] == "claude"
        # 活动会话（含 opencode session）改工作区 → 提示一次将新建会话
        assert info_calls == []
        mw._chat._apply_pref("workspace", "C:/b")
        assert store.get_prefs("ta")["workspace"] == "C:/b"
        assert len(info_calls) == 1 and "新建会话" in info_calls[0][1]

        # 7) 新建对话回到默认值
        app._on_new_conversation()
        assert app._current_prefs["route"] == "chat" and app._current_prefs["agent"] == "opencode"
        assert app._current_prefs["workspace"] == "C:/work/default"
    finally:
        mw.close()
