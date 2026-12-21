"""视觉 grounding：截图 + 目标描述 → 屏幕坐标。

用 Qwen3-VL（qwen3-vl-plus / gui-plus）通过阿里云百炼 OpenAI 兼容接口完成。

实测要点（2026-12 跑通）：
- 必须把约束放 system 消息，user 只放「目标：xxx」+ 图；否则模型会输出解释文字。
- `enable_thinking=False` 是必须的，否则非流式要 5s+ / 不可控；开了后 ~1.6-2.8s。
- 坐标是归一化 [0,999]（相对送入的图），不是像素。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any

from openai import OpenAI

from ..settings import Settings
from .coords import CropBox, norm_to_screen

SYSTEM_PROMPT = (
    "你是 GUI 视觉定位器。用户会给一张界面截图和一个目标。"
    "只输出一行 JSON：{\"found\": true, \"point\": [x, y], \"confidence\": 0.0}。"
    "x,y 是目标控件中心点在图中的归一化坐标（0-999，左上角为原点）。"
    "找不到时输出 {\"found\": false, \"point\": null, \"confidence\": 0.0}。不要输出任何解释。"
)


@dataclass
class GroundResult:
    found: bool
    point_norm: tuple[float, float] | None
    confidence: float
    reason: str
    raw_text: str


def _extract_json(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                pass
    return {}


class Grounder:
    def __init__(self, settings: Settings, model: str | None = None):
        vlm = settings.vlm
        self._provider = str(vlm.get("provider") or "dashscope").strip().lower()
        self._model = model or vlm.get("model") or os.environ.get("VLM_MODEL") or "qwen3-vl-plus"
        self._detail = vlm.get("detail", "high")
        self._high_res = bool(vlm.get("high_resolution", True))
        self._client = OpenAI(
            api_key=vlm.get("api_key") or os.environ.get("DASHSCOPE_API_KEY", ""),
            base_url=vlm.get("base_url") or os.environ.get(
                "DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
            ),
            timeout=float(vlm.get("timeout_s", 45)),
        )

    def _extra_body(self, thinking: bool) -> dict[str, Any] | None:
        """enable_thinking / vl_high_resolution_images 是百炼 Qwen 专属参数；自定义 VLM 不发送。"""
        extra: dict[str, Any] = {}
        if self._provider == "dashscope":
            extra["enable_thinking"] = bool(thinking)
            if self._high_res:
                extra["vl_high_resolution_images"] = True
        return extra or None

    def _call(self, image_b64: str, target: str, thinking: bool) -> str:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"目标：{target}"},
                    {"type": "image_url", "image_url": {"url": image_b64, "detail": self._detail}},
                ],
            },
        ]
        resp = self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            temperature=0,
            max_tokens=80,
            stream=False,
            extra_body=self._extra_body(thinking),
        )
        return resp.choices[0].message.content or ""

    def ground(self, image_b64: str, target: str, retry_with_thinking: bool = True) -> GroundResult:
        """image_b64 是 data URL；返回归一化坐标。"""
        text = self._call(image_b64, target, thinking=False)
        result = self._parse(text)
        if retry_with_thinking and (not result.found or result.confidence < 0.6):
            text2 = self._call(image_b64, target, thinking=True)
            r2 = self._parse(text2)
            if r2.found and (not result.found or r2.confidence >= result.confidence):
                return r2
        return result

    @staticmethod
    def _parse(raw: str) -> GroundResult:
        data = _extract_json(raw)
        found = bool(data.get("found", False))
        point = data.get("point")
        if found and isinstance(point, (list, tuple)) and len(point) == 2 and point[0] is not None:
            try:
                nx, ny = float(point[0]), float(point[1])
            except (TypeError, ValueError):
                return GroundResult(False, None, 0.0, "point 非数值", raw)
            return GroundResult(True, (nx, ny), float(data.get("confidence", 0.5)), str(data.get("reason", "")), raw)
        return GroundResult(False, None, float(data.get("confidence", 0.0)), str(data.get("reason", "")), raw)

    @staticmethod
    def to_screen(result: GroundResult, crop: CropBox) -> tuple[int, int] | None:
        if not result.found or result.point_norm is None:
            return None
        return norm_to_screen(result.point_norm[0], result.point_norm[1], crop)
