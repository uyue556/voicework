# Round 2 方向确认 · 已选定 F 几何声场

- 状态：已选定，已补做完整原型并开始落地应用代码。
- 用户本次选择原话：「用这个F几何声场吧」（在 A 仪器台 / B 红白声符 / C 轻清单 三版完整稿 + D/E/F 备选缩略图之后）。
- 已展示：
  - 方向 1 · 仪器台：`design-demos/dir-1.html`，首屏 `design-demos/shot-dir-1.png`
  - 方向 2 · 红白声符：`design-demos/dir-2.html`，首屏 `design-demos/shot-dir-2.png`
  - 方向 3 · 轻清单：`design-demos/dir-3.html`，首屏 `design-demos/shot-dir-3.png`
  - 六张候选缩略图：`design-demos/thumbs.html`，总览 `design-demos/thumbs-shots/thumbs-full.png`
  - 选定方向完整稿 · F 几何声场：`design-demos/dir-f.html`，首屏 `design-demos/shot-dir-f.png`，状态与页面截图在 `design-demos/shots/dir-f/`
- F 完整稿内容：对话 / 设置 / 关于三页；可输入发送并追加展签记录；「开始聆听」完整状态演示（聆听 → 识别 → 思考 → 执行 → 播报 → 完成，几何装置随状态改变构成 + 底部电平条 + HUD）；设置表单、开关、Agent 接入切换、保存与恢复。
- F 校验：`design_lint.py check dir-f.html` 无红灯（仅等宽小字读数黄灯，与 dir-1/2/3 同）；Playwright 截图无 JS / Console 错误。
- 上一轮（声波场）的确认记录与旧稿已归档在 `design-demos/round-1/`。

## 落地记录（PySide6 真应用）
- 主窗口 `src/voicework/ui/main_window.py` 重写为 F：报头（四格几何标 + 日期 + 四页导航 + 三颗状态灯）、`chat_page.py`（400px 方形几何装置 + 8 根方形电平条 + 竖排粗宋「桌面声场」+ 红标签信息列 + 红色「开始聆听」+ 展签式记录 + 74px 输入条）、`pages.py`（设置 / 关于 / Agent）、`f_widgets.py`（几何装置 / 电平条 / 按钮 / 开关等自绘控件）。
- 几何装置随语音状态变形（待机 / 聆听 / 思考 / 执行 / 播报 / 完成 / 出错），由 `app.py` 的 `bridge.stateChanged` 驱动；「开始聆听」/ 麦克风钮接入 `start_listening` / `stop_listening`。
- HUD、对话框、托盘图标、`theme.py` token 同步改为 F（墨色方角条 + 纸色文字 + 朱红主按钮）；`--self-test` 通过。
- 实测截图（真应用 1440×900）：`design-demos/shots/dir-f/app/`（对话待机 / 聆听 / 思考 / 执行 / 播报 / 完成、设置、关于、Agent、HUD）。
- 校验：`pytest -q` 40 passed；按钮信号、输入提交、实时追加、设置保存与恢复、最小窗口 1160×760 布局均已验证。
