# app-shell/android — Gradle 工程骨架

软件名「栖境Win」，仓库名 `LYJ-Win`，包名 `com.lyjandroid.windows`。

> **状态：骨架落仓，未编译、未真机验证。** 本目录只是工程形态与
> 口径落位，不代表 APK 可构建，更不代表真 Windows 已跑通。
> AGP/Kotlin/compileSdk 等版本为暂定值，首次构建实测后再锁定。

## 结构

```text
android/
  settings.gradle.kts        # 只含 :app、:core:model、:core:safety、:core:launch、:core:image
  build.gradle.kts           # 插件版本走版本目录
  gradle/libs.versions.toml  # AGP/Kotlin/SDK 版本暂定，未实测锁定
  gradle/wrapper/            # 仅 properties；wrapper.jar 待首次构建补齐
  gradle.properties          # 无凭据；签名密钥永不进仓库
  app/                       # 壳本体：单 Activity、首页/设置两页占位
    src/main/AndroidManifest.xml  # 四季 alias（默认只启用夏季）+ 占位图标
    src/main/java/com/lyjandroid/windows/MainActivity.kt
    src/main/res/values/     # app_name / 主题骨架
  core/model/                # 纯 Kotlin 契约首批：TriState/Engine/两页状态，零 Android 依赖
  core/safety/               # 纯 Kotlin 契约第二批：未知 exe 提醒判定+提醒链，零 Android 依赖
  core/launch/               # 纯 Kotlin 契约第三批：启动链配置/argv/预检/状态机/首页视图，依赖 core/model
  core/image/                # 纯 Kotlin 契约第四批：镜像目录/来源/校验/ISO探测/SHA-256，依赖 core/model
```

## 口径（与 docs/KOTLIN-SHELL.md 一致）

- UI 只留「首页」「设置」两页，无刷机页/软件页/工具箱入口；
  底层驱动/USB/COM 支持照常做，需要的人进 Windows 后自己下载工具。
- 输入控制悬浮钮只在 Windows 桌面画面显示，首页/设置不显示。
- 免 Root 优先：x86/x64 走 QEMU（x64 全档标「实验」），
  ARM64 原生须 Root + 硬件虚拟化，Wine 不承诺驱动。
- 镜像从微软官方拉取或用户自备导入，不打包进 APK、不进仓库；
  产品密钥不内置、不生成。
- 未知 exe 仅提醒不隔离，默认焦点「取消」；
  驱动文案按引擎分：原生仅已测、完整归真虚拟机。
- 引擎一律外部进程 + IPC，壳内不嵌引擎源码；
  新增依赖先查许可证与体积，不引入闭源 SDK。
- `core/*` 禁止 `import android.*`；平台接线只在 `app/platform/`
  （待建），桩实现必须明示未核实、禁止假成功。

## 缺口（如实标注）

- **Gradle/Android 未编译**：本轮不跑 Gradle；wrapper.jar 未生成，本地 SDK 路径
  （local.properties）未建且不入库，依赖未下载验证。
- 版本未选型锁定：AGP/Kotlin/SDK 为暂定，Compose 未引入，
  两页 UI 真实现（Apple HIG 口径）待选型后移植。
- 四季图标仍为系统占位图标，mipmap 分档/自适应图标待打包阶段；
  alias 运行时切换逻辑待 core/icons 移植。
- core/model 契约首批已移植：TriState（三态与/或/非、wire 回读）、
  Engine/GuestArch/HostCapability/selectEngine（与 Python launch 同判定、
  x64 实验标、驱动文案按引擎分、不静默换引擎）、
  ShellPage/LaunchState/ShellState/homeView（两页、悬浮钮只进桌面显示、
  置灰写原因）；零依赖契约自测 42 项已用本地缓存的
  kotlin-compiler-embeddable 真编译真跑通过（非 Gradle 构建）。
- core/safety 契约第二批已移植：ReminderGate（三因子门槛、默认焦点
  「取消」、记住/取消不记住、兼容清单不弹）、提醒链 ChainSession/
  ReminderQueue（按钮序、回车/返回键等同取消、快照失败二次确认不
  降级、排队合并）、M0-10 AcceptanceSession；零依赖契约自测 53 项
  已用本地 Gradle 自带 kotlin-compiler-embeddable 真编译真跑通过
  （非 Gradle 构建）。通道清单/共享目录未移植。
- core/launch 契约第三批已移植：VmProfile 配置校验（路径拒逗号/
  换行防参数注入）、buildLaunchPlan（argv 列表不拼 shell、IDE 兼容
  存储、安装模式挂 ISO、NAT 默认、USB 只预留 xhci、x64 实验标）、
  runPreflight（未核实拦截、内存留 4 GiB、空间 <2 GiB 拦截）、
  LaunchSession 状态机（进桌面前退出算失败、15 分钟超时、悬浮钮
  只进桌面显示）、homeView 完整判定；零依赖契约自测 65 项已用本地
  Gradle 自带 kotlin-compiler-embeddable 真编译真跑通过（非 Gradle
  构建）。引擎选择复用 core/model selectEngine，未重复移植。
- core/image 契约第四批已移植：目录七组合（x64 实验标）、官方来源
  判定（仿冒域名/http 降级）、24h 直链过期、下载/导入校验、空间
  预检、ISO 与系统盘分离删除、ISO9660/Joliet/UDF 探测、El Torito
  可启动、卷标启发式推断、SHA-256 流式可取消、综合报告回填；
  零依赖契约自测见 core/image 自测文件，真编译真跑结果以当轮汇报为准
  （非 Gradle 构建）。平台文件 IO（SAF/下载器/续传）未移植。
- 其余 core/*（compatdb/usb/probe 等）未移植，
  Python 原型仍是契约来源；platform/ 平台接口未建；
  MainActivity 仍是占位壳，未接 core/model 状态渲染。
- 签名未接：release 无正式签名配置，密钥永不进仓库；
  APK 交付前须验 dex 类数/签名/badging，结构验证不等于真机可用。
- CI 未接安卓构建：现有 `scripts/ci_checks.py` 只验 Python 原型
  与文档口径，不假装全绿等于真机可用。
