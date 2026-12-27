"""语音识别文本后处理：热词纠正 + 口头禅过滤。

配置（config/settings.yaml → asr）：
  hotwords:
    - voicework                 # 规范写法：把「voice work / VoiceWork」等变体纠正为它
    - "vox work => voicework"   # 显式替换：左边 => 右边
    - PySide6
  filler_words: true            # true=内置中文/英文口头禅表；false=关闭；也可给列表自定义
  filler_word_list: []          # 自定义口头禅（留空用内置）
"""
from __future__ import annotations

import re
from typing import Any

DEFAULT_FILLERS = [
    "嗯", "呃", "额", "啊", "呃呃", "嗯嗯", "那个", "就是", "然后", "这个",
    "um", "uh", "erm", "ah", "like", "you know",
]


def normalize_hotwords(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = re.split(r"[\n,，;；]+", raw)
    elif isinstance(raw, (list, tuple)):
        items = [str(x) for x in raw]
    else:
        return []
    out: list[str] = []
    for it in items:
        s = it.strip()
        if s and s not in out:
            out.append(s)
    return out


def normalize_fillers(raw: Any) -> list[str]:
    if raw is None or raw is False:
        return []
    if raw is True:
        return list(DEFAULT_FILLERS)
    if isinstance(raw, str):
        if raw.strip().lower() in ("", "false", "off", "0", "no", "none"):
            return []
        if raw.strip().lower() in ("true", "on", "1", "yes", "default"):
            return list(DEFAULT_FILLERS)
        return [x.strip() for x in re.split(r"[\n,，;；]+", raw) if x.strip()]
    if isinstance(raw, (list, tuple)):
        return [str(x).strip() for x in raw if str(x).strip()]
    return []


def apply_hotwords(text: str, hotwords: Any) -> str:
    """按热词表纠正识别文本。

    - `wrong=>right`：不区分大小写地替换 wrong；
    - 普通热词：把「字符间夹空格/连字符」的变体（voice work、voice-work）纠正为规范写法。
    """
    out = text or ""
    if not out:
        return out
    for item in normalize_hotwords(hotwords):
        if "=>" in item:
            left, right = [p.strip() for p in item.split("=>", 1)]
            if left:
                out = re.sub(re.escape(left), lambda _m: right, out, flags=re.IGNORECASE)
            continue
        word = item.strip()
        if len(word) < 2:
            continue
        # 用 \s*[-_ ]?\s* 允许字符间夹分隔符；要求不在更长英文单词内部
        chars = [re.escape(ch) for ch in word.replace(" ", "")]
        body = r"[\s\-_]*".join(chars)
        pattern = rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])"
        try:
            out = re.sub(pattern, lambda _m, w=word: w, out, flags=re.IGNORECASE)
        except re.error:
            continue
    return out


def remove_fillers(text: str, fillers: Any = True) -> str:
    """去掉独立成词的口头禅（位于句首/标点/空白之间，后接标点或空白），并清理多余标点。"""
    words = normalize_fillers(fillers)
    out = text or ""
    if not out or not words:
        return out
    ordered = sorted(words, key=len, reverse=True)
    alt = "|".join(re.escape(w) for w in ordered)
    # 需要前后都是边界（中文标点 / 空白 / 开头结尾），避免误删正文中的字
    boundary_l = r"(^|[\s，。、；：,.;:!?！？])"
    boundary_r = r"(?=$|[\s，。、；：,.;:!?！？])"
    pattern = re.compile(rf"{boundary_l}(?:{alt}){boundary_r}[，,、\s]*", flags=re.IGNORECASE)
    prev = None
    while prev != out:
        prev = out
        out = pattern.sub(lambda m: m.group(1), out)
    # 清理重复标点与首尾空白
    out = re.sub(r"[，,]{2,}", "，", out)
    out = re.sub(r"^[，,、\s]+", "", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    return out


def postprocess_text(text: str, asr_cfg: dict[str, Any] | None) -> str:
    """识别结果统一后处理入口（定稿与草稿都可调用；空配置直接返回原文）。"""
    if not text:
        return text
    cfg = asr_cfg or {}
    out = apply_hotwords(text, cfg.get("hotwords"))
    if cfg.get("filler_words") is False:
        return out
    fillers: Any = cfg.get("filler_word_list") or cfg.get("filler_words", True)
    if fillers:
        out = remove_fillers(out, fillers)
    return out


def hotword_list_for_bias(asr_cfg: dict[str, Any] | None) -> list[str]:
    """给支持热词偏置的 ASR 请求用的词表（去掉 `=>` 的替换项）。"""
    out: list[str] = []
    for item in normalize_hotwords((asr_cfg or {}).get("hotwords")):
        word = item.split("=>")[0].strip() if "=>" in item else item.strip()
        if word and word not in out:
            out.append(word)
    return out
