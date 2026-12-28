# AI 交接文档（AI_HANDOFF）

> 目的：让下一个接手的 AI（或开发者）在**不重新摸索**的情况下理解、运行、调试并继续开发本项目。
> 最后更新：2026-12-28 22:35（北京时间）。配套文档：[`CONFIG.md`](./CONFIG.md)（配置逐项说明）、[`../README.md`](../README.md)（项目简介）、[`../retrain/work/NOTES.md`](../retrain/work/NOTES.md)（棋子模型训练记录，历史文档）。

---

## 0. 一页速览（TL;DR）

- **这是什么**：Windows 本机运行的中国象棋辅助工具。用屏幕截图 + OpenCV + ONNX 棋子分类模型识别微信小程序 **JJ象棋**（另有天天象棋 TT 适配）的棋盘，用 **Pikafish** 引擎算着法，在独立的 PySide6 置顶窗口里显示棋盘镜像、推荐走法和箭头。**只读屏幕、只在自己窗口显示，不注入游戏进程、不模拟点击、不自动走子。**
- **仓库**：`D:\Doubao\chess-helper-app`；远端 `https://github.com/Tsukci/chess-helper-app.git`，分支 `main`（另有远端分支 `ui-MatteRetro`，非主线，勿误推）。
- **运行环境**：Windows 11，物理屏 2520×1680、缩放 175%（Qt 逻辑 1440×960）；Python 3.10.22，虚拟环境 `.venv`（其 `base_prefix` 是共享 conda 环境 `D:\miniconda\envs\myenv`，**不要删除/改动该 conda 环境**）；依赖锁定见 `requirements-windows-lock.txt`。
- **当前状态（2026-12-28 22:30 实测）**：代码可正常启动、识别、出着。2026-12-21 完成窗口自适应、CPU 限流、30 分钟定时重启三项修复并验证；2026-12-25 23:57 启动实例成功（窗口可见、识别线程与引擎线程在跑）；2026-12-26 00:23 该实例在用户取消手动定位后正常关窗退出。**2026-12-28 完成一轮全面优化**（见 §6.1）：启动耗时打点、单实例锁、配置默认/运行时分离、有界帧队列+复用 mss、识别热点提速、引擎默认参数、单元测试 38 项、GitHub Actions CI；冒烟启动 `[startup]` 日志显示进程→窗口约 **2.0 s**（本机当前负载下）。高负载时仍可能明显变慢，以 `[startup]` 日志定位。
- **本次提交（2026-12-28，本地 commit，未推送 GitHub）**：性能/稳定性优化 + 单元测试 + CI + 文档同步；详见 §11。
- **最容易踩的坑**：
  1. 坐标有两套：`board_coords` 是 **800×900 归一化画布坐标**；`regions.board` 是**物理屏幕像素**。
  2. 日志在 `C:\Users\<你>\Library\Logs\chess-helper-app\`（不是 AppData）；DEBUG/print 只在 stdout。启动阶段另有 `[startup] ... ms` INFO 日志。
  3. 配置分两份：仓库 `app/json/game_config.json` 是只读默认；运行时改动写入 `%APPDATA%\ChessHelper\game_config.json` 并叠加生效。手改/删除运行时文件前先退程序。
  4. 窗口/进程 PID、hwnd 都是易变的，文档里的旧 ID 不能当常量用。
  5. 不要动用户的 v2rayN；GitHub 直连较慢但可通，push 卡住先查网络而不是改代理软件。
  6. 已有实例在跑时再次启动会被单实例锁拦下（弹窗提示后退出）；「定时清理重启」会先释放锁再拉起新进程，不会自杀。

---

## 1. 给接手 AI 的协作约定（来自用户长期偏好）

- 用户称呼 **Tsukci**，使用中文回复。
- 本机 Windows 在线且任务依赖本机时，**必须在本机执行**（PowerShell 工具），不要切云主机。
- Python 任务直接用 `D:\Doubao\chess-helper-app\.venv\Scripts\python.exe`（或 `D:\miniconda\python.exe` 对应的 conda 环境），不要重复下载 Python；缺包用该解释器的 `-m pip install`。
- **不要删除或修改 `D:\miniconda\envs\myenv`**（`.venv` 的 base 环境，共享）。
- **不要动 v2rayN**（节点切换、进程、配置、订阅、内核都不要碰）；代理不通时只说明情况，由用户操作。
- 不要请求桌面接管、不要控制鼠标移动/点击/接管光标；窗口前置/移动只用轻量 Win32 API（`SetWindowPos`/`ShowWindow` 等）或让用户自己点。
- 环境/工具/脚本不要放到 `D:\豆包下载`（该目录只放交付成品）；本项目的文档属于仓库文件，放在仓库 `docs/` 下。
- 用户开启「睡眠工作模式」时：连续推进、不再逐步确认；每约 10 分钟对照目标查漏；外部硬阻塞（登录/验证码/网络/付费）最多试 1–2 次，搞不定就挂起并记录待办，不要空转重试。
- 修改代码前先 Read 当前文件（用户可能手动改过）；不要删除用户的临时文件（根目录 `cell_*.png`、`live_*.png` 等只是被 gitignore，仍在磁盘上）。
- 仓库历史提交信息以英文 conventional commits 为主，可沿用。

---

## 2. 项目定位与整体架构

### 2.1 输入 → 输出管线

```
微信小程序 JJ象棋 窗口（屏幕画面）
        │  mss 按 regions.board / 实时窗口比例截图（约 5.5 帧/秒，0.18s 间隔）
        ▼
process_queue（多线程 worker：proc-0 / proc-1）
        │  recognizer._recognize_pieces：9×10 格裁剪 → ONNX 批量分类（16 类）
        │  → 后处理（圆盘/空点/置信度投票/合法棋子修正）
        ▼
checker（局面合法性、轮次、结算/死局 latch、FEN）
        │  result_queue → result_handler_worker / sort 线程
        ├──► UI：board_display 镜像棋盘 + 推荐走法文字 + 箭头（Qt 主线程刷新）
        └──► engine.py：Pikafish UCI（pikafish.exe 子进程）分析 FEN
                 └── bestmove → 推荐文字（如「俥八进五」）
