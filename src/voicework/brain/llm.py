"""LLM 客户端：规划 + 工具调用（DeepSeek，OpenAI 兼容）。

语音场景必须关思考（thinking disabled），否则首 token 延迟不可接受。
"""
from __future__ import annotations

import os
from typing import Any, AsyncIterator

from openai import AsyncOpenAI

from ..settings import Settings


class LLMClient:
    def __init__(self, settings: Settings):
        llm = settings.llm
        self.model = llm.get("model") or os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")
        self._temperature = float(llm.get("temperature", 0.1))
        self._max_tokens = int(llm.get("max_tokens", 1024))
        self._thinking = llm.get("thinking", "disabled")
        self._provider = str(llm.get("provider") or "deepseek").strip().lower()
        self._client = AsyncOpenAI(
            api_key=llm.get("api_key") or os.environ.get("DEEPSEEK_API_KEY", ""),
            base_url=llm.get("base_url") or os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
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
