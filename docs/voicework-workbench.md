# voice&work 编排工作台

> 产品显示名为 **voice&work**；Python 包、命令行、exe、数据目录、MCP server 名、提交前缀与分支前缀统一使用 `voicework`。

工作台（Workbench）是 voice&work 主窗口的默认页面：把「一句话交给一个 coding agent」升级为
**多项目工作区 · 每任务独立 git worktree · 并行任务 · 权限确认 · Diff 审查 / 批注反馈 / 本地提交**。

本文与代码同步，涉及的主要文件：

| 文件 | 职责 |
|---|---|
| `src/voicework/workbench/models.py` | 领域模型（`Workspace` / `Worktree` / `Task` / `Run` / `TaskEvent` / `Annotation`）与状态、事件常量 |
| `src/voicework/workbench/store.py` | SQLite（WAL）持久化：工作区、任务、运行、事件、批注、meta |
| `src/voicework/workbench/orchestrator.py` | 调度器：任务队列、并发池、worktree 准备、后端驱动、事件落盘、拆分 / 回撤 / 删除 / 权限答复 |
| `src/voicework/workbench/backends/` | 执行后端：`opencode_backend.py`（HTTP + SSE）、`cli_backend.py`（子进程）、`cli_profiles.py`（模板与输出解析） |
| `src/voicework/workbench/git_ops.py` | git / worktree 操作（创建、移除、status、diff、stage、commit） |
| `src/voicework/workbench/review.py` | 审查辅助：行内批注拼反馈、提交说明草稿、任务 diff、本地提交 |
| `src/voicework/workbench/model_catalog.py` | 模型候选项：opencode 服务、Claude 配置、自定义 CLI 模型列表 |
| `src/voicework/proc.py` | 统一隐藏窗口子进程启动（Windows `CREATE_NO_WINDOW` + `SW_HIDE`、`.cmd` shim、日志重定向） |
| `src/voicework/ui/workbench_page.py` | 工作台界面（三栏） |
| `src/voicework/ui/workbench_bridge.py` | 把调度器回调转成 Qt 信号，投递到主线程刷新界面 |
| `src/voicework/ui/diff_view.py` | Diff 视图与行内批注入口 |

---

## 1. 概念模型

- **Workspace（工作区）**：一个项目目录（`repo_path`），带默认 Agent（`default_agent`）与默认模型（`default_model`）。
- **Task（任务）**：一条要交给 Agent 执行的提示词。`parent_id` 非空表示由「拆分」产生的子任务；`model` 为空时跟随工作区默认模型。
- **Run（运行）**：任务的一次执行记录，保存 `agent_key`、`session_id`、退出码与耗时。同一任务的后续运行会复用上一次同 Agent 的 `session_id`（回撤提示词时会清空）。
- **Worktree（工作树）**：任务在 git 仓库下的隔离工作副本，分支为 `<branch_prefix><task_id 前 8 位>`（默认 `voicework/`），基线为工作区的 `branch_base` 或自动探测的 `base_ref`。
- **TaskEvent（事件）**：任务时间线（状态、用户提示词、助手增量、工具调用 / 结果、权限请求、错误、完成、日志、拆分），既是界面回放的来源，也是回撤提示词的依据。
- **Annotation（批注）**：Diff 视图里在某文件某行留下的审查意见，可一键拼成反馈追加给任务。

### 任务状态机

```
queued ──► preparing ──► running ──► done / failed / cancelled
                │            │
                │            ├─► needs_input（Agent 请求权限，等待答复）──► running
                └─ 队列中取消 ─► cancelled
```

- 活动态：`queued`、`preparing`、`running`、`needs_input`（`models.ACTIVE_STATUSES`）。
- 终态：`done`、`failed`、`cancelled`；终态任务可「重试」（重新入队）。

### 事件类型（`models.py`）

