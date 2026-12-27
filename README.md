# voice&work

Windows 本地语音助手 + 多 Agent 编排工作台。

> 产品显示名为 **voice&work**；代码包、命令行、exe 文件名、数据目录、MCP server 名与工具前缀统一使用 `voicework`。

按 `Ctrl+Alt+Space` 说一句话（或在主窗口打字），voice&work 用火山引擎 ASR 识别，做意图分流：
闲聊交给 DeepSeek 直接回答，需要动手的任务交给本机 [opencode](https://opencode.ai) 执行，
回复用小米 MiMo TTS 流式播报。主窗口还内置「工作台」：把开发任务派给多个 coding agent 并行执行，
每个任务一个隔离的 git worktree，可审阅 Diff、行内批注、反馈修改并提交到本地。

> 界面采用 Codex 桌面版风格（PySide6）：左侧栏（导航 / 最近对话 / 运行环境）+ 顶栏 + 对话或页面 + 可收起的右侧检查面板；
> 中性黑白灰表面、圆角卡片、细描边，支持浅色 / 深色双主题（在 设置 → 外观 即时切换）。
> 风格对照稿见 `design-demos/codex-style.html`。

## 功能概览

- **语音对话**：全局热键 / 托盘 / 主窗口三种入口；流式 ASR 草稿与定稿；流式 TTS 边收边播；可随时打断（活动期间按 Esc 或点停止）。
- **单实例**：同一 Windows 会话只允许一个 GUI 实例（命名互斥体 `Local\voicework-gui-instance-v1` + 本地管道）：重复双击
  不会新增托盘图标/进程，而是把已运行的主窗口唤到前台并提示；关闭主窗口隐藏到托盘时会弹托盘气泡说明仍在后台运行，
  单击（或双击）托盘图标即打开。`--mcp`（agent 的 stdio 服务）、`--self-test` 不受限制；开发调试可用
  `--allow-multi` 或环境变量 `VOICEWORK_ALLOW_MULTI=1` 临时放开。
- **动手任务**：`opencode/intent.py` 做四分类意图路由（`chat` 闲聊直接回答 / `agent` 动手或需要实时信息与工具 /
  `computer` 直接操作电脑界面 / `uncertain` 交 LLM 兜底分类）：动手词、实时信息信号（天气、新闻、行情、汇率、搜索、
  编程任务等）直接交给本机 opencode 后台服务（HTTP + SSE），过程（工具调用、权限请求）实时进入 HUD 与主窗口；
  危险操作弹权限确认，可点按钮或用语音「确认 / 取消」答复。对话页里没有调用工具的回复旁带「交给 Agent 重做」按钮，
  可把该轮原样改派给 opencode，结果原位回写历史（不新增轮次）；opencode 不在线时在该条记录里标出错误。
- **电脑操控**：说「帮我点一下屏幕上的保存按钮 / 在浏览器里打开设置页面」这类要操作界面的目标，路由到内嵌的
  [dsh-skydive](https://github.com/anfreshman/dsh-skydive) 电脑操控引擎（`computer/` 包 + Node sidecar，MIT）：
  每步截屏 + UIA 控件树 / Set-of-Mark / Crop-Zoom → 视觉模型（复用 `DEEPSEEK_*` 配置，`mode=external`，强制关思考）
  输出流式微指令 → 原生桥（C#，.NET 4.x 编译）注入键鼠，可操作任意桌面应用。过程动作以工具时间线进入 HUD 与对话历史，
  `say` 状态实时语音播报；密码框 / 不可逆删除 / 支付 / 对外发送等高危动作弹 HUD 确认卡片（语音「确认 / 取消」同样生效）；
  Esc / 停止 / 人工接管鼠标即停手。需要本机安装 **Node.js ≥ 22**（脚本与源码已随项目/安装包分发）。
- **HUD**：屏幕底部居中的悬浮圆角卡片，显示聆听 / 识别 / 思考 / 执行 / 播报 / 完成状态、电平条、工具时间线与权限确认卡片。
- **对话页**：欢迎页（大标题 + 输入卡片 + 建议词条）与会话流切换；用户气泡右对齐，助手回复带可折叠工具卡片与元信息行
  （复制 / 交给 Agent 重做）；左侧栏列出最近对话，可切换、重命名、删除、搜索；支持「回撤」某一轮及其之后内容并放回输入框。
  输入卡片的三个下拉可按会话设置（存入 `conversations.json` 的会话 meta，新对话沿用 `settings.yaml` 的 `chat` 默认值，语音与打字共用）：
  **工作区**（工作台项目 / 任意文件夹 / 默认目录，决定 opencode 新会话的工作目录；中途换工作区时下一条 Agent 任务会新建会话）、
  **路由模式**（自动分流 / 仅直接回答 / 仅交给 opencode / 仅电脑操控，手动模式跳过分流、不可用时报错不静默降级）、
  **模型**（自定义 OpenAI 兼容对话模型档案 + opencode Agent 模型，后者在会话创建后用 `POST /api/session/{sid}/model` 切换；
  菜单里的「管理自定义模型…」可增删改档案、测试连接，API Key 写入 `.env` 的 `CUSTOM_MODEL_n_API_KEY`）。
- **工作台**：多项目工作区、任务队列与并发池、独立 worktree、任务拆分（LLM 生成子任务）、追加指示 / 重试 / 取消 / 删除、
  Diff 审查与行内批注反馈、生成提交说明并本地提交、并行 Worker 视图。详见 [docs/voicework-workbench.md](docs/voicework-workbench.md)。
- **工作台增强**：worktree 创建在后台线程执行并在时间线推送进度；`.worktreeinclude`（拷贝 `.env` 等被忽略文件）+ `voicework.yaml` 的 `worktree.sharedDirectories` / `workbench.shared_directories`（软链或目录联接共享 `node_modules`、`.cache`）；任务可指定起始分支（`base_ref`）；「清理」按钮先预览规则命中的旧工作树再删除，未合并分支自动保留并列出。
- **通知中心与语音播报**：任务「需要你 / 已完成 / 失败」进入顶栏「通知」铃铛（未读数、点击跳转任务、全部已读、按工作区静音），同时弹托盘气泡，并可用 TTS 播报一句（`notifications.voice`）。
- **语音输入增强**：热词纠正（`asr.hotwords`，支持「错=>对」）、口头禅过滤（`asr.filler_words`）、麦克风设备选择与回退、静音自动结束（`asr.silence_stop_s`）、`hotkey.mode: hold` 按住说话松开提交。
- **Agent Hooks 与语音审批**：本机回环 Hook 服务（`hooks.port`，路径携带随机 token）接收 Claude Code 等 hook 事件并映射进任务时间线；设置 → Agent 接入 可一键安装/卸载 Claude Code Hooks（自动备份原配置）；`hooks.approve_tools: true` 时 PreToolUse 阻塞等待 HUD 按钮或语音「确认 / 取消」。
- **提交后闭环**：提交被 pre-commit hook 拒绝时可「交给 Agent 修复」（只要求修复，不绕过 hook、不自动提交推送）；Diff 面板新增「推送分支」「创建 PR」（Draft，依赖本机 `gh`）「PR 反馈」（读取失败 checks 与评审意见回流给 Agent）。
- **用量 / 定时自动化 / 长期记忆**：工作台顶栏显示 DeepSeek 余额，低于阈值（`usage.low_balance_threshold`）时气泡 + 语音提醒；工作台「定时」支持每天/工作日/每周/每小时/简易 5 段 cron、precheck 失败跳过、错过运行窗口宽限、运行历史与立即运行；工作台「记忆」编辑工作区 Markdown 长期记忆（自动过滤疑似密钥），作为参考前缀注入后续任务提示词，可调用 LLM 从最近完成任务提炼后人工确认保存。
- **Agent 资产页（MCP / 技能 / 插件）**：左侧导航新增「MCP」「技能」「插件」三个独立页面，每页左侧列出各 Agent（含安装/检测状态与数量），右侧展示与管理该 Agent 的资产。MCP 支持 20 种 Agent 的列表、启用/停用、新增、编辑、删除（HTTP/SSE/stdio，写前自动备份）及一键接入/移除 voicework；技能扫描各 Agent 技能根的 `SKILL.md`（解析 frontmatter），支持查看编辑、新建、复制到其他 Agent、删除；插件盘点 opencode（可启用/停用/卸载/安装本地插件）以及 Claude Code、WorkBuddy、Gemini、DeepSeek Harness（读取 `~/.dsh/profiles/<profile>/package.json` 的插件依赖）的已安装清单（只读+打开目录）。
- **Agent 接入**：`agents/registry.py` 探测本机 23 种 coding agent（Claude Code / Claude Desktop / opencode / Codex / Cursor /
  Gemini CLI / Kimi Code / CodeBuddy / Qwen / Qoder / iFlow / TRAE CLI / WorkBuddy / Copilot CLI 等）及其 MCP 配置，
  可一键把 MCP server `voicework` 写入它们的 MCP 配置（先自动备份到 `data/server_backups/`），首次启动会提示一次。
- **MCP server**：`python -m voicework --mcp`（或 `voicework.exe --mcp`）以 stdio JSON-RPC 提供 3 个工具：
  `voicework_status`、`voicework_list_agents`、`voicework_speak`。
- **设置与向导**：首次启动弹「模型配置向导」；设置页为分类侧栏（通用 / 外观 / 语音与路由 / 模型服务 / Agent 接入 / 关于）
  + 行式设置项，可视化编辑 `.env` 密钥与 `config/settings.yaml`；**修改即自动保存并立即生效**（开关点击即存；文本框回车/失焦即存；
  数字框停止输入约 0.45s 后保存），无需再点保存按钮。「外观」可切换浅色 / 深色主题（写入 `ui.theme`，
  原地换肤：同一窗口重算样式 + 旧画面淡出过渡，不重建窗口，当前页面 / 会话 / 输入草稿都不丢）。

## 快速开始

要求：Windows 10/11、Python ≥ 3.11、[uv](https://docs.astral.sh/uv/)（项目已配置清华 PyPI 镜像）；
「动手任务」和工作台的 opencode 后端需要本机安装并启动 opencode 服务；「电脑操控」需要本机安装
[Node.js](https://nodejs.org/) ≥ 22（首次使用会用系统自带 .NET Framework 4.x 把 `vendor/dsh-skydive/native/SkydiveNative.cs`
编译到 `data/skydive/native/bin/`）。

```powershell
cd voicework
uv sync                                  # 创建 .venv 并安装依赖
copy .env.example .env                   # 然后填入三类模型 API Key（ASR / LLM / TTS，或首次启动用配置向导填写）
.venv\Scripts\python.exe -m voicework    # 启动应用（托盘 + 主窗口）
```

`pyproject.toml` 的 `[voice]` 可选依赖（pipecat / openwakeword / edge-tts）是早期本地语音层预留，当前代码未引用，无需安装。

### 常用命令

| 命令 | 说明 |
|---|---|
| `python -m voicework` | 启动桌面应用（关闭主窗口默认隐藏到托盘，可在设置里改为退出） |
| `python -m voicework --self-test` | 不接麦克风，HUD 自动演示各状态并截图到 `data/debug/hud_selftest.png` |
| `python -m voicework --allow-multi` | 允许同时运行多个 GUI 实例（开发调试用；等价于 `VOICEWORK_ALLOW_MULTI=1`） |
| `python -m voicework --mcp` | 启动 MCP server（stdio，可多实例） |
| `python scripts/check_api.py` | 只读自检：settings 加载、LLM / TTS / ASR / opencode 连通性；`--only llm\|tts\|asr\|opencode` |
| `python scripts/check_skydive.py` | 电脑操控自检：Node 版本 → 启动 sidecar → 引擎健康 → 采屏/UIA 观察（`--preview` 另存一帧到 `data/debug/`） |
| `python scripts/smoke_asr_roundtrip.py` | 端到端冒烟：TTS 合成 → 火山 ASR 识别，校验文字一致 |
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
          ├─ 意图分流（opencode/intent.py：chat / agent / computer / uncertain）
          │     ├─ 闲聊 ──► DeepSeek LLM（brain/llm.py）流式回答
          │     ├─ 动手 / 需工具 ──► opencode（opencode/client.py + runner.py，HTTP:28894 + SSE）
          │     │               └─ 按句切分 ──► MiMo TTS（tts/mimo.py）流式 PCM 播放（audio/player.py）
          │     └─ 操作界面 ──► computer/（Node sidecar：dsh-skydive 引擎，HTTP+SSE，127.0.0.1）
          │                    ├─ 每步截图+UIA ──► 视觉 LLM（复用 DEEPSEEK_*，thinking off）
          │                    ├─ NDJSON ──► SkydiveNative.exe（采屏 / UIA / Set-of-Mark / SendInput 键鼠）
          │                    └─ say / 动作 / 审批 ──► 工具时间线 + MiMo TTS + HUD 确认卡片
          └─ EventBus（agent/events.py）──► HUD / 主窗口对话页 / history.jsonl
```

- 语音与打字共用同一条 `_reply` 链路；轮次结束时把「用户文本 + 工具时间线 + 助手回复 + session_id + thread_id + error」写入历史。
- 权限确认：opencode 发起 `permission.asked`、或电脑操控引擎触发高危刹车（`approval` 事件）时经 `EVT_CONFIRM` 弹 HUD 卡片，
  同时登记当前请求 id；用户点按钮或在下一次语音里说「确认 / 取消」类词语即答复（电脑操控映射为 `approve / abort`，
  超时 `skydive.approval_timeout_s` 按中止处理）；opencode 的权限等待超过 `safety.confirm_timeout_s` 默认拒绝。
- 电脑操控 sidecar 按需启动（首次执行电脑任务时拉起 Node 宿主，配置经 stdin 一行 JSON 传入、不落盘），常驻至应用退出；
  `Esc` / 停止按钮 → `POST /stop`，引擎释放键鼠与抢占护栏；移动物理鼠标超过阈值或按原生急停键会触发人工接管并停止任务。
- 工作台与语音链路相互独立：`ui/app.py` 启动时创建 `WorkbenchStore` + `WorkbenchOrchestrator`（自有事件循环线程）+
  `WorkbenchBridge`，界面通过 Qt 信号接收调度事件。
- 子进程一律后台静默：项目拉起的全部子进程（CLI agent、`opencode service start`、Node sidecar、`git`、`taskkill`、
  版本探测等）统一经 `src/voicework/proc.py`，Windows 下附加 `CREATE_NO_WINDOW` + `STARTUPINFO(SW_HIDE)`，
  不弹控制台、不闪窗、不抢焦点；npm 的 `.cmd/.bat` shim 显式经 `cmd.exe /d /s /c` 并逐参数加引号；
  守护进程（如 opencode 服务启动）输出追加到 `DATA_DIR/logs/opencode_service.log`（2 MB 轮转为 `.old`）。

### 目录结构

```
voicework/
├─ config/settings.yaml        # 行为配置（密钥全部用 ${ENV} 占位）
├─ .env / .env.example         # 密钥（不提交）
├─ src/voicework/
│  ├─ __main__.py              # 入口：默认 GUI，--mcp 启动 MCP server
│  ├─ settings.py              # .env + settings.yaml 加载；DATA_DIR 选址与数据迁移
│  ├─ proc.py                  # 统一隐藏窗口子进程启动（CREATE_NO_WINDOW / SW_HIDE / .cmd shim / 日志重定向）
│  ├─ agent/{events,runtime}.py# 事件总线；语音/打字会话运行时（分流、历史、回撤、确认）
│  ├─ chat_prefs.py            # 会话级偏好（工作区 / 路由 / 对话模型 / Agent 模型）默认值与合并
│  ├─ asr/volcano.py           # 火山 2.0 双向流式 ASR（WebSocket，二遍识别）
│  ├─ audio/{mic,player}.py    # 麦克风采集；流式 PCM / WAV 播放（sounddevice）
│  ├─ brain/llm.py             # DeepSeek（OpenAI 兼容）流式对话
│  ├─ tts/mimo.py              # MiMo 流式语音合成（PCM16）
│  ├─ opencode/                # 本机 opencode 桥接：client(HTTP/SSE) / runner(事件翻译) / session / intent(意图分流)
│  ├─ agents/                  # 本机 agent 探测 registry、MCP 配置写入 mcp_install、CC Switch 状态
│  ├─ workbench/               # 编排工作台：models / store / orchestrator / backends / git_ops / review / model_catalog
│  ├─ computer/                # 电脑操控：sidecar.py（Node 宿主生命周期 + aiohttp REST/SSE 客户端）
│  ├─ history.py               # history.jsonl + conversations.json 会话存储（原子写、回撤、重命名）
│  ├─ hotkey.py                # Win32 全局热键（后台消息循环）
│  ├─ mcp_server.py            # stdio MCP server（3 个工具）
│  └─ ui/                      # app / main_window / sidebar / inspector / chat_page / workbench_page / pages / hud / dialogs
│                              # theme（双主题 token + 原地换肤绑定）/ fade（换肤淡入）/ model_manager（自定义模型）
│                              # icons（矢量图标）/ f_widgets 等
├─ vendor/
│  ├─ skydive_host.mjs         # 电脑操控 sidecar 宿主（external 模式 + 本机 HTTP/SSE 控制面）
│  └─ dsh-skydive/             # dsh-skydive 引擎（MIT，上游 commit bfc66461）：lib/*.js + native/SkydiveNative.cs
├─ scripts/                    # check_api / check_skydive / smoke_asr_roundtrip / make_icon
├─ packaging/                  # PyInstaller spec 与入口
├─ tests/                      # pytest 用例
├─ docs/voicework-workbench.md # 编排工作台详解
└─ design-demos/               # 界面设计对照 demo（codex-style.html）与新界面实机截图
```

## 配置

密钥只放 `.env`（设置页与配置向导会写它），行为配置放 `config/settings.yaml`，其中 `${VAR}` 会被替换为环境变量值。

`.env` 键：

| 键 | 用途 |
|---|---|
| `VOLC_ASR_API_KEY` / `VOLC_ASR_RESOURCE_ID` / `VOLC_ASR_ENDPOINT` | 火山引擎流式 ASR |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | 闲聊 LLM 与任务拆分（OpenAI 兼容） |
| `MIMO_API_KEY` / `MIMO_BASE_URL` / `MIMO_TTS_MODEL` | 小米 MiMo 流式 TTS |

> 早期实验性的百炼 Qwen3-VL（VLM）视觉定位已移除：`DASHSCOPE_*` / `VLM_MODEL` 不再读取，`vlm` 配置段与 `eyes/` 包已删除；
> 电脑操控的视觉推理统一复用 `DEEPSEEK_*`。

`settings.yaml` 主要分组：`asr`（判停与二遍识别参数）、`llm`、`tts`（`enabled` 控制是否播报）、
`chat`（输入卡片默认值：`default_route` / `default_workspace` / `default_chat_model` / `default_agent_model`，
以及自定义对话模型列表 `models`，`api_key` 用 `${ENV}` 引用 `.env`）、
`hotkey.speak`、`ui`（`close_to_tray` / `show_on_start` / `start_page` / `theme`：light | dark）、`agents`（启动自动探测与 MCP server 名称）、
`opencode`（服务地址、密码文件、工作目录、空闲超时）、`skydive`（电脑操控：开关、`node_path`、可选独立视觉模型
`base_url/api_key/model`；留空回退 `llm`/`DEEPSEEK_*`，另含 `max_width / jpeg_quality / safety_brake /
verify_before_done / overlay_hud / max_stuck_steps / approval_timeout_s / task_timeout_s`）、`workbench`、`safety`。
逐项说明见文件内注释。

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
| `skydive/computer-memory.jsonl` | 电脑操控的跨应用操作记忆（本地） |
| `skydive/native/bin/SkydiveNative.exe` | 电脑操控原生桥（首次使用由 .NET 4.x 编译，按源码哈希校验） |
| `server_backups/` | 修改 agent MCP 配置前的备份 |
| `logs/` | 后台静默子进程日志（如 `opencode_service.log`，超过 2 MB 轮转为 `.old`） |
| `debug/`、`boot.log` | 自检截图与启动诊断日志 |
| `.model_setup_shown`、`.agents_probed` | 首次运行提示只弹一次的标记 |

## 测试

```powershell
.venv\Scripts\python.exe -m pytest -q
```

测试默认不访问网络；例外是 `tests/test_opencode_runner.py`：它是对本机 opencode 服务的**真实集成测试**，
需要本机 opencode 后台服务在运行且其模型凭据有效。服务不可用（无 `service.json` 密码）时自动 skip；
服务在线但上游鉴权失败时会失败——这反映的是本机 opencode 的状态，不是代码回归（在 opencode 里重新登录 / 刷新
provider 凭据即可）。`tests/test_proc.py` 还做静态守护：`src/voicework` 下除 `proc.py` 外直接出现
`subprocess.run/Popen`、`asyncio.create_subprocess_*`、`os.system/popen` 等裸调用即失败（子进程必须经 `proc.py`）。

## 排障

- **opencode 相关功能报 `401 ... refresh token revoked` / `invalid_grant`**：opencode 的模型凭据失效。在 opencode 中重新登录
  （或重配 provider），确认 `%USERPROFILE%\.config\opencode\service.json` 存在且服务已启动（`opencode service start`）。
- **主窗口不弹 / 托盘图标不见**：看 `data/boot.log`；`ui.show_on_start` 为 false 时只留托盘，单击（或双击）托盘图标打开主窗口。
- **重复启动没有多开**：单实例守卫会把已有主窗口唤到前台并在托盘提示；若已有实例窗口卡死无响应，先在任务管理器结束旧的
  `voicework.exe` 再启动。`--mcp` 子进程是 agent 调用的工具服务，多个并存属于正常现象。
- **热键无效**：`Ctrl+Alt+Space` 可能被其他程序占用；改 `config/settings.yaml` 的 `hotkey.speak` 后重启生效
  （启动时读取；写法无法解析时回退默认 `Ctrl+Alt+Space`）。
- **模型 Key 未配置**：状态栏「模型 x/3」会提示，按设置页或配置向导填写；`python scripts/check_api.py` 可逐项验证连通性。
- **数据写不进去**：`settings.py` 会自动换到可写的候选目录并迁移旧数据；检查是否有安全软件拦截写入。
- **电脑操控不可用**：先确认本机 `node --version` ≥ 22（`skydive.node_path` 可指定 node 路径），再跑
  `python scripts/check_skydive.py` 查看 sidecar 启动/采屏自检；首次运行需要系统 `.NET Framework 4.x`（Windows 自带）。
  若视觉模型端点不接受图片输入，可在 `skydive` 段把 `base_url/api_key/model` 指向其他 OpenAI 兼容视觉模型。
- **电脑操控任务被急停 / 暂停**：任务运行中移动物理鼠标超过阈值会暂停并停止；按 `Esc` 也会触发原生急停。重新发起即可。
