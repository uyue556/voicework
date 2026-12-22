"""LLM 客户端：规划 + 工具调用（DeepSeek，OpenAI 兼容）。

语音场景必须关思考（thinking disabled），否则首 token 延迟不可接受。
"""
from __future__ import annotations

import os
from typing import Any, AsyncIterator

from openai import AsyncOpenAI

from ..settings import Settings


_PRETTY_MODELS = {
    "deepseek-flash": "DeepSeek V4.1 Flash",
    "deepseek-v4.1-flash": "DeepSeek V4.1 Flash",
    "deepseek-chat": "DeepSeek Chat",
    "deepseek-reasoner": "DeepSeek Reasoner",
}


def pretty_model_name(model: str) -> str:
    """模型 id → 输入卡片 / 菜单上的友好名称（未知模型原样返回）。"""
    m = str(model or "").strip()
    return _PRETTY_MODELS.get(m.lower(), m)


def list_chat_models(settings: Settings) -> list[dict[str, Any]]:
    """对话模型选项：首项内置默认（id=""，跟随 settings.llm），其后是 settings.chat.models 自定义模型。"""
    llm = settings.llm or {}
    default_model = str(llm.get("model") or os.environ.get("DEEPSEEK_MODEL", "deepseek-flash"))
    out: list[dict[str, Any]] = [{
        "id": "", "label": pretty_model_name(default_model), "model": default_model,
        "base_url": str(llm.get("base_url") or ""), "builtin": True,
    }]
    chat = settings.get("chat") or {}
    models = chat.get("models") if isinstance(chat, dict) else None
    if isinstance(models, list):
        seen: set[str] = set()
        for m in models:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "").strip()
            model = str(m.get("model") or "").strip()
            if not mid or not model or mid in seen:
                continue
            seen.add(mid)
            out.append({
                "id": mid,
                "label": str(m.get("label") or model).strip() or model,
                "model": model,
                "base_url": str(m.get("base_url") or "").strip(),
                "builtin": False,
            })
    return out


def find_chat_model(settings: Settings, model_id: str) -> dict[str, Any] | None:
    """按 id 找自定义对话模型档案；空 id 或找不到返回 None（用默认 llm 配置）。"""
    mid = str(model_id or "").strip()
    if not mid:
        return None
    chat = settings.get("chat") or {}
    models = chat.get("models") if isinstance(chat, dict) else None
    if isinstance(models, list):
        for m in models:
            if isinstance(m, dict) and str(m.get("id") or "").strip() == mid:
                return dict(m)
    return None


def chat_model_label(settings: Settings, model_id: str) -> str:
    mid = str(model_id or "").strip()
    for opt in list_chat_models(settings):
        if opt["id"] == mid:
            return str(opt["label"])
    return mid or "默认模型"


class LLMClient:
    def __init__(self, settings: Settings, profile: dict[str, Any] | None = None):
        base = dict(settings.llm or {})
        prof = profile if isinstance(profile, dict) else None
        if prof is not None:
            for key in ("base_url", "api_key", "model", "temperature", "max_tokens", "thinking"):
                val = prof.get(key)
                if val is not None and str(val).strip() != "":
                    base[key] = val
            # 自定义档案默认按通用 OpenAI 兼容端点处理，不发送 DeepSeek 专属 thinking 参数
            base["provider"] = str(prof.get("provider") or "custom").strip().lower() or "custom"
            if not str(base.get("api_key") or "").strip():
                base["api_key"] = "not-needed"
        llm = base
        self.profile = prof
        self.model = llm.get("model") or os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")
        self._temperature = float(llm.get("temperature", 0.1))
        self._max_tokens = int(llm.get("max_tokens", 1024))
        self._thinking = llm.get("thinking", "disabled")
        self._provider = str(llm.get("provider") or "deepseek").strip().lower()
        self._client = AsyncOpenAI(
            api_key=str(llm.get("api_key") or os.environ.get("DEEPSEEK_API_KEY", "")),
            base_url=str(llm.get("base_url") or os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")),
        )

    def _extra_body(self) -> dict[str, Any] | None:
        """DeepSeek 专属 thinking 关闭参数；自定义 OpenAI 兼容接口不发送。"""
        if self._provider == "deepseek" and self._thinking == "disabled":
            return {"thinking": {"type": "disabled"}}
        return None

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[str]:
        """流式返回文本增量；tool_calls 由调用方通过 chat 非流式获取（简化）。"""
        extra = self._extra_body()
        stream = await self._client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=self._temperature,
            max_tokens=self._max_tokens,
            tools=tools or None,
            stream=True,
            extra_body=extra,
        )
        async for chunk in stream:
            delta = chunk.choices[0].delta if chunk.choices else None
            if delta and delta.content:
                yield delta.content


class Planner:
    """把用户语音指令拆成工具调用计划（P1 再完善，这里先占位）。"""

    def __init__(self, llm: LLMClient):
        self._llm = llm

    async def plan(self, user_text: str, screen_summary: str = "") -> dict[str, Any]:
        raise NotImplementedError("P1 阶段实现")
