# 象棋助手（Chess Helper）· Windows 本机版

一款中国象棋辅助工具：实时识别微信小程序 **JJ象棋**（并适配 **天天象棋**）的棋盘，调用 **Pikafish** 象棋引擎计算推荐着法，在独立的置顶窗口中显示棋盘镜像、推荐走法与走子箭头。

> 本仓库是在上游开源项目基础上的 **Windows 本地 fork**，重点适配了微信小程序窗口、高 DPI 屏幕、JJ 皮肤识别与长时间稳定运行。
> 默认只读取屏幕画面并在自己的窗口中显示建议，**不注入游戏进程**。开启「自动走子」后，助手会用系统鼠标事件自动替你点击游戏棋盘走出推荐着法（默认关闭，开关状态会记住）；该模式仍只靠屏幕识别局面，不读写游戏内存。任何第三方辅助都可能违反游戏用户协议，使用风险自负；仅供学习交流。

---

## 文档导航（给使用者与接手 AI）

- 📘 **[`docs/AI_HANDOFF.md`](docs/AI_HANDOFF.md)**：AI/开发者交接文档——架构、线程模型、模块地图、调试命令、已知坑、后续待办（**接手前先读**）。
- ⚙️ **[`docs/CONFIG.md`](docs/CONFIG.md)**：配置文件与路径逐项说明（`game_config.json`、日志、窗口状态、引擎、模型、环境变量）。
- 🧠 **[`retrain/work/NOTES.md`](retrain/work/NOTES.md)**：棋子识别模型微调记录与训练/回滚流程（历史文档）。

---

## 功能特性

- **自动窗口识别与跟随**：按窗口标题查找 JJ象棋/天天象棋，窗口移动、缩放后实时换算棋盘区域；支持高 DPI（本机 2520×1680 @175%）。
- **自动棋盘标定**：格线投影 + 圆盘连通域 + Hough 直线多重检测，适配多种棋盘皮肤；失败时按经验比例兜底，也支持手动两点定位。
- **棋子识别**：ONNX 微调模型（JJ 16 类，炮/卒/兵/砲混淆已解决，留出集准确率约 99.6%），多帧投票与合法性后处理。
- **Pikafish 引擎**：默认 `depth 20`（界面显示 20；实际思考时间像人一样随局面难度变化：简单步约 1.6 秒、困难步约 5.2 秒，参数悬停显示区间；基础预算按 depth 2–8 秒映射、movetime 1–60 秒直通，再按难度系数 0.55–1.75 伸缩并钳制在 1.2–9 秒）；分析永远只发裸局面（不携带历史着法，避免非法着法序列让引擎 `Illegal move` 退出）；引擎异常退出会自动重启并重试，启动阶段失败会在内部自动重试 3 次；并发局面请求只保留最新一次分析结果；若引擎持续无法启动，会自动请求重启助手进程（60 秒冷却，防循环），由助手启动时预拉起的独立看门狗进程负责拉起新实例（`%APPDATA%\ChessHelper\logs\watchdog.log` 记录拉起结果）。
- **自动走子（新模式，默认关闭）**：点亮「自动走子」后，轮到己方时助手会把引擎推荐着法自动点击到游戏棋盘上（起点→终点两次点击，点完把鼠标移回原位）。落子前等待按难度随机（简单局面 0.9–1.8 秒，困难局面 2.0–3.5 秒），「起点→终点」两次点击的间隔随机 0.22–0.62 秒，落子节奏不固定、像人下棋；等待期间会持续采样画面局面，一旦发现和推荐时不一致就放弃本次点击。点击前会复核局面没过期、起点是我方棋子、游戏窗口在前台且点击点没被遮挡；点击后等识别到棋盘变化，没变化会安全重试一次；变招等非主推荐不会自动点。日志/提示关键字「自动走子」。
- **稳健运行**：单实例锁防重复启动；识别队列有界（处理跟不上时丢旧帧，内存与延迟可控）；结算画面/异常遮挡 latch 防误判卡死；ONNX/OpenCV 线程限流避免占满 CPU；默认每 30 分钟自动拉起新进程清理内存/线程；启动阶段写 `[startup]` 耗时日志。
- **窗口可自由缩放并记忆位置**：自动避开顶部置顶工具栏与底部停靠栏。
- **自动续局与巡查**：开启「自动走子」后自动处理「再来一局」、关闭快速升级弹窗、段位提升页返回；「巡查」按钮（右键可调巡查间隔，默认 75s）在棋子长时间不变时按阶梯自愈：L1 窗口最小化/被遮挡置前 → L2 匹配结算「确定」/大厅「10分钟」点击 → L3 Kimi 视觉兜底（限次/日额度与最低余额保护）→ L4 写 WorkBuddy 工单；底栏显示 Kimi 余额（15 分钟自动刷新、点击重查）。
- **界面与强度滑条**：主要按钮为「开始/停止」「自动走子」「巡查」「退出」「定位」，另有「引擎强度滑条（左快右强、最右顶格，对应 depth 13–54，不显示档位数字，悬停看思考区间）」和 Kimi 余额按钮；主题、棋盘皮肤、己方颜色锁定保留为配置项。已去掉变招、刷新、识别模式切换、更换主题/棋盘、己方锁定菜单、depth/movetime 切换等不常用入口。
- **配置分离**：仓库内 `app/json/game_config.json` 是只读默认值，运行时改动写入 `%APPDATA%\ChessHelper\game_config.json`，不污染 git。

