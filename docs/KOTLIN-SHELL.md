# Kotlin 壳工程骨架规划

> 状态：Gradle 工程骨架已落仓（`app-shell/android/`，含 `:app`、
> `:core:model`、`:core:safety`、`:core:launch`、`:core:image`），**Gradle/Android 未编译、未真机
> 验证**；版本暂定待首次构建实测锁定。
> 仓库名 `LYJ-Win`，软件名「栖境Win」，包名 `com.lyjandroid.windows`。
> 本文只定骨架与移植顺序；现有 Python 原型是规格与契约来源，
> 不等于安卓端已实现，更不等于真 Windows 已跑通。

## 1. 目标与不降级口径

- 安卓里启动真 Windows 桌面；Windows 里底层驱动/USB/COM 支持照常做，
  工具箱 exe 能运行；QQ、微信等常见电脑软件按核心动作实测回填。
- 尽可能免 Root：x86/x64 走免 Root QEMU（x64 全档标「实验」展示、
  不作卖点）；ARM64 原生虚拟机须 Root + 硬件虚拟化；Wine 只是用户态
  兼容层，不承诺驱动、不冒充真 Windows。
- 镜像从微软官方拉取或用户自备导入，不打包进 APK、不进仓库；
  产品密钥不内置、不生成，只接受用户自备。
- UI 只留「首页」「设置」两页，无刷机页/软件页/工具箱入口；
  需要的人进 Windows 后自己用浏览器下载工具。
- 输入控制悬浮钮只在 Windows 桌面/运行画面显示，首页/设置不显示；
  菜单含触摸/鼠标切换、呼出/收起键盘、外接 USB/蓝牙/WiFi 键鼠状态。
- 未知 exe 仅提醒不隔离，默认焦点「取消」，
  「先快照再运行」为推荐按钮但非默认焦点；快照失败不自动降级直接运行。
- 驱动文案按引擎分：原生仅已测、完整归真虚拟机、Wine 不承诺驱动。
- 许可证 GPL-3.0-or-later + DCO；上游 GPL 组件独立进程聚合、
  附源码与署名，不与本仓代码合并（见 `docs/DECISIONS.md`）。

## 2. 工程形态（骨架已落地，未编译）

单仓 monorepo 内安卓工程已落位 `app-shell/android/`（骨架文件齐，
wrapper.jar 待首次构建补齐），
与现有 Python 原型并存：原型继续当契约与回归基准，
Kotlin 侧逐模块移植，移植完一个、对照测一个，不一次性重写。

```text
app-shell/android/
  settings.gradle.kts          # 只含 :app 与 :core:*，不引引擎源码
  build.gradle.kts             # 版本目录统一管理，禁止散落硬编码版本
  gradle/libs.versions.toml    # Kotlin/Compose/AGP 版本在此锁定（待实测选型）
  app/                         # 壳本体：两页 UI + 桌面画面 + 平台接线
    src/main/AndroidManifest.xml
    src/main/java/com/lyjandroid/windows/
      MainActivity.kt          # 单 Activity，两页导航，无第三页入口
      home/                    # 首页：状态卡、引擎卡、镜像、进入桌面
      settings/                # 设置：外观/输入/镜像存储/反馈与诊断
      desktop/                 # Windows 画面宿主 + 输入悬浮钮（仅桌面显示）
      onboarding/              # 首次启动引导七步（体检→…→进桌面）
      platform/                # 平台接口实现（见 §4），只做接线不写判定
      di/                      # 手工组装优先，避免过早引入重型 DI 框架
    src/main/res/              # 四季图标 mipmap 分档 + 自适应图标（待打包）
    src/test/                  # JVM 单测（契约测试 + golden 向量）
    src/androidTest/           # 真机/模拟器测试（未真机前只占位不宣称）
  core/                        # 纯 Kotlin 判定层，零 Android 依赖
    model/                     # 枚举/数据类/三态信号（未知≠失败）
    launch/  image/  onboarding/  safety/  compatdb/
    usb/  probe/  milestone/  router/  feedback/
    input/  display/  netaudio/  storage/  lifecycle/
    unattended/  basedrv/  icons/
```

约束：

- `core/*` 禁止 import `android.*`；判定逻辑必须能在 JVM 单测里跑。
- `app/platform/` 是唯一碰 Android API 的地方；UI 只消费状态与事件，
  不直接调 UsbManager/进程/文件系统。
- 引擎（QEMU/DroidVM/Wine）一律外部进程 + IPC，壳内不嵌引擎源码；
  QEMU 二进制的来源、签名、更新通道单独决策，不随手塞进 APK。
