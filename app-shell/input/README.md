# app-shell/input — 输入映射核心逻辑（原型，未真机验证）

手机上用 Windows 不方便，输入适配是重点（主人 2026-12-28 定）。
本模块是纯逻辑原型：只产出抽象事件，不直接注入虚拟机，
**未真机验证**，阈值均为设计规格、待真机调参。

## 语言选择

Python 原型（纯标准库）。理由：本仓 app-shell 现有模块
（feedback / router / icons）均为 Python，先把状态机与映射逻辑
跑通自测、不依赖 Android 构建环境；逻辑无平台调用、时间戳由
调用方注入，移植 Kotlin 时按类/枚举 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `InputMode` / `Surface` / `Transport` / `DeviceKind` / `KeyboardBackend` | `enum class` |
| `InputModeController` / `GestureMapper` / `KeyboardRouter` / `ExternalDeviceRegistry` | 同名 class，状态字段照搬 |
| 事件 dict（`{"type": ...}`） | sealed class `InputEvent` 各子类 |
| `ExternalDevice` dataclass | `data class` |
| `pointer_down/move/up(pid,x,y,t_ms)` / `tick(t_ms)` | MotionEvent 适配层喂入，`eventTime` 作 t_ms |

## 内容

- `input_mapper.py`
  - **模式状态机** `InputModeController`：touch/mouse；外接键鼠接入
    自动切 mouse、最后一个断开回接入前模式；手动切换优先
    （`manual_override`），`clear_manual_override()` 恢复自动。
  - **悬浮钮规则** `floating_button_visible`：只进 Windows 桌面后
    显示，首页/设置不显示；`input_menu_items` 为菜单模型，
    下载/刷机中隐藏「回首页」、输入项保留。
  - **手势映射** `GestureMapper`：
    - 触摸模式：单指点按=左键（带坐标）、拖动=左键按下拖移、
      长按=右键、双击、双指滚动/捏合缩放、三指点按呼键盘。
    - 鼠标模式：单指拖动=相对移动光标、点按=左键（光标处）、
      双指点按=右键、双指滚动/捏合。
  - **键盘映射**：`SPECIAL_KEYS`（HID usage + Windows VK）、
    `KEY_COMBOS`（Win、Win+R/D/E/L、Alt+Tab、Alt+F4、
    Ctrl+Alt+Del、Ctrl+Shift+Esc、Ctrl+C/V/Z/S）；
    `KeyboardRouter` 后端二选一——安卓输入法（组字不转发、
    commit 整串送入）/ Windows 触摸键盘（只送按键事件）。
  - **外接设备模型** `ExternalDevice` / `ExternalDeviceRegistry`：
    USB HID / 蓝牙 HID / WiFi 三种传输，连接状态、电量、VID/PID
    字段；连接变化驱动模式状态机；`summary()` 按三行汇总喂菜单。
- `test_input_mapper.py` — 自测 50 项：`python3 test_input_mapper.py`

## 与原型菜单的对应关系

`app-shell/ui/prototype.html` Windows 桌面演示画面右下角输入钮菜单：

| 原型菜单项 | 本模块 |
|---|---|
| 触摸/鼠标分段切换（当前高亮） | `input_menu_items` 的 `mode` 项 + `manual_switch` |
| 呼出/收起键盘 | `keyboard` 项 + `KeyboardRouter.toggle`；三指点按亦触发 |
| 外接键鼠状态（USB/蓝牙/WiFi） | `external` 项 ← `ExternalDeviceRegistry.summary()` |
| 底部回首页/设置；下载刷机中隐藏回首页 | `back_home` / `settings` 项（`busy_download_or_flash`） |
| 首页/设置无悬浮钮、桌面才有 | `floating_button_visible(Surface)` |
| 设置页「输入·触摸与键鼠」默认模式 | `InputModeController(default=...)` + 手动优先规则 |
| 设置页触摸手势说明卡 | `GestureMapper` 手势表（阈值常量在模块顶部） |

## 缺口（未做 / 待真机）

- 事件注入通道未接：抽象事件译为 QEMU/VNC/SPICE/virtio-input
  的真机层不在本模块，Ctrl+Alt+Del 等安全注意序列客人系统
  是否响应取决于通道，未验证。
- 外接设备发现未接：USB Host 枚举、蓝牙 HID 配对状态、WiFi
  键鼠协议均为规格字段，无真实监听；电量读取未接。
- 手势阈值（点按/长按/滚动/捏合）未真机调参；多指手势与
  Windows 原生触摸（客人系统直接收触摸事件）的取舍待定，
  本原型按「映射为鼠标事件」实现。
- 键盘：安卓输入法 commit 之外的选词/删除联动、Windows 触摸
  键盘呼出方式（客人系统设置/注册表）未做。
