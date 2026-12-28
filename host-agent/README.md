# host-agent — 安卓宿主代理

## 职责

UsbManager 枚举/授权/claim、模式迁移编排状态机（按物理端口绑身份）、fd 经 QMP getfd 传 QEMU、9008/MTK 宿主协议代理、虚拟 COM/WinUSB 桥、刷机写前身份复核与审计。

## 边界

非 Root 时 QEMU 看不到 USB 设备节点，必须由本模块拿授权与 fd；授权弹窗时序是 MTK 成败关键，默认处理应用引导必须做完。

## 当前状态

USB 探针 App 已编出，工程已迁入 `usb-probe/`（独立探针包名，见 ARCHITECTURE 注）；编排与代理设计已成，未真机验证。
目标机只读检查脚本在 `device-check/`（采集 sh + 判定/脱敏 py，mock 自测通过，未真机）。
