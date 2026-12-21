"""单测：opencode 桥接层的纯逻辑部分（意图分流、SSE 解析、工具展示、句子切分）。
运行：.venv/Scripts/python.exe -m pytest tests/test_opencode.py -q
"""
from voicework.opencode.client import _iter_sse_frames, parse_sse_lines
from voicework.opencode.intent import looks_like_action
from voicework.opencode.runner import _SENTENCE_RE, _tool_display
from voicework.opencode.session import is_continue, is_new_task


def test_intent_action_words():
    assert looks_like_action("帮我打开记事本") is True
    assert looks_like_action("把桌面上的文件整理一下") is True
    assert looks_like_action("新建一个文件夹叫测试") is True
    assert looks_like_action("搜索一下电脑里的大文件") is True


def test_intent_chat():
    assert looks_like_action("你好") is False
    assert looks_like_action("讲个笑话") is False
    assert looks_like_action("你是谁") is False


def test_intent_realtime_info_goes_to_agent():
    # 实时信息类问题需要工具，交给 opencode（不再被「怎么样」误判为闲聊）
    assert looks_like_action("今天天气怎么样") is True
    assert looks_like_action("今天珠海的天气怎么样？") is True
    assert looks_like_action("帮我查一下明天的汇率") is True


def test_intent_question_with_action_word():
    # 带明确动手词的问句算动手
    assert looks_like_action("能帮我打开记事本吗") is True


def test_intent_unknown():
    assert looks_like_action("这个东西挺好") is None


def test_session_words():
    assert is_continue("继续刚才那个") is True
    assert is_continue("接着做") is True
    assert is_continue("打开记事本") is False
    assert is_new_task("新任务：整理桌面") is True
    assert is_new_task("重新开始") is True
    assert is_new_task("打开记事本") is False


def test_tool_display():
    assert _tool_display({"description": "列出桌面文件"}) == "列出桌面文件"
    assert _tool_display({"command": "ls -la"}) == "ls -la"
    assert _tool_display({"filePath": "C:\\a\\b.txt"}) == "C:\\a\\b.txt"
    assert _tool_display({"unknown": "value"}) == "value"
    assert _tool_display(None) == ""
    assert _tool_display({}) == ""


def test_sentence_regex():
    text = "好的。我这就去办！然后呢？"
    parts = [m.group(0) for m in _SENTENCE_RE.finditer(text)]
    assert parts == ["好的。", "我这就去办！", "然后呢？"]


def test_sse_frames():
    body = 'data: {"type":"session.idle","data":{"sessionID":"ses_1"}}\n\n'
    assert _iter_sse_frames(body) == ['{"type":"session.idle","data":{"sessionID":"ses_1"}}']


def test_parse_sse_lines_async():
    import asyncio

    async def gen():
        for line in [
            b': heartbeat\n',
            b'data: {"id":"evt_1","type":"session.idle","data":{"sessionID":"ses_1"}}\n',
            b'\n',
            b'data: {"id":"evt_2","type":"permission.asked","data":{"id":"perm_1","sessionID":"ses_1","action":"shell"}}\n',
            b'\n',
        ]:
            yield line

    async def collect():
        return [item async for item in parse_sse_lines(gen())]

    items = asyncio.run(collect())
    assert items[0] == ("session.idle", {"sessionID": "ses_1"})
    assert items[1][0] == "permission.asked"
    assert items[1][1]["action"] == "shell"
