# QEMU 目标树锁定核查（2026-12-28）

结论先行：**主线锁定 QEMU v11.2.0 tag**（2026-12-18 官方发布），
Android 构建若因工具链/依赖卡死，**回退 stable-10.0 的 v10.0.16**
（2026-12-01 发布）；两棵树 `usb_host_open` 均已有 `hostfd` 参数、
`usb_host_reset_state` 均已合入。fdname 补丁仍是草案，**未 apply、
未编译、未真机验证**，落地时按锁定树 rebase。

## 版本锁定

| 档位 | 版本/tag | 依据 |
|---|---|---|
| 主线 | `v11.2.0` | qemu.org 2026-12-18 发布公告，最新稳定版 |
| 回退 | `v10.0.16`（stable-10.0） | lore 2026-12-01 stable 发布公告；stable-10.0.17 补丁串已含 reset_state |
| 仅参考不锁定 | Vectras 社区版 QEMU 包（版本随包、3dfx 版 9.2.x 一代）、Play 版 QEMU 10.0.2 | Vectras README 明示 QEMU 版本由安装包决定、不由 APK 固定；只借做法不借代码 |

锁定理由：自研构建不跟 Vectras 的包走；v11.2.0 是当前最新稳定，
usb-host 近期修复（reset_state，issue 3189）已在内；回退档选
仍在维护的 stable-10.0，避免一卡死就无路。升级锁定须重新核对
host-libusb.c 结构与补丁上下文，并更新本文件日期。

## hostfd 语义核查

- 已确认：`usb_host_open(USBHostDevice *s, libusb_device *dev,
  int hostfd)` 签名在 stable-10.0 与 11.2 两棵树都存在（lore
  2026-12-07 原补丁与 2026-12-17 stable-10.0.17 补丁串上下文
  均为此签名）；该参数至少 2021 年上游讨论中已存在，不是新加的
  Android 通道。
- 已确认：`usb_host_reset_state()`（清 altsetting/ninterfaces/
  configuration）已合入 11.2（2026-12-08 pull）并回移到
  stable-10.0.17 补丁串；补丁 rebase 时不要重复实现。
- **已确认（2026-12-28 查 v11.2.0 源码，commit
  88504569ca0b）**：已有 fd 直通入口——`hostdevice` 属性
  （`hw/usb/host-libusb.c:1807`，LIBUSB_API >= 0x01000107）
  在 realize（:1233）`qemu_open(hostdevice, O_RDWR)` 后调
  `usb_host_open(s, NULL, fd)`；open（:968）`dev==NULL` 分支
  `libusb_wrap_sys_device(ctx, hostfd, &s->dh)` 并记
  `s->hostfd=hostfd`。普通路径传 `dev!=NULL, hostfd=0`；
  `s->hostfd` 初值 -1（:1230）。fdname 补丁因此只做
  fdname→hostfd 桥，已 rebase 到 v11.2.0 并通过
  `git apply --check`（未编译、未真机）。
- 已确认的两个上游坑（补丁已处理）：① v11.2.0 无
  `needs_autoscan`，所有 usb-host 都进 hostdevs，
  `usb_host_auto_check` 对 match 全零的直通设备会误匹配、
  `seen==0` 会误关；② open 失败（wrap 失败/attach 失败/
  bh_postld_pending）与 exit notifier 不 close hostfd，
  泄漏。另：全局 ctx 为普通 `libusb_init`，免 Root 须在
  首个直通设备 realize 时以 NO_DEVICE_DISCOVERY 初始化，
  代价是同进程 autoscan 枚举失效（混合模式不支持）。

## libusb 要求

- 下限 **>= 1.0.24**：`libusb_wrap_sys_device` 与
  `LIBUSB_OPTION_NO_DEVICE_DISCOVERY` 同为 1.0.24 引入
  （libusb ChangeLog，2020-12-09）。
- 建议 **>= 1.0.27**：1.0.27 起 NO_DEVICE_DISCOVERY 改为
  per-context（ChangeLog 2024-01-31），独立 fd_ctx 方案更干净；
  低于此版 set_option 作用域须在落地时实测。
- 免 Root 配方（libusb 官方 android/README）：
  `libusb_set_option(NULL, LIBUSB_OPTION_NO_DEVICE_DISCOVERY,
  NULL)` → `libusb_init(&ctx)` →
  `libusb_wrap_sys_device(ctx, (intptr_t)fd, &devh)`；
  wrap 的 fd 须保持打开到 `libusb_close`，且 `libusb_close`
  **不关**该 fd，之后由调用方自己 close（libusb 官方文档；
  QEMU 上游 close 亦在 libusb_close 后 close(s->hostfd)）。
  旧文档「wrap 后 fd 归 libusb、不要单独 close」为误记，已改。
- 构建开关见 `fd-patch/build-switches.md`（`--enable-libusb`
  必开不靠 auto、CONFIG_POSIX、qemu-xhci）。

## 缺口

- 补丁已对 v11.2.0 做 `git apply --check`，但未编译；
  monitor_cur 同源、wrap 后 bus/addr/port 返回值、
  detach/attach 跳过、NO_DEVICE_DISCOVERY 全局 ctx 对
  autoscan 的影响均未真机验。
- Android/PRoot 构建链（glibc vs bionic、libusb 来源）未核对；
  现有 Vectras 运行时大概率无 libusb，落地 = 重编 QEMU +
  自带 libusb。
- 性能与真机结论无：TCG 估计原生 15%–35% 未真机实测，
  x64 为实验档，驱动文案按引擎分。

## 来源（查询日期 2026-12-28）

- QEMU 11.2.0 发布：https://www.qemu.org/2026/12/18/qemu-11-2-0/
- QEMU 10.0.16 stable：https://lore.kernel.org/all/20261201055949.971794-1-mjt@tls.msk.ru/
- usb-host reset_state 原补丁：https://lore.kernel.org/qemu-devel/20261207192319.624602-1-dongwon.kim%40intel.com/
- stable-10.0.17 同补丁：https://lore.kernel.org/all/20261217155527.2551635-42-mjt@tls.msk.ru/
- libusb android/README：https://github.com/libusb/libusb/blob/master/android/README
- libusb ChangeLog：https://raw.githubusercontent.com/libusb/libusb/master/ChangeLog
- Vectras 社区版 README：https://github.com/xoureldeen/Vectras-VM-Android
