# app-shell/unattended — 无人值守安装/首启（原型，未真机验证）

无人值守装到可登录桌面全链判定：安装配置校验→应答文件
生成与落位计划→阶段判定→分阶段超时→恢复判定→安装会话
（2026-12-28 口径，对应里程碑 0 的 M0-08）。纯逻辑原型：
不起进程、不写介质、不碰真实文件，阶段信号/时间戳由平台
层注入，**未真机验证**，阶段预算为设计规格、待真机调参。
镜像从微软官方拉取或用户导入，不打包分发微软文件；本模
块只生成我们自己的应答文件文本，不含微软二进制/驱动，
产品密钥不内置、不生成、不猜测。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块一致。移植
Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `WindowsVersion` / `Arch` | 与 image/ 共用一份 `enum class` |
| `InstallStage` / `TimeoutVerdict` / `RecoveryAction` | `enum class` |
| `InstallConfig` / `AnswerFilePlan` / `StageSignals` | `data class`（校验进 `init`） |
| `generate_answer_file` / `classify_stage` / `check_timeout` / `decide_recovery` | 同名顶层函数或 `object UnattendedCore` |
| `InstallSession` | 同名 class + `StateFlow`；阶段信号/桌面到达由平台层喂入 |

## 内容

- `unattended_core.py`
  - **配置校验** `InstallConfig`：官方实际组合才支持
    （Win11 无 x86、Win7 无 ARM64，不假装能装）；映像序
    号、用户名（保留名拒绝）、计算机名、区域/时区、驱动
    路径（拒引号换行防注入）、磁盘下限构造期校验；产品
    密钥只接受用户自备 5×5 格式，空=不写入不承诺激活；
    x64 全档实验标；无密码/跳硬件检查/Win7 停更明示警
    告；脱敏摘要密码密钥永不出现。
  - **应答文件生成** `generate_answer_file`：三 pass
    （windowsPE 区域/整盘 GPT 分区 EFI+MSR+Windows/映像
    序号/驱动注入路径/Win11 LabConfig 跳 TPM 等硬件检查
    +BypassNRO 本地账户；specialize 计算机名/时区；
    oobeSystem 跳 OOBE、本地管理员账户、自动登录一次、
    首次登录清理 Panther 应答文件副本）。用户输入全经
    XML 转义；密码明文只在此文件内。
  - **落位计划** `plan_answer_file`：独立应答介质根目录
    与官方 ISO 同时挂载，不改官方 ISO；进桌面后卸载介质
    并删除；对外只给 SHA-256 与脱敏摘要，内容禁止进日
    志/诊断包。
  - **阶段判定** `classify_stage`：备介质→WinPE→展开映
    像→specialize/OOBE→首次登录→桌面，按最靠后明确信
    号判定；全无信号 UNKNOWN 不猜，进程活着不算进桌面，
    桌面只认明确就绪信号，失败信号优先于一切。
  - **超时判定** `check_timeout`：分阶段预算（展开 120
    分钟、首启 90 分钟等设计值，TCG 慢给足有上限）；无
    进展 15 分钟先警告不自动杀，超预算停原地明示不无限
    等待、不假装进桌面；超时只给判定不自动动盘。
  - **恢复判定** `decide_recovery`：PE/展开失败半成品盘
    删除重建（须用户确认）、首启中断从系统盘继续不重
    装、自动重试上限 2 次超了交用户（有快照可回滚须确
    认，快照未核实不许当有）；官方 ISO 永远保留不动。
  - **安装会话** `InstallSession`：阶段只向前推进、旧信
    号不倒退、进桌面前进程退出（哪怕退出码 0）算失败、
    输入悬浮钮只进桌面后显示、首启自动快照只触发一次、
    checkpoint 落盘/冷启动恢复（损坏抛错回退重探不猜）、
    进度只报阶段名不编造百分比。
- `test_unattended_core.py`：自测 72 项（配置校验、应答文
  件 XML 良构与三 pass、阶段/超时/恢复判定、会话状态机）。

## 缺口（未真机，如实标注）

- 平台层未接：应答介质制作与挂载（虚拟软盘/第二 ISO 形
  态未定）、阶段信号真来源（guest agent/安装日志标记/
  画面判定均未做）、桌面到达信号、快照真执行、checkpoint
  真落盘均未接。
- 应答文件未在真机/真镜像上跑过：分区布局、映像序号与
  官方 ISO 实际映像对应、LabConfig/BypassNRO 在当前
  Win11 版本是否仍有效、Win7 应答差异（老 pass 行为）
  均待 M0-08 实测校准；驱动注入路径只声明不承诺驱动
  可用（virtio 驱动包来源与签名见 drivers/ 口径）。
- 阶段预算与无进展阈值为设计值，TCG 实际展开/首启耗时
  待真机调参；自动登录一次后密码策略、本地账户命名与
  用户改名流程未做 UI。
- 与 onboarding/ 七步引导、launch/ 启动状态机、storage/
  快照的衔接为口径对齐，未做跨模块真调用串联。