```

- 截图、识别、校验、引擎、UI 全部在独立线程/进程，UI 主线程只负责渲染与事件。
- 消息总线 `app/chess/message_bus.py` + `message.py` 用于跨线程事件（如 `RETRY_CAPTURE`、错误提示、状态）。
- 设计上**不操作游戏**：没有任何向 JJ 窗口发送鼠标/键盘事件的代码路径（`pyautogui`/`pynput` 主要用于手动定位器的全局鼠标监听与历史遗留功能，`ManualPositioner` 只监听点击位置，不点击游戏）。

### 2.2 进程与线程（2026-12-25 23:58 py-spy dump 实测）

| 线程名 | 位置 | 职责 |
|---|---|---|
| `MainThread` | `app/main.py::main` → `MainWindow` | Qt 事件循环；`paintEvent`（`board_display.py:132`）等 |
| `Thread-1 (start_worker)` | `main_window.py:510` → `screenshot.py::main_process_flow` | 初始定位循环、窗口移动监控 `monitor_window_movement`（阻塞式循环） |
| `Thread-2 (_continuous_capture_worker)` | `screenshot.py:183` | 每 0.18 s 解析实时棋盘区域并截图入队 |
| `proc-0` / `proc-1` | `processor.py::process_worker`（约 694 行） | 识别 worker；`recognize_batch` / `_mask_hint_overlay` 等热点 |
| `sort`（实测 2 个） | `processor.py::result_sort_worker`（约 712 行） | 结果排序/去重 |
| `handler` | `processor.py::result_handler_worker`（约 734 行） | 结果分发到 UI/引擎 |
| 重试线程 | `screenshot.py::_retry_capture_worker` | 收到 `RETRY_CAPTURE` 后延时 0.6 s 强制重截 |
| 引擎子进程 | `app/Pikafish/src/pikafish.exe`（UCI） | 独立进程，PID 随分析/崩溃重启变化 |

> `.venv\Scripts\python.exe` 是启动器（实测父 PID 16272，约 7 MB），真正跑代码的是它拉起的 `D:\miniconda\envs\myenv\python.exe -u app\main.py`（子 PID 32700，约 150–440 MB）。停止时按命令行匹配 `main\.py` 会把两个都杀掉。
>
> 2026-12-28 起：`process_queue` 有界（`MAX_PENDING_FRAMES=4`，满时丢最旧帧）；连续截图线程复用单个 `mss` 实例并用 `stop_event.wait`；`sort` 线程的 Condition 等待带 0.5 s 超时，停止时能及时退出不再泄漏；主进程启动时持有单实例 mutex（`app/tools/single_instance.py`），自动重提前先释放。

---

## 3. 模块地图（`app/`）

| 文件 | 职责 | 关键入口 / 锚点 |
|---|---|---|
| `main.py` | 程序入口；单实例锁（`acquire_instance_lock`，重复启动弹窗退出）、`cv2.setNumThreads(2)`、引擎文件复制、`[startup]` 计时日志、全局线程异常钩子、Qt 启动 | `main()`（约 130 行） |
| `ui/main_window.py` | 主窗口（约 1560 行）：全部控件、菜单、线程启停、窗口几何记忆、**30 分钟自动重启 + 引擎不可恢复自愈重启**（`check_queue` 每 100 ms 查询 `context.consume_app_restart_request()`）、**看门狗拉起**（`_start_watchdog`，启动即拉起 `restart_watchdog.py --pid <pid>`）、手动定位器 `ManualPositioner` | `MainWindow.__init__`（29）、`on_start/on_stop`（459/471）、`check_queue`（555）、`_schedule_auto_restart`（944）、`_start_watchdog`（955）、`_auto_restart(reason)`（985）、`_restore/_save_window_state`、`moveEvent`、`on_exit/closeEvent` |
| `ui/board_display.py` | 助手自己的棋盘绘制（棋子、箭头、动画、皮肤底图切换）；`paintEvent` 在 132 行附近 | `BoardDisplay` |
| `chess/context.py` | 全局单例 `context`（`ChessContext`）：**默认配置+运行时配置叠加**（`merge_config`、`_read_config_file`；`save_config` 只写 `%APPDATA%\ChessHelper\game_config.json`）、重载时复用 `Platform`/ONNX 会话、平台 `Platform`、引擎/识别器/checker/history 锁、`auto_restart_minutes`、`DEFAULT_ENGINE_PARAMS`、**自愈重启请求**（`request_app_restart` / `consume_app_restart_request`，60 s 冷却 + `last_app_restart.txt` 跨进程冷却）与**看门狗信号文件**（`restart_request_path` / `write_restart_request` / `clear_restart_request`，`RESTART_REQUEST_FILENAME = restart_request.txt`） | `load_config`、`save_config`、模块末尾 `context = get_context()` 及紧随其后的重启请求/信号文件函数 |
| `chess/board_locator.py` | **最复杂模块（约 1700 行，81 KB）**：窗口查找（Win32/macOS）、DPI 换算、棋盘区域定位、格线/圆盘/Hough 检测、实时区域解析、窗口移动监控 | `find_game_window`（约 250）、`find_window_by_title_windows`（197）、`resolve_current_board_region`（1025）、`_detect_jj_grid`（1071）、`_detect_grid_hough`（1355）、`monitor_window_movement`（1560 附近）、初始定位写 `regions`（993） |
| `chess/recognizer.py` | 高层识别：9×10 格裁剪、坐标线性映射（800×900 画布，`map_grid_centers`）、ONNX 批量推理、空点/标记点/置信度投票、合法棋子与特殊规则后处理、提示遮罩处理（cv2 掩码 + 1/4 缩略中值背景）、整图奶油色掩码 `_cream_mask` 复用 | `recognize_piece_from_grid`（约 120–430）、`map_grid_centers`、`_cream_mask` / `_disc_center` / `_snap_edge_center`、`_mask_hint_overlay` |
| `chess/piece_recognizer.py` | ONNX Runtime 封装（16 类，80×80 输入）；**线程限流与关闭自旋的修复点** | `ChessPieceRecognizer.__init__`（8，SessionOptions 在 28–37）、`recognize_batch`（108） |
| `chess/processor.py` | 线程池/队列、识别结果处理、排序与 handler worker、向 checker/引擎分发 | `start_process_worker`、`process_worker`（694）、`_process_image`（98）、`_recognize_pieces`（142）、`result_sort_worker`（712）、`result_handler_worker`（734） |
| `chess/screenshot.py` | 截图采集管理：连续采集线程、重试线程、初始定位主流程、手动刷新（硬重置） | `ChessCaptureManager.main_process_flow`（55）、`_continuous_capture_worker`（183）、`manually_capture_once`（258） |
| `chess/checker.py` | 局面合法性、轮次（红黑）、走子校验、结算/将死/困毙判定、结算 latch（防止误读永久卡死） | 结算 latch 逻辑见提交 `06b70c0` |
| `chess/engine.py` | Pikafish UCI 封装：启动/保活/崩溃重启、思考预算换算 `resolve_go_command`（depth→2–8 s 限时；movetime 1–60 s）、`describe_engine_budget`（UI tooltip）、FEN/着法解析、bestmove 回调、**`_position` 永远忽略 moves 只发裸 FEN**（根除非法着法致引擎 `CRITICAL ERROR: Illegal move` 退出）、**启动失败自愈判断** `_maybe_request_app_restart`（连续 `RESTART_AFTER_START_FAILURES=2` 次完整失败 + 曾成功过 + exe 存在 → 请求重启助手） | `_get_default_engine_path`、`start`、`_position`、`_maybe_request_app_restart`、`resolve_go_command`、`get_bestmove` |
| `chess/history.py` | 走子历史与 FEN 锚点（中断恢复） | `MoveHistory` |
| `chess/hash_checker.py` | 稳定帧/dHash 过滤（连续模式每帧入队，主要用于重试/手动路径） | `filter_stable_frame` |
| `chess/marker_detector.py` | 棋盘标记点（`.` 提示点等）检测 | — |
| `chess/border_detector.py` | 棋盘边框/直线检测（定位辅助，33 KB） | — |
| `chess/simulation.py` | 局面模拟/走子推演辅助 | — |
| `chess/message.py` / `message_bus.py` | 跨线程消息类型与发布订阅 | `MessageType` |
| `tools/utils.py` | 路径解析（`resource_path` / `app_data_path` / `app_cache_path`）、图像哈希（`compute_image_hash`：numpy 输入走 cv2 快速 dHash，PIL 输入走 imagehash）、numpy 类型转换、绘图工具 | 路径函数 9–155 行 |
| `tools/single_instance.py` | 单实例锁：Windows 命名 mutex（进程退出/崩溃自动释放），其它平台临时锁文件；`SingleInstanceLock`、`acquire_instance_lock` / `release_instance_lock`、`show_already_running_message` | `SingleInstanceLock.acquire/release` |
| `tools/restart_watchdog.py` | 独立看门狗进程（新增）：0.4 s 轮询 `restart_request.txt`；收到请求 → 等旧助手退出（最多 8 s，超时强杀）→ 删请求 → `spawn_new_app`（venv `pythonw`/`python` 交替、最多 4 次、每次观察 1.5 s，输出写 `logs/app_spawn.log`）→ 退出；无请求且助手消失即退出。日志 `%APPDATA%\ChessHelper\logs\watchdog.log` | `run_watchdog`、`spawn_new_app`、`_spawn_once`、`_python_candidates`、`is_process_alive/terminate_process` |
| `tests/` | 纯逻辑单元测试（unittest，**59 项**，离线 <1 s）：坐标映射、奶油色掩码/圆盘中心、哈希、引擎预算、配置合并、checker 合法走子、FEN 校验、单实例锁、**自愈重启请求与冷却、看门狗循环/拉起重试、`_position` 忽略 moves** | `python -m unittest discover -s tests -t . -v` |
| `.github/workflows/ci.yml` | GitHub Actions：Windows runner 上 py_compile + 单元测试（仅装测试所需轻量依赖） | — |
| `tools/log_config.py` / `log_viewer.py` | 日志器封装 / 日志查看 UI | — |
| `themes/` | `dark.qss` / `light.qss` / `theme_manager.py` | — |
| `json/game_config.json` | 主配置（见 [`CONFIG.md`](./CONFIG.md)） | — |
| `models/` | JJ/TT ONNX 模型与类别映射 | — |
| `Pikafish/src/` | 引擎 exe + nnue（**不入库**，需自备，见 CONFIG §6） | — |
| `retrain/work/` | 棋子模型微调的全部脚本、诊断脚本、训练笔记 `NOTES.md`（代码/标注/笔记入库，二进制与截图忽略） | 见 §8 |
| `demo.gif` / `demo_2.gif` | README 演示动图 | — |
| `启动助手.bat` | 用户日常启动入口：设 `PYTHONPATH` 后用 `.venv` python 跑 `app\main.py`（带控制台窗口） | — |

---

## 4. 运行、停止与诊断手册（Windows / PowerShell）

> 以下命令均在仓库根 `D:\Doubao\chess-helper-app` 执行。

### 4.1 启动

```powershell
cd D:\Doubao\chess-helper-app

# 方式 A：用户日常方式（双击 启动助手.bat，或命令行）
.\启动助手.bat

# 方式 B：隐藏控制台 + 重定向 stdout/stderr（排查时推荐，print/DEBUG 才留得下来）
Remove-Item gui_out.log,gui_err.log -ErrorAction SilentlyContinue
Start-Process -FilePath ".venv\Scripts\python.exe" `
  -ArgumentList "-u app\main.py" -WorkingDirectory "D:\Doubao\chess-helper-app" `
  -RedirectStandardError "gui_err.log" -RedirectStandardOutput "gui_out.log" `
  -WindowStyle Hidden
```

