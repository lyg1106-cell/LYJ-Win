# app-shell/netaudio — 网络/声音/剪贴板核心逻辑（原型，未真机验证）

网络默认 NAT 零配置、桥接仅 Root、VPN 继承、断网明示；
声音播放默认通、麦克风用到才申请；剪贴板文本/图片双向、
共享目录默认只读沙箱外不可见（4851Muse 网络/声音/剪贴板
规范，2026-12-28）。本模块是纯逻辑原型：只生成配置与状态
判定，不调 Android API、不起 QEMU、不开 socket，
**未真机验证**，数值（大小上限等）为设计规格、待真机调参。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块
（feedback / router / icons / input / display）一致。
移植 Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `NetworkMode` / `NicModel` / `HostTransport` / `Connectivity` / `AudioOutput` / `MicState` / `ClipboardKind` | `enum class` |
| `PortForward` / `NetworkConfig` / `ConnectivityReport` / `ClipboardPayload` / `SyncDecision` / `SharedFolder` | `data class`（校验逻辑进 `init`） |
| `build_network_config` / `qemu_net_args` / `validate_forwards` / `assess_connectivity` | 同名顶层函数或 `object NetAudioCore`；`ipaddress` 校验换 `InetAddress` + 手写网段判断 |
| `AudioRouteController` / `ClipboardSync` / `ShareRegistry` | 同名 class；返回的指令 dict 改 sealed class（`RequestPermission` / `OpenMic` / `SwitchOutput` / `SyncVolume`…），由平台层执行 |
| `hashlib.sha256` | `MessageDigest.getInstance("SHA-256")` |
| `PurePosixPath` 路径校验 | `java.io.File` canonicalPath 前缀比对（顺带覆盖符号链接，见缺口） |

## 内容

- `netaudio_core.py`
  - **网络配置** `build_network_config` / `qemu_net_args`：
    默认 NAT（QEMU user，网段 10.0.2.0/24、网关 10.0.2.2、
    DNS 10.0.2.3、DHCP 起 10.0.2.15，零配置开箱上网）；
    网卡 virtio-net-pci 首选、e1000e 回退（inbox 驱动）；
    桥接仅 Root，没 Root 回退 NAT 并明示；断网模式不挂网卡；
    宿主 VPN 开启时标记 `vpn_inherited` 并明示流量走 VPN。
  - **端口转发** `PortForward` / `validate_forwards`：
    hostfwd 串生成；同协议+地址+宿主端口冲突检出；
    宿主端口 <1024 特权端口检出（免 Root 绑不了）；
    监听全部地址只提醒（建议 127.0.0.1 只本机）。
  - **断网判定** `assess_connectivity`：在线（WiFi/移动/有线）/
    宿主无网 / 门户认证 / 断网模式四态，各带明示横幅文案，
    宿主没网就明说、不让用户在 Windows 里猜。
  - **声音路由** `AudioRouteController`：播放默认通、扬声器
    默认输出；麦克风默认关、用到才申请权限、拒绝明示不偷开、
    用完释放；蓝牙/有线/USB 耳机接入自动切换、断开回落到
    接入前设备、无关设备断开不抢路由；音量 0-100 双向同步
    带 origin 防回声、静音同步。
  - **剪贴板** `ClipboardSync` / `ClipboardPayload`：文本
    （UTF-8，上限 1MiB）/图片 PNG（上限 10MiB）双向；
    来源标记 + SHA-256 哈希去重防循环回声（对端报回同内容
    丢弃、同端重复复制不重复转发）；空/超限/关闭不转发。
  - **共享目录** `SharedFolder` / `ShareRegistry`：默认只读
    （写/删拒绝并明示改法）；只暴露显式登记目录、未登记
    不可见；客户机相对路径映射宿主路径，`..` 穿越/绝对路径
    越界拒绝。
- `test_netaudio_core.py` — 自测 72 项：
  `python3 test_netaudio_core.py`

## 缺口（未做 / 待真机）

- 平台层未接：QEMU 实际启动参数下发、tap/桥创建（Root 路径）、
  ConnectivityManager 状态监听、RECORD_AUDIO 真申请、
  AudioManager 路由与音量键拦截、ClipboardManager 监听、
  virtiofs/9p/SMB 共享真实挂载均不在本模块，未真机验证。
- 剪贴板只建模文本/PNG：富文本（HTML/RTF）、文件列表、
  图片格式转换（BMP/DIB ↔ PNG）未做；上限数值未真机调参。
- 共享目录只做词法路径校验：符号链接指向沙箱外的真实目标
  校验须平台层 realpath 后再比前缀；文件锁、并发写、权限
  变更即时生效未做。
- 声音只建模路由与音量：采样率/延迟（virtio-sound vs HDA）、
  蓝牙 SCO 通话模式、回声消除未做；麦克风「用到才申请」的
  触发信号（客户机应用开麦事件）通道未接。
- 网络只建模配置：DNS 劫持/DoH、IPv6、端口转发冲突时
  自动换端口、桥接 DHCP 失败回退未做。
