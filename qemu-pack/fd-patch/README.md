# QEMU usb-host fdname 补丁落地准备

2F 开发部 · QEMU 补丁组。承接 USB 探针（`../usb-probe/`，G0–G5 设计、
`QmpFdSender` 已真实实现 getfd/device_add/closefd），本目录只做补丁
落地准备：**不构建 Vectras、不动 Vectras-src、不应用补丁到任何源码树**。

## 文件

1. `0001-usb-host-fdname.patch` —— diff 草案（`hw/usb/host-libusb.c`
   加 `fdname` 属性、`libusb_wrap_sys_device`、NO_DEVICE_DISCOVERY
   独立 context）。**未 apply、未编译**，上下文行号为近似值，落地时
   以目标树实际版本为准 rebase。
2. `build-switches.md` —— 构建开关清单（configure/meson、libusb 版本
   下限、Android/PRoot 注意事项、构建后自检）。
3. `g3-verification.md` —— 与探针 G3 对接的验证步骤（前置、命令、
   通过/失败判定、与探针 README 的两处口径修正）。

## 静态核对结论（2026-12-28）

核对方式：公开源码页面只读查看（Launchpad 上的 QEMU
`hw/usb/host-libusb.c` 镜像全文、lore.kernel.org 2026-12 的
usb-host 补丁、libusb 官方 android/README、QEMU monitor/fds.c
公开镜像）。浅克隆 `../qemu-src-readonly/` 时 sparse 设置失败且
该目录触发执行风险检查，未在其内运行任何命令、未用其内容；
落地构建前须在获批的源码树上重新核对。

### 已核对（有公开源码依据）

- `hw/usb/host-libusb.c` 结构：`TYPE_USB_HOST_DEVICE "usb-host"`；
  `struct USBHostDevice`（parent_obj、match{bus_num,addr,port,
  vendor_id,product_id}、needs_autoscan、dev/dh、ddesc、ifs[]）；
  文件已 `#include "monitor/monitor.h"`——补丁调 monitor fd 接口
  不需要新增 include。
- 属性表 `usb_host_dev_properties[]`：hostbus/hostaddr/hostport
  （`DEFINE_PROP_STRING`）/vendorid/productid/isobufs/isobsize/
  loglevel/pipeline。加 `fdname` 照 hostport 的写法即可。
- `usb_host_realize(USBDevice*, Error**)`：hostbus+hostaddr 精确
  匹配时 `needs_autoscan=false` 并直接 open；其余进 hostdevs
  列表走 `usb_host_auto_check` 每 2 秒扫描。fd 模式必须走前一条
  路（不进 autoscan，免 Root 下扫描必失败且 seen==0 会误关设备）。
- `usb_host_init()`：全局 `static libusb_context *ctx`，普通
  `libusb_init(&ctx)` + `libusb_set_pollfd_notifiers`。免 Root
  Android 上普通 init 会扫 `/dev/bus/usb` 被 SELinux 拦——这正是
  NO_DEVICE_DISCOVERY 要解的；但全局 ctx 改成 no-discovery 会
  废掉普通 usb-host 的枚举/autoscan，所以补丁用**独立 fd_ctx**。
- `usb_host_close()`：abort xfers → detach → release interfaces →
  `libusb_reset_device` → attach kernel → `libusb_close(s->dh)`。
  fd 模式下 attach_kernel 无意义、reset 会触发目标机重枚举，
  补丁在 fd 模式跳过这两步（reset 语义见 patch 注释，需真机定）。
- monitor 侧现成接口（`include/monitor/monitor.h` 声明、
  `monitor/fds.c` 实现）：`qmp_getfd(fdname)` 收 SCM_RIGHTS 存
  命名 fd；`int monitor_get_fd(Monitor*, const char *fdname,
  Error**)` 取出并**转移所有权**（从命名表移除）；
  `int monitor_fd_param(Monitor*, const char *fdname, Error**)`
  非数字名走 monitor_get_fd、数字名按裸 fd 解析。补丁用
  monitor_fd_param，探针传非数字名即可。
- libusb 侧：`libusb_wrap_sys_device(ctx, (intptr_t)fd, &handle)`
  （1.0.24 起有此 API 与 `LIBUSB_OPTION_NO_DEVICE_DISCOVERY`）；
  官方 android/README 的免 Root 配方是
  `libusb_set_option(NULL, LIBUSB_OPTION_NO_DEVICE_DISCOVERY, NULL)`
  后 `libusb_init(&ctx)` 再 wrap。wrap 后 fd 所有权归 libusb，
  `libusb_close(handle)` 会关 fd，**不要再单独 close**。
- 新版上游（2026-12 lore 的 stable-10.0 补丁上下文）里
  `usb_host_open` 签名已是
  `usb_host_open(USBHostDevice *s, libusb_device *dev, int hostfd)`，
  且已有 `usb_host_reset_state()` 在 open 时清 altsetting/
  ninterfaces/configuration。旧版镜像里签名是
  `usb_host_open(s, dev)`、内部 `libusb_open(dev, &s->dh)`。

### 未核对（落地时必须先确认，勿当事实）