启动顺序与耗时（2026-12-25 实测）：导入 PySide6/cv2/onnxruntime → 读配置 + 加载 ONNX（第一条日志到「模型初始化完成」）→ 构造主窗口（第二次 `load_config`、主题、定时器）→ `window.show()`。机器繁忙时**全程可能超过 1 分钟**，期间没有窗口属正常，先看进程和日志，不要反复双击启动多个实例。

### 4.2 停止（会匹配启动器与实际 Python 两个进程）

```powershell
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'main\.py' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

关闭助手窗口会走 `closeEvent`：停线程、退出引擎、保存窗口状态与配置；但**定时自动重启拉起的 detached 新进程**不受旧进程退出影响（这是设计行为）。

### 4.3 日志

```powershell
# 文件日志（INFO；按天 + 10MB 轮转）
Get-Content "$env:USERPROFILE\Library\Logs\chess-helper-app\chess_helper_$(Get-Date -Format yyyyMMdd).log" -Wait -Tail 40

# 控制台/print 日志（仅重定向启动时有）
Get-Content D:\Doubao\chess-helper-app\gui_out.log -Tail 40
Get-Content D:\Doubao\chess-helper-app\gui_err.log -Tail 40
```

需要 DEBUG 文件日志：把 `app/json/log_config.json` 的 `log_level` 改成 `DEBUG` 后重启。

### 4.4 窗口与屏幕诊断（DPI-aware 脚本已随仓库提供）

```powershell
# 枚举所有可见窗口：标题 / hwnd / 物理矩形（脚本内部设 PerMonitorV2 DPI 感知）
.\.venv\Scripts\python.exe retrain\work\enum_win2.py

# 截取当前物理全屏到 retrain\work\screen_phys.png，并打印物理分辨率与 workarea
.\.venv\Scripts\python.exe retrain\work\screen_dpi.py
```

其它可复用脚本（均在 `retrain/work/`，已入库）：`inspect_styles.py`（窗口扩展样式/Z 序，排查 topmost/透明点击穿透）、`diag_cp_confusion.py`（炮/卒混淆诊断）、`bring_front.py`（把助手窗口前置，轻量 Win32）、`probe.py`（格线 xs/ys 与网格叠加图）。

### 4.5 CPU / 卡顿采样（py-spy 已装在 `.venv`）

```powershell
# 先拿到实际 Python 子进程 PID（命令行含 app\main.py，且工作集较大的那个）
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'main\.py' } |
  Select-Object ProcessId, ParentProcessId

# 一次性栈转储（看当前卡在哪一行）
.\.venv\Scripts\py-spy.exe dump --pid <实际Python PID>

# 6 秒采样火焰图/原始 profile（2026-12-21 用过，输出 profile.txt，已忽略不入库）
.\.venv\Scripts\py-spy.exe record --pid <PID> --duration 6 -o retrain\work\profile.txt
```

注意：py-spy 对权限不足的进程会报 os error 31；PID 已退出会报 os error 3。不要使用 `--force`（该版本不支持）。

### 4.6 语法自检

```powershell
.\.venv\Scripts\python.exe -m py_compile app\main.py app\ui\main_window.py app\chess\context.py `
  app\chess\piece_recognizer.py app\chess\board_locator.py app\chess\recognizer.py
```

### 4.7 验证自动重启（慎用，会真的换进程）

把 `app/json/game_config.json` 的 `auto_restart_minutes` 临时改成 `0.4`（24 秒），重启助手；标准输出应出现「自动重启(定时清理)：已通知看门狗拉起新进程，旧进程退出」，`%APPDATA%\ChessHelper\logs\watchdog.log` 出现 `spawned app alive: pid=…` 与 `watchdog exit: restarted (pid=…)`，新进程 PID 变化且 `chess_helper_*.log` 有新的 `[startup] 单实例锁已获取`、引擎 `start attempt 1`。验证后改回 `30`。`<=0` 为关闭。

也可手动触发：`Set-Content "$env:APPDATA\ChessHelper\restart_request.txt" "手动测试"`（看门狗最多等旧进程 8 s 后强杀再拉起；**注意**：若助手是从 WorkBuddy 工具命令启动的，命令结束后看门狗 spawn 会全部 `exit=5`，见 §6.3.2；手工验证请用用户桌面启动的实例，或在同一条工具命令里完成启动+触发）。

---

## 5. 关键机制详解

### 5.1 Windows DPI 与两套坐标（最容易出错）

- 物理屏 2520×1680，系统缩放 175%；Qt（Per-Monitor DPI Aware）逻辑屏 1440×960。
- Win32 `GetWindowRect`、mss 截图、`enum_win2.py` 等 DPI-aware 进程拿到的是**物理像素**；Qt 的 `geometry()`、`availableGeometry()` 是**逻辑像素**（×1.75 换算）。
- `board_locator.py` 内对窗口矩形做了 DPI 换算（约 182–229 行注释与 `_get_window_rect` 类逻辑），保证与 mss 坐标一致。
- `regions.board` / `avatar_*` 是**物理像素**；`board_coords` 是 **800×900 归一化画布坐标**（见 CONFIG §2.2）。改坐标时先确认属于哪一套。
- 2026-12-21 时屏幕顶部有 OEM「精美工具栏」（物理高 56，topmost）、底部有透明点击穿透的停靠栏（物理 y≈1274–1680，topmost + layered + `WS_EX_TRANSPARENT`），助手旧版用整块屏幕高度算尺寸且 `setFixedSize` 锁死，导致标题栏被顶栏盖住、底部缩不回去。修复见 §6。2026-12-26 00:14 实测 workarea 变为物理 `0,0 - 2520,1596`（顶部工具栏当时不在），说明这类置顶悬浮栏会变化，窗口钳制逻辑按运行时 `availableGeometry()` 处理。

### 5.2 窗口查找与跟随

- 标题表：`{"JJ": ["JJ象棋"], "TT": ["天天象棋"]}`（`board_locator.py:93`）。微信小程序宿主窗口标题可能是「微信」，因此打分机制（约 261–290 行）：精确标题 110 分、子串 60 分，当前平台 +10，「微信」泛标题 50/40 分；取最高分候选。
- 找到窗口后记录物理矩形；`resolve_current_board_region()`（1025）每次截图前重新取窗口边界，因此**拖动/缩放 JJ 窗口后棋盘区域自动跟随**。
- 定位三级策略：① `_detect_jj_grid()` 实时格线/圆盘自标定（投影峰训练 + Hough 直线兜底 + 经验带校验，带 3s/30s 缓存）；② 窗口相对比例 `board_fractions`；③ JJ 经验比例（左 3.0%、上 24.4%、宽 92.7%、高 55.3%）。
- 首次定位成功会把 `regions.board`、头像区写入配置（约 993–999 行）；手动两点定位也会写（`main_window.py:1460`）。

### 5.3 棋子识别与模型

- 裁剪区按 9 列 × 10 行切格，格心由 `board_coords`（800×900 归一化）线性映射；每格 resize 到 80×80、BGR→RGB、除以 255、NCHW，批量送 ONNX。
- 模型 16 类：小写黑方 `a b c k n p r`、大写红方 `A B C K N P R`，`-` 空点、`.` 提示标记点（映射表见 CONFIG §7）。
- 后处理包含：空点/标记点特殊处理、多帧/多候选置信度投票（0.65 阈值）、圆盘存在性与空点升降级、合法棋子约束、`_mask_hint_overlay`（屏蔽游戏自身高亮/提示遮罩造成的误判）等。
- JJ 当前模型是 2026-12 微调版 `app/models/jj_piece_model.onnx`（9,089,105 字节；237 标注样本 + 783 负样本，留出 236/237）；原始模型备份在本地 `retrain/backup/`（未入库）。TT 仍是原始模型。
- 性能相关：ONNX Runtime SessionOptions 固定 `intra_op_num_threads=2`、`inter_op_num_threads=1`、关闭 intra/inter 自旋（`piece_recognizer.py:28-37`）；`app/main.py` 开头 `cv2.setNumThreads(2)`。原因见 §6。

### 5.4 轮次、结算与引擎

- `checker.py` 基于棋盘数组 + 走子历史做合法性与轮次判断；结算画面/异常遮挡有 latch，且「结算 latch 只在空棋盘触发、棋子数 ≥6 才释放」（提交 `06b70c0`），防止误读导致永久卡在「等待对弈」。
- 引擎路径与参数见 CONFIG §6 / §2.3。`goParam=depth` 会被换算成 2–8 秒 `movetime`（`engine.py::resolve_go_command`，depth 20 → 3 秒）；引擎进程崩溃自动重启一次；历史 FEN 不一致导致 Pikafish 静默挂死时退化为裸局面重试。
- 推荐结果通过 UI 文字（如「推荐走法：俥八进五」）与棋盘箭头展示；`board_display.py` 负责箭头动画。

