# 配置文件与路径说明（CONFIG）

> 适用项目：chess-helper-app（JJ象棋 / 天天象棋 微信小程序 AI 助手，Windows 本机 fork）
> 最后核对：2026-12-28。代码以 `app/` 下当前版本为准；本文档中的行号可能随修改漂移，优先按函数名/字段名检索。

---

## 1. 配置与数据文件总览

| 文件 / 目录 | 位置 | 是否入库 | 作用 |
|---|---|---|---|
| 默认配置 | `app/json/game_config.json` | ✅ 已跟踪 | **只读的出厂默认值**：平台、棋盘坐标/区域、引擎参数、主题、重启间隔等（含本机校准值，见 §2） |
| 运行时配置 | `%APPDATA%\ChessHelper\game_config.json`（本机 `C:\Users\31118\AppData\Roaming\ChessHelper\game_config.json`） | ❌ 运行时生成 | 用户实际改动（主题/皮肤/引擎参数/平台切换/窗口定位写入的区域）落在这里；启动时叠加在默认配置之上，`save_config()` 只改写这个文件 |
| 日志配置 | `app/json/log_config.json` | ✅ | 日志级别、轮转、格式 |
| 棋子模型 | `app/models/jj_piece_model.onnx`、`tt_piece_model.onnx` | ✅ | ONNX 棋子分类模型（JJ 为微调版，约 8.7 MB/个） |
| 类别映射 | `app/models/jj_piece_map.json`、`tt_piece_map.json` | ✅ | 模型输出下标 → 棋子字符 |
| 引擎程序 | `app/Pikafish/src/pikafish.exe` + `pikafish.nnue` | ❌ `.gitignore` 排除（约 55 MB） | Pikafish UCI 引擎与 NNUE 权重，需自行下载放置，见 §6 |
| 引擎运行副本 | `%APPDATA%\ChessHelper\Pikafish\` | ❌ 运行时生成 | 首次启动会尝试从 `app/Pikafish/src` 复制（`app/main.py::_ensure_engine_files`） |
| 窗口状态 | `%APPDATA%\ChessHelper\window_state.json` | ❌ 运行时生成 | Qt 窗口几何（base64 `saveGeometry()`），下次启动恢复位置/大小 |
| 调试缓存 | `%LOCALAPPDATA%\ChessHelper\Cache\` | ❌ 运行时生成 | 头像/棋盘调试截图（`app_cache_path()`） |
| 运行日志 | `C:\Users\<用户名>\Library\Logs\chess-helper-app\chess_helper_YYYYMMDD.log` | ❌ | **注意在 `~/Library/Logs`，不是 `%APPDATA%`**（`app/chess/context.py::setup_logging` 硬编码） |
| stdout/stderr | 启动时重定向的 `gui_out.log` / `gui_err.log`（仓库根，已忽略） | ❌ | 文件日志只有 INFO；**DEBUG/print 主要在控制台**，要排查识别过程需重定向启动 |

> Windows 上 `%APPDATA%` 通常是 `C:\Users\<用户名>\AppData\Roaming`，`%LOCALAPPDATA%` 是 `C:\Users\<用户名>\AppData\Local`。

---

## 2. `game_config.json` 逐项说明

**两份文件、叠加生效（2026-12-28 起）**：
- 仓库里的 `app/json/game_config.json` 是**出厂默认配置**（只读；记录本机 2520×1680、175% DPI、JJ 窗口在右侧的校准值，作为参考）。
- 运行时实际生效的是 **`%APPDATA%\ChessHelper\game_config.json`**：`ChessContext.save_config()` 把当前全部设置原子写入（先写 `.tmp` 再 `os.replace`）到这里；`load_config()` / `_read_config_file()` 先读仓库默认，再用 `merge_config()` 把运行时文件按字段覆盖上去（平台块 `JJ`/`TT` 按子字段合并）。
- 首次运行（或删除运行时文件后）等价于直接使用仓库默认值；之后改主题/参数/定位区域再也不会污染 `git diff`。
- **手动改配置**：先退出助手，改 `%APPDATA%\ChessHelper\game_config.json`（若该文件不存在，说明还没改过设置，直接启动一次再退出即可生成）；想恢复出厂默认就删掉该文件重启。
- 注意：`ManualPositioner` 手动两点定位写入的 `regions.board` 与自动定位一致，键为 `left/top/width/height`（2026-12-28 修复了旧版写成 `x/y` 的 bug）。

文件为 UTF-8 JSON，应用启动时读取，运行中通过 `ChessContext.save_config()` **原子覆写**。
因此：**手动改文件前先退出助手**，否则退出/设置变更时会被内存中的旧配置覆盖。

当前仓库内版本是 2026-12-26 本机（2520×1680 物理分辨率、175% DPI、JJ 窗口位于屏幕右侧）校准后的值，可作为参考；换机器/分辨率/窗口布局后以自动标定结果为准（见 §4）。

### 2.1 顶层字段

```json
{
  "JJ": { ... },
  "TT": { ... },
  "platform": "JJ",
  "board_index": 2,
  "theme": "dark",
  "side_lock": "auto",
  "auto_play": false,
  "auto_restart_minutes": 30.0,
  "engine_params": { "movetime": "8000", "depth": "20", "goParam": "depth" }
}
```

| 字段 | 类型 | 取值 / 默认 | 说明 |
|---|---|---|---|
| `JJ` / `TT` | object | 见 §2.2 | 两个平台各自的棋盘标定数据；切换平台只改 `platform`，两份标定都保留 |
| `platform` | string | `"JJ"` / `"TT"`，缺省 `TT` | 当前平台。JJ=微信小程序「JJ象棋」，TT=「天天象棋」。窗口标题精确匹配，见 `board_locator.py::game_titles` |
| `board_index` | int | `0..n`，缺省 0 | **助手自身棋盘展示区**使用的底图皮肤索引（对应 `app/images/media/chessboard*.png`），不影响 JJ 游戏画面识别；当前为 2。已无 UI 入口，改配置后重启生效 |
| `theme` | string | `"dark"` / `"light"`，缺省 `light` | 助手界面 QSS 主题（`app/themes/`）。已无 UI 入口，改配置后重启生效 |
| `side_lock` | string | `"auto"` / `"red"` / `"black"`，缺省 `auto` | 己方执子颜色锁定的兜底值（界面上已去掉该菜单）。`auto` 时按将帅位置自动判断红黑；仅当将帅缺失时用此值兜底（`context.py`、`checker.py`） |
| `auto_play` | bool | 默认 `false` | **自动走子**开关（界面「自动走子」按钮，状态会保存）。`true` 时，助手在给出主推荐着法后自动用鼠标点击游戏棋盘的起点/终点完成落子；落子前等待按难度随机（简单 0.9–1.8 秒 / 困难 2.0–3.5 秒），「起点→终点」间隔随机 0.22–0.62 秒；等待期间持续采样画面复核局面未过期、起点属于我方、游戏窗口在前台且未被遮挡，点击后等待识别到棋盘变化（没变化最多重试 1 次）。日志/提示关键字「自动走子」；代码见 `app/chess/auto_player.py`、难度刻度见 `app/chess/pace.py` |
| `auto_restart_minutes` | number | `30.0`；`<= 0` 关闭 | 定时清理重启间隔（分钟）。到点后 `main_window.py::_auto_restart` 用 detached 新进程拉起 `.venv\Scripts\python.exe -u <app\main.py>`，再正常退出旧进程（重启前会先释放单实例锁，拉起失败会重新抢回锁）。测试时可临时改成 `0.4` 验证，验证后改回 30 |
| `engine_params` | object | 见 §2.3 | Pikafish UCI 分析参数（字符串值，UI 强度滑条直接改） |

### 2.2 `JJ` / `TT` 平台块

```json
"JJ": {
  "board_coords": {
    "x": [48, 135, 222, 309, 396, 483, 570, 657, 744],
    "y": [53, 141, 229, 317, 406, 494, 583, 671, 759, 847]
  },
  "regions": {
    "board":        { "left": 1300, "top": 436, "width": 679, "height": 754 },
    "avatar_upper": { "left": 1300, "top": 193, "width": 159, "height": 159 },
    "avatar_lower": { "left": 1876, "top": 1280, "width": 159, "height": 159 }
  }
}
```

**`board_coords.x`（9 个）/ `board_coords.y`（10 个）——归一化画布坐标，不是屏幕像素！**

- 坐标系是固定的 **800 × 900 虚拟画布**：`x` 取值范围约 0–800（9 列格心），`y` 约 0–900（10 行格心）。
- 识别时 `recognizer.py` 按实际裁剪区 `regions.board` 的宽高做线性映射：
  `实际列中心 = x[j] / 800 * 裁剪区宽 + pad`，`实际行中心 = y[i] / 900 * 裁剪区高 + pad`
  （见 `recognizer.py` 中 `_x_center` / `_y_center`，约 130–141 行）。
- 这组值由 `board_locator.py::_detect_jj_grid()` 从实时窗口截图做格线/圆盘检测后自动生成（约 1342–1345 行），并随定位流程落盘；**不要手工按像素理解它**。
- 部分版本还可能出现 `y_equal` 字段（等间距行的兜底坐标），当前主路径不依赖它，缺省即可。

**`regions.board`——棋盘裁剪区，物理屏幕像素坐标（mss / Win32 DPI-aware 坐标系）：**

- `{left, top, width, height}`，单位物理像素，用于 `mss.grab()` 截图。
- 写入时机：
  1. 首次自动定位成功时 `board_locator.py` 约 993–999 行写入（同时写两个头像区并 `save_config()`）；
  2. UI 底部「定位」按钮手动两点定位完成后 `main_window.py::ManualPositioner.confirm_position` 写入。
- 运行时**每帧并不直接使用这个静态矩形**：`screenshot.py::_continuous_capture_worker` 每 0.18 s 调 `board_locator.resolve_current_board_region()`，按当前 JJ 窗口实时边界重算：
  1. 优先 `_detect_jj_grid()` 实时格线自标定（3 秒缓存；窗口尺寸不变时 30 秒长缓存）；
  2. 其次用 `board_fractions`（相对窗口比例）映射；
  3. 最后用 JJ 经验比例兜底：左 3.0%、上 24.4%、宽 92.7%、高 55.3%（`board_locator.py` 约 1060–1069 行）。
- 因此窗口拖动/缩放后无需手动改配置；只有自动标定与比例都失败时才需要手动定位。

**`regions.avatar_upper` / `avatar_lower`**：上/下玩家头像方形区域（物理像素），用于头像状态/轮次辅助判断与调试截图（`%LOCALAPPDATA%\ChessHelper\Cache\board\avatar_*.png`）。

> 坐标系背景：本机物理屏 2520×1680，Windows 缩放 175%，Qt 逻辑屏为 1440×960。Win32/mss/py-spy 等 DPI-aware 工具拿到的是物理像素；Qt 的 `geometry()`/`availableGeometry()` 是逻辑像素。两套坐标不要混用，详见 `docs/AI_HANDOFF.md` §5。

### 2.3 `engine_params`

```json
"engine_params": { "movetime": "8000", "depth": "20", "goParam": "depth" }
```

| 字段 | 说明 |
|---|---|
| `goParam` | 当前生效的思考预算类型：`"depth"`（按深度）或 `"movetime"`（按毫秒）。**默认 `"depth"`（界面显示 `20`）**；界面已去掉 depth/movetime 切换，UI 始终按 depth 显示和调整（启动时若配置不是 depth 会自动改回 depth）。如需固定毫秒预算，可退出助手后手改运行时配置的 `goParam`/`movetime`（此时界面上的 depth 数值不参与计算） |
| `depth` | 深度值（UCI `go depth N` 的意图值）；界面强度滑条范围 13–54（左=最快 2 秒，右=顶格 8 秒；范围外的旧值启动时自动归一化），默认 `20` |
| `movetime` | 时间预算毫秒；默认 `8000`，仅在 `goParam="movetime"` 时生效（非法值回退 `3000`）。界面已无入口，仅配置保留 |

**实现细节（`app/chess/engine.py::resolve_go_command`）**：Pikafish 在同时给 depth 时会忽略 movetime，而无界深搜在复杂局面可能超过 35 秒读超时，所以 `goParam="depth"` 时程序会把深度意图**换算成有界时间预算**：

```
goParam="depth"  → 实际 movetime(ms) = clamp(depth * 150, 2000, 8000)
goParam="movetime" → 直接使用 movetime（限制在 1000–60000 ms；非法值回退 3000）
```

即 **基础预算 depth=20 → 3000 ms**；depth ≤ 13 为 2000 ms 下限，depth ≥ 54 封顶 8000 ms。12-28 实测 1.5 s 可达 depth 24、3 s 可达 depth 27，原 `depth * 400 = 8 秒` 的默认预算明显偏慢，已调为 3 秒基准（界面上仍显示 `20`）。12-28 曾试过把默认切到 `movetime`，但界面直接显示毫秒（8000、按 − 后 2000）不符合"20 步"的使用习惯，已回退为 `depth` 默认。

**按难度自适应（2026-12-29 起，`app/chess/pace.py`）**：实际思考时间不再固定，而是模拟人下棋「简单步快、困难步慢」——

```
每步先做 0.6 s 的 MultiPV=3 快速探测 → 取最佳与次佳候选分差 gap（厘兵）
基础难度 = clamp((260 - gap) / 252, 0, 1)（只有 1 条候选 / 唯一应着 → 0.03）
难度 = 基础难度 × 阶段系数（开局 ≥28 子 ×0.25；23–27 子 ×0.70；残局 ≤9 子 ×0.8；其余 ×1.0）
实际思考时间 = 基础预算 × (0.55 + 1.2 × 难度)，钳制在 1200–9000 ms
```

默认 depth 20：**简单约 1.6 秒、困难约 5.2 秒**（开局普遍 ~2.5 秒，中局关键选择更久）。探测失败时按默认难度 0.5（基础 ×0.55~1.75 的中段）处理，不影响出招。鼠标悬停在滑条/档位数字上会显示区间 tooltip（`describe_strength_slider`，例如 `强度滑条：往左越快、往右越强，最右为顶格｜depth 20 … → 思考 1.6–5.2 秒（简单快、困难慢）`）。

**引擎崩溃/非法命令的处理**：Pikafish 收到与局面不匹配的 `position ... moves ...`（例如识别抖动产生的非法着法序列）会打印 `CRITICAL ERROR: ... Illegal move: <move>` 并直接退出（实测 exit code 1/5）。现处理方式：

- 引擎 stdout 由后台读线程写入队列（`_start_reader`），读端带超时、遇 EOF 立即返回，**不再在进程退出后忙等 35 秒**；
- `_eof_event` / `poll()` 判定引擎已退出 → `_ensure_alive()` 重启引擎（`CREATE_NO_WINDOW`，stderr 追加到 `%APPDATA%\ChessHelper\logs\pikafish_stderr.log`）→ **改用不含 moves 的裸 FEN 重试一次**；确认无着法且引擎仍活着时才走"静默挂死退化重试"分支；
- 启动握手要求收到 `uciok`/`readyok`；`start()` 内部对"启动后立即退出"（如偶发 exit code 5）**自动重试 3 次**（间隔 0.3 s），每次都把 stderr 以追加方式写入 `%APPDATA%\ChessHelper\logs\pikafish_stderr.log`（带时间戳与尝试序号），最终失败时把退出码与 stderr 尾部写进日志；
- 并发分析用递增的 `analysis_seq` 去重：新局面上门时 `get_bestmove(abort_check=...)` 会让排队中的旧请求拿到锁后立即放弃、过期的搜索结果直接丢弃，不再出现旧请求逐个白跑一轮。

---

## 3. `app/json/log_config.json`

```json
{
  "log_level": "INFO",
  "log_to_file": true,
  "log_to_console": true,
  "max_log_size_mb": 10,
  "backup_count": 5,
  "log_format": "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
  "date_format": "%Y-%m-%d %H:%M:%S"
}
```

- `log_level` 可改为 `DEBUG` 以记录更多识别细节（文件 logger 初始化在 `context.py::setup_logging`，启动时读取一次）。
- 日志文件按天切分：`chess_helper_YYYYMMDD.log`，单个文件 10 MB 轮转、保留 5 份。
- 注意：大量 `print()` 调试输出（`[continuous] region=...`、`[DEBUG_GRID] ...`、`定时清理重启...`、`初始定位成功` 等）**不进文件**，只到 stdout/stderr；需要时用重定向方式启动（见 AI_HANDOFF §4）。

---

## 4. 换机器 / 换分辨率 / 换游戏皮肤后怎么办

1. 先正常打开微信 JJ象棋小程序并**进入一局对局**（停在大厅/结算页无法定位棋盘）。
2. 启动助手，等待自动定位（首次可能要几十秒，见 AI_HANDOFF §7「启动慢」）。
3. 若棋盘区域偏移/裁切：
   - 优先什么都不改——`_detect_jj_grid()` 会按当前窗口实时格线自标定，窗口移动缩放也会跟随；
   - 仍失败：在助手菜单点「重新定位」，按提示手动框选棋盘两个角（`ManualPositioner`），结果写入运行时配置的 `regions.board`（`left/top/width/height`）；
   - 想彻底清掉旧标定：退出助手后删除 `%APPDATA%\ChessHelper\game_config.json`（回到仓库默认配置）；或只改其中的 `JJ.regions` / `JJ.board_coords`（不要改 `app/json/game_config.json`，那是出厂默认）。
4. 若 DPI 缩放或显示器改变：确认 Windows 显示缩放为固定值；助手窗口位置/大小记忆在 `window_state.json`，异常时删除该文件即可恢复默认布局。
5. 引擎找不到：按 §6 放置 `pikafish.exe` + `pikafish.nnue`。

---

## 5. `%APPDATA%\ChessHelper\window_state.json`

```json
{ "geometry": "<Qt QByteArray.saveGeometry().toBase64() 字符串>" }
```

- 由 `main_window.py::_save_window_state()` 原子写入（关闭窗口 `closeEvent`、退出 `on_exit` 时保存）；启动时 `_restore_window_state()` 恢复，恢复后执行 `_clamp_to_screen()` 防止窗口跑到屏幕外/顶部置顶工具栏下方。
- 该文件与显示器分辨率/缩放绑定；换显示器后若窗口不可见，删除本文件即可。

---

## 6. Pikafish 引擎放置

- 代码解析顺序（`engine.py::_get_default_engine_path`）：
  1. `%APPDATA%\ChessHelper\Pikafish\pikafish.exe`（Windows 自动补 `.exe`）；
  2. 仓库内 `app/Pikafish/src/pikafish.exe`（开发模式兜底）。
- NNUE 权重 `pikafish.nnue` 需与 exe 同目录（引擎运行时按相对路径/工作目录查找，建议两个文件放一起）。
- 仓库 `.gitignore` 排除了 `Pikafish/` 目录（约 55 MB：exe 6.6 MB + nnue 48.4 MB），**clone 后必须自行准备**：
  - 官方源码/发布：<https://github.com/official-pikafish/Pikafish>（选 Windows x86-64 构建；NNUE 随发布包或按官方说明下载）。
  - 本机当前可用副本：`D:\Doubao\chess-helper-app\app\Pikafish\src\pikafish.exe` 与 `pikafish.nnue`（2026-12-26 实测存在）。
- `app/main.py::_ensure_engine_files()` 会在启动时尝试把 `app/Pikafish/src` 下的引擎复制到 `%APPDATA%\ChessHelper\Pikafish\`，但复制失败是静默的，不影响启动（引擎真正被调用时才报错）。

---

## 7. 模型与类别映射

`app/models/jj_piece_map.json`（JJ 微调模型，16 类，下标即模型输出维度）：

| 下标 | 字符 | 含义 | 下标 | 字符 | 含义 |
|---|---|---|---|---|---|
| 0 | `a` | 黑方 炮/砲（cannon） | 8 | `.` | 棋盘上的提示标记点（可走点等） |
| 1 | `b` | 黑方 象/相（bishop） | 9 | `A` | 红方 仕/士 |
| 2 | `c` | 黑方 另一种炮/砲样式（JJ 不同皮肤字形） | 10 | `B` | 红方 相/象 |
| 3 | `k` | 黑方 将/帅（king） | 11 | `C` | 红方 炮/砲 |
| 4 | `n` | 黑方 马（knight） | 12 | `K` | 红方 帅/将 |
| 5 | `p` | 黑方 卒/兵（pawn） | 13 | `N` | 红方 马 |
| 6 | `r` | 黑方 车（rook） | 14 | `P` | 红方 兵 |
| 7 | `-` | 空交叉点 | 15 | `R` | 红方 车 |

> 大小写约定：**小写 = 黑方，大写 = 红方**；`-` 空点，`.` 标记点。`a/b/c` 三个炮/象类是为兼容 JJ 不同皮肤的字形/变体保留的细分类，后处理会归并到合法棋子。
>
> `jj_piece_model.onnx` 为 2026-12 微调版（237 个人工标注棋子样本 + 783 负样本，留出集 236/237 ≈ 99.6%，炮/卒/兵/砲混淆问题已解决）。训练/回滚记录见 `retrain/work/NOTES.md` 与 `retrain/backup/RESTORE.md`（训练集、旧模型二进制未入库，仅脚本/标注/笔记入库）。

---

## 8. 环境变量

| 变量 | 作用 |
|---|---|
| `DEBUG_GRID=1` | `board_locator.py` 打印格线标定细节：`xs/sx/ys/sy`、`band_ok`、最终 `region=(left,top,width,height)`，并在检测处输出圆盘/行投影诊断（约 1213、1261、1338 行） |
| `COL_FRAMES` | 仅 `retrain/work/collect.py` 训练采集使用（见 `retrain/work/NOTES.md`），运行助手不需要 |

---

## 9. 常用配置操作速查

```powershell
cd D:\Doubao\chess-helper-app

# 改完配置后重启助手（先停旧实例，命令见 AI_HANDOFF §4）
# 配置文件为运行时文件（先退出助手再改）：
notepad "$env:APPDATA\ChessHelper\game_config.json"
# 例如关闭 30 分钟自动重启：把 "auto_restart_minutes" 改成 0
# 想恢复出厂默认：删除该运行时文件后重启（下次保存会重新生成）

# 查看今天的文件日志（实时跟随）
Get-Content "$env:USERPROFILE\Library\Logs\chess-helper-app\chess_helper_$(Get-Date -Format yyyyMMdd).log" -Wait -Tail 30

# 带 stdout/stderr 重定向启动（才能看到 print/DEBUG、[startup] 启动耗时与自动重启日志）
Start-Process -FilePath ".venv\Scripts\python.exe" `
  -ArgumentList "-u app\main.py" -WorkingDirectory "D:\Doubao\chess-helper-app" `
  -RedirectStandardError "gui_err.log" -RedirectStandardOutput "gui_out.log" `
  -WindowStyle Hidden

# 运行单元测试（78 个，离线）
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
```
