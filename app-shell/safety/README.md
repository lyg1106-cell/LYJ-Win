# app-shell/safety — 安全/隔离+引擎分流核心逻辑（原型，未真机验证）

未知 exe 仅提醒不隔离、宿主-客户机通道白名单、共享默认
单目录只读、三引擎分流判定（2026-12-28 口径）。本模块是
纯逻辑原型：只做判定与状态机，不验签名、不解析 PE、不起
引擎、不碰真实文件，**未真机验证**；签名状态/架构/驱动
需求由平台层（router/exe_router.py 等）解析后注入。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块
（feedback / router / icons / input / display / netaudio /
storage）一致。移植 Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `SignatureStatus` / `ExeOrigin` / `PromptChoice` / `Channel` / `ExeArch` / `Engine` | `enum class` |
| `ExeProfile` / `PromptAssessment` / `DecisionRecord` / `ChannelSpec` / `ChannelChange` / `SharedFolderPolicy` / `HostCapability` / `ExeRequirement` / `EngineCandidate` / `EngineRecommendation` | `data class`（校验逻辑进 `init`） |
| `parse_channel` / `validate_channel_config` / `recommend_engine` | 同名顶层函数或 `object SafetyCore` |
| `ReminderGate` / `ChannelManager` | 同名 class；返回的指令 dict 改 sealed class，由平台层执行运行/快照/开关通道 |
| 时间戳由调用方注入 | `System.currentTimeMillis()` 在平台层取后传入，核心逻辑不读时钟（可测） |
| 记住选择/决策记录的持久化 | 平台层落 DataStore/文件，只存哈希与因子，不存文件名与内容 |

## 内容

- `safety_core.py`
  - **未知 exe 提醒** `ExeProfile` / `ReminderGate`：
    无签名（签名无效同计）/ 网络下载 / 首次运行三因子
    满足其二才弹提醒，单因子不打扰；兼容清单内不弹；
    三选项继续 / 先快照 / 取消，**默认焦点为「取消」
    （零副作用，7455Muse 裁决 2026-12-28），「先快照」
    是推荐按钮但非默认焦点**（`default_focus=CANCEL`、
    `recommended_choice=SNAPSHOT_FIRST`），
    弹窗文案写明不隔离不拦截、确认后照常运行；记住
    选择后同哈希不再弹（哈希变了重新判定），取消不
    记住（下次再提醒，不把程序永久堵死），设置可清除
    记住的选择；决策记录只记哈希/因子/选择/时间，
    不记文件名与内容。先快照指令要求平台层快照成功
    后再运行，失败明示不静默降级。
  - **通道清单** `Channel` / `CHANNEL_SPECS` /
    `ChannelManager`：显示/输入/音频/NAT/vsock/共享
    目录/剪贴板七条白名单，**清单外一律默认关、拒绝
    开启**（摄像头、USB 直通等新通路须先登记进清单
    再开放）；默认全开，显示/输入会话必需不可关
    （关了锁死在 Windows 外）；剪贴板/共享依赖 vsock，
    开依赖项连带开 vsock、关 vsock 连带关依赖项，
    级联全部明示不静默；配置校验抓清单外键、非布尔、
    必需通道被关、依赖断裂。
  - **共享策略** `SharedFolderPolicy`：默认单目录只读、
    沙箱外不可见；多目录/改可写须用户显式确认；
    路径须宿主绝对路径且无 `..` 穿越。
  - **引擎分流** `recommend_engine`：三引擎原生 ARM64
    虚拟机（Root+硬件虚拟化同时具备才可用）/ 免 Root
    QEMU x86 / Wine 辅助。内核驱动按驱动架构定死：
    x86/x64 驱动只能 QEMU 真 Windows，ARM64 驱动只能
    原生，无对应引擎时明示无引擎可跑、不假装；USB/COM
    连机首选 QEMU fd 直通+宿主代理（刷机写入仍宿主
    二次确认）；ARM64 exe 原生首选、Wine 受限回退；
    x86 exe 默认 QEMU 兼容优先、优先快时 Wine 首选；
    **x64 全档标「实验」徽章**、不作卖点；未知架构
    默认真虚拟机。候选全列含跑不了与理由，回退链只含
    当前宿主真能跑的；驱动文案按引擎分（原生仅已测、
    完整归虚拟机、Wine 不承诺）。
- `reminder_chain_core.py` — **安全提醒链**（M0-10）：
  在 `ReminderGate` 判定之上补齐整链状态机
  `ChainSession`（排队→弹窗等选→快照中→快照失败
  二次确认→放行/取消）。弹窗规格 `DialogSpec` 按钮序
  固定取消 / 先快照再运行（推荐高亮）/ 仍要运行，
  **默认焦点「取消」**，回车/空格激活当前焦点，返回
  键/ESC/点弹窗外/弹窗被关闭一律等同取消零副作用，
  记住勾选默认不勾；快照能力未核实明示警告、已核实
  不可用按钮禁用带原因（不静默消失）。选先快照先出
  `SnapshotPlan`（名含时间+哈希前缀），快照成功须给
  snapshot_id 才放行并带回滚点；**快照失败/结果未
  核实不自动降级直接运行**，二次确认默认焦点仍取消，
  明确选仍要运行只放行这一次、不把「继续」写进记住；
  记住先快照下次不弹窗直接快照，失败仍二次确认。
  决策记录终态才经 `ReminderGate.resolve` 写入（快照
  没出结果不记已放行）；诊断摘要哈希只给前 12 位，
  无文件名路径。`ReminderQueue` 多程序弹窗一次一个
  FIFO 排队、同哈希合并、排队可取消。`AcceptanceSession`
  M0-10 八项验收（默认未测、标通过须证据）。
  移植 Kotlin：枚举→`enum class`，规格→`data class`，
  `ChainSession`/`ReminderQueue` 同名 class + `StateFlow`，
  平台层按 `instruction()` 渲染弹窗/打快照/放行，
  结果回注 `snapshot_result()`。
- `test_safety_core.py` — 自测 57 项：
  `python3 test_safety_core.py`
- `test_reminder_chain_core.py` — 自测 53 项：
  `python3 test_reminder_chain_core.py`

## 缺口（未做 / 待真机）

- 平台层未接：Authenticode 签名真校验、下载标记
  （Mark-of-the-Web/来源应用）真读取、首次运行与记住
  选择真持久化、提醒弹窗 UI 真渲染与焦点/返回键真
  事件、快照真执行与失败注入、放行真启动 exe、
  弹窗与 Windows 内运行请求的真拦截点（文件关联/
  共享目录双击/下载完成打开）未接，链路时序与
  快照耗时未真机调参、
  通道开关真下发（QEMU 设备增删/vsock 监听/剪贴板
  监听启停）、共享目录真挂载与符号链接 realpath 校验。
- 引擎可用性判定输入（Root/硬件虚拟化/QEMU/Wine 包
  就绪）靠平台层探测，未写探测器；原生引擎 USB 直通、
  ARM64 Windows 跑 x86/x64 的实际兼容面未真机实测，
  分流等级为规格推断。
- USB 直通、摄像头、麦克风独立通道未登记进清单
  （按口径默认关）；登记时须补默认/可关/依赖/风险
  说明再开放。入站端口转发、桥接网络不在本清单模型内
  （netaudio 模块另管，默认不开放入站）。
- 提醒因子权重未调参：签名无效与无签名同权、来源
  不明不计因子，是否加严待真机与用户反馈；兼容清单
  命中判定（版本/哈希粒度）由 compat-core 定义，
  本模块只消费布尔结果。
