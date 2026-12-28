# app-shell/basedrv — 基础驱动注入计划 + 输入就绪判定（原型，未真机验证）

进桌面能用全链判定：基础驱动注入计划（存储/网络/显示/
输入必需类别、签名与架构拦截、virtio 按需注入、回退设备
降级明示）→ 输入就绪判定（触摸/鼠标/键盘各验一次、悬浮
钮只进桌面显示、外接键鼠状态如实）→ 进桌面后验收清单
（2026-12-28 口径，对应里程碑 0 的 M0-09）。纯逻辑原型：
不下载驱动、不注入镜像、不起进程、不碰真实文件，驱动包
清单与输入通道信号由平台层注入，**未真机验证**。
不打包分发微软/厂商驱动二进制：本模块只排计划，驱动包
来源必须是官方渠道（virtio-win/厂商）或我们自写 INF。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块一致。移植
Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `Arch` / `Engine` | 与 image/launch/ 共用一份 `enum class` |
| `DriverCategory` / `DriverSource` / `SignatureState` / `InjectionPhase` / `PlanVerdict` / `ChannelState` / `InputVerdict` / `CheckResult` | `enum class` |
| `DriverPackage` / `PlanStep` / `InjectionPlan` / `InputSignals` / `InputReadiness` | `data class`（校验进 `init`） |
| `build_injection_plan` / `assess_input_readiness` | 同名顶层函数或 `object BasedrvCore` |
| `AcceptanceSession` | 同名 class + `StateFlow`；验收结果由平台层喂入 |

## 内容

- `basedrv_core.py`
  - **驱动包模型** `DriverPackage`：类别/架构清单/来源
    （系统自带、virtio 官方、厂商官方、自写 INF-only、
    来源不明）/签名状态（已核实、声称未核实、未签名、
    没探出来）/版本/客户机内 INF 路径（拒引号换行通配
    防注入、必须 .inf 结尾）/设备是否已挂载（None=没
    核实不许当有）构造期校验。
  - **注入计划** `build_injection_plan`：驱动文案按引擎
    分（原生仅已测 ARM64、完整归虚拟机、Wine 不适用
    明示不假装）；来源不明、架构不符、未签名（含
    INF-only catalog 未签名）、签名未核实/没探出来一律
    拦截给人话原因；设备未挂按需跳过不全量塞、没核实
    可注入但警告；存储 boot 关键进 WinPE/boot 阶段，
    网络/显示/输入必需类离线注入，可选类（声音/串口/
    气球）首启在线安装；同类二选一不重复注入
    （viostor/vioscsi）；必需类被拦靠回退设备（IDE/
    SATA、e1000、基本显示、PS/2+USB tablet）判降级
    明示，无回退判拦截；x64 全档实验标；脱敏摘要只给
    判定计数不带路径。
  - **输入就绪判定** `assess_input_readiness`：没进桌面
    一律不判就绪、输入悬浮钮不显示（首页/设置/安装中
    同理）；指针（触摸/鼠标）与键盘（安卓软键盘/Win
    触摸键盘任一）都须真验证才算通，通道在未验证/没
    核实不冒充可用；三路全验就绪、能操作但未全验降级
    明示哪路、指针或键盘缺已验证通道拦截明示；外接
    键鼠不参与就绪门槛（直接触摸也要能用），状态分
    已验证/已连接未验证/未连接/未核实如实显示。
  - **验收清单** `AcceptanceSession`：M0-09 八项（显示
    分辨率档、触摸、鼠标、呼出键盘、网络 NAT、声音、
    外接键鼠状态、悬浮钮），默认未测不冒充通过，标
    通过必须给证据说明，必需项全过才可回填兼容口径，
    失败/未测必需项明示下一步。
- `test_basedrv_core.py`：自测 44 项（包校验、计划齐全/
  拦截/回退/二选一、输入就绪四档、验收清单）。

## 缺口（未真机，如实标注）

- 平台层未接：virtio-win 官方包获取与清单解析、签名真
  核实（Authenticode/catalog）、离线注入真执行（DISM/
  应答文件驱动路径衔接）、QEMU 设备挂载真探测、输入
  通道真信号（触摸/鼠标/键盘回显验证）均未接。
- 驱动包名/类别/回退设备为规格口径：virtio 各驱动在
  Win7/10/11 x86/x64 的实际可用性与签名、ARM64 是否
  有可用签名 virtio 驱动、基本显示分辨率档上限均未
  真机实测，待 M0-09 校准；Win7 老系统驱动差异未细化。
- 与 unattended/ 应答文件驱动路径、launch/ QEMU 设备
  参数、input/ 输入映射、display/ 分辨率档、netaudio/
  NAT 与声音的衔接为口径对齐，未做跨模块真调用串联。
- 验收证据只收文字说明，截图/日志附件与兼容数据库回填
  格式未对接。
