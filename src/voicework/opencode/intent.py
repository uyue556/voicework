"""意图分流：判断一句话该由谁处理。

四种结论（``ROUTE_*``）：
  - ``chat``      闲聊 / 常识问答：DeepSeek 直接回答（低延迟）；
  - ``agent``     动手任务 / 实时信息 / 代码文件 / 联网检索：交给本机 opencode 执行；
  - ``computer``  直接操作电脑界面（看屏幕、点按钮、填输入框、拖拽、切窗口、操作浏览器/桌面应用）：
                  交给 dsh-skydive 引擎（computer/ 通道）执行；
  - ``uncertain`` 规则拿不准：由调用方用一次极短 LLM 分类兜底（失败回退 chat）。

规则顺序：GUI 操控信号 → computer；动手动词 / 实时信息信号 → agent；寒暄、问句句式 → chat；其余 → uncertain。
误判补救：对话页每条未调用工具的回复旁有「交给 Agent 重做」按钮，可一键改派给 opencode。
"""
from __future__ import annotations

import re

ROUTE_CHAT = "chat"
ROUTE_AGENT = "agent"
ROUTE_COMPUTER = "computer"
ROUTE_UNCERTAIN = "uncertain"

# 明确的「动手干活」动词/意图词
_ACTION_WORDS = (
    "打开", "启动", "运行", "关闭", "关掉", "退出", "安装", "卸载", "下载", "上传",
    "创建", "新建", "建立", "生成", "写一个", "写个", "写份", "写一篇", "写一段",
    "整理", "分类", "移动", "复制", "拷贝", "粘贴", "重命名", "改名", "删除", "删掉", "清理",
    "搜索", "搜一下", "搜一搜", "搜下", "查找", "找一下", "找到", "定位",
    "查一下", "查查", "查一查", "查询", "查下", "帮我查", "帮我搜",
    "保存", "另存", "导出", "导入", "压缩", "解压", "转换", "截图", "录屏",
    "发送", "发给", "回复", "提交", "推送", "拉取", "克隆", "编译", "构建", "部署",
    "执行", "帮我", "给我", "替我", "搞定", "处理", "操作", "设置", "修改", "改一下",
    "批量", "播放", "暂停", "切到", "切换", "切换成", "最小化", "最大化", "全屏",
    "把", "将", "跑一下", "跑个", "列一下", "调出", "读取", "写入",
)

# 纯问答 / 寒暄的句式（不含动作词与实时信息信号时判闲聊）
_CHAT_PATTERNS = (
    r"^(你好|嗨|哈喽|hi|hello|hey|早上好|晚上好|晚安)",
    r"^(谢谢|感谢|辛苦了|好的|嗯|哦)",
    r"(是什么|为什么|怎么样|什么意思|是多少|在哪|哪里|能不能|可以吗|好不好|吗[？?]?$)",
    r"^(讲个|说个|来个)(笑话|故事)",
    r"^(你叫什么|你是谁|你能做什么|你会什么)",
    r"^(什么是|解释一下|介绍一下|说说)",
)

# 需要外部信息 / 工具的信号：实时数据、搜索、编程任务等，命中即判 agent
_AGENT_SIGNALS = (
    # 实时信息（天气、新闻、行情……）
    r"(天气|气温|降雨|下雨|台风|雾霾|空气质量|紫外线|穿衣指数|冷不冷|热不热)",
    r"(新闻|热搜|热点|头条|最新|实时|现价|股价|股票|基金|行情|汇率|油价|金价|币价|"
    r"比分|赛程|赛果|航班|火车票|快递|物流|限行|票房|排行榜)",
    r"(今天|现在|目前|当前|此刻|今年|最近).{0,8}(几号|几点|星期几|周几|多少度|价格|行情)",
    # 联网 / 检索
    r"(上网查|上网搜|网上查|帮我看看|帮我找)",
    # 编程 / 文件任务（动词 + 对象）
    r"(写|改|修|重构|调试|修复|优化|实现).{0,12}(代码|函数|脚本|程序|bug|报错|接口|页面|组件|项目)",
    r"(代码|程序|脚本|项目|仓库|git|终端|命令行).{0,12}(报错|错误|bug|修复|运行|编译|部署|怎么改)",
)