| 常量 | kind | 载荷（payload）示例 |
|---|---|---|
| `EV_STATE` | `state` | `{"state": "running", "model": "..."}` |
| `EV_USER_TEXT` | `user_text` | `{"text": "..."}`（回撤以它为单位） |
| `EV_ASSISTANT_DELTA` | `assistant_delta` | `{"delta": "..."}` |
| `EV_TOOL_CALL` | `tool_call` | `{"id": "...", "text": "..."}` |
| `EV_TOOL_RESULT` | `tool_result` | `{"id": "...", "text": "...", "ok": true}` |
| `EV_CONFIRM` | `confirm` | `{"id": "...", "message": "..."}` |
| `EV_CONFIRM_RESULT` | `confirm_result` | `{"id": "...", "decision": "once/always/reject"}` |
| `EV_ERROR` | `error` | `{"message": "..."}` |
| `EV_DONE` | `done` | `{"status": "done", "exit_code": 0, "error": "", "session_id": "..."}` |
| `EV_LOG` | `log` | `{"text": "..."}` |
| `EV_SPLIT` | `split` | `{"count": 3, "child_ids": [...]}` |
| `EV_TASK_DELETED` | `task_deleted` | `{"ids": [...]}`（仅通知，不写入 `task_events`） |

---

## 2. 调度器 `WorkbenchOrchestrator`

所有后端执行跑在调度器自己的 asyncio 事件循环线程里（`start()` 启动，`stop()` 优雅关闭）；
公开方法线程安全，可由 Qt 主线程直接调用。

```python
orch = WorkbenchOrchestrator(store, settings)        # 可传 on_event / backend_factory
orch.add_listener(fn)                                # fn(task_id, kind, payload)
orch.start()
task = orch.create_task(workspace_id, title, prompt, agent_key="", parent_id="", priority=0, model="")
```

| 方法 | 说明 |
|---|---|
| `create_task(...)` | 校验工作区 → 写库 → 发 `state=queued` → 触发调度 |
| `cancel_task(task_id)` | 正在运行则调用后端 `cancel()`；仍在排队 / 准备中则直接置为 `cancelled` |
| `retry_task(task_id)` | 终态任务重新置为 `queued` |
| `follow_up(task_id, text)` | 把新提示词写回任务并重新入队（批注反馈即走此路径） |
| `answer_permission(task_id, request_id, decision)` | 把 `once / always / reject` 答复转给后端；`needs_input` 恢复为 `running` |
| `split_task(task_id)` | 调用 LLM 把终态任务拆成 2–5 个带标题与提示词的子任务（复用同工作区 / Agent / 模型），发 `split` 事件并入队 |
| `retract_prompt(task_id, event_id)` | 回撤某条 `user_text` 事件及其后的全部事件；运行中先取消。裁剪 `runs` 并清空 `session_id`，恢复任务 `prompt` 与状态；**不撤销工作树里已改的文件** |
| `remove_worktree(task_id, force=False)` | 移除任务的活动工作树（git worktree remove），记录标记为 `removed` |
| `delete_task(task_id, timeout=15)` | 取消运行中任务 → 强制移除任务树（含全部子任务）的活动工作树 → 级联删除任务 / runs / 事件 / 批注 / worktree 记录；失败时不删库 |
| `wait_for(task_id, statuses, timeout)` | 测试与脚本用的轮询等待 |

调度循环（`_pump`）：把已结束的 asyncio task 从运行表清理掉，然后按 `max_parallel` 补齐
`queued_tasks()`（按 `priority DESC, created_at ASC` 排序）中的任务，逐个置为 `preparing` 并启动 `_run_task`。

`_run_task` 的流程：

1. `_prepare_worktree`：`auto_create_worktree=false` 或目录不是 git 仓库时直接在工作区目录执行（返回空 worktree）；
   否则复用已有的活动 worktree，或新建分支 + 工作树（根目录 `worktree_root`，留空为 `DATA_DIR/worktrees/<task_id>`）。
2. 计算生效模型：任务 `model` 优先；为空且任务 Agent 等于工作区默认 Agent 时取 `workspace.default_model`。
3. 复用上一次同 Agent 运行的 `session_id`，写入新的 `run` 记录，任务置为 `running`。
4. 通过 `backend_factory(agent_key, settings)` 创建后端并 `await backend.start(prompt, cwd, session_id=..., model=..., on_event=...)`。
5. 后端事件经 `_handle_backend_event` 落盘并通知：`confirm` 会把任务置为 `needs_input`；`error` 记 `error` 事件；其它类型原样写入。
6. 收尾：更新 run / task 终态，写 `done` 与 `state` 事件。若任务在删除或回撤中（`_deleting` / `_retracting`），不写回任何记录。