### 5.5 助手窗口几何与持久化（2026-12-21 修复）

- `MainWindow.__init__` 用 `screen.availableGeometry().intersected(screen.geometry())` 计算可用区；默认客户区约 404×641 逻辑像素（外框约 418×677），`setMinimumSize(380,460)`，**不再 `setFixedSize`**，可自由拖边缩放；棋盘区 Expanding、stretch=1。
- 位置/大小存 `%APPDATA%\ChessHelper\window_state.json`（Qt `saveGeometry()` base64），启动恢复、关闭/退出保存；`_clamp_to_screen()` 保证至少 100 px 留在屏内；`moveEvent` 中把窗口顶部钳到可用区顶部，防止标题栏钻到 topmost 顶栏下面再也点不到。

### 5.6 定时清理重启（2026-12-21 新增）

- `context.auto_restart_minutes`（float，默认 30，`<=0` 关闭）持久化在 `game_config.json`。
- `MainWindow` 建一个单次 `QTimer`，到点 `_auto_restart()`：
  1. 用 `.venv\Scripts\python.exe -u <abspath(sys.argv[0])>` 以 `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` 拉起新实例，cwd=仓库根；
  2. 拉起失败只打印异常、不退出旧进程；
  3. 成功则 `on_exit()`（停线程、退引擎、存窗口状态与配置、`QApplication.quit()`）。
- 设计目的：长时间连续运行后内存/线程/句柄上涨，用周期换进程做「软清理」。30 分钟间隔曾用 0.4 分钟实测成功（2026-12-21 00:16）。

---

## 6. 2026-12 修复时间线与性能基线

- **12-10～12-11**：项目从上游 macOS 版适配 Windows；建立 JJ 窗口/DPI 感知、截图、引擎链路；训练并部署首个微调棋子模型；记录了左列幻影、整行下移等几何问题（见 `retrain/work/NOTES.md`，注意该笔记停在 12-11，后续问题已在 12-18～21 解决）。
- **12-18～12-20（几何/识别）**：圆盘连通域锚定 + Hough 兜底 + 几何定位；行/列投影与圆盘行仲裁、30 秒滞后防抖；外框跨度锚定、等间距约束、经验带校验，解决绿皮/木纹皮的整行偏移与最左列裁切；提示遮罩屏蔽；多帧投票与空点降级。
- **12-19～12-20（模型）**：微调模型部署到 `app/models/jj_piece_model.onnx`，炮/卒/兵/砲混淆解决；旧模型备份在 `retrain/backup/`。
- **12-21 00:14（窗口可用性）**：可用区计算、自由缩放、几何持久化、顶部防遮挡（§5.5）。
- **12-21 00:19（CPU 与重启）**：
  - 诊断：旧实例 Python 进程 CPU 约 60 s/8 s（≈7.6 核）、67 线程、工作集 531 MB、私有内存约 1.24 GB；py-spy 热点为 ONNX `session.run`、`_detect_grid_hough`、`_mask_hint_overlay`、PIL 转换等；根因是 ONNX Runtime 默认按 16 逻辑核开 intra-op 线程且允许自旋，OpenCV 默认 16 线程。
  - 修复：ONNX 限 2 线程 + 关自旋；`cv2.setNumThreads(2)`。修复后基准 CPU/wall 从约 7.6× 降到约 2.1×，稳态约 1.5–2 核、约 47 线程、工作集约 328 MB。
  - 新增 30 分钟定时重启（§5.6），实测通过。
- **12-25 23:50～23:58（「用不了」排查）**：
  - 23:50 有一次启动，日志停在「模型初始化完成」，23:57 检查时进程已不存在，**无 Traceback/ERROR**；未复现崩溃。
  - 23:57 手动重启：进程 23:57:26 创建，23:57:54 才打印首次配置加载、23:58:19 第二次加载与模型初始化完成，随后窗口出现（hwnd `0x1400922`，物理矩形 499,181–1230,1367），py-spy 显示采集/识别/定位线程均在运行。结论：**启动阶段在高负载下极慢（约 1 分钟），用户可能在窗口出现前关闭了它**。
  - 当时屏幕右下角有 OEM 电脑管家类「性能模式切换」弹窗（电源已连接，建议切换高能模式）。助手不代点鼠标；如用户愿意，可让其手动点「立即切换」以改善启动/卡顿。

### 6.1 2026-12-28 全面优化（本地已提交，未推送）

**启动与稳定性**
- `app/main.py`：导入/建 Qt/显示窗口各阶段写 `[startup] ... ms` INFO 日志（冒烟实测：模块导入 ~1.0 s、QApplication ~1.1 s、主窗口显示 ~2.0 s）；`app.processEvents()` 立刻刷出首帧。
- 单实例锁 `app/tools/single_instance.py`（Windows 命名 mutex）：重复启动提示"已经在运行"后退出；`_auto_restart` 前先 `release_instance_lock()`，拉起失败再抢回。
- `context.load_config()` 复用已有 `Platform`（含 ONNX `piece_recognizer`），不再每次重读配置都重建推理会话；去重了重复的 `_board_index` 赋值。
- 配置拆分：仓库 `app/json/game_config.json` 为只读默认值，`save_config()` 写 `%APPDATA%\ChessHelper\game_config.json`；`_read_config_file()` = 默认 + 运行时 `merge_config()` 叠加。本机首次优化后启动已生成运行时文件。
- `ManualPositioner` 手动两点定位改为写 `left/top/width/height`（旧版写成 `x/y`，重启后无法复用/与 mss 不兼容）；`closeEvent`（右上角 X）也保存配置。

**性能（每帧约 180 ms 的截图周期里识别是主要 CPU 来源）**
- `screenshot.py`：`process_queue` 从无界改为有界（`MAX_PENDING_FRAMES = 4`），满时丢弃最旧未处理帧（打印丢弃计数），防止处理跟不上时内存上涨/推荐延迟累积；连续截图线程复用同一个 `mss` 实例（每帧省约 4 ms）；用 `stop_event.wait()` 替代 `sleep` 便于快速停止；`stop_capture` 先清队列再发 STOP 哨兵。
- `processor.py`：`result_sort_worker` 的 `Condition.wait()` 加 0.5 s 超时，修复每次"停止→开始"残留一条永久阻塞线程的泄漏。
- `utils.compute_image_hash`：numpy 输入改走 cv2 快速 dHash（9×8 resize + 相邻列比较），90 格/帧哈希约 10 ms → 1.4 ms；PIL 输入仍走 imagehash。
- `recognizer.py`：`preprocess_image(need_gray=False)` 网格路径不再算灰度图；奶油色圆盘掩码 `_cream_mask()` 每帧只算一次（cv2 位运算），`_disc_center` / `_snap_edge_center` / 弱格复投 / 低置信度回退都复用该掩码；`_mask_hint_overlay` 改用 cv2 inRange 掩码，背景估计改为 1/4 缩略 `medianBlur(9)` 再放大 + `cv2.copyTo`（提示圈出现时从 ~62 ms 降到 ~15 ms 量级）；新增纯函数 `map_grid_centers()` 便于测试。
- 实测（合成帧全量 90 格）：全量识别帧 ~136 ms → ~113 ms（其中 ONNX 批量推理约 93 ms 占大头）。

**引擎默认参数与 UI**
- 默认 `engine_params` 为 `{"movetime": "8000", "depth": "20", "goParam": "depth"}`（界面显示 `20`，实际按 3 秒预算；12-28 晚曾默认切到 `movetime`，因界面显示毫秒 8000/2000 不符合使用习惯而回退为 `depth`）；`engine.resolve_go_command()` 统一换算并做数值钳制；参数数字悬停 tooltip 显示实际计时（`describe_engine_budget`）。

**工程化**
- 新增 `tests/`（unittest，38 项全过，离线 <1 s）：坐标映射、奶油色掩码等价性、圆盘中心/边缘吸附、提示遮罩、dHash、FEN 生成/中文着法转换、`_fen_plausible`、引擎预算换算、配置合并、checker 合法走子、单实例锁。
- 新增 `.github/workflows/ci.yml`：Windows runner 上 py_compile + unittest（只装 numpy/opencv/onnxruntime/pillow/ImageHash/loguru）。
- `requirements-windows.txt` 的 numpy 对齐为 2.2.6（与锁文件/实测一致）。

### 6.2 2026-12-28 22:50 实局现场排查与修复

**现象 1：参数框显示几千（8000 → 用户按 − 到 2000）** — 因为默认 `goParam` 被改成 `movetime`，界面直接显示毫秒。已回退默认 `goParam="depth"`（显示 `20`），并同步清理了运行时 `%APPDATA%\ChessHelper\game_config.json` 里的 `goParam/movetime`。

