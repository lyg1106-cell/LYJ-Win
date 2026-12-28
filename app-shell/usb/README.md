# usb — USB/驱动编排核心逻辑原型

栖境Win 底层驱动/USB/COM 支持的判定层：设备模式表、授权与绑定、模式迁移重枚举。UI 只留「首页」「设置」两页、无刷机入口——要的是底层支持，用户进 Windows 后自己在浏览器下载工具使用；状态只在首页卡/设置里展示。驱动文案按引擎分（原生仅已测、完整归虚拟机、Wine 不承诺），未知 exe 默认焦点「取消」、先快照为推荐（与 safety/、compatdb/ 同口径）。

**未真机验证。** 纯 Python 标准库原型，只做判定与状态机：不枚举真实 USB、不申请权限、不传 fd、不碰驱动文件。VID/PID、描述符、物理端口路径由平台层（host-agent/usb-probe 等）采集后注入，时间戳由调用方注入。

## 内容

- `usb_core.py` — 模式表判定 + 授权绑定 + 迁移状态机
  - 模式表：VID/PID 四位十六进制归一；一条一模式一路线一验证档；冲突登记拒绝，unknown/pending 不入表。路线三档：WinUSB 直通（adb/fastboot/Odin/Flashmode，ARM64 INF-only 绑系统 WinUSB）、虚拟 COM（MTK 描述符判 CDC ACM 合规时）、宿主代理（9008、MTK 不合规，客户机侧虚拟 COM 呈现）。未知设备 route=pending，不授权不直通。
  - verification 四档 `unverified/descriptor-only/handshake/flash-tested`：握手以下不许宣称「可用」，只能说「识别到疑似」；升级只许逐档升、不跳档不降档。种子表 8 条均为公开常识 VID/PID、全部 unverified，真机抓描述符核对前不承诺。
  - 授权与绑定：按物理端口+模式绑定；记住归属+默认处理应用才自动授权，首次/归属别家/非默认都问用户（非默认引导设默认处理应用）；未知设备永不自动授权；归属记忆可单清/全清（设置里清）。
  - 迁移状态机：接入→授权→绑定；刷机中途预期模式切换先 `expect_migration`，窗口（30s 设计值）内同端口重枚举且新模式在预期清单内 → 自动重绑不重复弹授权；非预期模式不重绑、超时回断开明示、非预期拔出明示不假装还在；归属记忆独立保留。
  - 诊断包字段只记 VID/PID/模式/路线/验证档/端口，不记序列号。
- `test_usb_core.py` — 自测（check 列表风格与同仓一致）

## 运行自测

```bash
cd app-shell/usb && python3 test_usb_core.py
```

## Kotlin 移植对照

| Python | Kotlin |
|---|---|
| `DeviceMode/Route/Verification/Engine/AuthDecision/SessionState` (Enum) | `enum class`，`value` 作序列化字符串 |
| `ModeEntry/DescriptorHints/ModeAssessment/AuthAssessment/TransitionResult` (frozen dataclass) | `data class`（val 字段） |
| `Binding` (dataclass) | `data class`（var 字段） |
| `ModeTable`（dict 登记/查询/逐档升级） | `class ModeTable`，`MutableMap<Pair<String,String>, ModeEntry>`；种子表改 JSON 资源加载（mode-table 单文件+Schema，App 与 INF 生成器同源派生） |
| `BindingStore` | `class` + DataStore/SharedPreferences 持久化（原型为内存 dict） |
| `DeviceSession` 状态机 | `class` + `StateFlow<SessionState>`，时间戳注入改 `SystemClock.elapsedRealtime()` |
| `decide_authorization/route_allowed_on_engine` 纯函数 | 顶层函数，判定逻辑 1:1 |
| `ValueError` | `IllegalArgumentException` |

## 缺口（未做/未实测）

- 平台层未接：UsbManager 枚举与授权弹窗、device_filter+默认处理应用注册、fd 经 QMP getfd/SCM_RIGHTS 传 QEMU、描述符真抓取与 CDC ACM 合规判定、物理端口路径真读取、归属持久化。
- 种子表 VID/PID 未真机抓描述符核对，全部 unverified；展锐/华为/LG/HTC 等模式未入种子表（归类 WinUSB 型或 COM 型复用，抓到描述符再登记）。
- 重枚举窗口 30s 为设计值，MTK 时序最苛刻，须真机调参；多设备同端口冲突、Odin 与 Heimdall 互斥的运行时仲裁未做。
- 宿主代理协议本体（9008/MTK 数据面）、虚拟 COM 驱动注入、INF 生成器均不在本模块。
- 授权/绑定状态的首页卡与设置 UI（Compose）未做；清除归属入口在设置，文案待 UI 阶段。