- 不引入闭源 SDK；新增依赖先查许可证与体积，写入 THIRD-PARTY 清单。

## 3. Python 原型 → Kotlin 模块对照

移植原则：先壳 + 契约 + 状态机，后平台真接线；
Python 自测转契约测试与 golden 向量，判定结果逐项对齐才算移植完成。

| Python 原型 | Kotlin 落位 | 移植要点 |
| --- | --- | --- |
| `launch/` 启动链 | `core/launch` + `desktop/` | 引擎选择不静默换引擎；argv 只给数组不拼 shell；进桌面前退出算失败 |
| `image/` 镜像管理+校验 | `core/image` | 官方来源判定、24h 直链过期、ISO 探测、SHA-256 流式可取消 |
| `onboarding/` 首次引导 | `core/onboarding` + `onboarding/` | 体检硬门槛置灰写原因；七步状态机中断恢复；免 Root 不拦 QEMU |
| `safety/` 安全+提醒链 | `core/safety` | 三因子提醒、默认焦点「取消」、快照失败二次确认、多程序排队 |
| `compatdb/` 兼容库+核心动作 | `core/compatdb` | 实测盖预测、待审不进清单、矩阵一格一条已审核实测 |
| `router/` exe 分流 | `core/router` | PE 解析、驱动绑引擎、x64 实验标、签名只判证书表存在性 |
| `usb/` USB 编排 | `core/usb` | 模式表判定、按物理端口绑定、迁移重枚举、未实测不宣称可用 |
| `probe/` G0–G5 判定 | `core/probe` | 前门不过后门不进、fd 四时点、假成功分流、第二轮复现 |
| `milestone/` 出口评审 | `core/milestone` | 达成与可公开分开、永不自动公开、仓库名 `LYJ-Win` |
| `feedback/` 反馈诊断 | `core/feedback` + 设置页 | 白名单字段、脱敏预览、用户确认才发、离线队列不自动发 |
| `input/` `display/` | `core/input` `core/display` + `desktop/` | 触摸/鼠标双模式、坐标同一矩阵、悬浮钮仅桌面显示 |
| `netaudio/` `storage/` `lifecycle/` | 对应 `core/*` | NAT 默认、剪贴板默认关、快照回滚确认、保活只按实测档承诺 |
| `unattended/` `basedrv/` | 对应 `core/*` | 应答文件自生成不打包微软文件、驱动按需注入未签名拦截 |
| `icons/` 四季切换 | `core/icons` + Manifest alias | activity-alias 四季、默认只启用当季、刷机/下载中不切换 |
| `integration/` 串联自测 | `app/src/test` 集成契约 | 全链合成信号回归；真机链路另行实测，不混为一谈 |

## 4. 平台接口（先桩后真）

`app/platform/` 对 core 只暴露接口，首版允许桩实现，
但桩必须明示「未核实/未接通」，禁止假成功、禁止把未知判成通过。

| 接口 | 真接线内容 | 桩期口径 |
| --- | --- | --- |
| `DeviceProbe` | 架构/内存/存储/Root/虚拟化节点/USB 枚举 | 未探出标 UNKNOWN，体检置灰写原因 |
| `EngineProcess` | QEMU 进程拉起、QMP、退出/桌面到达信号 | 无二进制明示不可用，不静默换引擎 |
| `DisplaySurface` | 帧缓冲/共享纹理、横竖屏、安全区 | 黑屏占位 + 状态文案，不冒充桌面 |
| `InputInjector` | 触摸/鼠标/键盘事件注入、外接键鼠发现 | 事件只记录不注入，状态如实显示 |
| `UsbHost` | UsbManager 授权、fd 经 SCM_RIGHTS 传 QEMU | 未授权不直通；G3 未通前预期失败 |
| `ImageStore` | SAF 导入、官方页跳转、下载与续传、StatFs | 只做校验判定，下载未接明示 |
| `SnapshotStore` | qcow2 overlay 创建/回滚/删除真执行 | 计划可生成，执行未接不报成功 |
| `ClipboardBridge`/`AudioBridge` | 双向剪贴板、声音路由、麦克风权限 | 默认关；开启须用户显式操作 |
| `KeepAlive` | 前台服务、电池白名单引导、被杀恢复卡片 | 只引导不改设置；档位未实测不承诺 |
| `Diagnostics` | 日志采集、脱敏、诊断包导出/Issue 预填 | 只生成不发送，确认后才走用户选择 |

## 5. UI 骨架（两页 + 桌面）

