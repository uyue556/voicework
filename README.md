# voice&work

Windows 本地语音助手 + 多 Agent 编排工作台。

> 产品显示名为 **voice&work**；代码包、命令行、exe 文件名、数据目录、MCP server 名与工具前缀统一使用 `voicework`。

按 `Ctrl+Alt+Space` 说一句话（或在主窗口打字），voice&work 用火山引擎 ASR 识别，做意图分流：
闲聊交给 DeepSeek 直接回答，需要动手的任务交给本机 [opencode](https://opencode.ai) 执行，
回复用小米 MiMo TTS 流式播报。主窗口还内置「工作台」：把开发任务派给多个 coding agent 并行执行，
每个任务一个隔离的 git worktree，可审阅 Diff、行内批注、反馈修改并提交到本地。

> 界面为方向 F「几何声场」：米纸底、墨黑线、朱红主按钮的 PySide6 桌面应用。设计定稿与截图见 `design-demos/`。

## 功能概览

- **语音对话**：全局热键 / 托盘 / 主窗口三种入口；流式 ASR 草稿与定稿；流式 TTS 边收边播；可随时打断（停止/Esc）。
- **动手任务**：`opencode/intent.py` 做三分类意图路由（`chat` 闲聊直接回答 / `agent` 动手或需要实时信息与工具 /
  `uncertain` 交 LLM 兜底分类）：动手词、实时信息信号（天气、新闻、行情、汇率、搜索、编程任务等）直接交给本机
  opencode 后台服务（HTTP + SSE），过程（工具调用、权限请求）实时进入 HUD 与主窗口；危险操作弹权限确认，可点按钮
  或用语音「确认 / 取消」答复。对话页里没有调用工具的回复旁带「交给 Agent 重做」按钮，可把该轮原样改派给 opencode，
  结果原位回写历史（不新增轮次）；opencode 不在线时在该条记录里标出错误。
- **HUD**：屏幕底部悬浮窗，显示聆听 / 识别 / 思考 / 执行 / 播报 / 完成状态与工具时间线，带权限确认卡片。
- **对话页**：按 `thread_id` 组织的多轮会话，可切换、重命名、删除、搜索；支持「回撤」某一轮及其之后内容并放回输入框；
  几何装置随语音状态变形。
- **工作台**：多项目工作区、任务队列与并发池、独立 worktree、任务拆分（LLM 生成子任务）、追加指示 / 重试 / 取消 / 删除、
  Diff 审查与行内批注反馈、生成提交说明并本地提交、并行 Worker 视图。详见 [docs/voicework-workbench.md](docs/voicework-workbench.md)。
- **Agent 接入**：`agents/registry.py` 探测本机 23 种 coding agent（Claude Code / Claude Desktop / opencode / Codex / Cursor /
  Gemini CLI / Kimi Code / CodeBuddy / Qwen / Qoder / iFlow / TRAE CLI / WorkBuddy / Copilot CLI 等）及其 MCP 配置，
  可一键把 MCP server `voicework` 写入它们的 MCP 配置（先自动备份到 `data/server_backups/`），首次启动会提示一次。
- **MCP server**：`python -m voicework --mcp`（或 `voicework.exe --mcp`）以 stdio JSON-RPC 提供 3 个工具：
  `voicework_status`、`voicework_list_agents`、`voicework_speak`。
- **设置与向导**：首次启动弹「模型配置向导」；设置页可视化编辑 `.env` 密钥与 `config/settings.yaml`，保存后即时生效。

## 快速开始

要求：Windows 10/11、Python ≥ 3.11、[uv](https://docs.astral.sh/uv/)（项目已配置清华 PyPI 镜像）；
「动手任务」和工作台的 opencode 后端需要本机安装并启动 opencode 服务。

```powershell
cd voicework
uv sync                                  # 创建 .venv 并安装依赖
copy .env.example .env                   # 然后填入四类模型 API Key（或首次启动用配置向导填写）
.venv\Scripts\python.exe -m voicework    # 启动应用（托盘 + 主窗口）
```

`pyproject.toml` 的 `[voice]` 可选依赖（pipecat / openwakeword / edge-tts）是早期本地语音层预留，当前代码未引用，无需安装。

### 常用命令

| 命令 | 说明 |
|---|---|
| `python -m voicework` | 启动桌面应用（关闭主窗口默认隐藏到托盘，可在设置里改为退出） |
| `python -m voicework --self-test` | 不接麦克风，HUD 自动演示各状态并截图到 `data/debug/hud_selftest.png` |
| `python -m voicework --mcp` | 启动 MCP server（stdio） |
| `python scripts/check_api.py` | 只读自检：settings 加载、LLM / VLM / TTS / ASR 连通性、截图 grounding；`--only llm\|vlm\|tts\|asr\|grounding\|opencode` |
| `python scripts/smoke_asr_roundtrip.py` | 端到端冒烟：TTS 合成 → 火山 ASR 识别，校验文字一致 |
| `python scripts/bench_grounding.py --target "保存按钮"` | 视觉 grounding 基准（早期实验能力，未接入运行时） |
| `.venv\Scripts\python.exe -m pytest -q` | 运行测试（见下文「测试」） |

打包（PyInstaller onedir）：

```powershell
.venv\Scripts\pyinstaller --clean --noconfirm packaging\voicework.spec
# 产物：dist\voicework\voicework.exe + _internal\（需整体分发）；支持的启动参数与源码形态一致
```

## 架构与数据流

```
托盘 / 全局热键 Ctrl+Alt+Space / 主窗口输入框
                │
                ▼
        AgentRuntime（agent/runtime.py，每轮一个后台线程 + asyncio loop）
          ├─ 麦克风（audio/mic.py）──► 火山双向流式 ASR（asr/volcano.py）
          ├─ 意图分流（opencode/intent.py：chat / agent / uncertain）
          │     ├─ 闲聊 ──► DeepSeek LLM（brain/llm.py）流式回答
          │     └─ 动手 / 需工具 ──► opencode（opencode/client.py + runner.py，HTTP:28894 + SSE）
          │                    └─ 按句切分 ──► MiMo TTS（tts/mimo.py）流式 PCM 播放（audio/player.py）
          └─ EventBus（agent/events.py）──► HUD / 主窗口对话页 / history.jsonl
```

- 语音与打字共用同一条 `_reply` 链路；轮次结束时把「用户文本 + 工具时间线 + 助手回复 + session_id + thread_id」写入历史。
- 权限确认：opencode 发起 `permission.asked` 时经 `EVT_CONFIRM` 弹 HUD 卡片，同时登记当前请求 id；
  用户点按钮或在下一次语音里说「确认 / 取消」类词语即答复；未答复按拒绝处理。等待超过 `safety.confirm_timeout_s` 默认拒绝。
- 工作台与语音链路相互独立：`ui/app.py` 启动时创建 `WorkbenchStore` + `WorkbenchOrchestrator`（自有事件循环线程）+
  `WorkbenchBridge`，界面通过 Qt 信号接收调度事件。

### 目录结构

```
voicework/
├─ config/settings.yaml        # 行为配置（密钥全部用 ${ENV} 占位）
├─ .env / .env.example         # 密钥（不提交）
├─ src/voicework/
│  ├─ __main__.py              # 入口：默认 GUI，--mcp 启动 MCP server
│  ├─ settings.py              # .env + settings.yaml 加载；DATA_DIR 选址与数据迁移
│  ├─ agent/{events,runtime}.py# 事件总线；语音/打字会话运行时（分流、历史、回撤、确认）
│  ├─ asr/volcano.py           # 火山 2.0 双向流式 ASR（WebSocket，二遍识别）
│  ├─ audio/{mic,player}.py    # 麦克风采集；流式 PCM / WAV 播放（sounddevice）
│  ├─ brain/llm.py             # DeepSeek（OpenAI 兼容）流式对话
│  ├─ tts/mimo.py              # MiMo 流式语音合成（PCM16）
│  ├─ opencode/                # 本机 opencode 桥接：client(HTTP/SSE) / runner(事件翻译) / session / intent(意图分流)
│  ├─ agents/                  # 本机 agent 探测 registry、MCP 配置写入 mcp_install、CC Switch 状态
│  ├─ workbench/               # 编排工作台：models / store / orchestrator / backends / git_ops / review / model_catalog
│  ├─ eyes/                    # 早期视觉 grounding（截图、坐标换算、Grounder）；仅脚本使用，未接入运行时
│  ├─ hands/                   # 空包（早期占位）
│  ├─ safety/confirm.py        # 确认超时等安全辅助
│  ├─ history.py               # history.jsonl + conversations.json 会话存储（原子写、回撤、重命名）
│  ├─ hotkey.py                # Win32 全局热键（后台消息循环）
│  ├─ mcp_server.py            # stdio MCP server（3 个工具）
│  └─ ui/                      # app / main_window / chat_page / workbench_page / pages / hud / tray / dialogs / theme 等
├─ scripts/                    # check_api / smoke_asr_roundtrip / bench_grounding / make_icon
├─ packaging/                  # PyInstaller spec 与入口
├─ tests/                      # pytest 用例
├─ docs/voicework-workbench.md # 编排工作台详解
└─ design-demos/               # 界面设计过程：方向选型、定稿、多轮截图
```

## 配置

密钥只放 `.env`（设置页与配置向导会写它），行为配置放 `config/settings.yaml`，其中 `${VAR}` 会被替换为环境变量值。

`.env` 键：

| 键 | 用途 |
|---|---|
| `VOLC_ASR_API_KEY` / `VOLC_ASR_RESOURCE_ID` / `VOLC_ASR_ENDPOINT` | 火山引擎流式 ASR |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | 闲聊 LLM 与任务拆分（OpenAI 兼容） |
| `DASHSCOPE_API_KEY` / `DASHSCOPE_BASE_URL` / `VLM_MODEL` | 百炼 Qwen3-VL（当前仅 `check_api` / grounding 脚本使用） |
| `MIMO_API_KEY` / `MIMO_BASE_URL` / `MIMO_TTS_MODEL` | 小米 MiMo 流式 TTS |

`settings.yaml` 主要分组：`asr`（判停与二遍识别参数）、`llm`、`vlm`、`tts`（`enabled` 控制是否播报）、`capture`、
`hotkey.speak`、`ui`（`close_to_tray` / `show_on_start` / `start_page`）、`agents`（启动自动探测与 MCP server 名称）、
`opencode`（服务地址、密码文件、工作目录、空闲超时）、`workbench`、`safety`。逐项说明见文件内注释。

## 数据目录

运行时数据写在 `DATA_DIR`，按以下顺序选第一个真正可写（会试写探针）的目录，并把旧位置已有文件迁移过去（不覆盖）：

- 源码运行：`<项目根>/data` → `%LOCALAPPDATA%\voicework\data` → `%TEMP%\voicework-data`
- 打包运行：`%LOCALAPPDATA%\voicework\data` →（若 exe 在 `dist/voicework/` 且上级目录有 `pyproject.toml`）`<项目根>/data` →
  exe 同级 `data` → `%TEMP%\voicework-data`

| 路径 | 内容 |
|---|---|
| `history.jsonl`、`conversations.json` | 对话轮次与会话元数据（标题、时间） |
| `opencode_last_session.json` | 语音链路最近一次 opencode 会话 |
| `workbench/workbench.db` | 工作台 SQLite 数据库 |
| `server_backups/` | 修改 agent MCP 配置前的备份 |
| `debug/`、`boot.log` | 自检截图与启动诊断日志 |
| `.model_setup_shown`、`.agents_probed` | 首次运行提示只弹一次的标记 |

## 测试

```powershell
.venv\Scripts\python.exe -m pytest -q
```

测试默认不访问网络；例外是 `tests/test_opencode_runner.py`：它是对本机 opencode 服务的**真实集成测试**，
需要本机 opencode 后台服务在运行且其模型凭据有效。服务不可用（无 `service.json` 密码）时自动 skip；
服务在线但上游鉴权失败时会失败——这反映的是本机 opencode 的状态，不是代码回归（在 opencode 里重新登录 / 刷新
provider 凭据即可）。

## 排障

- **opencode 相关功能报 `401 ... refresh token revoked` / `invalid_grant`**：opencode 的模型凭据失效。在 opencode 中重新登录
  （或重配 provider），确认 `%USERPROFILE%\.config\opencode\service.json` 存在且服务已启动（`opencode service start`）。
- **主窗口不弹 / 托盘图标不见**：看 `data/boot.log`；`ui.show_on_start` 为 false 时只留托盘，双击托盘图标打开主窗口。
- **热键无效**：`Ctrl+Alt+Space` 可能被其他程序占用；改 `config/settings.yaml` 的 `hotkey.speak` 后重启生效
  （启动时读取；写法无法解析时回退默认 `Ctrl+Alt+Space`）。
- **模型 Key 未配置**：状态栏「模型 x/4」会提示，按设置页或配置向导填写；`python scripts/check_api.py` 可逐项验证连通性。
- **数据写不进去**：`settings.py` 会自动换到可写的候选目录并迁移旧数据；检查是否有安全软件拦截写入。