**现象 2：界面持续「引擎分析失败: 'NoneType' object has no attribute 'stdout'」、随后 `引擎未初始化`**
- 实际日志：`22:35:16` 起 repeatedly 报错；py-spy 显示 `Thread-108 (run_analysis)` 在 `engine.py:374 _read_output_with_timeout` 活跃空转；系统中已无 `pikafish.exe` 进程。
- **根因**：Pikafish 收到 `position ... moves ...` 中与局面不匹配的非法着法（识别抖动污染历史着法）时会打印 `CRITICAL ERROR: ... Illegal move: a3e3` 并直接退出（实测 `position fen ... w moves a3e3` 后进程退出）。旧代码在进程退出后 `stdout.readline()` 持续返回 `''` → 读循环忙等 35 s 占总 CPU 并长期持有 `analysis_lock`；并发线程看到半死状态把 `self.process` 置 None/重启失败，于是全部报 `NoneType` / `引擎未初始化`。
- **修复（`app/chess/engine.py`）**：
  - 新增后台读线程 `_start_reader` + 行队列；`_read_output_with_timeout` / `_wait_for_response` 用 `queue.get(timeout)` 读，遇 EOF（`None` 哨兵 + `_eof_event`）立刻返回，不再忙等、不再碰全局 `self.process.stdout`。
  - `get_bestmove` 把 `_ensure_alive()` 移入 `analysis_lock` 内部；引擎队列读空时先 drain 残留输出。
  - 引擎在分析中退出（`_eof_event` 或 `poll()!=None`）→ 重启后**改用裸 FEN（moves=None）重试一次**；仅当引擎仍活着且静默时才走原「无 moves 退化」分支。
  - `start()`：清理残留进程/句柄、`CREATE_NO_WINDOW`（避免 pythonw 启动时给引擎弹独立控制台，关闭会连带杀掉引擎）、stderr 追加写入 `%APPDATA%\ChessHelper\logs\pikafish_stderr.log`、校验 `uciok`/`readyok` 并在启动即退出时抛出带退出码的错误。
  - `quit()` 统一走 `_cleanup_process_locked`；`__del__` 包 try/except。
- **诊断补强**：`app/tools/log_config.py` 的 `ENABLED_MODULES` 加入 `"app.chess.engine"`，引擎的启动/重启/EOF 日志才会进 `gui_*.err.log`（此前被 loguru filter 静默过滤，完全看不到）。
- **验证**：独立脚本 `get_bestmove` 8.00 s 出着（当时预算）；带非法 `moves="a3e3"` 调用自动重启 + 裸 FEN 重试 8.65 s 返回 `b6b1`；之后普通调用正常且进程存活；实局重启后助手界面显示「推荐走法：车9平8」、参数框 `20`，日志无 ERROR；38 项 unittest 通过。
- **遗留（已于 §6.3/§6.3.2 处理）**：`start()` 偶发首次抛 `exit code=5`（引擎进程刚起即退，stderr 为空，重试即好）；该现象 23:40 查明为工具沙盒假象（见 §6.3.2）。

### 6.3 2026-12-28 23:00 响应速度与引擎启动自愈

**反应慢（实局日志每步 8.0 s）**
- 日志显示每次「开始引擎分析 → Engine Analysis Done」固定 8 秒：默认 `depth 20` 按 `400 ms/单位` 换算成 8 s；且画面抖动时 2–3 个请求排队，旧请求逐个也要再跑 8 s。
- 调整：`DEPTH_MS_PER_UNIT = 150`、钳制 2–8 s（`depth 20 → 3.0 s`，界面仍显示 `20`，tooltip 显示「实际计时 3.0 秒（2–8 秒）」）；实测 1.5 s 达 depth 24、3 s 达 depth 27，3 秒足够强。
- 过期分析去重：`ChessProcess._analysis_seq` 递增代次；`get_bestmove(..., abort_check=is_stale)` 在拿到锁后过期即返回（不跑搜索），`run_analysis` 在搜索后再次判断，过期结果直接丢弃、不推送。实测排队旧请求 0.00 s 放弃，正常请求 3.00 s 返回。

**exit code=5 启动失败**
- 本地连续 95 次启动复测 0 次复现（含完整 uci/setoption/isready 握手 30 次、`ChessEngine.start()` 40 次、25 次直接 Popen），确认为偶发一次性失败（stderr 为空）。
- 修复：`start()` 内部重试 `ENGINE_START_ATTEMPTS = 3` 次（间隔 0.3 s），失败日志带退出码与 stderr 尾部；stderr 文件改为追加写并带时间戳/尝试序号头（之前每次 `"w"` 覆盖导致现场丢失）；`_initialize_engine` 校验 `readyok`；`_start_reader` 每次启动独立 `_eof_event`，避免旧读线程误置新进程 EOF。模拟首次 exit 5 → 第 2 次重试成功（0.86 s）。
- 实测：默认调用 3.00 s；`abort_check=True` 0.000 s 返回；模拟重试成功；38 项 unittest 通过。
- 排障补强（23:03 现场又遇到一次 app 进程内 Pikafish 全部秒退、stderr 空，重启助手后立即恢复；连续手动启动 95 次与同方式 pythonw 启动均未复现）：`_start_once` 记录拉起 pid 与路径；`_send_command` 返回是否写入成功，`uci` 写入失败单独报错；`uci`/`readyok` 握手失败时先等 0.15 s 再取退出码；stderr 改追加写保留历史。以后再出现可从 `gui_*.err.log` 与 `%APPDATA%\ChessHelper\logs\pikafish_stderr.log` 直接看到退出码和原因。

### 6.3.1 2026-12-28 23:10 实局「又分析失败」：本进程内引擎全面秒退 → 加自愈重启

**现象**：23:09:40 分析中读到 EOF（引擎进程消失），此后同一助手进程内每次尝试拉起 Pikafish 都在 **70–120 ms 内退出，exit code=5，无任何 stdout / stderr 输出**（外部监视到 1 线程、2–4 MB WS，连 banner 都没打印，死在本体初始化之前）。`start()` 3 次重试 × 多个帧全部失败，界面持续「引擎分析失败: 引擎未初始化或启动失败」。

**对照实验（同期）**：
- 同一时刻独立 `pythonw` / PowerShell `Start-Process` 拉起引擎 **5/5 成功**（0.32–0.42 s 出 `uciok`），与日志路径（`app\Pikafish\src\pikafish.exe`）一致；
- 新建助手进程（同样的 venv / cwd / 参数）启动引擎立刻成功（23:16:57 启动成功，23:17:03 `c2d4`、23:17:07 `h2e2`）；
- `Popen.kill()` 的退出码实测是 1（不是 5）；非法 move 退出码是 1（不是 5）；Defender 无检测/拦截记录（`Get-MpThreatDetection` 空）；WER/事件日志无 pikafish 崩溃记录；stderr 文件只有表头。
- 助手进程被放进了一个 job 对象（`IsProcessInJob=1`，我们的工具链启动方式导致），但同 job 的新进程拉引擎完全正常，**排除 job 限制**。

**结论**：是该长期运行进程（约 3.5 分钟 + 非法局面风暴 / 引擎崩溃之后）**进程内部的存量状态**问题；具体根因未定位（exit 5 / 0.1 s / 无输出，疑似运行期/加载器层面被拒）。重启整个助手进程 100% 可恢复。

**自愈实现（本次提交）**：
- `context.py`：`request_app_restart(reason)` / `consume_app_restart_request()` / `reset_app_restart_state_for_tests()`；线程安全，60 s 冷却（进程内 + `%APPDATA%\ChessHelper\last_app_restart.txt` 跨进程，防重启风暴）。
- `engine.py`：`start()` 成功时 `_ever_started=True`、清零失败计数；完整 3 次尝试都失败后 `_consecutive_start_failures += 1`，达到 `RESTART_AFTER_START_FAILURES=2` 且「曾成功过 + exe 存在」时调用 `request_app_restart`；从未成功过 / exe 缺失不会请求（避免无意义循环）。
- `main_window.py`：`check_queue()`（100 ms 定时器）发现请求 → `_auto_restart(reason)`（释放单实例锁 → detached 拉起新进程 → `on_exit()` 关旧进程）；新进程自动检测窗口并重新开始分析。`_auto_restart` 增加 `reason` 参数（默认「定时清理」）。
- 测试：`tests/test_app_restart.py`（9 项：请求/消费一次、幂等、进程内与跨进程冷却、触发阈值/未成功过/exe 缺失不触发）；`unittest` 共 **47 项通过**。
- 现场状态：23:16 重启的实例（`gui_20261228j.log`，PID 1176）已正常出着；下局起新代码生效后遇到同类故障会在数秒内自动重启恢复，日志关键字「请求自动重启助手进程」「引擎无法恢复（…），自动重启助手」「自动重启(…)：已拉起新进程」。
- **23:40 修正**：上面说的「本进程 spawn 任何子进程 exit=5」并非运行期状态问题，而是**从 WorkBuddy 工具命令启动的进程树的沙盒限制**（命令结束后该进程树再 spawn 子进程一律 ACCESS_DENIED=5），详见 §6.3.2。引擎真正的崩溃诱因是 `_position` 把非法历史着法发给 Pikafish，已在 §6.3.2 根除。