---

## 快速开始（Windows 10/11）

### 1. Python 环境

- 需要 Python 3.10（本机实测 3.10.22）。
- 推荐在仓库根目录创建虚拟环境：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-windows.txt
# 若要完全复现本机版本：
# .\.venv\Scripts\python.exe -m pip install -r requirements-windows-lock.txt
```

> 本机现有 `.venv` 的 base 环境是共享 conda 环境 `D:\miniconda\envs\myenv`，请勿删除或改动该 conda 环境。

### 2. 放置 Pikafish 引擎（仓库不含引擎二进制）

下载 Windows 版 [Pikafish](https://github.com/official-pikafish/Pikafish)，把

- `pikafish.exe`
- `pikafish.nnue`

放到 `app\Pikafish\src\`（或运行后放到 `%APPDATA%\ChessHelper\Pikafish\`）。详见 [`docs/CONFIG.md` §6](docs/CONFIG.md)。

### 3. 打开游戏并进入对局

在微信中打开 **JJ象棋** 小程序，**进入一局实际对局**（停在大厅/结算页无法定位棋盘）。

### 4. 启动助手

双击 **`启动助手.bat`**，或命令行：

```powershell
cd D:\Doubao\chess-helper-app
.\.venv\Scripts\python.exe -u app\main.py
```

启动通常只需几秒（高负载时可能更久），窗口出现后会自动定位棋盘并开始分析。重复双击不会开出第二个实例（会提示已在运行）。

> 排查问题时建议带日志重定向启动，见 [`docs/AI_HANDOFF.md` §4.1](docs/AI_HANDOFF.md)。配置改的是运行时文件 `%APPDATA%\ChessHelper\game_config.json`（见 [`docs/CONFIG.md` §2](docs/CONFIG.md)）。

---

## 目录结构（简版）

```
chess-helper-app/
├─ app/
│  ├─ main.py                 # 入口（单实例锁、OpenCV 线程限制、引擎复制、[startup] 计时、异常钩子）
│  ├─ ui/                     # PySide6 主窗口、棋盘绘制、手动定位器
│  ├─ chess/                  # 定位、识别、处理器、checker、引擎、截图、配置上下文、自动走子（auto_player.py）
│  ├─ models/                 # JJ/TT ONNX 棋子模型 + 类别映射
│  ├─ json/game_config.json   # 默认配置（只读；运行时改动写 %APPDATA%\ChessHelper\game_config.json）
│  ├─ themes/                 # 深色/浅色 QSS
│  ├─ tools/                  # 路径、日志、单实例锁、工具函数
│  └─ Pikafish/src/           # 引擎 exe + nnue（需自行下载，git 忽略）
├─ docs/                      # AI_HANDOFF.md / CONFIG.md
├─ retrain/                   # 模型微调脚本与笔记（数据集/旧模型备份已于 2026-12-28 清理）
├─ tests/                     # 单元测试（unittest，离线可跑）
├─ .github/workflows/ci.yml   # GitHub Actions：py_compile + 单元测试
├─ demo.gif / demo_2.gif      # 演示动图
├─ requirements-windows.txt   # Windows 依赖
├─ requirements-windows-lock.txt  # 本机实测版本锁定
└─ 启动助手.bat
```

### 运行测试（开发）

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
```

