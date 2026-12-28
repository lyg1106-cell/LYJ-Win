# QEMU 安卓构建链核查（2026-12-28）

结论先行：**两条路，里程碑0 先走 PRoot+Alpine(musl) 路**，NDK/bionic
原生路作长期目标。目标树 QEMU v11.2.0（回退 v10.0.16），fdname 补丁
已 rebase 未编译；本文件只核构建链，**未编译、未真机验证**。

## 路线对比

| | A. PRoot + Alpine | B. NDK / bionic 原生 |
|---|---|---|
| libc | musl（Alpine rootfs 内） | bionic（Android 系统） |
| QEMU 来源 | Alpine 官方 qemu 包或在 Alpine 内自编 | NDK 交叉编译，依赖全自编 |
| 参照 | Vectras 社区版：bootstrap+Alpine 经 PRoot，在线 QEMU 包 | Vectras Play 版 QEMU 10 原生；Termux 包 NDK+bionic |
| fd 直通 | QMP Unix socket 跨 PRoot 边界，路径/SELinux 待验 | 同进程/同 uid，fd 传递最干净 |
| 代价 | PRoot ptrace 开销、路径映射、性能损耗 | bionic 缺 POSIX 接口需补丁（execinfo、pthread 等），glib/pixman/libslirp/libusb 全交叉编 |
| 许可证 | QEMU GPL-2.0 独立进程聚合，附源码 | 同左；借做法不借 Vectras 代码 |

## 依赖（v11.2.0）

- 必需：glib、pixman（BLFS qemu-11.2.0 页列 GLib/Pixman 为 Required）。
- 构建工具：meson、ninja、python3、flex、bison、pkgconf
  （QEMU docs/devel/build-environment.rst 最小清单）。
- 本项目必需可选：libusb >=1.0.24（建议 >=1.0.27，见 TARGET-TREE.md）、
  libslirp（user 网络 NAT）、dtc/libfdt（aarch64 target）。
- 关：libudev、usb-redir、gtk/sdl（无头+自有显示，见 fd-patch/build-switches.md）。

## libusb 来源

- 官方 android/README：NDK ndk-build 编 libusb，免 Root 用
  NO_DEVICE_DISCOVERY + wrap_sys_device(fd)。
- PRoot 路：在 Alpine 内编/装 libusb（musl），与 QEMU 同 rootfs，
  禁与 bionic 版混搭。
- Termux 有 libusb 包与 TERMUX_USB_FD 补丁生态，只作参照不依赖。

## 落地顺序（未执行）

1. Alpine aarch64 rootfs 内装构建依赖，编 v11.2.0 + fdname 补丁，
   `--enable-libusb` 确认摘要 YES。
2. 构建后自检（build-switches.md 四项：libusb YES、fdname 属性、
   getfd 命令、libusb 版本）。
3. 真机 G0–G5；PRoot 性能/路径问题成立再切 NDK 路。

## 缺口

- 未编译：Alpine 当前 qemu/libusb 版本、musl 下 host-libusb 行为、
  PRoot 内 QMP socket 与 SCM_RIGHTS、SELinux 放行均未验。
- NDK 路 bionic 补丁量未评估；glib 交叉编版本未锁定。
- 性能估计原生 15%–35% 未真机实测，x64 实验档。

## 来源（查询日期 2026-12-28）

- https://linuxfromscratch.org/blfs/view/svn/postlfs/qemu.html
- https://github.com/qemu/qemu/blob/master/docs/devel/build-environment.rst
- https://github.com/xoureldeen/Vectras-VM-Android
- https://raw.githubusercontent.com/wiki/termux/termux-packages/Termux-execution-environment.md
- https://github.com/libusb/libusb/blob/master/android/README