### 6.3.2 2026-12-28 23:40 根因确认：裸 FEN 防引擎崩溃 + 看门狗进程 +「exit=5 是工具沙盒假象」

**真正的引擎崩溃诱因（已根除）**
- 旧 `_position` 每步都发 `position fen <FEN> moves <历史着法...>`；识别抖动时历史着法常含非法着法，Pikafish 打印 `CRITICAL ERROR: ... Illegal move: xxx` 后 `exit(1)`（引擎一崩又撞上旧的读循环空转 35 s 锁死，§6.3 已修读线程/队列）。
- 修复：`engine._position()` **永远忽略 `moves` 参数**，只发裸 `position fen <FEN>`（或 `position startpos`）；`get_bestmove` 删掉旧的「silent + move list」分支，引擎中途死亡时重启后以裸 FEN 重试一次。裸局面少了重复局面/步数上下文，对「这一步怎么走」的推荐无实质影响。测试：`tests/test_watchdog.py::PositionCommandTests`（2 项）。

**「子进程秒退 exit=5」的真相：WorkBuddy 工具沙盒的产物，不是用户环境的问题**
- 实测（23:35–23:40）：**同一命令内**启动助手 + 写 `restart_request.txt` → 看门狗拉起新助手 1 次成功（`spawned app alive`）；该命令一结束再写请求 → 看门狗 spawn 任何解释器（venv `pythonw.exe` / `python.exe` 交替 4 次）全部 `exit=5`（= Windows `ERROR_ACCESS_DENIED`）、1.5 s 内、零输出；而在**新命令**（新沙盒会话）里直接 Popen 同类命令 21/21 成功。
- 历史佐证：`~/Library/Logs/chess-helper-app/` 12-10 ~ 12-26 全部日志 + 官方 `chess_helper_20261228.log` 里 `exit code=5` **0 次**；约 150 次全部出在今天从工具会话启动的实例（`gui_20261228c..k.err.log`）。即：WorkBuddy Bash/PowerShell 工具每次命令跑在独立沙盒作业里，**命令结束后同一进程树再 spawn 任何子进程都被拒**（父进程本身还活着，但已不能创建子进程——引擎、看门狗、python 皆然）。用户从桌面 `象棋助手.lnk` / `启动助手.bat` 启动的实例不受影响。
- **约定**：用工具启动助手做验证可以（命令结束前一切正常）；**留给用户用的实例必须由用户自己双击桌面图标启动**。`restart_watchdog.py` 的 4 次重试救不了这种情况（整棵树的 spawn 权限已被收回）。

**看门狗进程（`app/tools/restart_watchdog.py`，新增）**
- `MainWindow.__init__` 调 `_start_watchdog()`：清 `restart_request.txt` 后 detached 启动 `pythonw.exe -u app/tools/restart_watchdog.py --pid <本进程 pid>`（`--root` / `--request` 可选，默认仓库根 / `%APPDATA%\ChessHelper\restart_request.txt`）。
- 重启协议（只走文件系统，不依赖助手自己 spawn）：`MainWindow._auto_restart(reason)` → `release_instance_lock()` → `write_restart_request(reason)` → `on_exit()`；看门狗 0.4 s 轮询：请求文件出现 → 最多等 8 s 旧进程退出 → 未退则 `TerminateProcess` → 删请求文件 → `spawn_new_app(root)` → 退出；无请求且旧进程消失 → 直接退出（用户主动关闭不复活）。
- `spawn_new_app`：`_python_candidates` 交替 venv `pythonw.exe` / `python.exe`；子进程 stdout/stderr 追加写 `%APPDATA%\ChessHelper\logs\app_spawn.log`（pythonw 下启动期 traceback 才看得到）；拉起后观察 `SPAWN_VERIFY_SEC=1.5 s`，写 `spawned app alive: pid=… exe=… attempt=i` 或 `spawned app exited early: pid=… exit=… attempt=i/4`；提前退出则隔 0.8 s 重试，最多 `SPAWN_ATTEMPTS=4` 次，全失败写 `spawn failed after 4 attempts`。看门狗自身日志 `%APPDATA%\ChessHelper\logs\watchdog.log`（`watchdog exit: restarted (pid=…)` / `idle_exit` / `watchdog error: …`）。
- 兜底：`_watchdog_proc` 已退出或写请求失败时，`_auto_restart` 退回旧的自 Popen 路径；失败则重新拿回单实例锁并打印原因。
- 测试：`tests/test_watchdog.py`（看门狗 5 项 + 拉起重试 4 项 + `_position` 2 项）+ `tests/test_app_restart.py`（10 项）；`unittest` 共 **59 项通过**。
- 端到端验证（工具会话内）：启动助手 → 写请求 → `watchdog.log` 出现 `spawned app alive: pid=15788`、`watchdog exit: restarted` → 新实例日志 `[startup] 单实例锁已获取`、`start attempt 1`、`Analysis Done`。**交付用户的实例目前不在运行（工具启动无法持久），请用户双击桌面「象棋助手」启动。**

---

## 7. 已知问题、限制与坑（按优先级）

