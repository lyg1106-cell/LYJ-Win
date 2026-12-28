# drivers — 自写驱动包

## 职责

ARM64 INF-only WinUSB（adb/fastboot）、usbser 绑 MTK CDC（先描述符验证）、虚拟 COM 驱动、驱动包六层结构与 manifest 哈希校验、未签名默认拦截。

驱动文案按引擎分：原生/兼容环境只承诺已实测驱动，完整驱动归真虚拟机。

## 边界

INF-only 不是免签名，catalog 仍需签名；旧 x64 驱动包不要装进 ARM64 虚拟机；架构/签名不通过拦截不放行。

## 当前状态

验收设计已成（四层判定）；ARM64 WinUSB INF 草案
`android_winusb_arm64.inf` 已于 2026-12-28 自本地
`win-on-android/shims/` 复制迁入（原处保留），未真机验证，
VID/PID 清单待真机枚举补全，catalog 未签名。
