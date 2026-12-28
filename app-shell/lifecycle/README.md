# app-shell/lifecycle — 后台保活+更新迁移核心逻辑（原型，未真机验证）

Windows 会话切后台/锁屏保活、被杀恢复卡片、电池白名单
只引导不改设置；应用更新保留镜像/设置、签名哈希拦截、
失败回滚、静默覆盖判失败；镜像导出/导入清单校验、中断
续传（2026-12-28 口径）。本模块是纯逻辑原型：只做判定
与状态机，不起前台服务、不装 APK、不拷文件、不算哈希，
**未真机验证**；存活/被杀/空间/校验结果由平台层注入。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块
（input / display / netaudio / storage / safety / feedback）
一致。移植 Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `SessionPhase` / `LifecycleEvent` / `RecoveryAction` / `BatteryGuide` / `UpdateVerdict` / `UpdateOutcome` / `ImportVerdict` / `TransferPhase` | `enum class` |
| `SessionSnapshot` / `Transition` / `RecoveryCard` / `BatteryGuideDecision` / `UpdatePackage` / `UpdateDecision` / `RollbackDecision` / `ImageManifest` / `ImportDecision` | `data class`（校验逻辑进 `init`） |
| `recovery_card` / `battery_guide` / `survival_promise` / `assess_update` / `assess_rollback` / `assess_import` | 同名顶层函数或 `object LifecycleCore` |
| `LifecycleMachine` / `TransferState` | 同名 class；`keep_alive` 指令由平台层启停前台服务，恢复卡片由 UI 层渲染 |
| 时间戳/空间/哈希/验签结果由调用方注入 | 平台层取 `System.currentTimeMillis()` / `StatFs` / `MessageDigest` / `PackageManager` 签名后传入，核心逻辑不读时钟不碰文件（可测） |
| 会话快照/被杀计数持久化 | 平台层落 DataStore/文件，冷启动带未关会话标记时喂 `PROCESS_KILLED` |
| 电池白名单引导 | 平台层用 `open_settings_intent` 跳系统设置页，只引导、永不替用户改设置 |

## 内容

- `lifecycle_core.py`
  - **后台状态机** `LifecycleMachine`：空闲/前台/后台/
    锁屏/被杀/恢复中六态，合法转移表驱动；切后台与锁屏
    保活（`keep_alive=True` 指令平台层维持前台服务），
    回前台直接恢复会话；被杀进 `KILLED` 弹恢复卡片、
    计数并记时间；用户主动关机任何运行态回空闲、不弹
    卡片；非法转移拒绝且状态不变、明示原因。
  - **恢复卡片** `recovery_card`：只在被杀态展示；选项
    恢复 Windows / 先不恢复，有快照多一项回滚到快照
    再恢复；客户机有未落盘写入时提示磁盘检查并如实
    写明可能丢什么（未保存文档/下载进度），不含糊。
  - **电池白名单引导** `battery_guide`：已白名单或从没
    被杀不打扰；被杀一次建议、两次以上强提示，文案
    明示去系统设置手动选「不优化」、我们不会替你改
    设置（`modifies_settings` 恒 False）。保活承诺
    `survival_promise` 只按实测档位（1/10/30/60 分钟）
    说，没实测不承诺时长。
  - **更新判定** `assess_update`：已最新/降级/签名不符/
    哈希不符（含未下完）/Windows 运行中/空间不足
    （包体×2+1GiB 预留，含回滚副本）任一拦截不装，
    签名哈希排在体验项前面；通过则明示镜像与设置
    保留、留旧版回滚副本。`assess_rollback`：成功不
    回滚，安装失败/首启崩溃/数据自检不过必回滚；
    无回滚副本明示失败并提醒不要卸载（卸载删数据）；
    `silent_overwrite` 恒 False，静默覆盖判失败。
  - **镜像迁移** `ImageManifest`（id/格式/虚拟与实际
    容量/哈希/导出版本，dict 往返）+ `assess_import`：
    同 id 已存在拦截不覆盖，文件不完整拦截、带中断
    进度可续传，大小/哈希不符拦截，空间不足（实际
    占用+2GiB 余量）拦截；通过后导入并开机自检才算
    完成。`TransferState`：拷贝→校验→完成，拷完不
    直接标完成；空间不足/被杀中断留进度可续传，
    校验失败判失败可从头来，半成品永不标完成。
- `test_lifecycle_core.py`：自测，`python3
  test_lifecycle_core.py` 全过退出码 0。

## 缺口

- 平台层未接：前台服务启停与常驻通知、冷启动被杀
  检测（未关会话标记）、电池白名单状态读取与跳设置
  Intent、APK 下载/验签/安装与回滚副本管理、镜像
  拷贝与哈希实算、StatFs 空间真读。
- 保活档位（1/10/30/60 分钟）未真机实测，承诺文案
  在实测前只能说不承诺；各厂商后台杀进程策略差异
  （ColorOS 等）未摸。
- 更新渠道（GitHub Release 拉取/增量包）、镜像增量
  导出、跨大版本镜像格式迁移未做。
