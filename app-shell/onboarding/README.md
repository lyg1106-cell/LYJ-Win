# app-shell/onboarding — 首次启动引导核心逻辑（原型，未真机验证）

体检判定 + 引导状态机：体检→选镜像→下载/导入→建盘→驱动
注入→首启→进桌面，中断 checkpoint 恢复、失败回退明示
（2026-12-28 口径）。纯逻辑原型：只做判定与状态机，不探
设备、不下载、不建盘、不起虚拟机，**未真机验证**，阈值
（内存/存储门槛）为设计规格、待真机调参。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块（input /
display / netaudio / storage / safety / lifecycle / image）
一致。移植 Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `CheckItem` / `CheckStatus` / `EngineOption` / `Step` / `ImageSourceChoice` | `enum class`（`EngineOption` 与 safety 的 `Engine` 共用一份） |
| `DeviceProbe` / `CheckResult` / `EngineCard` / `HealthReport` / `FailureInfo` | `data class`（校验进 `init`） |
| `run_health_check` | 同名顶层函数或 `object OnboardingCore`；探测结果由平台层（Build.SUPPORTED_ABIS / ActivityManager / StatFs / 网络回调）注入 |
| `OnboardingFlow` | 同名 class + `StateFlow` 暴露步态；`checkpoint()` 落 Preferences/文件，冷启动 `restore()` |
| 失败/恢复文案常量 `STEP_ROLLBACK` / `STEP_RESUME` | 字符串资源（i18n 时进 strings.xml），逻辑不拼文案 |

## 内容

- `onboarding_core.py`
  - **体检判定** `run_health_check`：架构/内存/存储为硬
    门槛（32 位架构、内存 <4GB、可用空间 <16GB 直接
    FAIL，两张引擎卡都置灰写原因）；Root/硬件虚拟化
    只决定原生 ARM64 卡是否可用——免 Root 优先，无
    Root 只警告并推荐 QEMU 路，不拦继续；无网络只
    置灰「下载镜像」，本地导入照常。探不出的项标
    UNKNOWN 明示未核实，不假装通过，原生卡先置灰。
  - **引擎卡置灰** `EngineCard`：置灰必带 `grey_reason`
    人话原因（缺 Root/虚拟化/硬门槛逐条列）；QEMU 档
    带实验标，原生可用时推荐原生、否则推荐 QEMU。
  - **引导状态机** `OnboardingFlow`：七步顺序推进，没选
    镜像不能跳步，选置灰引擎/无网选下载当场拒绝给
    原因；`fail_current` 停原地明示回退（建盘失败删
    半成品保镜像、驱动注入幂等重跑、首启失败保盘
    重试），不可重试失败明示拒绝；`back_to` 回退重选
    清其后标记。
  - **中断恢复** `checkpoint/restore`：每步落盘，冷启动
    回到中断步并置 `interrupted` 明示恢复动作（下载
    断点续传、半成品盘重建、首启续装）；checkpoint
    损坏/步序不连续直接抛错回退重新体检，不猜状态。
  - **口径一致**：UI 只留首页+设置（引导挂首页流程，
    无新 Tab）；输入悬浮钮只进 Windows 桌面后显示；
    未知 exe 默认焦点「取消」、先快照为推荐（safety/
    同口径）；镜像官方拉取/x64 实验标（image/ 同口径）。

## 缺口（未真机、平台层待接）

- 设备探测未接：ABI/内存/存储/Root/硬件虚拟化/网络的
  真实探测（尤其 Gunyah/KVM 可用性判定）待平台层。
- 各步真执行未接：下载续传、qemu-img 建盘、驱动注入、
  首启监控均由平台层/引擎包执行，本模块只管步态。
- 阈值未真机调参：4/6GB 内存、16/32GB 存储门槛为
  设计值，低端机与轻量版本（LTSC/x86）实测后校准。
- 引导 UI 未做：体检卡/置灰原因/恢复卡片的 Compose
  实现待 UI 原型口径落地（两页 + 苹果 HIG）。
