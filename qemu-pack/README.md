# qemu-pack — 免 Root 真 Windows 档

## 职责

QEMU 构建与补丁（usb-host fdname、libusb 无总线枚举）、三档性能预设（工具箱/QQ微信/省电）、Win10 x64（实验档）无人值守安装与精简、驱动预装顺序。

## 边界

TCG 纯模拟性能有限（估计原生 15%–35%，未真机实测）；刷机成败取决于 USB 直通与重枚举，不只看 Windows 版本。

## 当前状态

目标树已锁定（2026-12-28 核查，见 `TARGET-TREE.md`）：主线
QEMU `v11.2.0`，回退 stable-10.0 `v10.0.16`；libusb >= 1.0.24
（建议 >= 1.0.27）。hostfd 语义已查锁定树源码（2026-12-28）：上游已有
hostdevice→hostfd→wrap 通道，fdname 补丁已 rebase 到 v11.2.0
并通过 `git apply --check`，仍未编译、未真机验证。安卓构建链
已核查（见 `ANDROID-BUILD.md`）：里程碑0 先 PRoot+Alpine(musl)，
NDK/bionic 原生作长期目标。
