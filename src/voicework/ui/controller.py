"""把 EventBus 的事件写进 HUD 的控制器（把界面操作逻辑从 app.py 里抽出来）。"""
from __future__ import annotations

from .hud import HudWindow


class HudController:
    def __init__(self, hud: HudWindow):
        self._hud = hud

    def bind(self, bridge) -> None:
        b = bridge
        b.stateChanged.connect(self._on_state)
        b.asrPartial.connect(self._hud.set_asr_partial)
        b.asrFinal.connect(self._hud.set_asr_final)
        b.userText.connect(self._on_user_text)
        b.assistantDelta.connect(self._on_delta)
        b.assistantDone.connect(self._on_done)
        b.toolCall.connect(self._on_tool_call)
        b.toolResult.connect(self._on_tool_result)
        b.confirmRequested.connect(self._on_confirm_request)
        b.errorOccurred.connect(self._on_error)
        b.done.connect(self._on_done_event)

    # ── 状态 ────────────────────────────────────────────────────
    def _on_state(self, state: str, detail: str) -> None:
        if state == "listening":
            self._hud.reset_assistant()
            self._hud.clear_tools()
            self._hud.hide_confirm()
            self._hud._text.clear()
        if state == "thinking":
            self._hud.reset_assistant()
            self._hud.hide_confirm()
            self._hud._text.clear()
        if state in ("idle", "done", "error"):
            # 保留文本，等自动隐藏
            pass
        self._hud.set_state(state, detail)

    def _on_user_text(self, text: str) -> None:
        # 用户文本（语音定稿或打字）：显示在文本区，并清空工具
        self._hud.set_asr_final(text)

    # ── AI 回复 ─────────────────────────────────────────────────
    def _on_delta(self, delta: str) -> None:
        if not getattr(self._hud, "_assistant_mode", False):
            self._hud._text.clear()
        self._hud.append_assistant_delta(delta)

    def _on_done(self, _text: str) -> None:
        pass

    # ── 工具 ────────────────────────────────────────────────────
    def _on_tool_call(self, text: str) -> None:
        self._hud.add_tool(text, "run")

    def _on_tool_result(self, text: str, ok: bool) -> None:
        # 更新最后一条：把 ⏳ 换成 ✓/✗
        self._hud.add_tool(text, "ok" if ok else "fail")

    def _on_confirm_request(self, message: str) -> None:
        # 权限请求：HUD 弹确认卡片（按钮结果由 app 层回传给 runtime）
        self._hud.ask_confirm(message)

    def _on_error(self, message: str) -> None:
        self._hud.set_state("error", message[:80])

    def _on_done_event(self) -> None:
        self._hud.set_state("done")