1. **启动慢 / 多实例风险**：机器高负载时启动可能明显变慢（2026-12-28 实测空载约 2 s 到窗口）；已加单实例锁（重复双击会弹窗提示并退出）和 `[startup]` 计时日志。排查顺序固定为：`Get-CimInstance ... main.py` 查进程 → 看当天日志最后几行（含 `[startup]`）→ `enum_win2.py` 看窗口 → `screen_dpi.py` 截图。
2. **必须处于 JJ 对局内**：大厅、匹配中、结算页没有棋盘，会报「您似乎还没有开始对局~」或「无法自动定位棋盘」；这是预期提示，不是崩溃。
3. **窗口标题**：JJ 小程序窗口标题应为「JJ象棋」；若微信把窗口合并成「微信」标题，靠打分兜底，但最好让 JJ 小程序窗口独立可见（不要最小化到托盘；最小化时 `GetWindowRect` 可能给负坐标/零尺寸）。
4. **坐标与本机环境强绑定**：`regions.board`、头像区是本机物理像素；换分辨率/缩放/显示器、JJ 窗口布局大改后，依赖实时自标定，失败则手动定位。`game_config.json` 里的校准值不要当成跨机器通用常量。
5. **置顶悬浮窗遮挡**：OEM 工具栏、桌面停靠栏、输入法/聊天弹窗等 topmost 窗口可能盖住助手或 JJ 窗口；助手只钳制自己的顶部位置，不能替用户关闭其它悬浮窗。
6. **皮肤泛化**：格线检测对装饰性强的皮肤（绿皮、木纹深红皮）曾出问题，已有 Hough/经验带/圆盘仲裁多重兜底，但新皮肤仍可能需要 `retrain/work/` 下脚本诊断或补训练数据；棋子模型对未见皮肤边缘裁切样本可能误分类。
7. **配置分两份**：仓库 `app/json/game_config.json` 是只读默认（入库）；运行时改动写 `%APPDATA%\ChessHelper\game_config.json`（叠加生效）。主题、模式、皮肤索引、侧锁、重启间隔、引擎参数、定位区域都会触发 `save_config()`（原子写运行时文件）。手改前先退程序；若要改实际生效值改运行时文件，删掉它则回到仓库默认。
8. **日志位置反直觉**：Windows 上文件日志在 `C:\Users\<用户>\Library\Logs\chess-helper-app\`（代码用 `~/Library/Logs`，沿用 macOS 路径习惯），不在 `%APPDATA%`。
9. **DEBUG 不可见**：大量诊断是 `print`，不进日志文件；必须用重定向方式启动才能看到 `[continuous] region=`、`[DEBUG_GRID]`、`定时清理重启` 等。
10. **引擎参数语义**：depth 模式实际被换算成 2–8 s 时间预算（§6.3，depth 20 = 3 s），UI 上把 depth 调到很大不会无限深搜；需要更长思考用 movetime 模式。
11. **自动重启的调试干扰**：30 分钟后进程会被替换；长时间 py-spy/复现实验时先把 `auto_restart_minutes` 设 0。自动重启的新进程没有重定向 stdout（detached），其 print 不落 `gui_out.log`。
12. **引擎/子进程「秒退」（exit code=5）**：2026-12-28 23:40 查明为 **WorkBuddy 工具沙盒假象**（§6.3.2）：从工具命令启动的进程树在命令结束后 spawn 任何子进程都 `exit=5`（ACCESS_DENIED）；用户桌面启动的实例历史 0 次、不受影响。**留给用户用的实例必须让用户双击桌面图标启动**。代码侧仍保留三层防护：`_position` 只发裸 FEN（根除非法着法崩溃）、`start()` 3 次重试、`_maybe_request_app_restart` 连续 2 次失败（且曾成功过）→ 看门狗重启助手（60 s 冷却，§6.3.2）。日志关键字：「请求自动重启助手进程」「引擎无法恢复（…），自动重启助手」「自动重启(…)：已通知看门狗」「`watchdog.log` spawned app alive/exited early/exit=5」。
12. **共享 conda 环境**：`.venv` 的 base 是 `D:\miniconda\envs\myenv`；不要卸载/升级该环境里的包，也不要删除它。依赖安装优先装进 `.venv`（`.\.venv\Scripts\python.exe -m pip install ...`）。
13. **网络/GitHub**：2026-12-26 00:0x 实测 `git ls-remote` 首次耗时约 1–2 分钟但成功（直连，未配置 git 代理；本机有 v2rayN 监听 127.0.0.1:10808，**不要替用户改 v2rayN**）。push 若长时间无响应，先让用户确认代理/网络，最多重试 1–2 次；不要反复强杀 git 进程。
14. **仓库体积**：`.git` 约 146 MB（历史中含较大二进制对象），`.venv` 约 1.4 GB、`retrain/` 约 117 MB、`app/Pikafish` 约 55 MB，均不入库；clone 后需自备引擎（CONFIG §6）。
15. **未使用/遗留代码**：`Flask`、`pyautogui`、`pynput`、`simulation.py`、`marker_detector.py` 等部分为上游遗留或特定功能使用，改动前先确认调用链；`requirements.txt` 是上游 macOS 版（含 pyobjc，且 numpy 钉在 1.24.3，与本机实际 2.2.6 不符），Windows 以 `requirements-windows.txt` + `requirements-windows-lock.txt` 为准。
16. **远端分支 `ui-MatteRetro`**（`970be60`）是另一条 UI 分支，与 `main` 不同步；除非用户明确要求，不要合并或推送它。

---

## 8. 模型训练资产（`retrain/`，本地为主）

- 目录策略（2026-12-26 调整）：`retrain/**` 中**代码、笔记、标注 JSON、txt 入库**（`work/*.py`、`work/NOTES.md`、`review/labels.json`、`review/manifest.json`、`backup/RESTORE.md`、类别映射等）；**二进制与截图不入库**（`*.onnx`、`*.onnx.data`、`*.png`、`*.jpg`、`profile.txt` 等仍被忽略）。
- 训练流程（详见 `retrain/work/NOTES.md`）：`collect.py` 采集（`COL_FRAMES` 环境变量控制帧数）→ `extract_offline.py` 切 9×10 格 → `make_labels.py` 生成标注 → 人工标注 `review/labels.json` → `train.py` head-only 微调并导出 → `eval_detail.py` 对比 → A/B 验证后替换 `app/models/jj_piece_model.onnx`；回滚用 `retrain/backup/`。
- 已知导出坑：`torch.onnx.export` 会写外部 `*.onnx.data`，需用 `onnx.load(..., load_external_data=True)` 后 `save_as_external_data=False` 重存为单文件；`onnx2torch` 要传已加载的 `ModelProto`（避免 Windows 临时文件 PermissionError）。
- 训练依赖 `torch==2.14.1+cpu`、`torchvision`、`onnx2torch`、`onnxscript`、`scipy` 等已在 `.venv` 中（见锁文件），但**运行助手不需要 torch**（运行时只用 onnxruntime）。

---

## 9. 常见任务操作手册

### 9.1 改识别/定位逻辑

1. 先 `screen_dpi.py` 截全屏、`enum_win2.py` 确认窗口矩形与标题。
2. 带 `DEBUG_GRID=1` 和 stdout 重定向启动，复现一局，保存 `gui_out.log`：
   ```powershell
   $env:DEBUG_GRID="1"
   Start-Process ... -RedirectStandardOutput gui_out.log -RedirectStandardError gui_err.log -WindowStyle Hidden
   ```
3. 用 `retrain/work/probe.py`（或临时脚本）对当前窗口截图并叠加 `xs/ys` 网格，区分是**几何问题**（区域/格心偏移）还是**模型问题**（裁对了但分类错）。
4. 几何改 `board_locator.py`（`_detect_jj_grid` / `_detect_grid_hough` / `resolve_current_board_region`），模型改 `recognizer.py` 后处理或重训。
5. 用 `py_compile` 自检后重启助手，对照助手棋盘镜像与 JJ 真实棋盘逐子核对。

### 9.2 调整引擎强度

- UI：参数菜单切换 depth/movetime 并用加减按钮；或退出后改 `game_config.json` 的 `engine_params`。
- 注意 depth→时间预算换算（§5.4）；要固定长思考用 movetime（如 `20000` = 20 秒）。

### 9.3 调整自动重启间隔 / 关闭

改 `auto_restart_minutes`（分钟，`0` 关闭），重启生效；运行中也可通过 `context.auto_restart_minutes` setter 持久化（UI 若未暴露入口则直接改文件）。

### 9.4 更换/回滚棋子模型

- 替换 `app/models/jj_piece_model.onnx`（保持文件名与输入 80×80、16 类输出一致），映射改 `jj_piece_map.json`。
- 回滚：本地 `retrain/backup/jj_piece_model.onnx`（旧原始模型，8,950,257 字节）；微调版备份在 `retrain/work/orig_before_finetune_*.onnx`、`model_copy.onnx`。
- 替换后必须在多皮肤、多局面（开局/中局/残局、炮卒兵砲、边缘列）实测，不要只看离线准确率。

### 9.5 窗口又被挡住 / 位置错乱

- 删除 `%APPDATA%\ChessHelper\window_state.json` 后重启，恢复默认位置；
- 或用 `retrain/work/bring_front.py` 前置助手窗口（Win32，不移动鼠标）；
- 若顶部/底部有新的 topmost 悬浮栏，检查 `inspect_styles.py` 输出的 exstyle/Z 序，并更新 `MainWindow.__init__` 的可用区计算（当前依赖 Qt `availableGeometry()`，通常能自动适配）。

### 9.6 查看助手是否真的在工作

- 进程：CPU 时间应缓慢增长、工作集几百 MB、线程 30–50；
- 日志：文件日志在定位/引擎事件时更新（INFO）；stdout 重定向日志有 `[continuous] region=...` 周期性输出（每 30 帧打印一次）；
- 屏幕：助手窗口棋盘与 JJ 一致、顶部有推荐文字；`screen_dpi.py` 截图可留证。

---

## 10. 后续待办 / 建议路线图（供下一个 AI 与用户确认）

**稳定性 / 体验**
- [x] 启动耗时打点（`[startup]` 日志）已加；延迟导入未做（当前导入约 1 s，非主要瓶颈）。
- [x] 单实例锁（命名 mutex，Windows 自动释放）已加，自动重启会先释放锁。
- [ ] 启动时若 60 秒内窗口未出现，写明确错误/自动重试，并把「启动中」状态可视化（目前只有 `[startup]` 日志；窗口本身约 2 s 出现）。
- [x] 配置拆分：入库默认 `app/json/game_config.json` + 运行时 `%APPDATA%\ChessHelper\game_config.json`。
- [ ] 窗口状态按显示器/分辨率分键保存，换屏不串位。

**识别 / 棋力**
- [ ] 多皮肤数据采集与泛化（绿皮/木纹/石头等），扩充 `retrain/review/labels.json` 后重训；关注边缘列与炮/卒/砲/兵混淆。
- [x] 为 board_coords 映射、checker 合法性、engine 预算换算补单元测试（`tests/`，38 项）；FEN 校验、配置合并等也覆盖。
- [x] 引擎默认参数评估：保持默认 `depth 20` 显示，实际按 3 秒限时（12-28 23:00 由 8 秒调低，§6.3），参数悬停 tooltip 说明实际耗时。
- [ ] 结算/轮次判定继续积累误判案例，扩展 latch 与 FEN 锚点恢复的测试。

**工程 / 分发**
- [ ] 补回 PyInstaller 打包配置（旧 README 提到 `ChessHelper.spec`，但仓库中不存在该文件）；评估引擎与 nnue（55 MB）首次启动下载方案，避免仓库/Git 历史膨胀。
- [x] GitHub Actions 做 `py_compile` + 最小导入测试（Windows runner，`.github/workflows/ci.yml`）。
- [x] `requirements-windows.txt` 的 numpy 对齐为 2.2.6；`requirements.txt` 上游 macOS 版保留作参考，跨平台说明待补。
- [ ] 确认 `ui-MatteRetro` 分支去留；如需合并，先与 `main` 做差异评审。
- [ ] 若用户要求把 `retrain/` 数据集/模型二进制也上 GitHub，需先用 Git LFS 或 Release 附件，并确认无版权/隐私问题（截图可能含微信头像/昵称）。

---

## 11. Git 状态与本次提交说明（2026-12-26）

- 提交前 `main` 与 `origin/main` 同在 `7b2ca21`（"chore: swap in head-finetuned JJ piece model; ignore local retrain workspace and runtime config"）。
- 本次提交包含：
  - 7 个已修改源码/配置文件：`app/chess/board_locator.py`、`app/chess/context.py`、`app/chess/piece_recognizer.py`、`app/chess/recognizer.py`、`app/json/game_config.json`、`app/main.py`、`app/ui/main_window.py`（12-19～12-21 的几何/性能/窗口/重启改动，此前一直未提交）。
  - 新增 `docs/README` 三件套：`docs/AI_HANDOFF.md`、`docs/CONFIG.md`，以及重写的 `README.md`（Windows 现状与文档导航）。
  - 新增 `requirements-windows-lock.txt`（本机实测依赖锁）。
  - `retrain/` 下的文本资产（`*.py/*.md/*.json/*.txt`，含训练脚本、诊断脚本、标注与 `NOTES.md`）；二进制/截图仍忽略。
  - `.gitignore` 更新：放行 retrain 文本、忽略根目录临时诊断图与 `profile.txt`；**移除了对 `app/json/game_config.json` 的忽略行**——该文件早已被跟踪（ignore 对已跟踪文件无效），且其中校准值对其它 AI 接手有参考价值，故显式继续跟踪；运行时它仍会被改写，提交前留意 diff。
- 明确**不提交**：`.venv/`（约 1.4 GB）、`app/Pikafish/`（约 55 MB 引擎）、`retrain/**/*.onnx|*.data|*.png|*.jpg`、`__pycache__/`、`*.log`、根目录 `cell_*.png/live_*.png/region_look.png/win_now.png/diag_left.py` 等本地临时物。
- 远端：`https://github.com/Tsukci/chess-helper-app.git`（**public**，fork 自 `YoungerIOS/chess-helper-app`）；本机 git 用户为 `Tsukci`（邮箱见 `git config user.email`，历史提交均如此，邮箱随公开提交元数据可见）；凭据走 Git Credential Manager（Windows 凭据管理器存有 `git:https://github.com`（User=Tsukci）与 `x-access-token` 两条）。
- **2026-12-26 推送结果**：`d0a5c1e` 已成功推送到 `origin/main`（`7b2ca21..d0a5c1e`），本地与远端一致；`docs/AI_HANDOFF.md`、`docs/CONFIG.md`、`requirements-windows-lock.txt` 经 raw.githubusercontent.com 匿名访问验证均为 HTTP 200。
- **推送网络（本机已验证可用）**：直连 github.com 慢（约 15 s）且 `git push` 曾报 `Recv failure: Connection was reset`；本机 v2rayN 的 SOCKS5 端口 `127.0.0.1:10808` 处于监听，可仅对单条 git 命令挂代理（**不要改 v2rayN 的进程/配置/订阅，也不必改全局 git config**）：

  ```powershell
  git -c http.proxy=socks5h://127.0.0.1:10808 -c https.proxy=socks5h://127.0.0.1:10808 `
    push https://Tsukci@github.com/Tsukci/chess-helper-app.git main
  ```

  URL 中带 `Tsukci@` 可指定账号、避免 GCM 弹「Select an account」窗口；若 GCM 交互窗口在无人值守时阻塞，可改用 `tool_search` 加载 `mcp__github_oauth__` 系列工具走 GitHub API 作为备用（Contents API 不适合大批量或二进制文件；API 方式会在远端生成不同 SHA 的新提交，之后需 `git fetch` 并 rebase/reset 对齐，避免分叉）。
- **公开仓库注意**：`app/models/jj_piece_model.onnx`（约 9 MB，微调模型）与 `tt_piece_model.onnx`（约 8.5 MB）在更早提交 `7b2ca21` 中已被跟踪，随本次推送一并公开；`retrain/review/labels.json`、`manifest.json` 为棋盘标注坐标（无微信头像/昵称），本次入库。若日后不希望公开模型或标注，需先将仓库转为私有，或用 `git filter-repo` 清理全部历史后强推（会重写 SHA，需同步所有克隆与 `ui-MatteRetro` 分支）。

### 2026-12-28 本地优化提交（**尚未推送到 GitHub**）

- 本地提交：`38fe09c` `feat: startup instrumentation, single-instance lock, runtime config overlay, perf hotpaths, engine budget helpers, tests and CI`；后续修复 `7f0164e` `fix(engine): survive Pikafish crash-loop on illegal move list; restore depth 20 default display`（`main` 领先 `origin/main` 3 个提交，工作区干净）。`38fe09c` 的默认参数在实局中被证明不合适（界面显示毫秒 8000/2000），`7f0164e` 已回退为 `depth 20` 并修复实局中暴露的引擎崩溃循环，详见 §6.2。
- 内容：`app/main.py`、`app/chess/context.py`、`app/chess/engine.py`、`app/chess/processor.py`、`app/chess/recognizer.py`、`app/chess/screenshot.py`、`app/ui/main_window.py`、`app/tools/utils.py`、`app/json/game_config.json`（引擎默认 movetime 8000）、`requirements-windows.txt`（numpy 2.2.6）、`.gitignore` 注释、新增 `app/tools/single_instance.py`、`tests/`、`.github/workflows/ci.yml`、更新 `docs/AI_HANDOFF.md` / `docs/CONFIG.md` / `README.md`。
- 验证：`python -m py_compile` 全部通过；`python -m unittest discover -s tests -t . -v` 38 项通过；重定向冒烟启动成功（`[startup] 主窗口已显示: 1997 ms`，无 Traceback，随后按进程名停止）。
- 推送时仍用 12-26 记录的 SOCKS5 单命令代理方式；推完请把本节改为已推送并补 commit SHA/结果。

---

## 12. 关键路径与易变 ID 速查

**固定路径**

- 仓库根：`D:\Doubao\chess-helper-app`
- 解释器：`D:\Doubao\chess-helper-app\.venv\Scripts\python.exe`（base：`D:\miniconda\envs\myenv\python.exe`，勿动）
- 主配置：仓库默认 `D:\Doubao\chess-helper-app\app\json\game_config.json`（只读）；运行时生效 `C:\Users\31118\AppData\Roaming\ChessHelper\game_config.json`
- 日志：`C:\Users\31118\Library\Logs\chess-helper-app\chess_helper_YYYYMMDD.log`
- 窗口状态：`C:\Users\31118\AppData\Roaming\ChessHelper\window_state.json`
- 单元测试：`D:\Doubao\chess-helper-app\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v`（在仓库根运行）
- 引擎：`D:\Doubao\chess-helper-app\app\Pikafish\src\pikafish.exe`（+ `pikafish.nnue`）；运行副本 `%APPDATA%\ChessHelper\Pikafish\`
- 调试缓存：`C:\Users\31118\AppData\Local\ChessHelper\Cache\`
- 诊断截图：`D:\Doubao\chess-helper-app\retrain\work\screen_phys.png`

**易变 ID（仅作 2026-12-25 23:58 当时快照，禁止当常量复用）**

- 助手窗口 hwnd `0x1400922`，物理矩形 (499,181)–(1230,1367)；启动器 PID 16272 / 实际 Python PID 32700。
- JJ象棋窗口 hwnd `0xfc0460`，物理矩形 (1284,175)–(2028,1534)，744×1359。
- 屏幕：物理 2520×1680 @175%，Qt 逻辑 1440×960；workarea 随置顶栏变化（12-21 为逻辑 (0,56,1440,904)，12-26 00:14 物理为 2520×1596 无顶部 inset）。

**标准排查顺序（「用不了」时照做）**

1. 进程在不在：`Get-CimInstance Win32_Process -Filter "Name='python.exe'" | ? CommandLine -match 'main\.py'`
2. 日志最后 30 行有无 ERROR/Traceback；没有则看 stdout 重定向日志。
3. 窗口在不在：`enum_win2.py` 找「象棋助手」「JJ象棋」。
4. 屏幕实况：`screen_dpi.py` 后查看 `screen_phys.png`（JJ 是否在对局、助手窗口是否被挡、是否有性能模式弹窗）。
5. 进程在但不动：`py-spy dump --pid <实际PID>` 看线程栈；CPU 高则查 ONNX/OpenCV 线程设置是否被回退。
6. 识别错：先区分几何还是模型（§9.1）；引擎不出着：查 `pikafish.exe` 与 nnue、引擎日志/重试记录。
7. 确认是启动慢而非崩溃后，耐心等待或让用户切 OEM 高能模式；不要重复开实例。