---

## 3. 后端

`backends/__init__.py::create_backend(agent_key, settings)`：

- `agent_key == "opencode"`（或为空）→ `OpencodeBackend`，走本机 opencode 的 HTTP / SSE 接口；
- 其它 → `CliBackend(resolve_profile(agent_key, settings), timeout_s=workbench.cli_timeout_s)`。

### 3.1 OpencodeBackend

- 先 `ensure_service(base_url)`：端口不可达且为本机地址时尝试执行 `opencode service start` 并等待最多 12 秒。
- 凭据来自 `opencode.password_file`（留空则 `%USERPROFILE%\.config\opencode\service.json`），Basic 认证。
- 新建会话（或在给定 `session_id` 上恢复）；`model` 非空时按 `provider/model[/variant]` 解析并调用切换模型接口。
- 复用 `OpencodeRunner` 把 SSE 事件翻译为 `assistant_delta` / `tool_call` / `tool_result` / `confirm` / `error` / `state`，
  最终以 `session.idle` / `session.execution.*` 结束；权限等待超时在里层为 1800 秒，实际由界面答复决定。
- 任务超时取 `opencode.task_timeout_s`（可选，默认 3600 秒）。

### 3.2 CliBackend 与 CLI 模板

`CliBackend` 以子进程方式启动 agent，逐行读取 stdout：

- `parser: plain`（默认）：每个非空行作为一条 `assistant_delta`；
- `parser: stream-json`：按 Claude Code `--output-format stream-json` 解析 `assistant` 文本 / `tool_use`、
  `user` 的 `tool_result`、`result` 错误，并提取 `session_id`；
- stderr 作为 `log` 事件上报（保留末尾 20 行，失败时拼入错误信息）；
- 超时或取消时在 Windows 上用 `taskkill /T /F` 终止整棵进程树。

内置仅收录两个已验证的 headless 模板（`cli_profiles.py::_BUILTIN`）：

| key | command | 参数模板 | parser |
|---|---|---|---|
| `claude` | `claude` | `{model_args} -p {prompt} --output-format stream-json --verbose`（模型参数 `--model {model}`） | stream-json |
| `codex` | `codex` | `exec {model_args} {prompt}`（模型参数 `-m {model}`） | plain |

其余 agent（由 `agents.registry` 探测到的 Claude Desktop / Cursor / Kimi / CodeBuddy / Qwen 等）默认
`terminal_only=True`：只启动交互式终端、不自动注入提示词，界面日志会给出提示。
可在 `config/settings.yaml` 的 `workbench.cli_profiles` 中**覆盖内置模板或新增任意 agent**：

```yaml
workbench:
  cli_profiles:
    myagent:
      display: My Agent
      command: myagent
      args_template: ["run", "{model_args}", "{prompt}"]
      model_args_template: ["--model", "{model}"]   # 模型为空时 {model_args} 展开为空
      models: ["fast", {"value": "deep", "label": "Deep 模式"}]   # 模型下拉候选项
      parser: plain              # plain | stream-json
      env: {}                    # 追加到子进程环境变量
      terminal_only: false
```

`resolve_profile` 的优先级：`workbench.cli_profiles[agent_key]` > 内置模板 > registry 探测（terminal_only）。
`model_catalog.list_models_sync(agent_key, settings)` 负责给界面提供模型候选项：opencode 读服务端模型列表，
Claude 读本机 Claude 配置，自定义 CLI 读 `models` 配置。

### 3.3 子进程一律后台静默（`proc.py`）

工作台与语音链路拉起的全部子进程（CLI agent、`opencode service start`、Node sidecar、`git`、`taskkill`、
`node --version` 探测）统一经 `src/voicework/proc.py` 启动：

- 入口：`run_hidden`（同步短命令）、`popen_hidden`（需 stdio 协议的长生命周期进程）、
  `async_exec_hidden`（asyncio 子进程）、`spawn_daemon`（守护型命令，输出只进日志文件）。