---

## 常见问题（速查）

| 现象 | 处理 |
|---|---|
| 双击后很久没窗口 | 正常约 2 秒见窗，高负载时更慢；日志里的 `[startup] ... ms` 可看卡在哪一阶段；用任务管理器/`Get-CimInstance ... main.py` 确认进程在 |
| 双击后提示"已经在运行" | 单实例锁生效：已有助手窗口（可能在托盘/后面），关掉旧的再启动，避免多开抢引擎 |
| 提示未检测到游戏窗口 | 确认 JJ象棋小程序窗口标题为「JJ象棋」且未最小化；微信宿主窗口合并时稍等自动打分匹配 |
| 提示还没有开始对局 | 进入实际对局棋盘，不要停在大厅/结算页 |
| 棋盘偏移、裁掉一排/一列 | 窗口移动后会自动重标定；仍异常则点底部「定位」手动框选，或删除 `game_config.json` 中 `JJ.regions` 后重启 |
| 窗口被顶部栏挡住/缩不回去 | 拖动窗口边缘可自由缩放；位置异常时删除 `%APPDATA%\ChessHelper\window_state.json` 重启 |
| 卡顿、CPU 占满 | 已限制 ONNX/OpenCV 线程；确认没有多开实例；必要时用 py-spy 采样（AI_HANDOFF §4.5），并留意 OEM 性能模式弹窗 |
| 引擎不出着法 | 检查 `app\Pikafish\src\pikafish.exe` 与 `pikafish.nnue` 是否齐全；depth 换算成可变思考时间（默认 depth 20：简单约 1.6 秒、困难约 5.2 秒，随局面难度变化），用底部滑条调整（越往左越快、越往右越强，最右边为顶格 8 秒上限），悬停滑条可看当前时间区间；引擎 stderr 与启动重试记录在 `%APPDATA%\ChessHelper\logs\pikafish_stderr.log` |
| 自动走子没反应 / 没落子 | 确认已点「开始」、按钮显示「自动走子：开」、游戏窗口在前台且棋盘没被别的窗口挡住；失败时顶部会提示（日志搜「自动走子」）。若提示成功但棋子只被选中没走，可能是游戏只接受拖拽，把现象告诉我再适配 |
| 想看详细日志 | 文件日志在 `C:\Users\<你>\Library\Logs\chess-helper-app\`；DEBUG/print 需重定向 stdout 启动 |

更多细节见 [`docs/AI_HANDOFF.md`](docs/AI_HANDOFF.md) 与 [`docs/CONFIG.md`](docs/CONFIG.md)。

---

## 免责声明与许可证

- 本项目采用 MIT 许可证（见 `LICENSE`），仅供学习交流。
- 请遵守游戏用户协议与当地法律法规；因使用本工具产生的账号封禁、纠纷等后果由使用者自行承担。
- 上游项目（macOS 版）的功能演示与说明可参考 Git 历史中的原始 README。