# 电脑界面操控信号：命中即判 computer（看屏幕操作桌面 / 浏览器 / 任意应用界面）
_COMPUTER_PATTERNS = (
    r"(屏幕上|屏幕里|屏幕上的|页面里|页面上|这个页面|当前页面|这个窗口|当前窗口|界面上|界面里|窗口里|"
    r"网页上|网页里|浏览器|标签页|地址栏|搜索框|输入框|下拉框|勾选框|复选框|弹窗|对话框|按钮)",
    r"(点一下|点一点|点击|双击|右键|点开|点掉|帮我点|点按|点到)",
    r"(填表|填写|填入|输入到|输入进|拖拽|拖动|滚到|滚动|向下滚|向上滚|切换窗口|切到这个窗口|切回)",
)


def route(text: str) -> str:
    """纯规则分类：返回 ``ROUTE_CHAT`` / ``ROUTE_AGENT`` / ``ROUTE_COMPUTER`` / ``ROUTE_UNCERTAIN``。"""
    t = (text or "").strip()
    if not t:
        return ROUTE_CHAT
    # 明确要操作界面（看屏幕 / 点击 / 输入 / 拖拽…）→ computer
    if any(re.search(pat, t) for pat in _COMPUTER_PATTERNS):
        return ROUTE_COMPUTER
    # 动手词 / 实时信息信号优先：问句里带这些也走 agent（如「今天珠海的天气怎么样？」）
    if any(w in t for w in _ACTION_WORDS):
        return ROUTE_AGENT
    if any(re.search(pat, t) for pat in _AGENT_SIGNALS):
        return ROUTE_AGENT
    for pat in _CHAT_PATTERNS:
        if re.search(pat, t):
            return ROUTE_CHAT
    return ROUTE_UNCERTAIN


def looks_like_action(text: str) -> bool | None:
    """兼容旧接口：True=明确动手（含电脑操控），False=明确闲聊，None=拿不准。"""
    verdict = route(text)
    if verdict in (ROUTE_AGENT, ROUTE_COMPUTER):
        return True
    if verdict == ROUTE_CHAT:
        return False
    return None


_CLASSIFY_PROMPT = (
    "判断用户这句话该由谁处理：\n"
    "A = 直接回答即可：寒暄、常识、观点、写作/翻译/解释这类不需要外部信息或操作电脑的问题。\n"
    "B = 需要调用工具或执行 Agent：查询实时信息（天气、新闻、股价、汇率等）、上网搜索、"
    "读写文件、运行命令、写或改代码。\n"
    "C = 需要直接操作电脑界面：看屏幕、点击按钮、填写输入框、拖拽、滚动、切换窗口、操作浏览器或任意桌面应用。\n"
    "只回复一个字母 A、B 或 C，不要解释。"
)


async def classify_route(text: str, llm=None) -> str:
    """判定最终路由：返回 ``ROUTE_CHAT`` / ``ROUTE_AGENT`` / ``ROUTE_COMPUTER``。

    规则先判；拿不准时若提供了 LLM 客户端，用一次极短调用分类；失败回退 chat。
    """
    verdict = route(text)
    if verdict != ROUTE_UNCERTAIN:
        return verdict
    if llm is None:
        return ROUTE_CHAT
    try:
        parts: list[str] = []
        messages = [
            {"role": "system", "content": _CLASSIFY_PROMPT},
            {"role": "user", "content": text},
        ]
        async for delta in llm.chat_stream(messages):
            parts.append(delta)
            if len("".join(parts)) >= 8:
                break
        head = "".join(parts).strip().lstrip("*`\"' \t\r\n").upper()
        first = head[:1]
        if first == "C":
            return ROUTE_COMPUTER
        if first == "B":
            return ROUTE_AGENT
        return ROUTE_CHAT
    except Exception:
        return ROUTE_CHAT


async def classify(text: str, llm=None) -> bool:
    """兼容旧接口：True=交给 Agent 执行（opencode 或电脑操控），False=LLM 直接回答。"""
    return (await classify_route(text, llm)) in (ROUTE_AGENT, ROUTE_COMPUTER)