- Windows 下统一附加 `CREATE_NO_WINDOW` + `STARTUPINFO(STARTF_USESHOWWINDOW, SW_HIDE)`、`close_fds=True`，
  默认 `stdin=DEVNULL`：打包版（`console=False`）与开发运行时都不弹黑框、不闪窗、不抢焦点。
- npm 全局安装的 `.cmd` / `.bat` shim（`claude.cmd`、`codex.cmd` 等）由 `resolve_command` 解析后显式走
  `cmd.exe /d /s /c`，参数逐个加双引号，避免 `& | < > ^` 被 cmd 当语法。
- `opencode service start` 的 stdout/stderr 追加写入 `DATA_DIR/logs/opencode_service.log`（超过 2 MB 轮转为 `.old`），
  不走 capture 管道，避免守护进程继承句柄导致等待超时。
- `terminal_only` 的 agent 不再弹终端窗口：仍以隐藏进程启动，并在任务日志里提示需配置 `workbench.cli_profiles` 模板。
- `tests/test_proc.py` 静态守护：`src/voicework` 下除 `proc.py` 外出现裸 `subprocess.run/Popen`、
  `asyncio.create_subprocess_exec/shell`、`os.system/popen` 即测试失败，防止后续新增调用回退到闪窗写法。

---

## 4. Git 工作树生命周期

- 创建：`create_worktree(repo, path, branch, base)`；分支已存在时先校验；非 git 目录自动降级为不建 worktree。
- 审阅：`review.task_diff(store, task_id)` 计算 `changed_files`、`diff_stat`、`diff_unified`（含未跟踪文件）。
- 批注：`store.add_annotation(task_id, file_path, line_no, note)`；`review.send_feedback` 把全部批注拼成
  「请根据以下代码审查意见修改：…」文本，通过 `orchestrator.follow_up` 追加给任务。
- 提交：`review.commit_task(store, task_id, message)` 在**工作树内** `git add -A` 并本地 `git commit`（不 push）；
  `review.draft_commit_message` 生成 `voicework: <任务标题>` 加变更文件列表的草稿。
- 移除：`remove_worktree` / 删除任务时强制移除；工作树路径默认在 `DATA_DIR/worktrees/<task_id>`。

---

## 5. 存储（`WorkbenchStore`）

SQLite 文件默认在 `DATA_DIR/workbench/workbench.db`（WAL 模式，单连接 + `RLock` 串行写入）。
旧库缺列时由 `_migrate_columns` 自动 `ALTER TABLE` 补列（目前：`workspaces.default_model`、`tasks.model`）。

| 表 | 主要列 |
|---|---|
| `workspaces` | id, name, repo_path, default_agent, branch_base, default_model, created_at |
| `worktrees` | id, workspace_id, task_id, path, branch, base_ref, status(active/removed), created_at |
| `tasks` | id, workspace_id, title, prompt, agent_key, status, worktree_id, parent_id, priority, error, model, created_at, updated_at |
| `runs` | id, task_id, agent_key, session_id, status, exit_code, started_at, ended_at |
| `task_events` | id(自增), task_id, kind, payload(JSON), ts |
| `annotations` | id(自增), task_id, file_path, line_no, note, created_at |
| `meta` | key, value（如 `last_workspace_id`） |

关键方法：`add/get/update_workspace`、`add/get/update_worktree`、`create_task` / `get_task` / `list_tasks` /
`queued_tasks` / `active_task_count` / `update_task` / `task_tree` / `delete_tasks`、`add_run` / `update_run` /
`latest_run` / `list_runs`、`append_event` / `list_events(after_id)` / `delete_events_from` / `trim_runs`、
`add_annotation` / `list_annotations` / `delete_annotation`。

---

## 6. 界面（`WorkbenchPage`，三栏）

- **顶栏**：默认 Agent 下拉、活动任务计数、`+ 新建任务`（弹 `NewTaskDialog`：标题、Prompt、工作区、Agent、模型、
  是否创建 worktree 的提示）。
- **左栏（300px）**：工作区选择 / 添加项目、默认模型、任务操作按钮（重试 / 取消 / 拆分 / 删工作树 / 删除）与任务列表。
- **中栏**：当前任务标题与元信息、事件时间线（用户提示词可回撤、助手增量、工具调用与结果、错误、拆分、完成）、
  权限确认条（仅本次批准 / 始终批准 / 拒绝）、追加指示输入框（发送 / 停止）。