- 新版 `hostfd` 参数的语义：是已有的 fd 直通入口（libvirt 传
  /dev/bus/usb fd 的路？）还是内部重构。**若目标树已有 hostfd
  通道，补丁应复用它、只加 fdname→hostfd 的桥，不要再写一套
  wrap 逻辑。** 这是落地第一步要查清的。
- `device_add` 执行时 `monitor_cur()` 是否就是发 getfd 的那个
  QMP monitor（命名 fd 存在 per-monitor 表里，取错 monitor
  就取不到）。探针用同一条 QMP 连接发 getfd 和 device_add，
  理论上同 monitor，未实测。
- wrap 后 `libusb_get_bus_number/address/port_numbers` 在
  Android 上的返回值（可能为 0/失败）：补丁已做容错（bus/addr
  只用于日志与 product_desc），但 `usb_host_get_port` 失败时
  s->port 为空对客户机的影响未验。
- `libusb_kernel_driver_active/detach` 在 wrap 的 fd 上是否
  返回 NOT_SUPPORTED：补丁在 fd 模式直接跳过 detach/attach，
  claim interfaces 仍走原路，未验。
- fd_ctx 的 pollfd notifier 与全局 ctx 共用
  `usb_host_handle_fd`（写死全局 ctx）的问题：补丁草案给了
  per-context handler 写法，未编译验证。
- 目标构建树（Vectras 的 QEMU 版本与补丁栈）与上游的差异：
  本轮按要求未动 Vectras-src，未核对。

## 与探针的两处口径修正（重要）

1. **G5 closefd 会失败且属预期**：`monitor_get_fd` 取 fd 时
   就把命名条目移除了，device_del 后再 `closefd 同名` 必然
   报 not found。探针 `QmpFdSender.closeFd` 现在会抛错。
   修法二选一：探针把 closefd 失败降级为日志（推荐，fd 已随
   libusb_close 关闭、无泄漏）；或补丁不消费命名 fd（需改
   monitor 层，不推荐）。详见 g3-verification.md。
2. **fdname 不能以数字开头**：monitor_add_fd 拒绝数字开头名
   （与裸 fd 语法冲突）。探针传名时用如 `usbprobe0` 这种
   字母开头名（MainActivity 现传什么名落地时核对）。

## 落地顺序（下一轮）

目标树已锁定（见 `../TARGET-TREE.md`，2026-12-28）：主线
`v11.2.0`、回退 `v10.0.16`，两树均有 hostfd 参数与
reset_state。本草案仍未 apply、未编译。

1. 在锁定树源码确认 `hostfd` 语义与调用方传值：已有直通
   通道则只做 fdname→hostfd 桥，否则维持独立 fd_ctx 方案。
2. 按目标树 rebase 本草案，编译只验 host-libusb.c 一个文件
   过不过（构建开关见 build-switches.md）。
3. 真机按 g3-verification.md 跑 G3，再回探针跑完整 G0–G5
   两轮。

## 迁入说明（2026-12-28）

来源：本地目录 `win-on-android/qemu-fd-patch/` 复制迁入，原处保留。
状态：补丁草案未 apply、未编译、未真机验证，落地时按目标 QEMU
版本 rebase 后再验 G3。

## 2026-12-28 rebase 结论（覆盖上文旧草案口径）

已浅克隆锁定树 QEMU v11.2.0（commit 88504569ca0b）只读核查
`hw/usb/host-libusb.c`，结论：**上游已有 hostfd 通道，补丁
瘦身为 fdname→hostfd 桥**，旧草案的独立 fd_ctx +
`usb_host_open_fd` 第二套 wrap 逻辑已删除。

- hostfd 语义：`hostdevice` 属性（:1807）→ realize（:1233）
  `qemu_open` → `usb_host_open(s, NULL, fd)`（:968）→
  `libusb_wrap_sys_device(ctx, hostfd, &s->dh)`，`s->hostfd`
  记 fd（初值 -1 :1230）；普通路径 `dev!=NULL, hostfd=0`。
- fd 所有权纠正：`libusb_close` **不关** wrap 的 fd，须保持
  打开到 libusb_close 后由调用方 close（libusb 官方文档；
  上游 close :1147 亦然）。上文「wrap 后 fd 归 libusb、
  不要单独 close」为误记，以本节为准。
- v11.2.0 无 `needs_autoscan`：所有设备进 hostdevs，
  auto_check 对 match 全零直通设备误匹配、`seen==0` 误关；
  补丁在 auto_check 两处跳过 fdname/hostdevice。
- 全局 ctx：首个直通设备（fdname/hostdevice）realize 时以
  NO_DEVICE_DISCOVERY 初始化（libusb >=1.0.27 用
  `libusb_init_context`，旧版 set_option 前置弃用路径）；
  代价同进程 autoscan 枚举失效，混合模式不支持。独立
  fd_ctx 方案因事件处理多处写死全局 ctx 而放弃。
- 补齐上游泄漏：open 失败三路径与 exit notifier 均 close
  hostfd；fdname 模式 close/fail/exit 跳过 reset+attach
  （真机定）。
- 新补丁 `0001-usb-host-fdname.patch` 已对干净 v11.2.0 树
  `git apply --check` 通过（1 文件 +79/-12）；**未编译、
  未真机验证**。下一步：安卓构建链编译 host-libusb.c，
  再真机 G3（monitor_cur 同源、bus/addr/port、detach
  行为在此验）。
