# app-shell/launch — 两页壳最小启动链核心逻辑（原型，未真机验证）

首页「进入桌面」全链判定：引擎选择→启动前检查→QEMU 命令
生成→启动状态机→首页视图模型（2026-12-28 口径，对应里程
碑 0 的 M0-06）。纯逻辑原型：不起进程、不探设备、不碰真实
文件，宿主能力/文件存在性/时间戳由调用方注入，**未真机
验证**，超时与内存余量为设计规格、待真机调参。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块一致。移植
Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `GuestArch` / `Engine` / `LaunchState` | `enum class`（`Engine` 与 safety 共用一份） |
| `HostCapability` / `VmProfile` / `EngineDecision` / `LaunchPlan` / `PreflightReport` / `HomeView` | `data class`（校验进 `init`） |
| `select_engine` / `build_launch_plan` / `run_preflight` / `home_view` | 同名顶层函数或 `object LaunchCore`；探测结果由平台层注入 |
| `LaunchSession` | 同名 class + `StateFlow` 暴露状态；进程拉起/退出、桌面到达信号由平台层喂入 |

## 内容

- `launch_core.py`
  - **引擎选择** `select_engine`：ARM64 客户机走原生虚拟
    机（Root+硬件虚拟化缺一不可用并写原因，未探出不假
    装可用）；x86/x64 走免 Root QEMU，x64 全档实验标；
    Wine 无桌面不能进桌面。首选引擎不可用不静默换引擎，
    回退须用户确认。驱动文案按引擎分（原生仅已测、完整
    归虚拟机）。
  - **配置校验** `VmProfile`：路径拒逗号/换行（防 QEMU
    参数注入与日志污染）、安装镜像须 .iso、vCPU/内存/
    分辨率范围校验。
  - **QEMU 命令** `build_launch_plan`：只生成 argv 元组不
    拼 shell（`shell_preview` 仅供日志展示）；存储走 IDE
    兼容路径（virtio 盘待驱动注入，后续优化），安装模式
    挂官方 ISO 从光盘启动、日常从硬盘启动；NAT 默认开、
    断网明示；USB 只预留 qemu-xhci 控制器，真机设备运行
    时经 QMP getfd+device_add fdname 动态直通，不在 argv
    写死；QMP socket 路径与显示后端由平台层注入。引擎不
    可用拒绝生成命令，不给假命令。
  - **启动前检查** `run_preflight`：引擎/系统盘/安装镜像
    未核实（None）一律拦截不假装通过；客户机内存超宿主
    额度（须给系统留 4 GiB）、可用空间 <2 GiB 拦截；每条
    拦截带人话原因与下一步，首页按钮置灰直接展示。
  - **启动状态机** `LaunchSession`：idle→preflight→
    starting→booting→desktop→shutting_down→stopped，
    任意启动阶段可转 failed 停原地明示；进桌面前进程退
    出（哪怕退出码 0）算失败不假装成功；启动超时（默认
    15 分钟）转失败明示；非法跳转抛错。输入悬浮钮只在
    desktop 显示，首页/设置/启动中都不显示。
  - **首页视图** `home_view`：只有首页/设置两页，无刷机
    入口；主按钮文案/可用/置灰原因/x64 实验徽章/状态
    文案一处生成，失败态给「重试进入桌面」并保留失败
    原因。
- `test_launch_core.py`：自测 68 项（引擎选择、配置校验、
  命令生成、启动前检查、状态机、首页视图、口径常量）。

## 缺口（未真机，如实标注）

- 平台层未接：QEMU 二进制定位与进程拉起、显示后端
  （当前 `-display none` 占位，画面渲染通道未定）、桌面
  到达信号（guest agent/画面判定未做）、关机信号下发、
  文件存在性与宿主内存真探测均未接。
- QEMU 参数未在锁定树（v11.2.0）真机冒烟：q35/IDE/
  e1000/ich9 组合、qemu32 CPU 型号、usb-tablet 坐标
  行为待 M0-05/M0-08 实测校准；virtio 存储/网卡/显示
  待驱动注入链就绪后切换。
- 原生引擎（KVM/Gunyah）命令为规格占位，未验证安卓上
  的可用形态；ARM64 免 Root 路径不存在已明示拦截。
- 启动超时 15 分钟、宿主留 4 GiB 为设计值，待真机调参；
  快照先行、被杀恢复与 lifecycle/ 的衔接未在本模块做。
