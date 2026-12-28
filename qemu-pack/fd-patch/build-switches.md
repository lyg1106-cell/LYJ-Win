# QEMU fdname 补丁构建开关清单

只列开关与自检，**本轮不构建**。目标树版本未核对（未动
Vectras-src），开关名以 QEMU 上游 meson_options.txt 公开镜像
为准：`libusb` 是 feature 型 option（auto），configure 对应
`--enable-libusb/--disable-libusb`。

## 必开

| 开关 | 值 | 为什么 |
|---|---|---|
| `--enable-libusb` | 开（不要靠 auto） | host-libusb.c 编不编全靠它；auto 在缺 libusb-dev 时会静默关掉，usb-host 设备直接不存在，G3 报 driver 不存在易误判成补丁没生效 |
| libusb 版本 | >= 1.0.24 | `libusb_wrap_sys_device` 与 `LIBUSB_OPTION_NO_DEVICE_DISCOVERY` 同为 1.0.24 引入（libusb ChangeLog 已核对）。低于此版补丁编译不过或 option 无效 |
| target | 至少含实际要跑的 softmmu（x86_64 和/或 aarch64） | usb-host 是 system 模拟设备，linux-user target 没有 |
| `CONFIG_POSIX` | 构建环境天然满足（Linux/Android/PRoot） | QMP `getfd` 只在 POSIX 宿主编译（qapi 条件已核对）；Windows 宿主构建无 getfd，fdname 无从谈起 |
| qemu-xhci | 随 softmmu 默认有 | 探针 G3 挂 `bus=xhci0.0`；启动参数 `-device qemu-xhci,id=xhci0`，不是构建开关但列在这里防漏 |

## 建议关/按需

| 开关 | 建议 | 说明 |
|---|---|---|
| `--disable-libudev` | Android/PRoot 构建关 | libudev 枚举宿主设备，免 Root Android 无 udev；留着可能 configure 探测失败或运行时无谓扫描。桌面 Linux 验证构建可留 |
| `--disable-usb-redir` | 可关 | 与 fd 直通无关；少一个 libusbredir 依赖。将来走 usbredir 备选路再开 |
| `--disable-docs`、`--disable-gtk`、`--disable-sdl` 等 UI | 按运行时形态定 | Vectras 类 PRoot 运行时通常无头/自有显示；与本补丁无关，照目标树现有配置，别为补丁改 UI 开关 |
| `--enable-debug` | 首轮联调开 | 断言与日志对定位 realize/wrap 失败有用；性能验证前关掉重编 |
| trace | 保留默认 | host-libusb 有 trace_usb_host_* 事件，G3 排障可用 `-trace 'usb_host_*'`（事件名以目标树 trace-events 为准，未逐个核对） |

## Android / PRoot 运行时注意

- libusb 必须与 QEMU 同一运行时环境构建（同为 PRoot 内的
  glibc，或同为 bionic NDK 构建），混搭会加载失败；这属于
  目标树构建链问题，本轮未核对 Vectras 的 QEMU/libusb 来源
  （其构建报告称 QEMU 运行时在线下载、build.sh 依赖里无
  libusb-dev、configure 未开 libusb——据摘要转述，引用前
  以目标树现查为准）。**即：现有 Vectras 运行时大概率没有
  libusb，补丁落地 = 重编 QEMU + 自带 libusb，不是改个
  参数就行。**
- QMP 必须是 Unix socket（TCP 带不了 SCM_RIGHTS），socket
  路径 PRoot 内外都可见、SELinux 放行（探针 README 已列）。
- 免 Root 下 QEMU 进程本身不要试图打开 `/dev/bus/usb/*`：
  普通 usb-host autoscan、`info usbhost`（hmp_info_usbhost
  会 get_device_list）都可能触发扫描失败日志；fd 模式不进
  autoscan 已避开前者，联调时别用 info usbhost 排障，
  用 `info usb`（客户机侧）。

## 构建后自检（不跑客户机先过这关）

1. configure 摘要里确认 `libusb support: YES`（摘要措辞以
   目标版本为准），不是 auto 静默关。
2. `qemu-system-<arch> -device usb-host,help` 输出含
   `fdname` 属性（属性名与补丁一致）；不含 = 补丁没进或
   libusb 没开，先修构建不要上真机。
3. `qemu-system-<arch> -qmp unix:/tmp/qmp.sock,server,nowait`
   起最小客户机，QMP 发 `query-commands` 确认含 `getfd`；
   再发 `device_add` 带不存在的 fdname，应得到明确报错
   （取不到命名 fd）而不是属性不存在——前者证明补丁在、
   只差探针送 fd，后者证明补丁没生效。
4. 动态链接检查：QEMU 二进制实际链接的 libusb 版本
   >= 1.0.24（PRoot 内 `ldd`/版本符号以环境为准）。

## 未核对

- 目标树 QEMU 版本、现有 configure 参数、libusb 来源与版本。
- `libusb_init_context` 引入版本（补丁草案里标待核对）；
  草案用的是官方 android/README 的 set_option+init 配方，
  不依赖 init_context。
- meson option 在目标树是否改名（上游近期有 QAPI 化属性
  的补丁串在飞，属性注册方式可能变，rebase 时核对
  DEFINE_PROP_STRING 是否仍适用）。