- **右栏（430px）**：`Diff` 页（变更文件摘要、生成提交说明、提交到本地、发送批注反馈、可点击行号添加批注的 Diff 视图）
  与 `Workers` 页（按状态分组的并行任务概览）。

界面只通过 `WorkbenchBridge` 接收调度器事件（`task_event(task_id, kind, payload)`），刷新任务列表、时间线、
Diff 与 Workers；所有写操作都调用调度器的公开方法。

**打开任务回填 opencode 消息**：任务结束时只记录了运行期间的事件；用户之后在 opencode TUI 里对同一会话追加的消息不会自动进入时间线。选中任务时 `WorkbenchPage` 会在后台调用 `workbench/opencode_sync.py::sync_task_messages()`，按该任务最近一次 opencode 运行的 `session_id` 拉取 `GET /api/session/{sid}/message`（自动翻页），把尚未记录的 user / assistant / 工具消息合并进 `task_events`：

- 仅处理 `agent_key=opencode` 且已结束（非活动态）的任务；运行中任务由实时事件流负责，不触发回填；
- 追加的事件带 `source=opencode_sync`、`backfill=true`、`backfill_key`、`opencode_msg_id`，按 `backfill_key` 幂等，重复打开不会重复追加；
- 与实时采集的事件按内容去重（user_text 文本、assistant 文本块）或工具 id 去重，本轮不会重复显示；
- 回填的用户消息在界面上标注「同步自 opencode」，不提供「回撤」按钮；回撤提示词时也不会把回填消息计入提示词计数；
- 尚未完成的 assistant 消息（无 `time.completed`）跳过，待下次打开再补；opencode 不在线/超时时静默跳过。

---

## 7. 相关配置（`config/settings.yaml`）

```yaml
opencode:
  base_url: http://127.0.0.1:28894
  password_file: ""                # 留空 = %USERPROFILE%\.config\opencode\service.json
  workdir: C:\Users\Administrator  # 语音对话场景下 opencode 会话的工作目录
  idle_timeout_s: 300              # 语音场景空闲会话超时
  # task_timeout_s: 3600           # 可选：工作台任务超时（秒）

workbench:
  default_agent: opencode          # 新建任务默认 Agent（agents.registry 的 key）
  max_parallel: 2                  # 同时运行的 worker 上限
  branch_prefix: voicework/        # worktree 分支前缀
  worktree_root: ""                # 留空 = DATA_DIR/worktrees
  auto_create_worktree: true       # 非 git 仓库自动降级为不建 worktree
  default_cwd: ""                  # 新建工作区时预填目录（留空 = 用户主目录）
  cli_timeout_s: 600               # CLI 后端单次任务超时（秒），超时终止进程树并标记失败
  cli_profiles: {}                 # CLI 后端模板覆盖 / 新增，见 §3.2
```

`Settings` 在每次保存设置后由 `app.py` 重新加载，并通过 `orchestrator.update_settings(settings)` 热更新。
拆分任务复用 `llm` 配置（DeepSeek，需已配置 `DEEPSEEK_API_KEY`）；缺少 Key 时 `split_task` 返回明确错误。

---

## 8. 测试

```powershell
.venv\Scripts\python.exe -m pytest tests\test_orchestrator.py tests\test_workbench_store.py tests\test_review.py `
    tests\test_git_ops.py tests\test_cli_backend.py tests\test_cli_profiles.py tests\test_model_catalog.py -q
```

- `tests/test_orchestrator.py`：用假后端（`backend_factory`）覆盖排队 / 并发上限 / 取消 / 权限确认 / 拆分 /
  回撤 / 删除 / worktree 降级等主流程。
- `tests/test_workbench_store.py`、`test_git_ops.py`、`test_review.py`：存储、git 操作与审查辅助。
- `tests/test_cli_backend.py`、`test_cli_profiles.py`：CLI 模板展开与 stream-json 解析。
- `tests/test_opencode_runner.py`：**集成测试**，需要本机 opencode 后台服务可用且其模型凭据有效；
  服务不在线会自动 skip，服务在线但上游鉴权失败（如 401 refresh token revoked）会失败。
