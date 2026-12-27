"""语音后处理单测：热词纠正与口头禅过滤。"""
from __future__ import annotations

from voicework.asr import textproc as tp


def test_hotwords_plain_and_mapping():
    hot = ["voicework", "PySide6", "vox work => voicework"]
    assert tp.apply_hotwords("打开 voice work 和 voice-work", hot) == "打开 voicework 和 voicework"
    assert tp.apply_hotwords("用 pyside 6 写界面", hot) == "用 PySide6 写界面"
    assert tp.apply_hotwords("打开 vox work", hot) == "打开 voicework"
    # 不误伤更长单词
    assert tp.apply_hotwords("myvoiceworking", hot) == "myvoiceworking"


def test_remove_fillers():
    assert tp.remove_fillers("嗯，帮我打开设置", True) == "帮我打开设置"
    assert tp.remove_fillers("那个，我觉得，嗯，这个可以", True) == "我觉得，这个可以"
    assert tp.remove_fillers("um, open settings please", True) == "open settings please"
    # 正文中的「那个文件」不误删
    assert tp.remove_fillers("打开那个文件", True) == "打开那个文件"
    assert tp.remove_fillers("嗯，你好", False) == "嗯，你好"


def test_postprocess_text_config_forms():
    cfg = {"hotwords": "voicework, 配置=>配置项", "filler_words": True}
    assert tp.postprocess_text("嗯，打开 voice work 配置", cfg) == "打开 voicework 配置项"
    assert tp.postprocess_text("嗯，你好", {"filler_words": False}) == "嗯，你好"
    assert tp.postprocess_text("呃，测试", {"filler_word_list": ["呃"]}) == "测试"
    assert tp.hotword_list_for_bias({"hotwords": ["voicework", "a=>b"]}) == ["voicework", "a"]
