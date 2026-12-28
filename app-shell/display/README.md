# app-shell/display — 显示/横竖屏核心逻辑（原型，未真机验证）

进 Windows 自动横屏全屏、等比缩放、三档分辨率、安全区
（4851Muse 显示规范，2026-12-28）。本模块是纯逻辑原型：
只算几何与状态，不调 Android API、不设真实分辨率，
**未真机验证**，档位数值与推荐规则为设计规格、待真机调参。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块
（feedback / router / icons / input）一致。移植 Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `ResolutionTier` / `EngineKind` / `FitMode` / `Rotation` / `Surface` / `RequestedOrientation` / `ExternalConnection` / `ExternalMode` | `enum class`（`Surface` 与 input 合并为一个） |
| `Size` / `Insets` / `Rect` / `GuestResolution` / `Viewport` / `ExternalDisplay` | `data class` |
| `OrientationController` | 同名 class；返回的指令 dict 改 data class `PlatformDirectives`，由 Activity 层执行 `requestedOrientation` / 沉浸式全屏 / 系统栏显隐 |
| `guest_resolution` / `compute_viewport` / `host_to_guest` 等纯函数 | 同名顶层函数或 `object DisplayMapper` |
| `transform_input_event(event dict)` | 对 input 的 sealed class `InputEvent` 做 `when` 分支换算坐标 |

## 内容

- `display_mapper.py`
  - **分辨率档位** `guest_resolution` / `all_tiers` / `recommend_tier`：
    流畅（长边 1280）/ 均衡（1920）/ 清晰（2560 封顶）三档，
    按宿主宽高比等比算客户机分辨率、横屏锁定、边长取偶数、
    不超过宿主原生；极小屏托底 1024x540；附 Windows 显示缩放
    建议（100/125/150%）。推荐规则按引擎分：模拟（TCG）高分屏
    默认均衡、原生虚拟化默认清晰（4K 级均衡）。
  - **等比缩放** `compute_viewport`：`LETTERBOX` 完整显示+黑边
    （默认，不丢内容）/ `CROP` 铺满+裁切（给出客户机可见区）；
    不提供非等比拉伸。安全区 `safe_rect` 扣挖孔/手势条，
    `insets_for_corner` 做圆角避让；画面在安全区内居中。
  - **坐标变换** `host_to_guest` / `guest_to_host` /
    `host_delta_to_guest`：宿主触摸坐标 ↔ 客户机坐标，
    含画面顺时针旋转 0/90/180/270；黑边点击返回 `None`
    （忽略），`clamp=True` 夹到边缘（拖动越界不断触）。
  - **与 input 对接** `transform_input_event`：`GestureMapper`
    事件坐标是宿主坐标，本函数把带 x/y 的事件换算为客户机坐标、
    `mouse_move_rel` 的 dx/dy 按缩放比+旋转换算、其余事件透传；
    黑边上的绝对坐标事件整条丢弃（返回 `None`，不注入）。
  - **横竖屏状态机** `OrientationController`：首页/设置竖屏锁定
    ↔ 进 Windows 横屏（`sensor_landscape` 允许左右翻转）全屏
    沉浸、输入悬浮钮只桌面显示；退出恢复进 Windows 前的外壳页
    （或指定页）；Windows 中竖屏角度被横屏锁定忽略、0/180 翻转
    记录；每次变化返回平台指令 dict。
  - **外接显示模型** `ExternalDisplay`：尺寸/刷新率/DPI/连接
    （USB-C DP / HDMI / WiFi 投屏）/镜像或扩展字段；接入后
    Windows 输出切外接、断开回落手机屏且不退出 Windows；
    外壳页接入只登记、进 Windows 生效。
- `test_display_mapper.py` — 自测 64 项：`python3 test_display_mapper.py`

## 坐标系约定

- 宿主坐标：当前方向窗口物理像素，原点左上。
- 客户机坐标：Windows 帧缓冲像素，恒横屏（宽>=高）。
- `rotation`：客户机画面在宿主窗口内顺时针旋转角；
  正常横屏全屏为 0，180 为横屏翻转，90/270 为宿主被迫竖屏等场景。

## 缺口（未做 / 待真机）

- 平台层未接：`requestedOrientation`、沉浸式全屏、挖孔
  `WindowInsets` 读取、真实分辨率下发（QEMU/VNC/SPICE/virtio-gpu
  模式设置）均不在本模块，未真机验证。
- 档位长边（1280/1920/2560）、推荐规则、圆角避让系数、
  Windows 缩放建议均为设计规格，未按真机帧率/发热调参；
  折叠屏/平板宽高比、4K 外接屏档位未单独设计。
- 外接显示只有规格字段：DisplayManager 发现、模式协商、
  镜像/扩展的真实渲染路径、WiFi 投屏协议未做。
- 动态分辨率（窗口尺寸变化时客户机跟随改分辨率）、
  多显示器拓扑、HDR/色域、刷新率同步未做。