- 单 Activity + Compose（选型待实测锁定版本），按
  `app-shell/ui/docs/UI-DESIGN.md` 的 Apple HIG 口径实现：
  44pt 触控、语义色深浅模式、分组列表、大标题。
- 首页：环境状态、引擎三档卡（ARM64 推荐 / x64 实验标 / 导入镜像）、
  一键装 Windows 向导入口、进入桌面；体检不通过对应卡置灰并写人话原因。
- 设置：外观（四季/深浅）、输入（默认触摸/鼠标、外接键鼠、手势说明）、
  镜像与存储、反馈与诊断（唯一反馈入口）、关于与许可证。
- 桌面画面：全屏横屏优先；输入悬浮钮仅此画面显示，
  下载/刷机进行中隐藏「回首页」防误触、输入项保留。
- 无障碍：默认焦点规则在弹窗层强制（取消为默认焦点），
  回车/空格激活当前焦点，返回键等同取消；文案不出现「支持刷机」式
  明面入口话术，底层能力只在状态与诊断里如实呈现。

## 6. 构建、签名与 CI（规划）

- 构建变体：`debug`（自测）/ `release`（正式签名）；
  引擎包不进 APK 时，首启下载须校验哈希与签名、失败明示不重试死循环。
- 签名密钥永不进仓库/CI 明文；Release 附 APK + 对应源码 +
  SHA-256 + THIRD-PARTY 快照 + CHANGELOG，tag 与 APK 对应。
- CI 分层：现有 `scripts/ci_checks.py`（Python 原型 + 口径）继续跑；
  Kotlin 侧新增 JVM 单测与 lint，安卓构建与真机测试未接 CI 前
  在流水线注释明示，不假装全绿等于真机可用。
- APK 交付前验 dex 类数、签名、badging（包名/版本/minSdk），
  结构验证不等于真机可用，汇报只说实际验过的结论。

## 7. 移植顺序（与里程碑 0 对齐）

1. 骨架：Gradle 工程 + 两页空壳 + 四季 alias + core/model 契约首批
   （TriState/Engine/两页状态已移植，零依赖契约自测 42 项真编译真跑过；
   Gradle/Android 构建未跑、未真机）。
2. 契约：launch/image/onboarding/safety 四模块移植 + golden 向量对齐
   （safety 提醒契约已移植第二批：ReminderGate+提醒链+排队+M0-10，
   零依赖契约自测 53 项真编译真跑过，通道清单/共享目录未移植；
   launch 启动契约已移植第三批：VmProfile/buildLaunchPlan/
   runPreflight/LaunchSession/homeView，零依赖契约自测 65 项
   真编译真跑过，引擎选择复用 core/model；
   image 镜像契约已移植第四批：目录/来源/直链/下载导入校验/空间/
   分离删除/ISO 探测/卷标推断/SHA-256 流式/综合报告，零依赖契约
   自测 78 项真编译真跑过，平台文件 IO 未移植；
   onboarding 待移植）。
3. 启动链真接线：EngineProcess 拉起 QEMU、桌面到达信号、输入钮显隐。
4. USB 链：UsbHost 授权 + fd 传递，配合探针 G0–G5 真机判定。
5. 回填链：compatdb/feedback/milestone 接真数据，核心动作实测回填。
6. 其余模块按需移植；每步交付后继续派下一轮，直到里程碑 0 出口评审。

每步验收：JVM 单测与 Python 原型同输入同判定；真机项单独标注
「未真机」直到备用机实测证据入档（样本/刷机类只用备用机）。

## 8. 缺口与风险（如实标注）

- **未真机**：Gradle 骨架已建但未编译，Compose 未引入，
  AGP/Kotlin 版本为暂定未选型锁定、minSdk/targetSdk 未定版实测。
- QEMU 安卓构建链（PRoot+Alpine 先行、NDK/bionic 长期）未编译验证，
  fdname 补丁未 apply/未编译，G3 仍预期失败。
- 显示后端、输入注入、桌面到达信号、快照真执行、SAF/下载器、
  保活档位、各厂商杀进程策略均未接平台层、未调参。
- 商标/包名风险已知：名称 Win、四季四格窗图标、包名 windows
  三处风险，触发条件满足时 48 小时内切备选「栖境桌面」；
  仓库名已定 `LYJ-Win`，可见性与推送状态以仓库实查为准，本文不断言。
- 性能口径未实测：TCG 慢为推断，桌面/输入/稳定性底线须真机数据，
  未达标只报进度缺口、不称成品。
