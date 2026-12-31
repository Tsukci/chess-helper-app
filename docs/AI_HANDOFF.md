# AI 交接文档（AI_HANDOFF）

> 目的：让下一个接手的 AI（或开发者）在**不重新摸索**的情况下理解、运行、调试并继续开发本项目。
> 最后更新：2026-12-29 01:00（北京时间）。配套文档：[`CONFIG.md`](./CONFIG.md)（配置逐项说明）、[`../README.md`](../README.md)（项目简介）、[`../retrain/work/NOTES.md`](../retrain/work/NOTES.md)（棋子模型训练记录，历史文档）。

---

## 0. 一页速览（TL;DR）

- **这是什么**：Windows 本机运行的中国象棋辅助工具。用屏幕截图 + OpenCV + ONNX 棋子分类模型识别微信小程序 **JJ象棋**（另有天天象棋 TT 适配）的棋盘，用 **Pikafish** 引擎算着法，在独立的 PySide6 置顶窗口里显示棋盘镜像、推荐走法和箭头。默认只读屏幕；**「自动走子」模式（`auto_play`，默认关闭，仅在用户手动点界面按钮开启时生效）用系统鼠标事件替用户点棋盘落子**（`app/chess/auto_player.py`），不注入游戏进程、不改游戏内存。
- **仓库**：`D:\Doubao\chess-helper-app`；远端 `https://github.com/Tsukci/chess-helper-app.git`，分支 `main`（另有远端分支 `ui-MatteRetro`，非主线，勿误推）。
- **运行环境**：Windows 11，物理屏 2520×1680、缩放 175%（Qt 逻辑 1440×960）；Python 3.10.22，虚拟环境 `.venv`（其 `base_prefix` 是共享 conda 环境 `D:\miniconda\envs\myenv`，**不要删除/改动该 conda 环境**）；依赖锁定见 `requirements-windows-lock.txt`。
- **当前状态（2026-12-28 22:30 实测）**：代码可正常启动、识别、出着。2026-12-21 完成窗口自适应、CPU 限流、30 分钟定时重启三项修复并验证；2026-12-25 23:57 启动实例成功（窗口可见、识别线程与引擎线程在跑）；2026-12-26 00:23 该实例在用户取消手动定位后正常关窗退出。**2026-12-28 完成一轮全面优化**（见 §6.1）：启动耗时打点、单实例锁、配置默认/运行时分离、有界帧队列+复用 mss、识别热点提速、引擎默认参数、单元测试 38 项、GitHub Actions CI；冒烟启动 `[startup]` 日志显示进程→窗口约 **2.0 s**（本机当前负载下）。高负载时仍可能明显变慢，以 `[startup]` 日志定位。**2026-12-28 深夜完成第三轮**（见 §6.4）：清理没用的功能/文件（`retrain` 117 MB → 385 KB，删除死代码、无引用资源、49 个诊断脚本、1062 张旧标注截图）+ 新增「自动走子」模式 + 界面精简为 5 类控件；离线单元测试 **80 项**通过，合成窗口上的真实鼠标点击端到端自测通过。**2026-12-29 00:05–00:16 在用户授权的真实 JJ 对局中实测自动走子并首胜**（黑方、15 着、+2000 铜钱），同时发现并修复「裸 FEN 后引擎只分析锚点/开局」的回归，见 §6.5。**2026-12-29 00:18–00:33 落子节奏随机化**（落子前等待 0.35–1.40 s、起点→落点 0.08–0.30 s，见 §6.6）：免费场 2 胜后试 5000 场 1 局负（残局识别抖动误判致败，金币 5000→0）。**2026-12-29 00:38 起：人类化节奏 + 残局误判防护**（见 §6.7）：引擎思考时间按难度自适应（0.6 s MultiPV 探测分差 × 阶段系数；默认 depth 20 下简单 ~1.6 s、困难 ~5.2 s）、落子前等待加长并按难度伸缩（简单 0.90–1.80 s / 困难 2.00–3.50 s）、提子→落点间隔加长到 0.22–0.62 s；新增「画面稳定闸门 / 强制同步稳定门槛 / 自动走子等待期间持续复核」四层防护；**2026-12-29 01:06–01:15 真实 JJ 免费场复测**（见 §6.8）：修复窗口置前、非法风暴重试积压、纳秒时间戳致稳定闸门永远超时、胜利结算屏误判回退四个实局 bug；实测一胜（+2000 铜钱），简单步思考 2.5 s / 落子等待 1.2–1.9 s、困难步 4.1–4.2 s / 2.6–2.8 s，提子→落点 0.26–0.62 s；单元测试 **114 项**。
- **提交状态（均为本地 commit，未推送 GitHub）**：`38fe09c`→`7f0164e`→`1c0a3b7`（优化/修复/看门狗）→`0f126b5`（清理 + 自动走子 + 精简 UI）→`73426e2`（裸 FEN 回归修复 + auto_player 日志）→`03913ba`（随机落子节奏）已提交；**本轮（人类化节奏 + 误判防护 + 文档）在工作区，待提交**；详见 §11。
- **最容易踩的坑**：
  1. 坐标有两套：`board_coords` 是 **800×900 归一化画布坐标**；`regions.board` 是**物理屏幕像素**。
  2. 日志在 `C:\Users\<你>\Library\Logs\chess-helper-app\`（不是 AppData）；DEBUG/print 只在 stdout。启动阶段另有 `[startup] ... ms` INFO 日志。
  3. 配置分两份：仓库 `app/json/game_config.json` 是只读默认；运行时改动写入 `%APPDATA%\ChessHelper\game_config.json` 并叠加生效。手改/删除运行时文件前先退程序。
  4. 窗口/进程 PID、hwnd 都是易变的，文档里的旧 ID 不能当常量用。
  5. 不要动用户的 v2rayN；GitHub 直连较慢但可通，push 卡住先查网络而不是改代理软件。
  6. 已有实例在跑时再次启动会被单实例锁拦下（弹窗提示后退出）；「定时清理重启」会先释放锁再拉起新进程，不会自杀。
  7. 自动走子默认关闭；开启后只在「识别到的局面 == 推荐时的局面」且游戏窗口在前台、两个点击点未被遮挡时才点（先点起点、再点终点两次左键），否则放弃并在界面顶部提示短句、日志记录原因。落子前等待（简单 0.9–1.8 s / 困难 2.0–3.5 s）与两次点击间隔（0.22–0.62 s）随机且加长；等待期间持续采样原始识别画面，发现与推荐局面持续不一致会提前放弃。游戏若只认拖拽需改 `AutoPlayer._click` 序列。**实局测试时不要让其它窗口（包括 WorkBuddy 自己）盖住 JJ 窗口**：mss 截到被遮挡画面会让识别持续丢帧（助手不会误点，但整局不会出着）。

---

## 1. 给接手 AI 的协作约定（来自用户长期偏好）

- 用户称呼 **Tsukci**，使用中文回复。
- 本机 Windows 在线且任务依赖本机时，**必须在本机执行**（PowerShell 工具），不要切云主机。
- Python 任务直接用 `D:\Doubao\chess-helper-app\.venv\Scripts\python.exe`（或 `D:\miniconda\python.exe` 对应的 conda 环境），不要重复下载 Python；缺包用该解释器的 `-m pip install`。
- **不要删除或修改 `D:\miniconda\envs\myenv`**（`.venv` 的 base 环境，共享）。
- **不要动 v2rayN**（节点切换、进程、配置、订阅、内核都不要碰）；代理不通时只说明情况，由用户操作。
- 不要请求桌面接管、不要控制鼠标移动/点击/接管光标；窗口前置/移动只用轻量 Win32 API（`SetWindowPos`/`ShowWindow` 等）或让用户自己点。**唯一例外**：用户 2026-12-28 明确要求「自己下，不需要我下了，自己点」后新增的「自动走子」模式——只在用户手动开启时用 `pynput` 点棋盘，默认关闭、可一键关闭；其它任何任务仍不得移动/点击真实鼠标（写自测时只允许对合成窗口做点击，并在结束后恢复光标）。
- 环境/工具/脚本不要放到 `D:\豆包下载`（该目录只放交付成品）；本项目的文档属于仓库文件，放在仓库 `docs/` 下。
- 用户开启「睡眠工作模式」时：连续推进、不再逐步确认；每约 10 分钟对照目标查漏；外部硬阻塞（登录/验证码/网络/付费）最多试 1–2 次，搞不定就挂起并记录待办，不要空转重试。
- 修改代码前先 Read 当前文件（用户可能手动改过）。用户 2026-12-28 授权清理没用的内容后，根目录调试残留、`retrain/review/*.png`（1062 张）、`retrain/backup/`、`retrain/work/` 诊断脚本与中间 onnx、无引用图标/日志查看器均已删除（见 §6.4）；未经用户再次同意，不要擅自删除其它文件。
- 仓库历史提交信息以英文 conventional commits 为主，可沿用。

---

## 2. 项目定位与整体架构

### 2.1 输入 → 输出管线

```
微信小程序 JJ象棋 窗口（屏幕画面）
        │  mss 按 regions.board / 实时窗口比例截图（约 8 帧/秒，0.12s 间隔）
        ▼
process_queue（多线程 worker：proc-0 / proc-1）
        │  recognizer._recognize_pieces：9×10 格裁剪 → ONNX 批量分类（16 类）
        │  → 后处理（圆盘/空点/置信度投票/合法棋子修正）
        ▼
checker（局面合法性、轮次、结算/死局 latch、FEN）
        │  result_queue → result_handler_worker / sort 线程
        ├──► UI：board_display 镜像棋盘 + 推荐走法文字 + 箭头（Qt 主线程刷新）
        ├──► engine.py：Pikafish UCI（pikafish.exe 子进程）分析 FEN
        │        └── bestmove → MOVE_CODE（推荐文字，如「俥八进五」，带 auto_execute 与 board_array 快照）
        └──► auto_player.py（仅当 auto_play 开启）：校验局面一致 → 起点/终点两次鼠标左键 → 3 s 内等棋盘变化，最多 2 次
```

- 截图、识别、校验、引擎、UI 全部在独立线程/进程，UI 主线程只负责渲染与事件。
- 消息总线 `app/chess/message_bus.py` + `message.py` 用于跨线程事件（如 `RETRY_CAPTURE`、错误提示、状态）。
- 默认**不操作游戏**：未开启自动走子时没有任何向 JJ 窗口发送鼠标/键盘事件的代码路径（`ManualPositioner` 只监听点击位置用于两点定位，不点击游戏）。唯一会向游戏发鼠标事件的是 `chess/auto_player.py`（`pynput` 左键点击，用户开启「自动走子」后才工作；`pyautogui` 剩余用途仅在上游遗留代码里）。

### 2.2 进程与线程（2026-12-25 23:58 py-spy dump 实测）

| 线程名 | 位置 | 职责 |
|---|---|---|
| `MainThread` | `app/main.py::main` → `MainWindow` | Qt 事件循环；`paintEvent`（`board_display.py:132`）等 |
| `Thread-1 (start_worker)` | `main_window.py:510` → `screenshot.py::main_process_flow` | 初始定位循环、窗口移动监控 `monitor_window_movement`（阻塞式循环） |
| `Thread-2 (_continuous_capture_worker)` | `screenshot.py:183` | 每 0.12 s 解析实时棋盘区域并截图入队（周期=处理耗时+0.12s） |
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
| `ui/main_window.py` | 主窗口（约 1350 行，2026-12-28 精简）：中间行「开始」+「自动走子：关/开」（`auto_play_btn`，checkable）+「巡查」（`patrol_btn`，右键调巡查间隔）；底行「退出」「定位」+ 强度滑条 `param_slider`（depth 13–54，不显示数字）+ Kimi 余额按钮 `kimi_balance_btn`；线程启停、窗口几何记忆、**30 分钟自动重启 + 引擎不可恢复自愈重启**（`check_queue` 每 100 ms 查询 `context.consume_app_restart_request()`）、**看门狗拉起**（`_start_watchdog`）、手动两点定位器 `ManualPositioner`、自动走子桥接（`_auto_play_latest_board/_auto_play_board_region/_auto_play_game_titles/_auto_play_notify` 提供依赖，`check_queue` 把 `MOVE_CODE` 交给 `AutoPlayer.submit`） | `MainWindow.__init__`（29）、`on_param_slider_changed`、`_set_patrol_interval`、`_refresh_kimi_balance`、`_refresh_auto_play_btn/on_toggle_auto_play`（370/377）、`on_start/on_stop`（401/413）、`check_queue`（484）、`on_reposition`（722）、`_schedule_auto_restart`（752）、`_start_watchdog`（763）、`_auto_restart(reason)`（793）、`on_exit/closeEvent`（909/928）、`ManualPositioner`（991） |
| `chess/auto_player.py` | **自动走子（2026-12-28 新增，约 600 行）**：`move_to_cells(move, is_red)`（红在下 `(9-sr,sc,9-er,ec)`；黑在下 `(sr,8-sc,er,8-ec)`）、`cell_to_screen(row,col,region,board_coords)`（与 `recognizer.map_grid_centers` 同一线性映射，800×900 画布）、`validate_move_on_board`（起点非空且属于我方、终点非己方棋子）、`board_signature/boards_equal`、`WindowsInputAPI`（ctypes：`WindowFromPoint`/`GetAncestor(GA_ROOT)`/`GetWindowTextW`/`EnumWindows`/`GetForegroundWindow`/`SetForegroundWindow`/`BringWindowToTop`/`AttachThreadInput`，非 Windows `available=False`）、`PynputClicker`、`AutoPlayer`（后台线程 `auto-player`；全部外部依赖可注入便于测试） | `AutoPlayer.submit(move, is_red, board, auto_execute=True, difficulty=None, confirm_sec=0.0)`、`_click_delay_range(difficulty)`、`_wait_before_click(board, low, high, confirm_sec)`（等待期间持续采样局面）、`set_enabled/cancel_pending/wait_idle/shutdown`；常量 `CLICK_DELAY_MIN/MAX_SEC=0.90/1.80`（简单）、`CLICK_DELAY_HARD_MIN/MAX_SEC=2.00/3.50`（困难）、`MOVE_SETTLE 0.06–0.14`、`CLICK_HOLD 0.04–0.09`、`BETWEEN_CLICKS_MIN/MAX_SEC=0.22/0.62`、`BOARD_CHANGE_CONFIRM_SEC=0.35`、`RESTORE_DELAY_SEC=0.25`、`VERIFY_TIMEOUT_SEC=3.0`、`MAX_ATTEMPTS=2`、`ACTIVATE_WAIT_SEC=0.25`；界面短句「自动走子: 无法定位棋盘 / 坐标换算失败 / 游戏窗口不可用 / 鼠标控制器不可用」「自动走子未生效,请检查窗口」；成功日志「自动走子: {move} 已点击执行（第 N 次尝试）」 |
| `ui/board_display.py` | 助手自己的棋盘绘制（棋子、箭头、动画、皮肤底图切换）；`paintEvent` 在 132 行附近 | `BoardDisplay` |
| `chess/context.py` | 全局单例 `context`（`ChessContext`）：**默认配置+运行时配置叠加**（`merge_config`、`_read_config_file`；`save_config` 只写 `%APPDATA%\ChessHelper\game_config.json`）、重载时复用 `Platform`/ONNX 会话、平台 `Platform`、引擎/识别器/checker/history 锁、`auto_restart_minutes`、`auto_play`（bool，默认 false，持久化；`analysis_mode` 字段已删）、`DEFAULT_ENGINE_PARAMS`、**自愈重启请求**（`request_app_restart` / `consume_app_restart_request`，60 s 冷却 + `last_app_restart.txt` 跨进程冷却）与**看门狗信号文件**（`restart_request_path` / `write_restart_request` / `clear_restart_request`，`RESTART_REQUEST_FILENAME = restart_request.txt`） | `load_config`、`save_config`、模块末尾 `context = get_context()` 及紧随其后的重启请求/信号文件函数 |
| `chess/board_locator.py` | **最复杂模块（约 1700 行，81 KB）**：窗口查找（Win32/macOS）、DPI 换算、棋盘区域定位、格线/圆盘/Hough 检测、实时区域解析、窗口移动监控 | `find_game_window`（约 250）、`find_window_by_title_windows`（197）、`resolve_current_board_region`（1025）、`_detect_jj_grid`（1071）、`_detect_grid_hough`（1355）、`monitor_window_movement`（1560 附近）、初始定位写 `regions`（993） |
| `chess/recognizer.py` | 高层识别：9×10 格裁剪、坐标线性映射（800×900 画布，`map_grid_centers`）、ONNX 批量推理、空点/标记点/置信度投票、合法棋子与特殊规则后处理、提示遮罩处理（cv2 掩码 + 1/4 缩略中值背景）、整图奶油色掩码 `_cream_mask` 复用 | `recognize_piece_from_grid`（约 120–430）、`map_grid_centers`、`_cream_mask` / `_disc_center` / `_snap_edge_center`、`_mask_hint_overlay` |
| `chess/piece_recognizer.py` | ONNX Runtime 封装（16 类，80×80 输入）；**线程限流与关闭自旋的修复点** | `ChessPieceRecognizer.__init__`（8，SessionOptions 在 28–37）、`recognize_batch`（108） |
| `chess/processor.py` | 线程池/队列、识别结果处理、排序与 handler worker、向 checker/引擎分发；`_get_engine_move` 在分析所用局面上算中文着法，`MOVE_CODE` 的 `kwargs` 带 `is_red`、`auto_execute=True`、`board_array` 快照、`difficulty`、`think_ms`、`confirm_sec` 供自动走子校验/控速（旧 `request_alternative_move`「变招」已删）。**2026-12-29 新增**：时域投票确认帧 `VOTE_CONFIRM_FRAMES=3`；画面稳定度跟踪 `update_stability/get_stable_board_state/wait_for_board_stable/reset_stability`（`STABLE_MIN_FRAMES=3`、`STABLE_MIN_SEC=0.25`、`FORCE_SYNC_STABLE_SEC=1.0`、`FORCE_SYNC_MIN_FRAMES=5`）；跨帧非法风暴状态 `_ILLEGAL_STATE`（`reset_illegal_storm`，修复旧代码把状态放实例属性导致 `same_as_prev` 永不生效的问题）；`run_analysis` 先过稳定闸门 → 真实引擎优先 `engine.analyze_with_pace`（单次 MultiPV=3 搜索内到 600ms 调 plan 估难度/目标思考时长，到点 stop 取 bestmove；无该方法的测试替身回退旧 `probe_position`+`get_bestmove`）；代次作废用模块级共享 `next_analysis_seq`/`current_analysis_seq`；强制同步后传 `forced_sync=True`（更长稳定门槛 + `confirm_sec=1.0`） | `start_process_worker`、`_process_image`（`update_stability` 调用点）、`_handle_illegal_board`（强制同步）、`_get_engine_move`（`run_analysis` 内稳定闸门/探测/思考时间）、`_temporal_vote`、`wait_for_board_stable` |
| `chess/screenshot.py` | 截图采集管理：连续采集线程、重试线程、初始定位主流程（手动刷新 `manual_trigger/manually_capture_once` 已于 2026-12-28 删除） | `ChessCaptureManager.main_process_flow`（55）、`_continuous_capture_worker`（183） |
| `chess/checker.py` | 局面合法性、轮次（红黑）、走子校验、结算/将死/困毙判定、结算 latch（防止误读永久卡死） | 结算 latch 逻辑见提交 `06b70c0` |
| `chess/engine.py` | Pikafish UCI 封装：启动/保活/崩溃重启、思考预算换算 `resolve_go_command`（depth→2–8 s 基础预算；movetime 1–60 s）、`think_range_ms`（简单/困难上下限）、`describe_engine_budget`（UI tooltip，显示区间）、`probe_position`（0.6 s MultiPV=3 快速探测，返回 `{'lines','scores','gap'}`，异常/超时返回 `{}`）、`parse_multipv_scores`、`get_bestmove(..., movetime_ms=None)`（不传按配置换算，传了用本轮难度换算值）、FEN/着法解析、bestmove 回调、**`_position` 永远忽略 moves 只发裸 FEN**（根除非法着法致引擎 `CRITICAL ERROR: Illegal move` 退出）、**启动失败自愈判断** `_maybe_request_app_restart`（连续 `RESTART_AFTER_START_FAILURES=2` 次完整失败 + 曾成功过 + exe 存在 → 请求重启助手） | `_get_default_engine_path`、`start`、`_position`、`_maybe_request_app_restart`、`resolve_go_command`、`think_range_ms`、`probe_position`、`get_bestmove` |
| `chess/pace.py` | **人类化节奏刻度（2026-12-29 新增，纯计算）**：`count_pieces(board, fen)`、`phase_factor(pieces)`（开局 ≥28 子 0.25、23–27 子 0.70、残局 ≤9 子 0.8、其余 1.0）、`gap_to_difficulty(gap_cp, lines)`（分差 8→难度 1，260→0；唯一应着 0.03）、`estimate_difficulty(board, probe, is_red, fen)`、`adaptive_think_ms(engine_params, difficulty)`（基础预算 × `0.55 + 1.2×难度`，钳制 1200–9000 ms）、常量 `PROBE_MS=600`、`PROBE_MULTIPV=3`、`THINK_EASY_FACTOR=0.55`、`THINK_HARD_FACTOR=1.75` | `estimate_difficulty`、`adaptive_think_ms`、`gap_to_difficulty` |
| `chess/hash_checker.py` | 稳定帧/dHash 过滤（连续模式每帧入队，主要用于重试/手动路径） | `filter_stable_frame` |
| `chess/marker_detector.py` | 棋盘标记点（`.` 提示点等）检测 | — |
| `chess/border_detector.py` | 棋盘边框/直线检测（定位辅助，33 KB） | — |
| `chess/simulation.py` | 局面模拟/走子推演辅助 | — |
| `chess/message.py` / `message_bus.py` | 跨线程消息类型与发布订阅 | `MessageType` |
| `tools/utils.py` | 路径解析（`resource_path` / `app_data_path` / `app_cache_path`）、图像哈希（`compute_image_hash`：numpy 输入走 cv2 快速 dHash，PIL 输入走 imagehash）、numpy 类型转换、绘图工具 | 路径函数 9–155 行 |
| `tools/single_instance.py` | 单实例锁：Windows 命名 mutex（进程退出/崩溃自动释放），其它平台临时锁文件；`SingleInstanceLock`、`acquire_instance_lock` / `release_instance_lock`、`show_already_running_message` | `SingleInstanceLock.acquire/release` |
| `tools/restart_watchdog.py` | 独立看门狗进程（新增）：0.4 s 轮询 `restart_request.txt`；收到请求 → 等旧助手退出（最多 8 s，超时强杀）→ 删请求 → `spawn_new_app`（venv `pythonw`/`python` 交替、最多 4 次、每次观察 1.5 s，输出写 `logs/app_spawn.log`）→ 退出；无请求且助手消失即退出。日志 `%APPDATA%\ChessHelper\logs\watchdog.log` | `run_watchdog`、`spawn_new_app`、`_spawn_once`、`_python_candidates`、`is_process_alive/terminate_process` |
| `tests/` | 纯逻辑单元测试（unittest，**114 项**，离线约 3 s）：坐标映射、奶油色掩码/圆盘中心、哈希、引擎预算/`parse_multipv_scores`/`think_range_ms`（`test_engine_budget.py` 9 项）、配置合并、checker 合法走子/结算锁存退出（`test_checker.py`）、FEN 校验、单实例锁、自愈重启请求与冷却、看门狗循环/拉起重试、`_position` 忽略 moves、**自动走子 26 项**（`test_auto_player.py`：坐标/合法性/点击序列/去重/过期/遮挡/激活/重试/关闭/随机区间/等待期间持续复核与单帧抖动容忍/难度伸缩等待/confirm_sec 延长等待）、**节奏刻度 10 项**（`test_pace.py`：子数、阶段系数、分差→难度、开局封顶、中局难易对比、思考时间伸缩与钳制）、**处理器稳定闸门/重试节流/自适应思考/风暴转结算 15 项**（`test_processor.py`：无帧放行、连续帧+时长门槛、异局面不确认、画面变化重置计数、纳秒时间戳归一化、难度→思考时间、强制同步 `confirm_sec`、探测失败回退、重试节流 2 项、持续非法→结算 1 项） | `python -m unittest discover -s tests -t . -v` |
| `.github/workflows/ci.yml` | GitHub Actions：Windows runner 上 py_compile + 单元测试（仅装测试所需轻量依赖） | — |
| `tools/log_config.py` | 日志器封装（`log_viewer.py` 无引用，2026-12-28 删除） | — |
| `themes/` | `dark.qss` / `light.qss` / `theme_manager.py`（`toggle_theme()` 已删；界面无换肤入口，改主题只能改配置 `theme`） | — |
| `json/game_config.json` | 主配置（见 [`CONFIG.md`](./CONFIG.md)） | — |
| `models/` | JJ/TT ONNX 模型与类别映射 | — |
| `Pikafish/src/` | 引擎 exe + nnue（**不入库**，需自备，见 CONFIG §6） | — |
| `retrain/work/` | 棋子模型训练主流程脚本 + 训练笔记 `NOTES.md` + `eval_report.json`（诊断脚本/中间 onnx/截图已于 2026-12-28 清理，可从提交 `1c0a3b7` 找回） | 见 §8 |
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

### 4.4 窗口与屏幕诊断（诊断脚本已清理，按需从 git 历史取回）

2026-12-28 清理把 `retrain/work/` 里的诊断脚本（`enum_win2.py`、`screen_dpi.py`、`inspect_styles.py`、`bring_front.py`、`diag_*.py` 等 49 个）删除了，提交 `1c0a3b7` 里仍在。需要时按需恢复：

```powershell
# 恢复窗口枚举 / 物理全屏截图脚本（DPI-aware）
git checkout 1c0a3b7 -- retrain\work\enum_win2.py retrain\work\screen_dpi.py
.\.venv\Scripts\python.exe retrain\work\enum_win2.py    # 标题 / hwnd / 物理矩形
.\.venv\Scripts\python.exe retrain\work\screen_dpi.py   # 截全屏到 retrain\work\screen_phys.png
```

`retrain/work/` 目前保留：`NOTES.md`、`eval_report.json`、`collect.py`、`extract_offline.py`、`make_labels.py`、`train.py`、`eval_detail.py`、`accept_live.py`、`check_markers.py`、`parity_check.py`、`probe.py`（格线 xs/ys 与网格叠加图）、`replay_grid.py`、`zoom_sheet.py`、`zoom_win.py`。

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
  app\chess\piece_recognizer.py app\chess\board_locator.py app\chess\recognizer.py `
  app\chess\auto_player.py app\chess\processor.py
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
- JJ 当前模型是 2026-12 微调版 `app/models/jj_piece_model.onnx`（9,089,105 字节；237 标注样本 + 783 负样本，留出 236/237）；原 `retrain/backup/` 旧模型备份与 `retrain/work/` 中间 onnx 已于 2026-12-28 清理（需回滚时见上游仓库/训练笔记重训）。TT 仍是原始模型。
- 性能相关：ONNX Runtime SessionOptions 固定 `intra_op_num_threads=2`、`inter_op_num_threads=1`、关闭 intra/inter 自旋（`piece_recognizer.py:28-37`）；`app/main.py` 开头 `cv2.setNumThreads(2)`。原因见 §6。

### 5.4 轮次、结算与引擎

- `checker.py` 基于棋盘数组 + 走子历史做合法性与轮次判断；结算画面/异常遮挡有 latch，且「结算 latch 只在空棋盘触发、棋子数 ≥6 才释放」（提交 `06b70c0`），防止误读导致永久卡在「等待对弈」。
- 引擎路径与参数见 CONFIG §6 / §2.3。`goParam=depth` 会被换算成 2–8 秒 `movetime`（`engine.py::resolve_go_command`，depth 20 → 3 秒）；引擎进程崩溃自动重启一次；历史 FEN 不一致导致 Pikafish 静默挂死时退化为裸局面重试。
- 推荐结果通过 UI 文字（如「推荐走法：俥八进五」）与棋盘箭头展示；`board_display.py` 负责箭头动画。

### 5.5 助手窗口几何与持久化（2026-12-21 修复）

- `MainWindow.__init__` 用 `screen.availableGeometry().intersected(screen.geometry())` 计算可用区；默认客户区约 404×641 逻辑像素（精简按钮后 2026-12-28 冒烟实测窗口约 408×646），`setMinimumSize(380,460)`，**不再 `fixedSize`**，可自由拖边缩放；棋盘区 Expanding、stretch=1。
- 位置/大小存 `%APPDATA%\ChessHelper\window_state.json`（Qt `saveGeometry()` base64），启动恢复、关闭/退出保存；`_clamp_to_screen()` 保证至少 100 px 留在屏内；`moveEvent` 中把窗口顶部钳到可用区顶部，防止标题栏钻到 topmost 顶栏下面再也点不到。

### 5.6 定时清理重启（2026-12-21 新增）

- `context.auto_restart_minutes`（float，默认 30，`<=0` 关闭）持久化在 `game_config.json`。
- `MainWindow` 建一个单次 `QTimer`，到点 `_auto_restart()`：
  1. 用 `.venv\Scripts\python.exe -u <abspath(sys.argv[0])>` 以 `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` 拉起新实例，cwd=仓库根；
  2. 拉起失败只打印异常、不退出旧进程；
  3. 成功则 `on_exit()`（停线程、退引擎、存窗口状态与配置、`QApplication.quit()`）。
- 设计目的：长时间连续运行后内存/线程/句柄上涨，用周期换进程做「软清理」。30 分钟间隔曾用 0.4 分钟实测成功（2026-12-21 00:16）。

### 5.7 自动走子模式（2026-12-28 新增，默认关闭）

- **开关**：主窗口中间行「自动走子：关/开」按钮（`auto_play_btn`，checkable，`setObjectName("secondary")`），状态存 `context.auto_play`（`%APPDATA%\ChessHelper\game_config.json` 的 `auto_play`，默认 `false`，重启保留）。切换时顶部显示短句「自动走子已开启」/「自动走子已关闭」并写日志；关闭立即 `cancel_pending()`。
- **触发链路**：`processor._get_engine_move` 发布 `MessageType.MOVE_CODE`（`kwargs` 含 `is_red`、`auto_execute=True`、`board_array` 快照）→ `MainWindow.check_queue` 刷新箭头后调 `self.auto_player.submit(move, is_red, expected_board or self._latest_board_array, auto_execute)`。
- **`AutoPlayer.submit` 闸门**（任一不满足即返回 `False`，不产生点击）：`enabled`（用户开关）→ `_is_active()`（`MainWindow.is_running`）→ `auto_execute` 为真 → `validate_move_on_board`（起点非空、起点属于走子方、终点非己方棋子）→ 签名 `(board_signature(board), move, is_red)` 不等于 `_last_sig`（已成功执行过的推荐）也不等于 `_pending.signature`（排队中的同一推荐）。
- **后台线程 `auto-player` 的 `_handle_job`**：
  1. 按难度随机等待并持续复核：`_click_delay_range(difficulty)` 在「简单 `CLICK_DELAY 0.90–1.80 s` ↔ 困难 `CLICK_DELAY_HARD 2.00–3.50 s`」间线性插值，`_wait_before_click(board, low, high, confirm_sec)` 每 `VERIFY_INTERVAL_SEC` 采样 `board_provider()`：与推荐局面不一致且持续 `BOARD_CHANGE_CONFIRM_SEC=0.35 s` → 提前放弃（日志「自动走子放弃: 推荐 … 等待期间局面变化或识别不稳定」）；`confirm_sec>0`（强制同步后的推荐）时要求一致持续到 `confirm_sec`。通过后日志「自动走子: {move} 难度 X.XX 随机等待 X.XXs 后落子」；
  2. 每次尝试开头做局面校验：`board_provider()` 取当前识别局面，`boards_equal(current, job.board)` 不一致 → 日志「自动走子放弃: 推荐 … 已过期（局面已变化）」并放弃（用户手走了、对手走了、识别抖动都属此类）；
  3. 坐标：`region = _auto_play_board_region()`（优先 `capture_manager.board_locator.resolve_current_board_region()`，否则 `platform_detector` 当前窗口），`board_coords = context.board_coords`，`cell_to_screen` 换算两个点；region 缺失/坐标表不足 9×10 → 提示「自动走子: 无法定位棋盘」或「自动走子: 坐标换算失败」；
  4. `_ensure_target_visible((src, dst))`：`WindowsInputAPI` 可用且游戏标题非空时，先查 `foreground_title()` 与两点处最上层根窗口标题 `window_title_at`，都必须是游戏标题（`platform_detector.game_titles[platform]`：JJ=`["JJ象棋"]`、TT=`["天天象棋"]`，忽略大小写/首尾空格）才算通过；否则 `find_windows(titles)` + `activate_window(hwnd)`（`SW_RESTORE/SW_SHOW`→`SetForegroundWindow`，失败用 `AttachThreadInput` 借前台线程重试），等 `ACTIVATE_WAIT_SEC=0.25 s` 后复查；仍不通过 → 提示「自动走子: 游戏窗口不可用」。非 Windows 或标题表为空时直接放行；
  5. 取 `PynputClicker`（懒创建；失败提示「自动走子: 鼠标控制器不可用」）；记录 `get_position()` 原位 → 移动到起点、随机停留 `MOVE_SETTLE 0.06–0.14 s`、按下、随机按压 `CLICK_HOLD 0.04–0.09 s`、抬起 → 随机「起点→落点」间隔 `BETWEEN_CLICKS 0.22–0.62 s`（日志「自动走子: {move} 起点→落点随机间隔 X.XXs」）→ 同法点终点 → `RESTORE_DELAY_SEC=0.25 s` → 光标移回原位（`finally` 再保险移回一次）；
  6. `_wait_for_board_change(old_board)`：每 `VERIFY_INTERVAL_SEC=0.1 s` 查 `board_provider()`，`VERIFY_TIMEOUT_SEC=3.0 s` 内局面与点击前不同即成功 → `_last_sig = signature`、日志「自动走子: {move} 已点击执行（第 N 次尝试）」；否则「自动走子: 点击 {move} 后棋盘未变化（第 N 次尝试）」并按当前局面重新校验后重试，最多 `MAX_ATTEMPTS=2` 次；仍不行 → 提示「自动走子未生效,请检查窗口」。
- **退出/停止**：`on_stop` 调 `cancel_pending()`；`on_exit`/`closeEvent` 调 `shutdown()`（置 `_shutdown`、清队列、`join(1.5)`）；正在点击的那一次最多在下一轮校验退出。
- **失败提示**：界面顶部走 `message_bus.publish(Message(MessageType.STATUS, 短句))`（`update_text` 是 18pt 大字，放不下长句，故 `_fail(text, ui_text)` 日志写长句、界面用短句）；所有关键事件用 `app.tools.log_config.get_logger("app.chess.auto_player")` 写 INFO 日志、同时 `print`。
- **随机节奏（2026-12-29 00:18 新增，00:38 加长并按难度伸缩）**：`AutoPlayer(..., rng=None)` 可注入 `random.Random`；`_random_between(low, high)` / `_pause(low, high, label)` 在区间内随机取值（区间两端都为 0 时退化为固定值，测试即如此）；落子前等待按 `difficulty`（来自 `MOVE_CODE.kwargs`，由 `pace.estimate_difficulty` 算出）在简单/困难区间之间插值；`RESTORE_DELAY_SEC=0.25 s`、`ACTIVATE_WAIT_SEC=0.25 s`、`VERIFY_TIMEOUT_SEC=3.0 s` 仍固定。`board_provider`（`MainWindow._auto_play_latest_board`）优先返回 `processor.get_stable_board_state()` 的**新鲜原始识别画面**（不受 checker 是否接受影响；无帧时才退回 `_latest_board_array`）。
- **局限**：① 假定游戏是「点起点→点终点」；若只认拖拽需改 `_click` 序列；② 游戏窗口标题必须是平台标题之一，被微信合并成「微信」时 `blocked()` 恒为真且 `find_windows` 找不到 → 跳过并提示（与 §5.2 的识别打分兜底不同，自动走子不做「微信」泛标题匹配）；③ 点击期间鼠标会被移走再放回，期间不要抢鼠标。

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

### 6.4 2026-12-28 深夜：清理没用的内容 + 「自动走子」模式 + 界面精简（已提交 `0f126b5`）

用户要求「这个软件上有些没用的可以删了，还有可以再弄个新模式，就是自己下，不需要我下了，自己点」，并在询问里选了全部清理范围（调试残留、废弃旧代码/资源、界面按钮/菜单、重训中间文件、从没用过的按钮和功能）。

**清理（共删约 1174 个文件 / 116.4 MB；其中被 gitignore 的未入库文件不进提交）**
- 仓库根调试残留（`.gitignore` 已忽略）：`gui_*.log`、`gui_err*.log`、`gui_out*.log`、`cell_*.png`、`live_*.png`、`region_look.png`、`win_now.png`、`diag_left.py`（清理脚本跑时已不存在，合计 0 个）。
- `retrain/review/*.png` 1062 张旧标注截图（保留 `labels.json`、`manifest.json`）；整个 `retrain/backup/`（旧模型/类别映射备份与 `RESTORE.md`）；`retrain/work/` 除保留清单外全部（49+ 个 `diag_*.py`、`finetuned*.onnx(.data)`、`orig_before_finetune*.onnx`、`profile.txt`、截图、`winlist.txt`、`enum_win*.py` 等）。`retrain/` 由 117.2 MB 降到 **385 KB**。
- 项目内所有 `__pycache__`。
- 无引用资源/模块：`app/icon-chinachess.icns`（macOS 专用）、`app/images/pulldown_arrow.png`、`app/images/pulldown_arrow_black.png`、`app/tools/log_viewer.py`。
- 死代码：`processor.request_alternative_move()`（变招）、`board_display.BoardCanvas.next_board()` / `BoardDisplay.next_board()`、`screenshot.manual_trigger` / `manually_capture_once()`、`theme_manager.toggle_theme()`、`context.get_log_info()` 与 `analysis_mode` 字段/读写、`MainWindow` 里的 `show_settings_menu/toggle_continuous/toggle_timer/on_manual_capture/on_change_move/show_param_menu/on_param_selected/show_board_menu/on_change_board_bg/on_change_theme/_refresh_side_actions/on_side_selected/update_icons/show_game_menu/on_game_selected`、`ManualPositioner.start_positioning` 里的 `update_icons()` 调用。

**界面精简（`ui/main_window.py` 约 1558 → 1350 行）**
- 中间行：`开始`（`start_btn`，stretch 2）+ `自动走子：关/开`（`auto_play_btn`，checkable，objectName `secondary`）。
- 底行：`退出`、`定位`（`reposition_btn`，两点手动定位）、强度滑条 `param_slider`（QSlider，depth 13–54；左端 `快`=2 秒下限、右端 `强`=顶格 8 秒上限，拖动写回 `depth` 并强制 `goParam=depth`；不显示档位数字；tooltip 由 `describe_strength_slider` 显示方向语义与实际计时）。
- 删掉的控件/菜单：棋盘皮肤按钮与菜单、换边（侧锁）菜单、设置菜单（连续/定时/参数模式）、`manual_refresh`、`变招` 等；`__init__` 读到 `goParam != "depth"` 会自动改回 `depth` 并保存。
- 配置：`app/json/game_config.json` 去掉 `analysis_mode`，新增 `"auto_play": false`；`board_index/theme/side_lock` 无 UI 入口但保留兜底生效（见 CONFIG.md）。旧运行时配置里的 `analysis_mode` 被忽略，下次保存自然消失。

**自动走子**：实现与参数见 §5.7；`tests/test_auto_player.py` 19 项。
- 验证 1：`py_compile` 关键文件全部通过；`python -m unittest discover -s tests -t .` **78 项 OK**。
- 验证 2（离屏 UI 冒烟，`APPDATA` 指向临时目录）：中间行两按钮、底行三组控件正常；点「自动走子」后按钮文字变「自动走子：开」、顶层显示「自动走子已开启」、运行时配置写入 `auto_play: true` 且无 `analysis_mode`、参数标签 `20` 与 tooltip「depth 20 → 实际计时 3.0 秒（2–8 秒）」、窗口约 408×646。
- 验证 3（真实鼠标点击端到端，合成窗口）：临时 PySide6 窗口贴棋盘纹理 + 标题「JJ象棋」，放在物理 (601,280)–(1255,1079)，把 `cell_to_screen` 结果注入 `AutoPlayer`，真实 `pynput` 点击后窗口收到的两次 `mousePressEvent` 物理坐标 `(1112,853)`、`(928,853)` 与预期完全一致，棋盘变化被识别，`_fail` 未触发，`SELFTEST PASS`。**注意**：只验证了合成窗口上的点击与校验链路，未在真实 JJ 对局里实测（工具启动的实例不能持久，且不应替用户打真实对局）；首版失败原因是测试脚本在 Qt 主线程 `time.sleep` + 阻塞 `wait_idle` 卡住事件循环，改成非阻塞定时器轮询后通过。
- 局限：见 §5.7 末段与 §7 第 18 条。

### 6.5 2026-12-29 00:05–00:16 实局验证（自动走子首胜）+「裸 FEN 只分析锚点」回归修复

用户授权直接用其微信测试（`自由桌-免费场`，1000 铜钱/局）。助手由工具后台启动（`run_in_background`，stdout/stderr 重定向），用 `pynput` 点「免费场→报名/再来一局」，在真实对局中验证自动走子。共 4 局：

1. **第 1 局（超时负，-1000）**：助手还没启动完/未开始识别，首步倒计时（约 13 s）走完超时。该场「前几步」每步倒计时很短（13–29 s）。
2. **第 2 局（超时负，-1000）**：用户此时在 WorkBuddy 里打字，**WorkBuddy 窗口被激活后铺满全屏盖住 JJ 与助手** → mss 截到的全是对白/白底页面 → 识别「全空/非法将帅/画面异常」循环、棋盘显示为空，自动走子没有推荐可点 → 超时。教训：实局测试时其它窗口（含 WorkBuddy 自己）不能遮挡 JJ 窗口；测试前把 WorkBuddy/微信主窗口最小化。
3. **第 3 局（超时负，-1000）**：这一局暴露了 **`1c0a3b7`（裸 FEN）引入的真回归**：
   - 现象：自动走子成功点出第一着（砲 2 平 5），对手炮 5 进 4 后，日志 `着法转换失败(无效/非法): b7e7 on board_fen=...`，之后 20 余秒无推荐 → 超时负。
   - 根因：`engine._position` 已固定「忽略 `moves`、只发裸 FEN」，但 `processor._get_engine_move` 仍按旧设计在连续模式送 `engine_fen = context.base_fen`（锚点=开局）+ `moves=历史着法` → **引擎每一步都在分析开局局面**；第一着碰巧正确，之后返回的 b7e7 在真实棋盘上非法。
   - 修复：`_get_engine_move` 改为引擎只拿**当前局面**的完整裸 FEN——优先 `fen_str`（当前画面 FEN），否则用 `analysis_board` 现算，再退回 `base_fen`；`_fen_plausible` 校验当前 FEN；无当前 FEN（初始局面）时送 `convert_array_to_fen(checker.START_RED, True)` 的完整开局 FEN（`get_bestmove` 按 `is_red` 追加 `w/b`），不再用 `position startpos`（否则黑方行棋时引擎按红方算）；`get_bestmove(..., moves=None)`。
   - 测试：`tests/test_processor.py` 新增 `TestEnginePositionInput`（2 项：中局送当前 FEN 且 ≠ 锚点/开局；空 FEN 送完整开局 FEN 且 `use_startpos=False`），`unittest` 共 **80 项 OK**。
4. **第 4 局（修复后，胜，+2000）**：助手「棋盘定位成功(自动)」（自动检测坐标 (1733.0, 420.5, 675.0, 750.0)，窗口 (1695,85)-(2443,1447)），自动走子连续点出 15 着（`h9g7 g6g5 i9h9 b9c7 c6c5 c7d5 d5c3 c3e2 b7c7 c7c0 a9b9 h7h3 h3h1 h1d1 b9b1`），终局界面「胜」「+2000」，金币 1000→3000。

其它改动/观察：
- `tools/log_config.py`：`ENABLED_MODULES` 补上 `app.chess.auto_player`。此前自动走子的「已点击执行 / 未生效 / 游戏窗口不可用 / 忽略推荐」日志被模块过滤器吞掉，console 与日志文件都看不到（排查时只能靠棋盘截图反推）。
- 对局中 Windows「快速设置」浮层抢到前台时，`AutoPlayer._ensure_target_visible` 自动把 JJ 窗口拉回前台并成功点击（fg 由 `快速设置` 回到 `JJ象棋`）。
- 结算画面（小棋盘）期间助手进入结算状态并显示空盘；点「再来一局」后新局开头约 5–8 s 是过渡期（匹配成功/动画），助手短暂出现「非法局面」，随后靠强制同步/自动重定位恢复，实测恢复后能正常出着。
- 金币账：4000→3000→2000→1000→3000（净 -1000；3 负 1 胜，前三负分别因未就绪、WorkBuddy 遮挡、引擎锚点回归）。
- 胜利截图：`D://WorkBuddyData//docs//chess-auto-play-win-20261229.png`（工作区过程截图在 `D://WorkBuddyData//2026-12-26-00-33-17//_live//`，为临时文件）。

### 6.6 2026-12-29 00:18–00:33 随机落子节奏 + 免费场 2 胜 + 5000 场 1 负（识别抖动误判）

- **随机化（`app/chess/auto_player.py`）**：`AutoPlayer` 新增可注入 `rng`（默认 `random.Random()`）与 `_pause(low, high, label)`；每次动作区间内 `uniform` 取值：落子前等待 `CLICK_DELAY_MIN_SEC=0.35`–`CLICK_DELAY_MAX_SEC=1.40` s、起点→落点间隔 `BETWEEN_CLICKS_MIN_SEC=0.08`–`BETWEEN_CLICKS_MAX_SEC=0.30` s、移鼠停留 `MOVE_SETTLE 0.04–0.09` s、按下时长 `CLICK_HOLD 0.03–0.06` s。日志新增「自动走子: {move} 随机等待 X.XXs 后落子」「自动走子: {move} 起点→落点随机间隔 X.XXs」。测试新增 2 项（区间/随机性、流程首段等待在区间内），`unittest` 共 **82 项 OK**。
- **免费场 2 局（自动走子）**：两局均胜（报名费 1000、胜 +2000，净 +1000/局，金币 3000→4000→5000），自动落子 21 着与 25 着；实测落子前等待 0.37–1.40 s 不等（1.29/1.20/1.11/0.37/0.66/0.39/0.76/0.55/0.82/0.58/1.37/1.40/1.15/0.82/0.64…），起点→落点间隔 0.09–0.30 s 不等（0.19/0.15/0.28/0.16/0.21/0.25/0.09/0.20/0.30/0.12/0.26/0.27…）。第二局结尾结算切换时有一次「第 2 次尝试」（点击落在结算过渡画面，无副作用）。
- **5000 场 1 局（负，金币 5000→0，报名费 5000）**：00:30 开局，前 35 着左右正常（复盘曲线中局红优 +51）。00:31:45–00:31:52 最后 7 秒识别连续报「检测到多步变化 / 棋子N数量增加 / 非法移动：只有一个格子变化」并两次「强制同步」；00:31:45 的 FEN 把黑马误认在 d5（实际 g7），00:31:47 的 FEN 才恢复（黑马 g7、红兵 e5）。引擎给出 `b9a7`，助手 00:31:50 点击执行；对手随即 `f9f0` 车沉底配合 g7 马将死（结算界面标「列马车」），00:31:52 引擎在 `.../1RBAKrB2` 返回空招 `''`，00:31:56 进入结算「负」。**结论：不是超时（当时双方均剩 5 分多钟），不是随机延迟导致；是残局阶段识别抖动/错误 FEN 喂给引擎 + 强制同步后仍沿用旧局面推荐，导致误判致败**（待修，见 §10）。
- 失局截图：`D://WorkBuddyData//docs//chess-5000-loss-20261229.png`。

### 6.7 2026-12-29 00:38 起：人类化节奏（思考随难度变化、随机时间加长）+ 残局误判四层防护（已提交 `7625dea`）

**需求（用户原话）**：「你继续刚才的任务，还有你思考的时间都太短了，要模拟人下棋，简单的步子时间短难的步子长，还有这两个随机时间都要长」。

**A. 难度自适应思考时间（`app/chess/pace.py` + `engine.probe_position` + `processor._get_engine_move`）**
- 每步先 `probe_position(..., probe_ms=600, multipv=3)`：解析 `info ... multipv N score cp/mate` 得 `{'lines','scores','gap'}`（`parse_multipv_scores`），探测后立即把 MultiPV 恢复为 1；探测异常/超时返回 `{}` 不致命。
- `gap_to_difficulty(gap, lines)`：唯一候选 0.03；`clamp((260-gap)/252, 0, 1)`（gap=8→1，gap≥260→0）；`estimate_difficulty = 基础难度 × phase_factor`（≥28 子 0.25、23–27 子 0.70、≤9 子 0.8、其余 1.0），结果 [0.02, 0.97]。
- `adaptive_think_ms(params, d) = clamp(基础预算 × (0.55 + 1.2×d), 1200, 9000)`，基础预算仍由 `resolve_go_command` 算（depth 20 → 3000 ms）。默认 depth 20：d=0 → 1650 ms、d=0.5 → 3450 ms、d=1 → 5250 ms；`get_bestmove(..., movetime_ms=think_ms)` 用本轮显式时间。
- 真实 Pikafish 验证（00:45）：开局 FEN probe `{'lines': 3, 'scores': [31, 21, 29], 'gap': 10}`，探测耗时 0.60 s；中局 FEN `{'lines': 3, 'scores': [-466, -482, -470], 'gap': 16}`；随后 `get_bestmove` 按 `movetime_ms` 正常返回。tooltip 变为「depth 20 → 思考 1.6–5.2 秒（简单快、困难慢）」（离屏冒烟确认）。
- 日志：`节奏: 难度 0.34 → 思考 2.9s (probe lines=3, gap=10, forced_sync=False)`；`MOVE_CODE.kwargs` 新增 `difficulty`、`think_ms`、`confirm_sec`。

**B. 随机等待加长并按难度伸缩（`auto_player.py`）**
- 落子前等待：简单 0.90–1.80 s、困难 2.00–3.50 s（按 `difficulty` 线性插值，`_click_delay_range`）；提子→落点间隔 0.22–0.62 s；移鼠停留 0.06–0.14 s；按压 0.04–0.09 s。
- 体验估算（depth 20、含 0.6 s 探测 + 投票/闸门约 1 s）：开局步 ≈ 0.6+2.5+1.1~2.2+1.0 ≈ 5.2–6.3 s；中局困难步 ≈ 0.6+4.9+1.9~3.3+1.0 ≈ 8.4–9.8 s；强制同步后额外 +1 s 稳定门槛 ~10–11 s（始终低于开局 13 s 步时）。

**C. 残局误判四层防护（针对 §6.6 的 5000 场失局）**
1. **时域投票确认帧 2 → 3**（`VOTE_CONFIRM_FRAMES=3`，约 0.54 s @5.5fps）：2 帧动画过渡不再被锁存成新棋盘。
2. **引擎分析前稳定闸门**（`wait_for_board_stable`）：推荐所依据的局面必须连续稳定 ≥3 帧且 ≥0.42 s；强制同步后 ≥5 帧且 ≥1.0 s（`FORCE_SYNC_*`）；等待中若 `is_stale()` 立即放弃；超时则继续分析但记 WARNING（由自动走子端复核）。
3. **强制同步要求局面稳定够久**：修复了「`_last_illegal_array` / `_illegal_storm_start` 放在每帧新建的 `ChessProcess` 实例上、实际永远不生效」的问题（改存模块级 `_ILLEGAL_STATE`，有效状态经 `reset_illegal_storm()` 清空）；同一候选局面须连续稳定 `FORCE_SYNC_STABLE_SEC=1.0 s` 才允许强制同步（一直跳变时阈值 6 帧、>12 帧兜底，不永久卡死）；强制同步触发的分析带 `forced_sync=True` → 推荐 `confirm_sec=1.0`。
4. **自动走子等待期间持续复核**：`board_provider` 改用原始识别画面（`get_stable_board_state()`，哪怕 checker 仍卡在旧/错局面也能看出画面已恢复）；等待期间每 0.1 s 采样，与推荐局面不一致且持续 0.35 s 即放弃（单帧抖动不会误放弃）；`confirm_sec` 要求一致持续到该时长才点击。

**未解决/边界**：① 若某格识别被缓存锁成错误棋子并稳定存在数秒，上述稳定性检查无法分辨（需要识别层二次全量复核，后续待做）；② 探测+正式分析共两次引擎搜索，每步多约 0.6 s；③ 节奏参数已在 2026-12-29 01:06 起实局验证（见 §6.8）。

**验证**：`py_compile` 通过；`unittest` **107 项 OK**（+25：`test_pace.py` 10、`test_auto_player.py` +5、`test_processor.py` +7、`test_engine_budget.py` +3）；真实 Pikafish 探测/出招脚本通过；离屏 UI 冒烟通过（tooltip、按钮切「自动走子：开」、配置写 `auto_play: true`、`_auto_play_latest_board` 返回稳定画面）。

---

### 6.8 2026-12-29 01:06–01:15：真实 JJ 免费场复测（一胜）与实局 bug 修复（提交 `fdf2670`、`388f774`）

**复测条件**：用户授权继续在微信小程序 JJ 象棋「自由桌-免费场」实局验证；`pynput` 点 免费场/再来一局，助手由工具后台启动（日志 `_live3/help_run*.log`），每 2 s 截 JJ 窗口观察。金币 0 → 赢一局 +2000。期间「设置」窗口只占左侧、不遮 JJ（x 1695–2443）。

**对局 1（第 1 个测试实例，旧代码，负）**：开局（黑方）首着 `h7e7` 推荐后「自动走子跳过：棋盘被遮挡或游戏窗口无法置于前台」→ 未落子超时负。复盘发现：
- `WindowsInputAPI.activate_window` 第三级（AttachThreadInput 借前台线程队列）引用未导入的 `ctypes`，`NameError` 被吞，置前永远失败且无日志 → 重写 `activate_window`（① 直接 `SetForegroundWindow` → ② `_alt_tap()` 轻敲 Alt 后重试 → ③ `AttachThreadInput+BringWindowToTop+SetForegroundWindow`，最后用 `GetForegroundWindow()==hwnd` 验证）；`__init__` 补 `GetForegroundWindow.argtypes=[]`、`keybd_event.argtypes` 等；新增 `_block_reason(points)` 返回具体遮挡窗口标题，`_ensure_target_visible` 记「窗口校验未通过（原因），尝试把游戏窗口提到前台」/「已把游戏窗口提到前台」/ 失败 WARNING。
- 非法将帅风暴：连续帧每帧都 `request_retry_capture` → 重试线程 0.6 s/次 + `retry_queue` 无界积压、补拍旧帧回灌 → 日志刷屏。修复：`processor.request_retry_capture(reason)` 模块级节流 `RETRY_PUBLISH_GAP_SEC=1.5`；`screenshot._on_retry_capture` 合并队列中已有请求；`_handle_illegal_board` 日志节流 `ILLEGAL_LOG_GAP_SEC=1.0`（首 2 帧与之后每秒一次完整 WARNING，其余一行 DEBUG「非法状态(节流)」）。

**对局 2（新实例，黑方，胜 +2000）**：`help_run2.log`。关键日志：
- `自动走子: g6g5 难度 0.25 随机等待 1.29s 后落子` / `起点→落点随机间隔 0.62s` / `已点击执行（第 1 次尝试）`——窗口激活/点击链路正常；
- 开局 0.23–0.25 → 思考 2.5 s、等待 1.2–1.9 s；中局 0.56–0.70 → 思考 3.7–4.2 s、等待 1.6–2.8 s（`节奏: 难度 0.70 → 思考 4.2s (probe lines=3, gap=1)`）；
- 走子：g6g5 h9g7 c6c5 b9c7 g7f5 … e6f4（13:09 附近引擎有一次 `exit code=1` 崩溃，`_ensure_alive` 自动重启后继续出着，未致败）；01:10:13 我方取胜。
- 仍暴露的 bug：① 每步都 `局面稳定确认超时（3 帧 / 0.42s）`；② 胜利结算屏（终局棋盘缩小重绘 + 金色高亮）识别出缺将数组 → 空盘帧进入结算后，下一帧 `piece_count>=6` 又「棋子恢复，退出结算状态」→ 触发 `handle_locating_board_tasks()` 在结算屏误标定 `region=(1792,367,561,854)` → 非法将帅风暴无限循环（连续丢帧 200+，每 6 s 清缓存自救也无效）。

**修复（提交 `388f774`）**：
- **纳秒时间戳归一化**：连续截图/重试截图 `capture_time = time.time_ns()`，而 `update_stability` 与 `get_stable_board_state` 用 `time.time()` 秒 → `seconds` 为巨大负数，稳定闸门必超时（`fresh` 反而恒 True）。`update_stability` 现在 `if now > 1e12: now /= 1e9`。同一 bug 还存在于 `discard_before_timestamp = time.time()`（秒）与 `capture_time < context.discard_before_timestamp`（纳秒）比较 → 「丢弃过期帧」从未生效，三处改为 `time.time_ns()`。实局验证：修复后新实例全程无「稳定确认超时」WARNING。
- **结算锁存退出条件**（`checker.check_settlement`）：`in_settlement_screen` 时仅当 `piece_count>=6 且 king_count==1 且 general_count==1` 才退出（原只判 `piece_count>=6`）；胜利结算屏终局棋盘缺将 → 保持结算，不再误退出、不再触发 re-locate 误标定。
- **持久非法局面兜底**：`_handle_illegal_board` 中非法局面（`is_illegal_board`）连续持续 `ILLEGAL_BOARD_SETTLEMENT_SEC=3.0` s → 判定为结算/非对局画面：`checker.in_settlement_screen=True`、`consecutive_drops=0`、`reset_illegal_storm()`、`reset_stability()`、发布 `MOVE_TEXT("")` + `NON_GAME_SCREEN`，停止分析/重试直到将帅齐全的合法棋局出现（替换原「每 6 s 清缓存自救」）。
- 测试：`tests/test_checker.py::TestSettlementExit` 3 项（空盘进结算、胜利屏缺将保持结算、合法开局退出结算）；`tests/test_processor.py` 新增 2 项（`test_nanosecond_capture_timestamps_are_normalized`、`TestIllegalStormBecomesSettlement`）；`TestRetryThrottle` 2 项（`fdf2670`）。共 **114 项 OK**。

**修复后实局验证（`help_run3.log`，当前实例）**：启动时停在胜利结算屏 → 3 s 后 `非法局面持续超过3秒…判定为结算/非对局画面`，之后安静「保持结算画面状态」（无风暴、无重试）；点「再来一局」→ 匹配成功（本局为红方）→ `棋子恢复且将帅齐全，退出结算状态` → `Side Detection: … I am RED` → 首着 `h2e2 难度 0.25 随机等待 1.44s` / 间隔 0.39s → 连续 h0g2、b0c2、i0h0、c3c4、h0h6、a0a1、a1f1、g2f4、f4d5… 全部第 1 次尝试点击成功；点击/动画过渡偶发 1–2 帧「多步变化/棋子位置不合法」，下一帧即恢复，无持续非法状态；全程无稳定超时告警。

---

### 6.9 2026-12-29 01:15–01:50：实局三连败的根因链修复（标定锁存、引擎拒绝非法局面、后台重定位、弹窗抢焦点重试）（提交 `58f0810`、`6b70aa2`）

**背景**：01:20–01:39 的 `help_run5` 里连输三局，日志复盘定位到 4 个互相叠加的独立缺陷（不是棋力问题）：

1. **JJ 棋盘区域漂移 + 坏帧自锁**（`board_locator.py`）
   - 现象：残局/过渡帧时 `_detect_jj_grid` 霍夫检测漂移（`708x765@(1715,406)` → `712x765@top+10` → `728x854@top-40` → `739x765`），整盘识别错位 → 缺将/错位 → 识别风暴。
   - 修复：**标定锁存**（模块级 `_GRID_CALIBRATION`）：`_region_plausible(reg, win)`（纵横比 1.02–1.16、`fx∈[-0.02,0.12]`、`fy∈[0.15,0.35]`、`fw∈[0.80,1.02]`、`fh∈[0.45,0.66]`，实测可拒掉结算缩小棋盘 `1792,367,561,854` 与所有历史漂移值）；`_note_grid_detection` 需**连续两次**自检一致（同尺寸按窗口平移对齐，±6 px）才 `_lock_calibration`；`_calibrated_region_for(win)` 同尺寸只平移不重检、窗口尺寸变化自动失效重标；`resolve_current_board_region()` 优先用锁存；`_detect_jj_grid` 与锁存偏差 >12 px 直接拒绝。`help_run5` 全程区域稳定在 `1715,406,708,765` 未再漂移。
   - 测试：`tests/test_grid_guard.py` 11 项（合理性/锁存确认/平移/缩放重标/复用不重检）。

2. **Pikafish 对「非行棋方可直接吃将」的 FEN 直接退出（exit 1）→ 引擎重启风暴**（`processor.py`、`engine.py`）
   - 白盒验证（`_live3/test_engine_fen.py`）：手喂 `position fen rnbakabnr/9/9/p1p1p1p1p/9/9/P7P/2N1C2C1/9/1RBAKABNR w`、`.../1RcAKABNR w`（缺帅 + 红车/红帅直指黑将）时引擎打印 `info string CRITICAL ERROR: Command position fen ... failed. Reason: Unsupported position. King can be captured.` 后**进程直接退出**；同一 FEN 改黑方行棋（`... b`）不报错 → 是否触发取决于行棋方。
   - 实局链条：结算退出后同步重定位卡 23 s → 积压帧里识别出缺帅残缺盘面 → `_handle_illegal_board` 因非法变化类（`is_multi_step` 等）**强制同步**接受了这个盘面 → 送引擎 → 引擎退出重启 → 新帧还是残缺盘面 → 循环（01:24:47–01:25:02 十余次 exit=1）。
   - 修复：
     - `processor.opponent_king_attacked(board, by_red)`：车（第 1 子为车）、炮（第 2 子为炮）、马（含正确蹩马腿：`(±2,±1)` 马腿在 `(±1,dc)`、`(±1,±2)` 马腿在 `(dr,±1)`；首版写成了紧邻将帅→被单测抓到并已纠正）、兵/卒（正向 + 过河横吃）、将帅照面。
     - `_fen_plausible(fen, side_red=None)` 增加行棋方可吃将判定；`_get_engine_move` 传 `side_red=is_red`。
     - `_board_plausible_for_side(board)`：将帅各 1 且行棋方不能直接吃将；`_handle_illegal_board` 对 `board_impossible` 的盘面**禁止强制同步**（与 `is_illegal_board` 同样走「拒绝 + 重试」，3 s 后仍不成立转结算锁存）。
     - `ChessEngine`：`_is_unsupported_position_error(lines)`（含 `CRITICAL ERROR` 或 `Unsupported position`）；`_rejected_fens`（上限 128，满了清空）记住被拒 FEN；`get_bestmove`/`probe_position` 命中即直接返回空，不再让引擎重启。
   - 测试：`tests/test_position_safety.py` 20 项（车/炮/马腿/兵卒/照面/缺将/结构校验、`_board_plausible_for_side`、引擎识别+记忆+跳过+探测）。

3. **同步自动定位冻结整条流水线 22 秒**（`board_locator.schedule_board_relocate`）
   - 现象：结算退出后 `handle_locating_board_tasks()` 在识别线程里同步跑霍夫圆（2× 放大），01:24:04–01:24:27 日志全停、连续截图停摆，新局直接超时判负。
   - 修复：`schedule_board_relocate(reason, min_interval=8.0)` 后台线程执行，`_RELOCATE_LOCK` 防并发 + `last_start` 频率限制；JJ 已有锁存标定（`_calibrated_region_for`）直接跳过；失败复位 `running`。`processor` 两处（结算退出、空盘/结算 20 s）改调用它。
   - 测试：`test_grid_guard.py::TestScheduleBoardRelocate` 5 项（后台执行+节流、防并发、JJ 锁存跳过、无锁存执行、异常复位）。

4. **外部程序周期性抢前台/盖住棋盘 → 自动走子直接放弃**（`auto_player.py`）
   - 现象：`rustdesk.exe` 常驻，`RustDesk - Connection Manager` 窗口 `(1995,0,2520,857)` 约每分钟弹出并抢前台（只是连 `10.255.255.1:21116` 超时重试，无远程连接）；01:33:53 出现前台 `Microsoft To Do`，`_ensure_target_visible` 单次置前失败即 `自动走子跳过：棋盘被遮挡或游戏窗口无法置于前台` → 未落子超时。弹窗遮住棋盘右上时识别出缺将（`MARKER_MISSING k=1 K=0`）→ 非法风暴 → 结算误判。
   - 修复：`_ensure_target_visible` 改为在 `VISIBLE_RETRY_TIMEOUT_SEC=2.6 s` 内每 `VISIBLE_RETRY_INTERVAL_SEC=0.35 s` 重试（`_block_reason` + `activate_window`，每次 `ACTIVATE_WAIT_SEC=0.25 s`）；只有校验通过才返回 True 并点击，超时则失败并提示（日志「已把游戏窗口提到前台（重试 N 次后恢复）」/「仍无法把游戏窗口置前（…，已尝试 N 次）」）；重试期间自动走子被关闭立即退出。
   - 测试：`test_auto_player.py` +3 项（两次失败第三次成功正常点击并落子、持续遮挡重试后放弃且零点击、重试中被关闭立即停止）。

5. **残留风暴时间戳误判新局为结算**（`processor.py`，`6b70aa2`）
   - 现象（`help_run6` 01:44:40）：启动时停在结算屏，`MARKER_MISSING` 丢帧循环 30 余秒期间 `storm_start` 保持旧值；点「再来一局」后第一帧残缺盘面（`棋子P在位置(3,3)不合法`）一来就满足 `now - storm_start > 3 s`，误判结算并多发一次 `NON_GAME_SCREEN`，白卡约 4 秒（随后自动退出结算并正常开局）。
   - 修复：`_ILLEGAL_STATE` 增加 `last_seen`，`_handle_illegal_board` 若距上一帧非法 > `ILLEGAL_STORM_GAP_SEC=1.5 s` 则视为新风暴（清零 `prev/same_since/storm_start`）；`reset_illegal_storm()` 同步清 `last_seen`。
   - 测试：`test_processor.py` +1 项（跨 30 s 丢帧的旧时间戳不触发结算；同候选持续 >3 s 仍正常锁存）。

**测试**：`py_compile` 通过；`unittest` **155 项 OK**（114 → 125 → 154 → 155）。

**修复后实局验证（`help_run6.log`，01:43:48 启动新版）**：
- 启动时位于结算屏（`检测到缩小棋盘（游戏结算界面）`，复用已保存区域 `(1715,406,708,765)`，全程未漂移）；点「再来一局」→ `Side Detection: Detected Red King at top -> I am BLACK`；开局的旧风暴误判见上条 5（已修，`6b70aa2`）。
- **4 局全胜（连胜）**：对局 1（黑，01:44:44–01:52:20）、对局 2（黑，01:52:37–01:56:20）、对局 3（红，01:57:52–02:00:25）、对局 4（黑，02:01:00–02:08:04）；每局结算屏显示「胜 … +2000」。四局间均由工具 `pynput` 点结算屏「再来一局」继续（坐标随画面 `(2106,1310)` 或 `(2065,1255)`，按钮位置在不同结算屏略有变化，均命中）。
- 对局期间统计（01:44:40 之后）：**自动走子点击 82 次全部「第 1 次尝试」成功**，0 次未生效/重试；3 次「自动走子放弃: 推荐 … 等待期间局面变化或识别不稳定」（均为强制同步后瞬时双推荐/动画过渡，安全放弃）；0 次「自动走子跳过：棋盘被遮挡」。
- 节奏实测：难度 0.02–0.97（n=90）；思考 1.7–5.1 s（简单档 58 步 1.70–2.50 s、中等 20 步 3.20–4.20 s、困难 12 步 4.50–5.10 s）；随机等待 1.01–3.29 s（简单 52 步 1.01–2.18、中等 19 步 1.44–2.78、困难 11 步 2.01–3.29，均值 1.89）；提子→落点间隔 0.23–0.62 s（均值 0.40）。
- 引擎 `exit code=None` 共 **5 次**，全部是**新开局过渡帧的残缺 FEN** 在 `probe_position` 被引擎拒绝（01:52:38 结算过渡 1 次；01:52:48 对局 2 开局、01:58:02 对局 3 开局、02:01:06 对局 4 开局各 1–2 次），随后 `_remember_rejected_fen` 记忆 + `get_bestmove` 跳过（「跳过已知被引擎拒绝的非法局面」共 5 次）→ 立即恢复出招，**无一次重启风暴**（旧版同类场景十余次连续退出）。新局首步会因该过渡帧多耗约 1–3 s，随后正常。
- 终局/中途均出现过的「检测到巨大变化」+ 短暂 `非法将帅数量 0 个` 帧：被 `_board_plausible_for_side` 拒绝强制同步（`拒绝强制同步(非法局面)`），下一稳定帧恢复；未再出现残缺盘面进入分析。
- 用 `popwatch.py` 观察外部窗口：`RustDesk - Connection Manager` 仍周期性出现，但对局期间未再触发窗口校验失败。

**最新代码重启验证（`help_run7.log`，02:09:52 启动，含 `6b70aa2`）**：启动在结算屏 → 02:10:04 `判定为结算/非对局画面` 后稳定「保持结算画面状态」；02:10:30 点「再来一局」→ 02:10:35 `退出结算状态` → 02:10:37 直接 `节奏: 难度 0.25 → 思考 2.5s (probe lines=3, gap=3)` → `b2e2` 第 1 次尝试成功；**无开局误判结算、无稳定超时、无引擎拒绝**（`6b70aa2` 生效，新局起步干净）。对局 5（红方，02:10:33–02:18:2x）：25 次自动走子点击全部「第 1 次尝试」成功，1 次终局过渡期安全放弃（`推荐 i8g9 等待期间局面变化或识别不稳定`），0 次引擎退出/拒绝/遮挡跳过，**胜 +2000**。本轮实局合计 **5 连胜**。

**仍存局限**：① 外部弹窗（RustDesk 等）若持续遮挡超过 2.6 s，仍会放弃当前这一步（不会误点，但可能超时）；未改动/未关闭用户任何外部程序。② 非空结算屏在「尚未进入过结算锁存」时只表现为 `MARKER_MISSING` 丢帧循环（不刷屏、不崩，但 20 s 一次「空盘/结算」告警并后台尝试重定位——JJ 有锁存时直接跳过）；进入过结算锁存后能稳定保持。③ 每次新开局的首个过渡帧仍可能被强制同步成残缺 FEN → 引擎 `probe` 拒绝 1 次并重启（约 1–3 s，已记忆跳过，不再风暴）；若想让新局首步更干净，可考虑「`forced_sync` 下稳定闸门超时即放弃分析」而不是继续分析（当前设计是继续 + 自动走子复核）。④ 自动走子/游戏规则合规性仍由用户判断。

### 6.10 2026-12-29 02:10–03:35：无人值守自动续局（点击「再来一局」）+ 跨线程死锁修复 + 兵卒位置校验 + 小程序渲染卡死排障（提交 `4e7cd4e`、`1c12476`、`7971909`）

**需求**：用户要求「不需要你这样 AI 也能运转」——助手自动开局、走子、结算后自己点「再来一局」、长跑稳定。实现后连打多局无人值守。

1. **自动续局 `app/chess/auto_rematch.py`**（`4e7cd4e`、`1c12476`）
   - 触发不依赖处理器结算锁存（结算屏常只有 `MARKER_MISSING` 丢帧、未必有 `NON_GAME_SCREEN`）：后台线程每 1 s 截取游戏窗口内容，用模板 `app/images/rematch_button.png`（302×102，取自实局结算屏 `(226,1130)-(528,1232)`）做灰度 `cv2.matchTemplate(TM_CCOEFF_NORMED)`，阈值 `MATCH_THRESHOLD=0.80`，模板按「窗口宽/748」缩放；命中即认为「再来一局」可见。
   - 判定与频率：按钮连续可见 `CONFIRM_SEC=2.0 s` 才点；`CLICK_COOLDOWN_SEC=10`，前 `MAX_CLICKS_PER_SETTLEMENT=4` 次快试，之后 `SLOW_RETRY_SEC=20 s` 一次；按钮消失 `RESET_AFTER_ABSENT_SEC=3 s` 后计数清零。点击复用 `WindowsInputAPI`：点击前校验点位最上层窗口属于游戏窗口（被遮挡则 `VISIBLE_RETRY_TIMEOUT_SEC=2.6 s` 内每 0.35 s 重试置前，仍失败不点击）。
   - 接线（`app/ui/main_window.py`）：`self.rematch = RematchController(...)` + `_rematch_thread`（daemon）；`check_queue` 收到 `CHANGE`/`PIECES` 时调 `note_game_active()`；`on_stop` 调 `reset()`；`on_exit`/`closeEvent` 置停止事件。日志白名单加 `app.chess.auto_rematch`（`app/tools/log_config.py`）。
   - 日志关键字：`自动续局: 发现「再来一局」按钮，画面稳定后自动点击`、`自动续局: 已点击「再来一局」 位置=(px,py) 匹配度=0.xx (第 N 次)`、`自动续局: 新对局已开始（此前共点击 N 次）`、`自动续局: 「再来一局」按钮已消失，重置续局尝试计数（此前 N 次）`、`自动续局: 窗口内未发现「再来一局」按钮（对局中/匹配中/等待画面变化）`（debug 节流）、`自动续局: 未找到游戏窗口，稍后重试`（debug 节流）。
   - 测试 `tests/test_auto_rematch.py` 17 项（模板定位 4、控制器行为 12、并发回归 1）。
2. **跨线程死锁修复**（`1c12476`）
   - 现象（run9 02:26）：进程冻结、日志停在 `Engine Analysis Done`、CPU 不涨；`py-spy dump` 显示主线程卡在 `note_game_active` 等锁，`auto-rematch` 线程持锁调 `win32gui.EnumWindows/GetWindowText`（跨线程向本进程 Qt 窗口发 `WM_GETTEXT`）→ 全进程静止。
   - 修复：`RematchController.tick` 只在极短内存临界区内改状态，所有 Windows I/O/截图/匹配/点击都在锁外；用 `_epoch` 标记 I/O 期间是否被 `note_game_active()/reset()`，过期则放弃本次点击；`note_game_active` 用 `acquire(blocking=False)`，拿不到锁就置 `_reset_pending` 由 tick 自处理。
3. **兵卒位置校验**（`7971909`，`app/chess/processor.py`）
   - run10 新开局过渡帧出现黑卒在奇数列（`p1pp2p1p`、`P1P2PP1P`、`p1pp4p`）→ Pikafish 打印 `CRITICAL ERROR: Command position fen ... failed. Reason: Unsupported position . BLACK pawn(s) on invalid positions.` 后退出。
   - 新增 `pawn_positions_valid(board)`：黑卒 `i<3` 或 `(i<=4 and j%2==1)` 不合法；红兵 `i>6` 或 `(i>=5 and j%2==1)` 不合法；`_fen_plausible` 在解析 board 后调用。`tests/test_position_safety.py` 新增 `TestPawnPositions` 2 项。run11 修复后 0 次引擎拒绝退出。
4. **无人值守实局验证（run10 02:26–02:59，`_live4/help_run10.log`）**
   - 02:29:11 启动后自动在结算屏点「再来一局」→ 新局自动开始 → 走子 → 结算 … 共 8 次结算自动点击（02:32:41、02:36:04、02:42:05、02:45:31、02:49:57、02:53:34、02:58:22 等，匹配度 0.95–0.99），每次点后 2–5 s 内 `新对局已开始（此前共点击 N 次）`；期间自动走子点击 112+ 次，0 次「仍无法置前」/放弃点击；02:59:09 触发 30 分钟定时重启（见第 5 条）中断。
5. **30 分钟定时重启在工具启动的实例上会「杀进程但拉不起来」**
   - 02:59:09 run10 日志 `自动重启(定时清理)：已通知看门狗拉起新进程，旧进程退出` → `%APPDATA%\ChessHelper\logs\watchdog.log` 记录 4 次 `spawned app exited early ... exit=5`（工具沙盒假象，§6.3.2）。结果：助手进程消失、JJ 停在桌面（对方超时判负结算屏，金币 12000）。
   - 处理：运行时 `game_config.json` 临时把 `auto_restart_minutes` 由 30.0 改为 0（原文件备份 `_live4/config_backup_0259.json`）；**收尾需还原为 30**。用户自己双击桌面「象棋助手」启动的实例不受此限。
6. **小程序渲染卡死事件与恢复**（03:01–03:17，run11）
   - 现象：run11（03:01:35 启动）停在超时判负结算屏，03:01:37–03:10:12 自动续局点击「再来一局」21 次（匹配度 0.95–1.00、坐标 (2072,1266) 在按钮正中）画面无任何变化；之后自动续局每 20 s 慢速重试（第 6–21 次）依旧无效，`checker` 一直「保持结算画面状态」。
   - 排查结论：窗口 hwnd 存在、点位最上层确是 JJ 窗口、DPI 感知点击/慢速 `mouse_event` 均试过；点标题栏「最小化」有效（原生非客户区正常）；全屏无遮挡弹窗；`WeChatAppEx` 进程 2876/3824 CPU 持续 ~65% 单核 → **小程序渲染进程主线程卡死**（页面、分享/胶囊按钮全部不响应）。属游戏/微信侧状态（疑似超时判负后点击「再来一局」触发），与助手无关，但助手没有自愈手段，只能重开小程序。
   - 恢复步骤（自动化已验证，用 `_live4/tap.py`/`dpi_click` 的 DPI 感知点击 + `SetWindowPos`）：
     1) `PostMessage(hwnd, WM_CLOSE)` 关闭卡死的小程序窗口（不能杀微信进程）；
     2) 恢复微信主窗（`ShowWindow(SW_RESTORE)`）→ 若主窗不可见用桌面微信图标打开 → 左侧 发现（指南针图标）→ 小程序 → 点「JJ象棋」；
     3) **新开的窗口默认带左侧「微信游戏侧栏」（福利/朋友/广告），窗口宽 1479 物理像素**；助手连续区域会按整窗宽算成 `left=1002,width=1398` → 全空识别。点侧栏左上「→|」折叠侧栏（窗口变 757 宽），再 `SetWindowPos(hwnd, 0, 1695, 85, 748, 1362, SWP_NOZORDER|SWP_NOACTIVATE)` 对齐原几何。
     4) 若重开停在牌桌（「再来一局 20金币」或不带价格的「再来一局」），点左下「↩」回大厅：象棋 → 自由桌 → 免费场；匹配成功即开局（其间若超时会自动判负扣 1000 金币）。run11 在窗口对齐后 `棋盘定位成功(自动)`、连续区域回到 `1715,406,708,765`，自动恢复走子，无需重启助手。
   - 之后 run11 连打三局：第 1 局 03:17:32 点「再来一局」开局（红，03:23:35 结算，本局结果未记录）；第 2 局 03:23:37 点（匹配度 0.94）→ 黑方 → 03:33:46 结算点（0.97）→ 第 3 局 03:33:48 开局（红，`新对局已开始（此前共点击 1 次）`）。三局间自动续局全部一次成功、无卡死、0 次引擎拒绝。
7. **测试**：`unittest` **174 项 OK**（155 → +17 auto_rematch → +2 pawn）。
8. **另记**：工具启动的 Qt 进程日志出现 `Screen size: 1440x960` / `Window size: 408x646`（逻辑像素），助手窗口变小但点击链路正常（`main.py` 已 DPI 感知）；用 pynput 写临时脚本点击物理坐标前必须 `ctypes.windll.shcore.SetProcessDpiAwareness(2)`，否则鼠标跑到 0.5714 倍坐标（`_live4/click.py` 曾踩坑）。

---

### 6.11 2026-12-29 08:16–11:35：长跑复盘 + 切到排位赛 10 分钟场 + 关闭「快速升级」弹窗（提交 `110d5f1`）

1. **长跑复盘（run11，03:01–08:16）**：03:17–05:04 正常连打 16 局（金币打到 29000，含最后一胜 +2000）；**05:04 那局结算后 JJ 弹出「比赛已经结束，点击“确定”返回大厅。」全屏提示**，遮罩吞掉「再来一局」点击，自动续局仍每 20 s 点一次、空点 545 次直到 08:16 被手动停掉（`help_run11.log` 15 MB）。用户明确：**这类「确定/回大厅」弹框由用户自己接管**，程序只负责「再来一局」。
2. **用户要求改打「排位赛 10 分钟场」**（「不是 5000 局，是打 5000 场」→ 后说「d排位赛10f分钟场」「打」）：
   - 排位赛入口：大厅/自由桌页面底部标签「排位」→ 弹窗「今日在线时长已达5小时」「开局好礼」「广告试玩22秒」逐个点掉（知道了/领取/关闭+放弃）→ 点「10分钟」→ 匹配成功。
   - 排位赛结算屏与自由桌同构，绿色「再来一局」在 **屏幕 (2072,1309)**（比自由桌的 (2072,1266) 低 43 px，模板匹配自动适配，匹配度 0.96–0.99）；**赢棋后**会额外弹「快速升级（看视频可获得额外分数 +1★ 领取 每日限5次）」全屏遮罩 —— 此时「再来一局」仍能匹配到（0.97）但点了完全没反应（实测 7 次无效）；正确做法是点弹窗右上角 **X（物理坐标 (2348,586)）**，关掉后「再来一局」立刻生效。
3. **修复（`110d5f1`，`app/chess/auto_rematch.py`）**
   - 新增模板 `app/images/ranked_upgrade_popup.png`（526×63，取自 11:00 实局结算屏「快速升级」金色横幅，验证：弹窗屏 1.00，无弹窗 0.36）。
   - `RematchController.tick` 每轮同一张截图额外匹配弹窗模板（阈值 `POPUP_MATCH_THRESHOLD=0.80`）；弹窗连续出现 `POPUP_CONFIRM_SEC=0.8 s` 后，点击「弹窗模板中心 + `POPUP_CLOSE_OFFSET=(283, -12.5)`（× scale）」，即 X 中心；`POPUP_CLICK_COOLDOWN_SEC=4.0`；关掉弹窗后 `_next_click_at=0` 允许立即点「再来一局」（不必等 20 s 慢速重试）；弹窗在时绝不点被遮罩吞掉的「再来一局」。弹窗模板缺失时自动退化为原逻辑。
   - 状态字段 `_popup_seen_since` / `_popup_next_click_at`，`_reset_locked` 一并清零；日志：`自动续局: 发现「快速升级」弹窗（看视频升级），准备点击右上角关闭`、`自动续局: 已点击关闭「快速升级」弹窗 位置=(px,py) 匹配度=0.xx`。
   - 测试 `tests/test_auto_rematch.py` +3 项（弹窗先关再点再来一局、弹窗在时不点再来一局且冷却内只关一次、弹窗模板缺失退化）→ 自动续局 20 项，**全套 177 项 OK**。
4. **实局监控（run13，11:03 用新代码重启接管）**
   - 11:05:52、11:11:30、11:19:36、11:24:30、11:26:28、11:29:49 共 6 次排位赛结算 → 全部**首次点击**命中（匹配度 0.89–0.98），点后 2–7 s 内新局开始，无卡死、无引擎拒绝；11:24 那局结束时处理器按 `非法局面持续超过3秒 → 判定为结算` 正常过渡。
   - 11:03 重启后 `[continuous] region` 从 `1715,406,708,765` 变为 `1704,417,727,755`（排位赛棋盘略大，`board_locator` 自动重标定，正常）。
   - 截至 11:35 未再遇到「快速升级」弹窗（可能每日限次或仅部分胜局触发），弹窗关闭的坐标与时机已由 11:01 手动点 X 验证 + 单测覆盖。
5. **运行时注意**：工具后台启动的实例仍需把 `auto_restart_minutes` 临时设 0（§6.10-5）；收尾时恢复 30。

---

### 6.12 2026-12-29 11:55–12:05：排位赛升段「段位提升」整屏页卡住 4 分钟（提交 `5463785`）

1. **现象**：11:36:21 与 11:59:06 两次赢棋结算后，画面变成「段位提升」整屏页（金色徽章 + 总对局数/胜率，只有左下角一个返回箭头），**没有「再来一局」按钮**；`auto_rematch` 每 10 s 只报「未发现按钮」，处理器卡在「保持结算画面状态」，各卡约 4 分钟。11:40 由用户手动返回、12:00 由我点左下角箭头 (1767,1377) 才恢复；点返回后回到普通结算屏（含「再来一局」(2072,1309)），自动续局立即命中（12:00:43，0.98）→ 12:00:50 开新局（执黑）。
2. **修复（`5463785`）**：`app/chess/auto_rematch.py`
   - 新增模板 `app/images/ranked_promotion.png`（450×150，「段位提升」标题条；实局验证：段位提升页 1.00，其他画面 ≤0.57）。
   - `tick` 每轮同时匹配（`PROMO_MATCH_THRESHOLD=0.80`）；连续出现 `PROMO_CONFIRM_SEC=1.0 s` 后点击「模板中心 + `PROMO_CLICK_OFFSET=(-308, 1152)`（× scale）」（748 宽窗口 → 屏幕 (1767,1377)，已实点验证）；`PROMO_CLICK_COOLDOWN_SEC=5.0`；点后 `_next_click_at=0`，回到结算屏时立即允许点「再来一局」。段位提升页在时不会去点不存在的「再来一局」；模板缺失时退化原逻辑。
   - 状态 `_promo_seen_since` / `_promo_next_click_at`，`_reset_locked` 清零；日志 `自动续局: 发现「段位提升」页面（升段结算），准备点击左下角返回`、`自动续局: 已点击「段位提升」返回按钮 位置=(px,py) 匹配度=0.xx`。
   - 测试 `tests/test_auto_rematch.py` +3（返回箭头→回结算屏→再来一局全流程、段位页只点一次返回不误点再来一局、模板缺失退化）→ 自动续局 23 项，**全套 180 项 OK**。
3. **实局**：12:04:26 起 run14（工具后台启动，含新代码）接管进行中的对局，12:04:48 自动走子 g0g1 第 1 次尝试命中。
4. 注：用户 12:01 先说「胜率控制在合理区间，100% 太高了」，随即改口「算了，你不要管胜率问题」——**未做胜率控制**；以后若要做，可在「某局是否放水」层面加开关再实现。

---

### 6.13 2026-12-29 16:35–12-30 09:12：排位赛 10 分钟场整夜长跑（run15–run17，无代码改动）

1. **run15（16:35:15–23:16，新窗口 hwnd 329430，位置 (1466,136) 757×1369）**：1h37m 内 12 次自动续局全部命中（0.96–0.98）；18:49:36 前累计 18 次续局全部命中。**18:50:52 起 WorkBuddy 窗口全屏盖住 JJ 窗口**，助手（mss 截屏幕物理区域）看到白屏，进入「空棋盘/结算 → 未发现再来一局」空转 4.5 h，游戏超时回大厅。→ **教训：任何窗口盖住 JJ 窗口都会让助手空转；整夜挂机应把 JJ 窗口置顶（`SetWindowPos(HWND_TOPMOST)`）**。
2. **run16（23:18:31–00:04:07）**：5 次续局全部首次命中（0.94–0.99，位置 (1847,1366)），147 次落子，0 错误。00:02:38 JJ 窗口被最小化 → 助手正常停止退出（exit 0）。
3. **run17（00:55:20–09:11:50，8 h 16 m 整夜）**：**86 次自动续局（84 次首次命中，2 次第 2 次命中；匹配度 0.89–0.99）→ 连续 87 局**；1822 次落子；**0 ERROR / 0 Traceback**；5 次「自动走子未生效」（00:56:58 因 WorkBuddy 抢前台、01:07:48 窗口移动瞬间、01:36:53、01:45:22、02:31:10）均 <1 分钟自愈。
   - 「快速升级」弹窗自动关闭 **3 次**（位置 (2126,639)，匹配度 0.94）；「段位提升」页自动返回 **2 次**（03:03、06:10；位置 (1814,1436)，匹配度 0.98）→ §6.11/§6.12 两处新逻辑首次在实局多次生效。
   - 约 01:07 用户把 JJ 窗口移到 (1741,129)（宽高不变 757×1369）：日志 `棋盘定位成功(窗口移动)` 自动重标定，续局按钮位置随之变为 (2122,1360)，之后 84 次全部命中；无需人工干预。
   - 夜间每 30 分钟巡检（WorkBuddy 定时任务查看截图/启停命令）期间，WorkBuddy 抢前台 59 次，助手 `_ensure_target_visible` 自动把游戏窗口提到前台后继续，无一失手。
4. **操作要点**：整夜挂机前先用 Win32 把 JJ 窗口 `HWND_TOPMOST` 置顶并复位到固定位置（脚本 `front2.py --topmost`，临时工具，已随 `_live4` 清理）；工具后台启动的实例仍保持 `auto_restart_minutes=0`，收尾时已还原为 30。日志归档：`D:\WorkBuddyData\archive\chess_run17_20261230.log`（28 MB）。

---

### 6.14 2026-12-30 晚：把外部 30 分钟巡检装进 app（巡查按钮 + 自愈阶梯 + Kimi 兜底 + 余额显示）

**背景**：12-30 白天靠 WorkBuddy 外部 30 分钟巡检维持 run19（09:29–18:42，9 h 13 m，1900 次落子、66 次自动续局、0 ERROR/Traceback）。10:39 结算后 JJ 弹出全屏「比赛已经结束，点击“确定”返回大厅」遮住棋盘，助手空转约 22 分钟（全是 MARKER_MISSING）；11:01 外部巡检截图发现 → 点「确定」回大厅 → 点「10分钟」→ 重启助手才恢复。用户要求：把这类巡查工作装进 app，在「自动走子」旁加「巡查」按钮，要求可靠且经济（先看棋子有没有连续变化，长时间没变化才分析原因；实在不行才用 Kimi；仍不行把问题提交 WorkBuddy 修；最终目标是少用 Kimi、大部分问题程序解决），并把 Kimi 余额显示在 app 上。

**实现（`app/chess/patrol.py`，本地提交 `1c3f7ae`，**未推送**）**
1. **按钮与配置**：中间按钮行新增 `巡查：关/开`（可勾选，持久化运行时配置 `auto_patrol`，默认关；需同时开启「自动走子」才生效）。**右键巡查按钮**可改巡查间隔（预设 30/60/120/300 秒或自定义 10–3600 秒，持久化 `patrol_interval_sec`，默认 75 s）；其余阈值按它推导：L2=2×、Kimi=3.2×（至少 +30s）、强制 Kimi=+max(30,间隔)、工单=8×（至少 +60s）、L1 重试=min(30, 0.4×)。
2. **进度信号**：`main_window` 每次收到 `CHANGE/PIECES` 棋盘消息调用 `patrol.note_board(arr)`（只有棋盘内容真的变了才刷新计时）；自动续局线程 `rematch.tick()` 返回点击（再来一局/关弹窗/段位返回）调用 `note_activity`。正常对局每 2 s tick 只做一次内存比较，**不截图、不联网、不点鼠标**。
3. **自愈阶梯（默认间隔 75 s）**：
   - **L1（75 s）**：只查游戏窗口是否最小化/在后台/棋盘中心被置顶窗遮挡，用 `WindowsInputAPI.activate_window` 置前（新增 `is_minimized`）；每 30 s 重试，不截图不点击。
   - **L2（150 s）**：截一次游戏窗口做灰度模板匹配：`images/match_ended_popup.png`（「比赛已经结束，点击“确认”返回大厅」弹框，点「确定」，偏移 (-22,115)）→ 4 s 后看大厅；`images/lobby_10min.png`（大厅「10分钟」按钮）→ 点它（4 s 后大厅出现、点后给 25 s 匹配期）。未知界面只记录不乱点；每次停滞最多 6 次确定性点击。
   - **L3（240 s，且 L2 已有界面识别、≥2 次未知或动作额度用尽或到 330 s）**：Kimi 视觉兜底。`kimi-k3.2-flash` 支持图片输入（`data:image/jpeg;base64`），发 420px 宽 JPEG(q60) 游戏窗口截图 + 现场摘要，要求只回一行 JSON（`cause` + `action`）；**只接受白名单动作**：截图内坐标的单击或 `none`（坐标按原图比例换算回屏幕，点击前做可见性校验）。经济性约束：每次停滞 ≤2 次、全局间隔 ≥120 s、每日 ≤10 次（`%APPDATA%\ChessHelper\patrol_kimi_usage.json` 跨进程计数）、余额 < ¥3 不调用、`reasoning_effort="low"`（实测同一张小图 completion 75→30 tokens）、`max_tokens=320`；余额查询缓存 10 分钟。
   - **L4（600 s 仍无起色，或 Kimi 次数/余额用尽）**：写 WorkBuddy 工单到 `D://WorkBuddyData//chess-patrol//tickets//ticket-YYYYmmdd-HHMMSS//`（可用环境变量 `CHESS_PATROL_TICKET_DIR` 覆盖）：`ticket.json`（现场、尝试次数、Kimi 结果、最近 60 条事件）、`game.png`、`full.png`、`log_tail.txt`、`README.md`；同一停滞事件 30 分钟内不重复写。**WorkBuddy 侧读取 `ticket.json` + 截图判断原因：能改代码/补模板就修，否则按现场处理并告知用户。**
   - 任意时刻棋子重新变化或续局点击即视为恢复：计数清零，阶段 ≥L2 时发界面提示「巡查: 对局已恢复」。
4. **模板与回放验证**：`match_ended_popup.png`（480×104，取自 `mon_1131.png` [618:722,160:640]）、`lobby_10min.png`（142×60，取自 `mon_1231_lobby.png` [1002:1062,230:372]）；阈值 0.80 / 0.85；用 `_live4/mon_*.png` 27 张历史截图回放：弹框 0.98–1.00、大厅 0.97–1.00、其余棋盘/匹配/结算/大厅以外画面全部未命中。
5. **Kimi 余额显示**：底栏新增 `Kimi ¥42.52` 按钮（`objectName=tertiary`）：启动后 1.2 s 异步查一次、每 15 分钟刷新、点击手动刷新、巡检调用 Kimi 后也刷新；tooltip 显示可用/代金券/现金；未配置 `MOONSHOT_API_KEY` 时显示「Kimi 未配置」。余额接口 `/v1/users/me/balance` 免费、不耗 token（实测 2026-12-30 19:47 可用 ¥42.52 = 代金券 ¥3.76 + 现金 ¥38.76）。
6. **引擎参数说明修正**：界面那个数字是 **`depth`（引擎搜索深度，单位「层/半步」，不是「往后算 n 步/回合」）**，且实际发给 Pikafish 的是限时预算 `movetime = clamp(depth×150ms, 2000, 8000)`（depth 20→3 s；depth ≥54 都是 8 s 上限），再按难度乘以 0.55–1.75 的节奏系数（简单快、困难慢）；`describe_engine_budget` 的 tooltip 已改写成「引擎搜索深度约 N 层/半步」并在 ≥53 时提示「已到时间上限（再调大基本不再变强）」。
7. **验证**：`unittest` **217 项 OK**（新增 `tests/test_patrol.py` 28 项：L1 置前/最小化恢复/重试、L2 弹框→大厅→10分钟点击坐标与冷却/上限/被遮挡跳过/模板分类、L3 Kimi 坐标换算/限额/余额不足/未配置/失败退避/用量持久化/回复解析、L4 工单证据/不重复/恢复后新工单；`tests/test_kimi.py` 9 项：余额/格式化/对话与视觉请求体/错误包装）；`py_compile` 通过；离屏冒烟验证按钮/开关/间隔联动/Kimi 余额显示 `Kimi ¥42.52`/配置读写；`auto_restart_minutes` 已从测试值 0 还原成 30，`auto_patrol` 默认关、`patrol_interval_sec` 默认 75。
8. **未做/待观察**：尚未在真实对局里跑过新版巡查（做功能时游戏窗口没开，用户在用 Word）。首次实跑重点看：① L2 点「确定」→ 大厅 →「10分钟」是否按预期各等 4 s/25 s；② L3 Kimi 首次真实诊断的延迟与命中率（现有余额 ¥42.52，按当前约束每天最多 10 次）；③ 外部 30 分钟巡检 automation（`32397c1b-…`，计划时间已是今天的过去时刻）仍留着未删，确认 app 内巡查稳定后应删除。工具后台启动实例的 30 分钟定时重启仍会 exit=5，挂机请双击桌面「象棋助手」。

### 6.15 2026-12-30 晚：引擎强度参数改成滑条（左快右强、最右顶格）

- 提交：`d96087d` feat(ui): replace engine depth +/- buttons with a left-fast/right-max strength slider。
- 界面：底栏原 `−` / 数字 / `+` 换成 `QSlider`（`param_slider`，objectName `paramSlider`，范围 depth **13–54**）+ 左端「快」/ 右端「强」小标签（`paramHint`），不显示档位数字（用户要求去掉，保持简洁）；拖动一步写回 `engine_params.depth`（`goParam` 强制 `depth`，与原按钮一致），同值不重复写盘。tooltip 改由 `describe_strength_slider` 生成：「强度滑条：往左越快、往右越强，最右为顶格｜depth N（引擎搜索深度约 N 层/半步）→ 思考 x–y 秒」，到 54 时额外提示「已到顶格 / 已到时间上限」。
- 语义对齐（`app/chess/engine.py`）：新增 `SLIDER_MIN_DEPTH=13`（13×150=1950 → 钳到 2000 ms，最快）、`SLIDER_MAX_DEPTH=54`（54×150=8100 → 钳到 8000 ms，顶格；53 只有 7950 ms 差 50 ms 不到顶，所以上界取 54）、`clamp_slider_depth()`、`describe_strength_slider()`。滑条范围只覆盖实际有效区间，不再有「调到 1–13 没区别 / 调到 54–200 没区别」的死区；旧配置里范围外的 depth 启动时自动归一化保存。
- 主题：`light.qss` / `dark.qss` 删除 `QPushButton#paramBtn`，新增 `QSlider#paramSlider`（左侧已填充进度条 + 圆角手柄，浅色 #4876AA / 深色 #5C86B8）与 `QLabel#paramHint`。
- 验证：`unittest` **220 项 OK**（`tests/test_engine_budget.py` 新增 4 项：滑条上下界对应 2 s/8 s、右移预算单调不减、`clamp_slider_depth`、`describe_strength_slider` 文案）；`py_compile` 通过；离屏冒烟（临时 `APPDATA`，`APPDATA` 不污染真实配置）确认 range 13–54、默认 20、拖到 54 写盘 `depth=54` 且 tooltip 出现「已到顶格」、拖到 13 写盘 `depth=13`，浅/深色截图各一张（`_live4/slider_light.png`、`slider_dark.png`）。

### 6.16 2026-12-31 下午：走子/思考提速（合并搜索）+ 全项目审阅加固（代次作废修复）

- **提速（commit `ca9741b`，不改强度参数、不动 `auto_player` 随机等待）**：
  - `engine.py` 新增 `analyze_with_pace` / `_analyze_with_pace_once`：单次搜索完成「600ms 难度探测 + 正式思考」，取代旧 `probe_position(600ms)` + `get_bestmove` 串行；恢复 MultiPV=1；`_initialize_engine` 去掉 setoption 后多余的 `sleep(0.2)`（`isready` 已同步）。
  - `processor.py`：普通稳定闸门 `STABLE_MIN_SEC` 0.42→0.25（仍 ≥3 帧）；`screenshot.py` 连续截图间隔 0.18→0.12s；`auto_player.py` 所有随机等待保持原样（用户明确要求）。
  - **真实 Pikafish 实测**（脚本/结果 `_live4/pace_benchmark_full.py` / `pace_benchmark_result.json`，depth=13，16 个引擎自对弈合法局面 ×2 轮 AB/BA，32 对）：引擎段均值 **2582ms → 2007ms（平均省 574.7ms，中位 593ms，-22.3%）**，**32/32 更快**；目标思考时间均值 1981 vs 1994ms 基本不变，着法完全一致 81.25%。稳定闸门实测均值 432ms → 307ms（省约 125ms），截图相位平均再省约 30ms/次检测 → 非随机部分每步合计约省 **0.73–0.75s**。
- **全项目审阅加固（提交 `d7a53a4` 等）**：
  - **修复 `_analysis_seq` 跨实例失效 bug**：此前 `_analysis_seq` 是实例属性，而 `result_handler_worker` 每条结果 `ChessProcess.from_context(context)` 新建实例，导致 `is_stale()` 跨请求永远 False、旧分析不按代次中止、可能推过期 MOVE_CODE。改为模块级 `_ANALYSIS_SEQ` + 锁；测试里 `__new__` 手工设 `_analysis_seq=0` 不影响判断。新增测试证明实例 B 发起新请求会立即触发实例 A 在搜索中的 `abort_check` 且只发布 B 的 MOVE_CODE。
  - 修 `patrol.py` `tick()` 的 docstring 被 `self._refresh_interval()` 挤到语句后的问题；同步 README 与本文档（巡查/余额按钮、强度滑条、0.12s、稳定阈值、`analyze_with_pace`）。
  - 已确认非问题：`.venv/python.exe` 会 spawn `myenv/python.exe`（pyvenv.cfg home 指向 myenv），所以任务管理器一对 Python 是同一份助手；看门狗同理。
  - 审阅记录但未改的低优先级风险：2 个识别 worker 在 `_process_image` 内并发更新 checker/stability，锁获取顺序不严格按 capture_time（长跑实测可用，后续如需再改按帧序更新 checker）。
- 验证：`py_compile` 通过；`unittest` **226 项 OK**。

## 7. 已知问题、限制与坑（按优先级）

1. **启动慢 / 多实例风险**：机器高负载时启动可能明显变慢（2026-12-28 实测空载约 2 s 到窗口）；已加单实例锁（重复双击会弹窗提示并退出）和 `[startup]` 计时日志。排查顺序固定为：`Get-CimInstance ... main.py` 查进程 → 看当天日志最后几行（含 `[startup]`）→ `enum_win2.py` 看窗口 → `screen_dpi.py` 截图。
2. **必须处于 JJ 对局内**：大厅、匹配中、结算页没有棋盘，会报「您似乎还没有开始对局~」或「无法自动定位棋盘」；这是预期提示，不是崩溃。
3. **窗口标题**：JJ 小程序窗口标题应为「JJ象棋」；若微信把窗口合并成「微信」标题，靠打分兜底，但最好让 JJ 小程序窗口独立可见（不要最小化到托盘；最小化时 `GetWindowRect` 可能给负坐标/零尺寸）。
4. **坐标与本机环境强绑定**：`regions.board`、头像区是本机物理像素；换分辨率/缩放/显示器、JJ 窗口布局大改后，依赖实时自标定，失败则手动定位。`game_config.json` 里的校准值不要当成跨机器通用常量。
5. **置顶悬浮窗遮挡**：OEM 工具栏、桌面停靠栏、输入法/聊天弹窗等 topmost 窗口可能盖住助手或 JJ 窗口；助手只钳制自己的顶部位置，不能替用户关闭其它悬浮窗。
6. **皮肤泛化**：格线检测对装饰性强的皮肤（绿皮、木纹深红皮）曾出问题，已有 Hough/经验带/圆盘仲裁多重兜底，但新皮肤仍可能需要补训练数据（`retrain/review/*.png` 旧截图与 `retrain/work/` 诊断脚本已于 2026-12-28 清理，重新采集用 `collect.py`，诊断脚本从提交 `1c0a3b7` 取回）；棋子模型对未见皮肤边缘裁切样本可能误分类。
7. **配置分两份**：仓库 `app/json/game_config.json` 是只读默认（入库）；运行时改动写 `%APPDATA%\ChessHelper\game_config.json`（叠加生效）。目前会触发 `save_config()` 的：`auto_play`（自动走子开关）、`engine_params`（强度滑条调 depth）、`auto_restart_minutes`、手动定位写入的 `regions`；`theme/board_index/side_lock` 已无 UI 入口但手改仍生效。`analysis_mode` 已移除。手改前先退程序；若要改实际生效值改运行时文件，删掉它则回到仓库默认。
8. **日志位置反直觉**：Windows 上文件日志在 `C:\Users\<用户>\Library\Logs\chess-helper-app\`（代码用 `~/Library/Logs`，沿用 macOS 路径习惯），不在 `%APPDATA%`。
9. **DEBUG 不可见**：大量诊断是 `print`，不进日志文件；必须用重定向方式启动才能看到 `[continuous] region=`、`[DEBUG_GRID]`、`定时清理重启` 等。
10. **引擎参数语义**：depth 模式实际被换算成 2–8 s 时间预算（§6.3，depth 20 = 3 s），UI 强度滑条范围 13–54（左最快 2 s、右顶格 8 s），拖到最右也只是 8 s 基础预算；需要更长思考用 movetime 模式（手改 `goParam`/`movetime`）。
11. **自动重启的调试干扰**：30 分钟后进程会被替换；长时间 py-spy/复现实验时先把 `auto_restart_minutes` 设 0。自动重启的新进程没有重定向 stdout（detached），其 print 不落 `gui_out.log`。
12. **引擎/子进程「秒退」（exit code=5）**：2026-12-28 23:40 查明为 **WorkBuddy 工具沙盒假象**（§6.3.2）：从工具命令启动的进程树在命令结束后 spawn 任何子进程都 `exit=5`（ACCESS_DENIED）；用户桌面启动的实例历史 0 次、不受影响。**留给用户用的实例必须让用户双击桌面图标启动**。代码侧仍保留三层防护：`_position` 只发裸 FEN（根除非法着法崩溃）、`start()` 3 次重试、`_maybe_request_app_restart` 连续 2 次失败（且曾成功过）→ 看门狗重启助手（60 s 冷却，§6.3.2）。日志关键字：「请求自动重启助手进程」「引擎无法恢复（…），自动重启助手」「自动重启(…)：已通知看门狗」「`watchdog.log` spawned app alive/exited early/exit=5」。
13. **共享 conda 环境**：`.venv` 的 base 是 `D:\miniconda\envs\myenv`；不要卸载/升级该环境里的包，也不要删除它。依赖安装优先装进 `.venv`（`.\.venv\Scripts\python.exe -m pip install ...`）。
14. **网络/GitHub**：2026-12-26 00:0x 实测 `git ls-remote` 首次耗时约 1–2 分钟但成功（直连，未配置 git 代理；本机有 v2rayN 监听 127.0.0.1:10808，**不要替用户改 v2rayN**）。push 若长时间无响应，先让用户确认代理/网络，最多重试 1–2 次；不要反复强杀 git 进程。
15. **仓库体积**：`.git` 约 150 MB（历史中含较大二进制对象），`.venv` 约 1.4 GB、`retrain/` 清理后约 **385 KB**、`app/Pikafish` 约 55 MB，均不入库；clone 后需自备引擎（CONFIG §6）。
16. **未使用/遗留代码**：`Flask`、`pyautogui`、`simulation.py`、`marker_detector.py` 等部分为上游遗留或特定功能使用，改动前先确认调用链（2026-12-28 已删 `log_viewer.py`、`pulldown_arrow*.png`、`icon-chinachess.icns`、`request_alternative_move`、`next_board`、`toggle_theme`、`manually_capture_once`、`analysis_mode` 等；`pynput` 现在被 `auto_player.py` 使用）；`requirements.txt` 是上游 macOS 版（含 pyobjc，且 numpy 钉在 1.24.3，与本机实际 2.2.6 不符），Windows 以 `requirements-windows.txt` + `requirements-windows-lock.txt` 为准。
17. **远端分支 `ui-MatteRetro`**（`970be60`）是另一条 UI 分支，与 `main` 不同步；除非用户明确要求，不要合并或推送它。
18. **自动走子的限制**：① 只用系统鼠标左键「先点起点、再点终点」，若游戏只接受拖拽需改 `AutoPlayer._click`；② 只认平台标题（`JJ象棋`/`天天象棋`），微信窗口标题合并成「微信」或游戏窗口被遮挡/被外部程序（本机实测 `RustDesk - Connection Manager` 约每分钟弹一次抢前台）抢占时，会在 `VISIBLE_RETRY_TIMEOUT_SEC=2.6 s` 内反复重试置前；仍失败才跳过并提示「自动走子: 游戏窗口不可用」（期间绝不向被遮挡位置点击）；③ 局面与推荐时不一致就放弃（不会替用户「纠错」），所以用户手动走子后不会重复落子；④ 点击后 3 s 内棋盘画面必须变化才算成功，识别卡顿/界面动画过长会触发重试或提示「自动走子未生效,请检查窗口」；⑤ 开启自动走子等于让程序操作游戏，是否违反游戏/平台规则由用户自行判断，默认关闭。

---

## 8. 模型训练资产（`retrain/`，本地为主）

- 目录策略（2026-12-28 清理后）：`retrain/work/` 只保留训练主流程脚本与笔记（`NOTES.md`、`eval_report.json`、`collect.py`、`extract_offline.py`、`make_labels.py`、`train.py`、`eval_detail.py`、`accept_live.py`、`check_markers.py`、`parity_check.py`、`probe.py`、`replay_grid.py`、`zoom_sheet.py`、`zoom_win.py`）；`retrain/review/labels.json`、`manifest.json` 保留，`review/*.png`（1062 张）与整个 `retrain/backup/` 已删；49 个诊断脚本（`enum_win2.py`、`screen_dpi.py`、`bring_front.py`、`inspect_styles.py`、`diag_*.py` 等）已删，需要时 `git checkout 1c0a3b7 -- retrain/work/<file>` 取回。二进制与截图仍不入库。
- 训练流程（详见 `retrain/work/NOTES.md`）：`collect.py` 采集（`COL_FRAMES` 环境变量控制帧数）→ `extract_offline.py` 切 9×10 格 → `make_labels.py` 生成标注 → 人工标注 `review/labels.json` → `train.py` head-only 微调并导出 → `eval_detail.py` 对比 → A/B 验证后替换 `app/models/jj_piece_model.onnx`。回滚：备份目录已删，需要时重新采集/重训或从上游仓库取原始模型。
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

- UI：底行 `−`/`+` 只调 `depth`（1–200，悬停看实际计时）；`movetime` 需退出后改 `game_config.json` 的 `engine_params`（`goParam` 设 `movetime`，但注意 `MainWindow.__init__` 会在启动时把非 `depth` 的 `goParam` 强制改回 `depth` 并保存——要固定用 movetime 需连这段逻辑一起改）。
- 注意 depth→时间预算换算（§5.4）；要固定长思考用 movetime（如 `20000` = 20 秒）。

### 9.3 调整自动重启间隔 / 关闭

改 `auto_restart_minutes`（分钟，`0` 关闭），重启生效；运行中也可通过 `context.auto_restart_minutes` setter 持久化（UI 若未暴露入口则直接改文件）。

### 9.4 更换/回滚棋子模型

- 替换 `app/models/jj_piece_model.onnx`（保持文件名与输入 80×80、16 类输出一致），映射改 `jj_piece_map.json`。
- 回滚：`retrain/backup/` 与 `retrain/work/orig_before_finetune_*.onnx` 已于 2026-12-28 删除；需要旧模型时从上游仓库/历史版本获取或重训。替换前务必先另行备份当前 `app/models/jj_piece_model.onnx`。
- 替换后必须在多皮肤、多局面（开局/中局/残局、炮卒兵砲、边缘列）实测，不要只看离线准确率。

### 9.5 窗口又被挡住 / 位置错乱

- 删除 `%APPDATA%\ChessHelper\window_state.json` 后重启，恢复默认位置；
- 或用 Win32 `SetWindowPos(HWND_TOPMOST)` 把助手窗口前置（`bring_front.py`/`inspect_styles.py` 已删，`git checkout 1c0a3b7 -- retrain/work/bring_front.py` 可取回）；
- 若顶部/底部有新的 topmost 悬浮栏，检查窗口 exstyle/Z 序（`inspect_styles.py` 同上取回），并更新 `MainWindow.__init__` 的可用区计算（当前依赖 Qt `availableGeometry()`，通常能自动适配）。

### 9.6 查看助手是否真的在工作

- 进程：CPU 时间应缓慢增长、工作集几百 MB、线程 30–50；
- 日志：文件日志在定位/引擎事件时更新（INFO）；stdout 重定向日志有 `[continuous] region=...` 周期性输出（每 30 帧打印一次）；
- 屏幕：助手窗口棋盘与 JJ 一致、顶部有推荐文字；`screen_dpi.py` 截图可留证。

### 9.7 JJ 小程序卡死 / 结算屏点「再来一局」无反应（2026-12-29 实操）

1. 先看 `自动续局: 已点击「再来一局」` 多次且画面不动、`WeChatAppEx` 渲染进程持续占单核 → 小程序渲染卡死（原生标题栏仍能最小化/关闭）。**不要杀微信进程**。
2. `PostMessage(JJ hwnd, WM_CLOSE)` 关掉卡死窗口；恢复微信主窗（`ShowWindow(SW_RESTORE)`，或双击桌面微信图标）→ 左侧「发现」→「小程序」→ 点「JJ象棋」。
3. 新窗口默认带左侧游戏侧栏（整窗 1479×1367 物理像素）：点侧栏左上「→|」折叠，再 `SetWindowPos(hwnd, 0, 1695, 85, 748, 1362, 4|16)`（DPI 感知进程下为物理像素；非 DPI 感知进程坐标会 ×1.75）。
4. 若停在牌桌：点左下「↩」回大厅 → 象棋 → 自由桌 → 免费场 → 匹配成功；助手会自动重新定位棋盘并继续。
5. 临时点击脚本要点：`ctypes.windll.shcore.SetProcessDpiAwareness(2)` 后再 `SetCursorPos/mouse_event`（pynput 不设会点到 0.5714 倍坐标）；全屏截图用 `mss`（自带 DPI 感知）或 PIL 截物理屏。

---

## 10. 后续待办 / 建议路线图（供下一个 AI 与用户确认）

**稳定性 / 体验**
- [x] 启动耗时打点（`[startup]` 日志）已加；延迟导入未做（当前导入约 1 s，非主要瓶颈）。
- [x] 单实例锁（命名 mutex，Windows 自动释放）已加，自动重启会先释放锁。
- [ ] 启动时若 60 秒内窗口未出现，写明确错误/自动重试，并把「启动中」状态可视化（目前只有 `[startup]` 日志；窗口本身约 2 s 出现）。
- [x] 配置拆分：入库默认 `app/json/game_config.json` + 运行时 `%APPDATA%\ChessHelper\game_config.json`。
- [ ] 窗口状态按显示器/分辨率分键保存，换屏不串位。

**识别 / 棋力**
- [ ] 多皮肤数据采集与泛化（绿皮/木纹/石头等），扩充 `retrain/review/labels.json` 后重训；关注边缘列与炮/卒/砲/兵混淆（旧标注截图已清，需重新 `collect.py` 采集）。
- [x] 为 board_coords 映射、checker 合法性、engine 预算换算补单元测试（`tests/`，2026-12-30 扩到 **220 项**，含自动走子 29 项、节奏刻度 10 项、处理器稳定闸门/节流/风暴转结算 16 项、checker 结算退出 3 项、标定锁存/后台重定位 16 项、非法盘面拦截与引擎拒绝记忆 20 项、自动续局 23 项、兵卒位置校验 2 项、应用内巡查 28 项、Kimi 客户端 9 项）；FEN 校验、配置合并等也覆盖。
- [x] 把外部「30 分钟巡检」沉淀进 app（2026-12-30，§6.14）：巡查按钮 + L1–L4 自愈阶梯 + Kimi 视觉兜底（限额/余额门槛）+ WorkBuddy 工单 + Kimi 余额显示；巡查间隔可右键调整（默认 75 s）。
- [x] 引擎强度改为滑条（2026-12-30，§6.15）：`param_slider` 范围 depth 13–54，左快右强、最右顶格（8 秒上限），旧值启动自动归一化。
- [x] 引擎默认参数评估：保持默认 `depth 20` 显示，基础预算 3 秒（12-28 23:00 由 8 秒调低，§6.3），12-29 起再按难度系数 0.55–1.75 伸缩（1.6–5.2 s），参数悬停 tooltip 显示区间（§6.7）。
- [ ] 结算/轮次判定继续积累误判案例，扩展 latch 与 FEN 锚点恢复的测试。

**工程 / 分发**
- [ ] 补回 PyInstaller 打包配置（旧 README 提到 `ChessHelper.spec`，但仓库中不存在该文件）；评估引擎与 nnue（55 MB）首次启动下载方案，避免仓库/Git 历史膨胀。
- [x] GitHub Actions 做 `py_compile` + 最小导入测试（Windows runner，`.github/workflows/ci.yml`）。
- [x] `requirements-windows.txt` 的 numpy 对齐为 2.2.6；`requirements.txt` 上游 macOS 版保留作参考，跨平台说明待补。
- [ ] 确认 `ui-MatteRetro` 分支去留；如需合并，先与 `main` 做差异评审。
- [ ] 若用户要求把 `retrain/` 数据集/模型二进制也上 GitHub，需先用 Git LFS 或 Release 附件，并确认无版权/隐私问题（截图可能含微信头像/昵称）。
- [x] **自动走子实局验证**（2026-12-29 完成，见 §6.5/§6.6）：JJ 接受「点起点→点终点」两次左键；标题为「JJ象棋」；落子前等待与两次点击间隔均已随机化；实测记录见 §6.6。
- [x] 清理没用的内容（2026-12-28 深夜，§6.4）：调试残留、死代码、无引用资源、重训中间文件、从没用过的按钮/菜单。
- [ ] 可选：把 `auto_play` 加进 `docs/CONFIG.md` 示例截图/说明之外的用户手册（目前 CONFIG 已有字段说明）；评估是否需要在自动走子时同时禁用「手动」复盘箭头。
- [x] **残局识别抖动误判防护（第一版，§6.7）**：投票 3 帧、引擎分析前稳定闸门（普通 3 帧/0.42 s，强制同步 5 帧/1.0 s）、强制同步稳定门槛 1.0 s（并修复跨帧状态失效）、自动走子等待期间持续复核原始识别画面 + `confirm_sec`。
- [x] **实局复测与生命周期修复（§6.8，`fdf2670`、`388f774`）**：窗口置前三级兜底 + `_block_reason` 日志；重试截图/非法日志节流；纳秒时间戳归一化（稳定闸门不再永远超时、过期帧过滤生效）；结算锁存退出要求将帅齐全；非法局面持续 >3 s 转结算锁存。免费场实测一胜。
- [x] **非法盘面拦截与实局稳定性修复（§6.9，`58f0810`、`6b70aa2`）**：JJ 标定锁存（二次确认+几何合理性+偏差拒绝，根治残局漂移）；`opponent_king_attacked`/`_fen_plausible(side_red)`/`_board_plausible_for_side` 禁止把「行棋方可直接吃将」的残缺盘面强制同步/送引擎；引擎识别 `CRITICAL ERROR / Unsupported position` 并记忆被拒 FEN（`_rejected_fens`），不再重启风暴；结算退出/空盘 20 s 改后台重定位（解除 23 s 冻结）；自动走子被抢焦点时 2.6 s 内重试置前（绝不向遮挡处点击）；旧风暴时间戳跨长丢帧间隔作废。
- [x] **无人值守自动续局 + 死锁修复 + 兵卒校验（§6.10，`4e7cd4e`、`1c12476`、`7971909`）**：`auto_rematch.py` 模板匹配「再来一局」自动点击（先校验窗口置前，冷却/重置/慢速重试）；锁外 I/O + `_epoch` 修复死锁；`pawn_positions_valid` 拦截奇数列兵卒 FEN。run10 连续 8 次自动续局 + 112+ 次自动走子；run11 重开小程序并复位窗口后连打 3 局自动续局、0 次引擎拒绝。
- [x] **排位赛 10 分钟场 + 关闭「快速升级」弹窗（§6.11，`110d5f1`）**：`auto_rematch` 逐帧同时匹配 `ranked_upgrade_popup.png`，命中即点弹窗 X（模板中心 +(283,-12.5)），关掉后立即点「再来一局」；run13 实局 6 次排位赛续局全部首次点击命中（0.89–0.98）。排位赛结算屏「再来一局」在 (2072,1309)。
- [x] **整夜长跑验证（§6.13，2026-12-29 晚–12-30 早）**：run17 连续 8 h 16 m、87 局、86 次续局全中、1822 次落子、0 错误；「快速升级」弹窗自动关 3 次、「段位提升」页自动返回 2 次；窗口移动后自动重标定并续局成功。注意要点：① 必须把 JJ 窗口置顶，否则被遮挡会空转（run15 18:50 教训）；② 只有用户桌面启动的实例才支持 30 min 自动重启（工具启动的会 exit=5）；③「比赛已经结束，点击确定返回大厅」类弹框仍由用户接管（run17 整夜未出现）；④ 用户切窗口时有极少数步被抢焦点吞掉（自动重算补上）。
- [ ] （可选）`_detect_jj_grid` 在结算/非对局画面不应改写 `regions.board`（目前靠退出结算后才 re-locate 兜底，结算屏期间若误标定一次，下一局可能用错区域直到再次重定位）。
- [ ] **实局验证新节奏与防护**（需用户授权/自行启动）：在免费场观察思考时间（简单/困难）、落子等待与间隔是否符合预期、开局步时是否够用；若某格被缓存锁成错误棋子持续数秒导致误判，补「识别层二次全量复核」或 FEN 合理性复核。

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

### 2026-12-28 深夜：清理 + 自动走子 + 界面精简（**工作区，尚未提交**）

- 基线提交：`1c0a3b7` `fix(engine): bare-FEN position to stop Pikafish crashes; watchdog-driven real restart`（`main` 领先 `origin/main` 4 个提交：`38fe09c`、`7f0164e`、`86b08ea`、`1c0a3b7`）。
- 待提交内容：
  - 新增 `app/chess/auto_player.py`、`tests/test_auto_player.py`（19 项）；
  - 修改 `app/chess/context.py`（删 `analysis_mode`/`get_log_info`，加 `auto_play`）、`app/chess/processor.py`（`MOVE_CODE` 带 `auto_execute`/`board_array`，删 `request_alternative_move`）、`app/chess/screenshot.py`（删手动刷新）、`app/ui/board_display.py`（删 `next_board`）、`app/themes/theme_manager.py`（删 `toggle_theme`）、`app/ui/main_window.py`（精简控件/菜单 + 自动走子桥接）、`app/json/game_config.json`（`analysis_mode`→`auto_play`）、`README.md`、`docs/CONFIG.md`、`docs/AI_HANDOFF.md`；
  - 删除约 54 个已跟踪文件：`retrain/backup/*`（3 个文本）、`retrain/work/` 49 个诊断脚本/文本、`app/tools/log_viewer.py`、`app/icon-chinachess.icns`、`app/images/pulldown_arrow*.png`；另有 1062 张被忽略的 `retrain/review/*.png`、中间 onnx 与 `__pycache__` 只在磁盘删除。
- 验证：`py_compile` 通过；`unittest` 78 项 OK；离屏 UI 冒烟通过；合成窗口真实鼠标点击自测 `SELFTEST PASS`。
- 推送：未执行（用户长期要求不自动 push）；要推时按上面的 SOCKS5 单命令方式，并把本段改为已推送 + SHA。

### 2026-12-29 凌晨：自动走子上线 → 节奏随机化 → 人类化节奏 → 实局生命周期修复（本地提交，**未推送**）

- 本地 `main` 领先 `origin/main`（`5e53d78`）17 个提交；均未推送（用户长期要求不自动 push）。相关提交（新→旧）：
  - `6b70aa2` fix(processor): expire stale illegal-storm timestamp after long frame-drop gaps（§6.9）
  - `58f0810` fix(stability): block impossible positions from engine, background relocation, retry activation（§6.9）
  - `388f774` fix(lifecycle): normalize ns frame timestamps, settle-lock on end screens (win-screen final board), stall->settlement fallback（§6.8）
  - `fdf2670` fix(auto-play): reliable window activation + retry/log throttling to stop illegal-state storms（§6.8）
  - `7625dea` feat(pace): human-like adaptive think time, longer randomized delays, board-stability guards for auto-play（§6.7）
  - `03913ba` feat(auto-play): randomize move delay and pickup-to-drop gap; log both（§6.6）
  - `73426e2` fix(engine): feed current-position FEN instead of anchor+moves; enable auto_player logs; real-game verification（§6.5）
  - `0f126b5` feat: auto-play mouse mode, slim UI, prune unused code and assets（§6.4）
- 验证：`unittest` **114 项 OK**；`py_compile` 通过；真实 JJ 免费场实局验证（见 §6.7、§6.8）。
- 要推时按 12-26 记录的 SOCKS5 单命令方式，并把本段改为已推送 + SHA。

### 2026-12-29 凌晨 02:10–03:40：无人值守自动续局 + 死锁修复 + 兵卒位置校验（本地提交，**未推送**）

- 本地 `main` 领先 `origin/main` 21 个提交（含本段 docs 提交；`git rev-list --count origin/main..main` 核对）。相关提交（新→旧）：
  - `docs: record unattended auto-rematch, deadlock fix, pawn validation and mini-program hang recovery`（§6.10、§9.7、§10、§11）
  - `7971909` fix(processor): reject FENs with pawns on invalid squares before engine call（§6.10-3）
  - `1c12476` fix(auto_rematch): avoid cross-thread deadlock, trigger on button visibility, log module（§6.10-1/2）
  - `4e7cd4e` feat(auto_rematch): click 'rematch' on settlement screen for unattended play（§6.10-1）
- 新增/修改：`app/chess/auto_rematch.py`（新）、`app/images/rematch_button.png`（新）、`app/ui/main_window.py`、`app/tools/log_config.py`、`app/chess/processor.py`、`tests/test_auto_rematch.py`（新，17 项）、`tests/test_position_safety.py`（+2）、`docs/AI_HANDOFF.md`。
- 验证：`unittest` **174 项 OK**；`py_compile` 通过；run10/run11 真实 JJ 免费场无人值守连打验证（§6.10-4/6）。
- 要推时按 12-26 记录的 SOCKS5 单命令方式，并把本段改为已推送 + SHA。

### 2026-12-29 上午 08:16–11:35：长跑复盘 + 排位赛 10 分钟场 + 关闭「快速升级」弹窗（本地提交，**未推送**）

- 本地 `main` 领先 `origin/main` 24 个提交（含本段 docs 提交；`git rev-list --count origin/main..main` 核对）。相关提交（新→旧）：
  - `docs: record long-run review, ranked 10-min room and upgrade-popup dismissal`（§6.11、§10、§11）
  - `110d5f1` feat(auto-rematch): close ranked 'quick upgrade' popup before clicking rematch again（§6.11-2/3）
- 新增/修改：`app/chess/auto_rematch.py`（弹窗模板匹配 + 点 X；`_popup_seen_since`/`_popup_next_click_at`；关弹窗后立即允许点再来一局）、`app/images/ranked_upgrade_popup.png`（新，526×63）、`tests/test_auto_rematch.py`（+3 → 20 项）、`docs/AI_HANDOFF.md`。
- 验证：`unittest` **177 项 OK**；`py_compile` 通过；run13（11:03 起，工具后台启动）排位赛 10 分钟场实测 6 次结算全部自动续局成功；「快速升级」弹窗关闭坐标 (2348,586) 于 11:01 实点验证。
- 要推时按 12-26 记录的 SOCKS5 单命令方式，并把本段改为已推送 + SHA。

### 2026-12-29 中午 12:00–12:05：排位赛升段「段位提升」页点返回（本地提交，**未推送**）

- 本地 `main` 领先 `origin/main` 27 个提交（含本段 docs 提交；`git rev-list --count origin/main..main` 核对）。相关提交（新→旧）：
  - `docs: record ranked promotion screen dismissal`（§6.12、§10、§11）
  - `docs: correct ahead-of-origin commit count in section 11`（本行计数修正）
  - `5463785` feat(auto-rematch): leave ranked promotion screen by clicking the back arrow before rematching（§6.12-2）
- 新增/修改：`app/chess/auto_rematch.py`（promo 模板匹配 + 点左下角返回）、`app/images/ranked_promotion.png`（新，450×150）、`tests/test_auto_rematch.py`（+3 → 23 项）。
- 验证：`unittest` **180 项 OK**；`py_compile` 通过；实点返回箭头 (1767,1377) 回到普通结算屏 → 自动续局 12:00:43 命中（0.98）→ 12:00:50 新局；run14 12:04:48 自动走子命中。
- 要推时按 12-26 记录的 SOCKS5 单命令方式，并把本段改为已推送 + SHA。

### 2026-12-30 上午：整夜排位赛长跑记录（仅文档，**未推送**）

- 本地 `main` 领先 `origin/main` 28 个提交（含本段 docs 提交；`git rev-list --count origin/main..main` 核对）。
- 本段**无代码改动**，仅 `docs/AI_HANDOFF.md`（新增 §6.13、更新 §10、§11）。
- 提交：`docs: record overnight ranked 10-minute run (run15-run17, 87 games)`。
- 验证：`unittest` 仍 **180 项 OK**（本段未改代码）；实局数据见 §6.13（run17 整夜 8h16m、87 局、86 次续局、0 错误）。

### 2026-12-30 晚：应用内巡查 + Kimi 兜底 + Kimi 余额（本地提交，**未推送**）

- 提交：`1c3f7ae` feat: in-app patrol (self-heal ladder, Kimi fallback, WorkBuddy tickets, Kimi balance)（含 `app/chess/patrol.py`、`app/chess/kimi.py`、2 个巡查模板、`tests/test_patrol.py`、`tests/test_kimi.py`、界面/上下文/参数提示改动）；本段 docs 更新另提交一次。
- 验证：`unittest` **217 项 OK**；`py_compile` 通过；离屏冒烟 + 历史截图模板回放通过（详见 §6.14）；`auto_restart_minutes` 已还原 30，`auto_patrol=False`、`patrol_interval_sec=75`。
- 本地 `main` 领先 `origin/main` 30 个提交（含本段 docs 提交；`git rev-list --count origin/main..main` 核对）；**未推送**。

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
- 诊断截图：`D:\Doubao\chess-helper-app\retrain\work\screen_phys.png`（`screen_dpi.py` 已删，按 §4.4 从 `1c0a3b7` 取回）
- 自动走子相关日志关键字：`自动走子`（成功「自动走子: {move} 已点击执行」、失败「自动走子: 游戏窗口不可用」等；文件日志 `%USERPROFILE%\Library\Logs\chess-helper-app\chess_helper_YYYYMMDD.log` 与 stdout 都有）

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

### 2026-12-30 晚：引擎强度滑条（本地提交 `d96087d`，**已推送**）

- 提交：`d96087d` feat(ui): replace engine depth +/- buttons with a left-fast/right-max strength slider（`app/chess/engine.py`、`app/ui/main_window.py`、`app/themes/light.qss`、`app/themes/dark.qss`、`tests/test_engine_budget.py`）；本段 docs 更新另提交一次。
- 验证：`unittest` **220 项 OK**；`py_compile` 通过；离屏冒烟通过（详见 §6.15）。
- 本次按用户明确要求推送到 GitHub（`git push` 走 12-26 记录的 SOCKS5 单命令代理，不改全局 git config、不动 v2rayN）：**2026-12-30 20:06 推送成功**，`5e53d78..bbe756c  main -> main`（一次推完本地领先的 32 个提交，含巡查 `1c3f7ae`/`a768326`、滑条 `d96087d`、docs `bbe756c`）；本条推送记录提交随后再推一次，推完 `origin/main` 与本地一致。

### 2026-12-30 20:09：滑条去掉档位数字

- 用户要求「那个数字不要了，简洁一点」：移除 `param_label`（原显示 depth 数字的 QLabel）及 tooltip/value 同步引用，滑条因此更宽；`快`/`强` 小标签与完整 tooltip 保留。`QSlider#paramSlider` 样式不变。
- 验证：`unittest` 220 项 OK；离屏冒烟通过（默认 20 → 54 写盘 `depth=54`、13 写盘 `depth=13`，无数字控件），截图 `_live4/slider_light.png`。

### 2026-12-30 21:55：修复 GitHub Actions CI（首次跑到我们推送的提交）

- 背景：推到 GitHub 后 Gmail 收到 3 封 `Run failed: CI - main`（bbe756c / 083d4a2 / c29254c），检查 Actions 日志确认是 CI 环境问题、不是本地回归：
  1. `tests/test_grid_guard.py` 导入 `app.chess.board_locator` → `import mss`，但 `.github/workflows/ci.yml` 的依赖安装列表漏了 `mss` → `ModuleNotFoundError`（Ran 205 vs 本地 220）；
  2. Windows runner 控制台默认编码不是 UTF-8，`test_auto_player` 3 项断言失败：loguru 写中文日志抛 `UnicodeEncodeError: 'charmap' codec can't encode ...`（`_fail` 内部日志异常被吞，notify 列表为空）。
- 修复（commit `e0f1743`，只改 `.github/workflows/ci.yml`）：`pip install` 增加 `mss==10.0.0`；job 级 `env: PYTHONUTF8: '1'`、`PYTHONIOENCODING: utf-8`。不改产品代码、不改本地测试。
- 推送后 CI 结果：run `52763336231`（e0f1743）**completed success**，GitHub Actions 变绿；`ci.yml` 修复已推送到 origin/main。

### 2026-12-31 15:20：走子/思考链路提速（不改强度参数、不动随机等待）

- 用户反馈：滑条已拉到最左（depth 13，基础预算 2s）仍觉得走子/思考慢；要求「不修改参数，优化代码提速」，并明确 **之前设置的随机等待不要动**（`auto_player.py` 的 `CLICK_DELAY_*`/`BETWEEN_CLICKS_*`/`RESTORE_DELAY_SEC` 等保持原值，本段未改 auto_player）。
- 改动：
  1. **探测与正式思考合并为一次搜索**（`app/chess/engine.py` 新增 `analyze_with_pace` / `_analyze_with_pace_once`）：以前每步先 `probe_position`（MultiPV=3 单独搜 600ms）再做正式 `get_bestmove`，现在直接 `setoption MultiPV 3` + `go movetime <最大预算>`，到 `PROBE_MS` 时用当前 MultiPV 评分调 `plan(probe)` 得到目标总思考时长 `think_ms`，到点 `stop` 取回 `bestmove`；`MultiPV` 结束恢复 1；保留 aborted/unsupported/engine_died 重试一次语义；`_initialize_engine` 去掉 setoption 后无用的 `time.sleep(0.2)`（isready 已同步）。
     - 真实 Pikafish 对拍（`_live4/pace_bench.py`，depth 13）：startpos legacy 2313ms（probe 609 + 1704）/ unified 1703ms；中局 legacy 2297ms / unified 1703ms，**每步约省 0.6s**，且选中着法与难度一致。
  2. **`app/chess/processor.py`**：`run_analysis` 优先走 `analyze_with_pace`（在 `plan` 回调里跑 `estimate_difficulty` + `adaptive_think_ms`，日志「节奏:」追加 `引擎实耗 Nms`）；没有该方法的引擎/测试替身仍走旧的 `probe_position + get_bestmove` 两段式；`STABLE_MIN_SEC` 0.42 → 0.25（8fps 采集下 3 帧≈0.25s，仍过滤动画/抖动）。
  3. **`app/chess/screenshot.py`**：连续截图间隔 0.18 → 0.12（约 8fps），局面检测/走子后校验更快（增量识别缓存保证静止帧开销低）。
- 未改：滑条 ↔ depth ↔ `resolve_go_command`/`adaptive_think_ms` 参数关系、`THINK_*`/`PROBE_*` 常量、`auto_player` 随机等待与点击节奏。
- 验证：`unittest` **225 项 OK**（新增 `tests/test_engine_pace_search.py` 5 项：一次搜索完成探测+思考、提前 bestmove 不调 plan、abort 不搜索、非法局面标记、引擎死亡重试一次）；`py_compile` 通过；真实引擎对拍如上。
- 预期每步总耗时（depth 13）：引擎段 ~1.2–3.5s（原 +0.6s 探测），检测/稳定段省 ~0.2s；随机等待仍按用户设置保留。

### 2026-12-31：提速（ca9741b）+ 代次作废/文档加固推送

- 本地 `ca9741b`（合并搜索提速）+ `d7a53a4`（代次作废/docstring）+ `fccfe19`（README）+ `d44f3e8`（docs）已推送；GitHub Actions CI run `52924987183`（d44f3e8）**completed success**，`origin/main` 与本地一致。
- **重启实跑发现联动 bug 并修复（本次 commit）**：`RematchController` 在结算「比赛已结束，点击“确认”返回大厅」模态框后方的「再来一局」盲点（弹窗拦截，点了没用），`main_window._rematch_loop` 每次点击都调 `patrol.note_activity("自动续局点击")` 刷新巡查 `_last_progress` → 停滞时钟永远到不了 L2（150s）→ L2 永远不去点「确定」→ 续局继续盲点死循环。修复：新增 `patrol.note_rematch_click()` 只写取证事件环不重置计时；`note_activity` 仅留给真实进展。`tests/test_patrol.py` 更新 1 项并新增 `test_rematch_clicks_do_not_starve_l2_modal_handling`（模拟每 10s 盲点续局，验证 L2 仍按时点「确定」）。**unittest 227 项 OK**。
